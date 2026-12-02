// kino-stt: Apple's on-device speech recogniser (the Siri/Dictation engine)
// as a tiny HTTP service on the Mac Mini, for the Pi5's stt_node.
//
//   POST /stt?lang=en-IN&context=Kino,Hey%20Kino    body = one WAV utterance
//     -> 200 {"transcript": "...", "secs": 0.31, "on_device": true}
//   GET  /health -> 200 {"ok": true, "auth": "authorized", "locales": [...]}
//
// Same shape as Sarvam's REST call (one whole utterance in, text out), so the
// Pi side is a 40-line provider: pi5_voice_pkg/stt_providers/apple.py.
// On-device only by default (no audio leaves the Mac); ?server=1 lets Apple's
// servers help when the on-device model is missing for that locale, and
// ?mode=server uses Apple's server model even when an on-device one exists --
// the bigger model Siri and Dictation use (for A/B tests; audio goes to Apple).
// ?lm=1 adds the custom language model built at start from kino_lm.txt (next to
// the .app): phrases + pronunciations that teach the recogniser the name "Kino"
// (2026-11-29: en-IN heard it as "Chino"/"Kinna"/"You know"). /health shows its state.
// No Telugu: SFSpeechRecognizer has no te-IN at all (probed 2026-10-10,
// macOS 15.5) -- en-IN and hi-IN only for India, hi-IN without an on-device model.
//
// Build + run: scripts/mac_mini/stt_server/build.sh, then ./kino-stt [port]

import Foundation
import Network
@preconcurrency import Speech

let port = UInt16(CommandLine.arguments.dropFirst().first ?? "") ?? 8091
let defaultLocale = "en-IN"
let timeoutS = 15.0

// MARK: - recognition

enum STTError: Error { case badLocale(String), unavailable(String), failed(String), timeout }

/// One recogniser per locale, built once (building one costs ~50 ms).
final class Recognizers: @unchecked Sendable {
    private var cache: [String: SFSpeechRecognizer] = [:]
    private let lock = NSLock()
    func get(_ id: String) throws -> SFSpeechRecognizer {
        lock.lock(); defer { lock.unlock() }
        if let r = cache[id] { return r }
        guard let r = SFSpeechRecognizer(locale: Locale(identifier: id)) else { throw STTError.badLocale(id) }
        r.defaultTaskHint = .dictation
        cache[id] = r
        return r
    }
}
let recognizers = Recognizers()

// MARK: - custom language model (kino_lm.txt)

/// Built once at start, for en-IN only (the robot's locale). Read-only after that.
final class CustomLM: @unchecked Sendable {
    private let lock = NSLock()
    private var _config: SFSpeechLanguageModel.Configuration?
    private var _state = "none"
    var config: SFSpeechLanguageModel.Configuration? { lock.lock(); defer { lock.unlock() }; return _config }
    var state: String { lock.lock(); defer { lock.unlock() }; return _state }
    func set(_ c: SFSpeechLanguageModel.Configuration?, _ st: String) { lock.lock(); _config = c; _state = st; lock.unlock() }
}
let customLM = CustomLM()
let lmLocale = "en-IN"

func lmFile() -> URL {
    if let p = ProcessInfo.processInfo.environment["KINO_LM"], !p.isEmpty { return URL(fileURLWithPath: p) }
    return URL(fileURLWithPath: Bundle.main.bundlePath).deletingLastPathComponent().appendingPathComponent("kino_lm.txt")
}

func buildData(_ lines: [String], pronunciations: Bool) -> (SFCustomLanguageModelData, Int, Int) {
    let data = SFCustomLanguageModelData(locale: Locale(identifier: lmLocale), identifier: "com.kino.stt", version: "1")
    var phrases = 0, prons = 0
    for raw in lines {
        let line = raw.trimmingCharacters(in: .whitespaces)
        if line.isEmpty || line.hasPrefix("#") { continue }
        let f = line.components(separatedBy: "\t")
        if f[0] == "@pron" {
            if pronunciations && f.count >= 3 {
                data.insert(term: SFCustomLanguageModelData.CustomPronunciation(grapheme: f[1], phonemes: [f[2]]))
                prons += 1
            }
        } else if f.count >= 2, let n = Int(f[0]) {
            data.insert(phraseCount: SFCustomLanguageModelData.PhraseCount(phrase: f[1], count: n))
            phrases += 1
        }
    }
    return (data, phrases, prons)
}

/// Export + compile the model; with pronunciations first, without if the phoneme set is refused.
func prepareCustomLM() async {
    let src = lmFile()
    guard let text = try? String(contentsOf: src, encoding: .utf8) else {
        customLM.set(nil, "none (no \(src.path))"); return
    }
    let lines = text.components(separatedBy: .newlines)
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("kino-stt-lm", isDirectory: true)
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    var lastError = ""
    for withProns in [true, false] {
        let (data, phrases, prons) = buildData(lines, pronunciations: withProns)
        let bin = dir.appendingPathComponent(withProns ? "kino_lm_p.bin" : "kino_lm.bin")
        let cfg = SFSpeechLanguageModel.Configuration(languageModel: dir.appendingPathComponent(withProns ? "lm_p" : "lm"))
        do {
            try? FileManager.default.removeItem(at: bin)
            try await data.export(to: bin)
            try await SFSpeechLanguageModel.prepareCustomLanguageModel(for: bin, clientIdentifier: "com.kino.stt",
                                                                       configuration: cfg)
            customLM.set(cfg, "ready (\(phrases) phrases, \(prons) pronunciations)")
            print("kino-stt: custom LM \(customLM.state)"); fflush(stdout)
            return
        } catch {
            lastError = "\(error)"
            print("kino-stt: custom LM with pronunciations=\(withProns) failed: \(error)"); fflush(stdout)
        }
    }
    customLM.set(nil, "error: \(lastError)")
}

/// Resumes a continuation exactly once (the result handler fires many times).
final class Once<T: Sendable>: @unchecked Sendable {
    private var done = false
    private let lock = NSLock()
    private let cont: CheckedContinuation<T, Error>
    init(_ c: CheckedContinuation<T, Error>) { cont = c }
    func finish(_ r: Result<T, Error>) {
        lock.lock(); defer { lock.unlock() }
        if done { return }
        done = true
        cont.resume(with: r)
    }
}

func transcribe(wav: Data, locale: String, context: [String], allowServer: Bool,
                preferServer: Bool = false, useLM: Bool = false) async throws -> (String, Bool) {
    let rec = try recognizers.get(locale)
    guard rec.isAvailable else { throw STTError.unavailable("recogniser for \(locale) not available") }
    let onDevice = rec.supportsOnDeviceRecognition && !preferServer
    if !onDevice && !allowServer && !preferServer {
        throw STTError.unavailable("no on-device model for \(locale) (pass server=1 to allow Apple's servers)")
    }
    let url = FileManager.default.temporaryDirectory
        .appendingPathComponent("kino-stt-\(UUID().uuidString).wav")
    try wav.write(to: url)
    defer { try? FileManager.default.removeItem(at: url) }

    let req = SFSpeechURLRecognitionRequest(url: url)
    req.requiresOnDeviceRecognition = onDevice
    req.shouldReportPartialResults = false
    req.addsPunctuation = true
    req.taskHint = .dictation
    if !context.isEmpty { req.contextualStrings = context }   // "Kino" instead of "Metro"
    if useLM && onDevice && locale == lmLocale, let cfg = customLM.config {
        req.customizedLanguageModel = cfg                     // needs on-device recognition
    }

    let text: String = try await withCheckedThrowingContinuation { cont in
        let once = Once(cont)
        var task: SFSpeechRecognitionTask?
        task = rec.recognitionTask(with: req) { result, error in
            if let result, result.isFinal {
                once.finish(.success(result.bestTranscription.formattedString))
            } else if let error = error as NSError? {
                // 1110 = "No speech detected": a normal empty result, not a failure
                // (stt_providers/base.py: ProviderUnavailable is for real faults only).
                if error.domain == "kAFAssistantErrorDomain" && error.code == 1110 {
                    once.finish(.success(""))
                } else {
                    once.finish(.failure(STTError.failed("\(error.domain) \(error.code): \(error.localizedDescription)")))
                }
            }
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + timeoutS) {
            task?.cancel()
            once.finish(.failure(STTError.timeout))
        }
    }
    return (text.trimmingCharacters(in: .whitespacesAndNewlines), onDevice)
}

// MARK: - HTTP (just enough of HTTP/1.1 for one request per connection)

func json(_ obj: Any) -> Data { (try? JSONSerialization.data(withJSONObject: obj)) ?? Data("{}".utf8) }

func respond(_ conn: NWConnection, _ status: Int, _ body: Data) {
    let reason = [200: "OK", 400: "Bad Request", 404: "Not Found", 503: "Service Unavailable"][status] ?? "Error"
    var head = "HTTP/1.1 \(status) \(reason)\r\nContent-Type: application/json\r\n"
    head += "Content-Length: \(body.count)\r\nConnection: close\r\n\r\n"
    conn.send(content: Data(head.utf8) + body, completion: .contentProcessed { _ in conn.cancel() })
}

func authName() -> String {
    switch SFSpeechRecognizer.authorizationStatus() {
    case .authorized: return "authorized"
    case .denied: return "denied"
    case .restricted: return "restricted"
    case .notDetermined: return "notDetermined"
    @unknown default: return "unknown"
    }
}

func handle(_ conn: NWConnection, method: String, target: String, body: Data) {
    let comps = URLComponents(string: target)
    let q = Dictionary((comps?.queryItems ?? []).map { ($0.name, $0.value ?? "") }, uniquingKeysWith: { $1 })
    switch (method, comps?.path ?? "") {
    case ("GET", "/health"):
        let ids = ["en-IN", "en-US", "en-GB", "hi-IN"]
        let locales = ids.map { id -> [String: Any] in
            let r = try? recognizers.get(id)
            return ["id": id, "available": r?.isAvailable ?? false, "on_device": r?.supportsOnDeviceRecognition ?? false]
        }
        let ok = SFSpeechRecognizer.authorizationStatus() == .authorized
        respond(conn, ok ? 200 : 503, json(["ok": ok, "auth": authName(), "locales": locales,
                                            "custom_lm": customLM.state]))
    case ("POST", "/stt"):
        guard !body.isEmpty else { return respond(conn, 400, json(["error": "empty body (send a WAV)"])) }
        let locale = q["lang"].flatMap { $0.isEmpty ? nil : $0 } ?? defaultLocale
        let context = (q["context"] ?? "").split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        let allowServer = q["server"] == "1"
        let preferServer = q["mode"] == "server"
        let useLM = q["lm"] == "1"
        let t0 = Date()
        Task {
            do {
                let (text, onDevice) = try await transcribe(wav: body, locale: locale, context: context, allowServer: allowServer,
                                                          preferServer: preferServer, useLM: useLM)
                let secs = Date().timeIntervalSince(t0)
                print(String(format: "%.2fs %@ %@", secs, locale, text)); fflush(stdout)
                respond(conn, 200, json(["transcript": text, "secs": secs, "on_device": onDevice]))
            } catch {
                print("FAIL \(locale): \(error)"); fflush(stdout)
                respond(conn, 503, json(["error": "\(error)"]))
            }
        }
    default:
        respond(conn, 404, json(["error": "POST /stt or GET /health"]))
    }
}

/// Reads until the headers and Content-Length bytes of body have arrived.
func receive(_ conn: NWConnection, _ buf: Data = Data()) {
    conn.receive(minimumIncompleteLength: 1, maximumLength: 1 << 20) { data, _, isComplete, error in
        var buf = buf
        if let data { buf.append(data) }
        if let sep = buf.range(of: Data("\r\n\r\n".utf8)) {
            let head = String(decoding: buf[..<sep.lowerBound], as: UTF8.self)
            let lines = head.components(separatedBy: "\r\n")
            let parts = lines.first?.split(separator: " ").map(String.init) ?? []
            var length = 0
            for l in lines.dropFirst() where l.lowercased().hasPrefix("content-length:") {
                length = Int(l.split(separator: ":")[1].trimmingCharacters(in: .whitespaces)) ?? 0
            }
            let body = buf[sep.upperBound...]
            if parts.count >= 2 && body.count >= length {
                return handle(conn, method: parts[0], target: parts[1], body: Data(body.prefix(length)))
            }
        }
        if isComplete || error != nil || buf.count > 32 << 20 { return conn.cancel() }
        receive(conn, buf)
    }
}

// MARK: - main

print("kino-stt: speech recognition auth = \(authName())")
if SFSpeechRecognizer.authorizationStatus() == .notDetermined {
    print("kino-stt: asking for Speech Recognition permission -- click Allow on the Mac's screen")
    SFSpeechRecognizer.requestAuthorization { _ in print("kino-stt: auth now \(authName())"); fflush(stdout) }
}
Task { await prepareCustomLM() }
let listener = try NWListener(using: .tcp, on: NWEndpoint.Port(rawValue: port)!)
listener.newConnectionHandler = { conn in
    conn.start(queue: .global())
    receive(conn)
}
listener.stateUpdateHandler = { if case .failed(let e) = $0 { print("listener failed: \(e)"); exit(1) } }
listener.start(queue: .main)
print("kino-stt: listening on :\(port) (default \(defaultLocale), on-device)"); fflush(stdout)
dispatchMain()
