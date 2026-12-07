# KINO — Future Research & Development

**Recorded:** 2026-12-07  
**Baseline:** `kino_0.4.0` (Pi 5 brain and Jetson perception repositories)  
**Status:** Research backlog only; no new runtime dependencies, model deployment, hardware purchase or implementation approved by this document.

## 1. Why we planned this

KINO is a distributed home assistant robot. We want it to become faster, more independent, more perceptive and capable of useful household assistance without sacrificing reliability, maintainability or affordability. The goal is not to collect models or replace working systems with fashionable ones. Each experiment must either fill a capability gap or beat an existing baseline on KINO's own measurements.

The discussion on 2026-12-07 started with Google's local models, then expanded to NVIDIA, Meta, AI4Bharat, Alibaba, Hugging Face and other robotics research. The owner explicitly shortlisted FunctionGemma. Cosmos Reason 2 / Cosmos 3 Edge and SAM 3.1 were then discussed in detail. Other entries below are research candidates, not commitments to adopt them.

## 2. Baseline and evidence

| Subsystem | Existing baseline (repository configuration/documentation) |
|---|---|
| Reasoning and vision | Gemma 4 12B Q4_K_M + multimodal projector, llama.cpp on Mac Mini (16 GB), five KV-cache slots |
| Brain | Pi 5 LangGraph: chat, local_agent, navigate; tool bridges; BGE-small-en-v1.5 routing and text memory |
| Frame memory | EmbeddingGemma 2 on Mac; OWLv2 proposals + embedding verification + selective Gemma checks |
| Voice | Apple on-device English STT on Mac; local Parakeet 0.6B fallback on Pi 5; Silero VAD; custom wake-word ONNX |
| Speech output | Sarvam streaming English-to-Telugu and Telugu TTS; Piper English fallback; Kokoro option |
| Perception/navigation | Jetson D555 RGB-D, LiDAR, YOLO, cuVSLAM, fused odometry, SLAM, nvblox, Nav2, exact goal execution |
| Manipulation | Custom Feetech arm is planned; no validated generalist learned policy assumed |
| Development | RTX 4050 laptop (6 GB VRAM), Isaac Sim twin; Pi 5 and Jetson on direct Ethernet |

Documented measurements, not current live telemetry:

- Mac restart/cold prefill: 25–40 s; first question after improvements: 18–21 s; subsequent questions: 4.2–4.5 s (2026-11-29).
- A warm visual question improved from 40.6 s to 9.4 s in an earlier cache test.
- Frame-memory voice questions: 12–14 s in the 2026-11-21 room test; repeated find pipeline can take 5–40 s.
- EmbeddingGemma 2 top-3 retrieval: 16/17 present objects, no false positives on 8 absent objects in one small-room benchmark. Chosen OWLv2/Gemma/EG2 chain: 15/20 present objects found and 0/16 false detections in the separate photo benchmark.
- A chair partly obscured by a bottle was localized at the bottle's depth because the current box-based grounding selects the nearest solid slab.
- The Mac is still a major dependency; the Pi's English STT fallback alone does not replace the main brain or visual memory. Telugu voice output still depends on a cloud provider in the documented default configuration.
- Repository issues record motor faults, Pi undervoltage, Jetson contention/discovery problems and depth blind spots; recheck their status before hardware-dependent trials.

Evidence: [Mac services](../mac/MAC_SERVICES.md), [architecture and latency](../ARCHITECTURE_LLD.md), [frame-memory plan](FRAME_MEMORY.md), [integration gaps](INTEGRATION_GAPS.md), [open Pi issues](../TODO.md), [Jetson open issues](https://github.com/Rakeshreddysr2401/-langrobo_perception-/blob/kino_0.4.0/docs/OPEN_ISSUES.md).

## 3. Research wishlist at a glance

Priorities are provisional; the owner confirmed interest in FunctionGemma, not deployment of every candidate.

| Priority | Candidate | Why it is on the list | Status |
|---|---|---|---|
| P1 | FunctionGemma 270M (Google) | Fast structured tool calls and lower Mac dependency | Owner-shortlisted |
| P1 | SAM 3 / SAM 3.1 (Meta) | Pixel-level masks, object tracking, better RGB-D grounding | Research |
| P1 | Cosmos Reason 2 / Cosmos 3 Edge (NVIDIA) | Physical, spatial and temporal reasoning | Research |
| P2 | Gemma 4 E2B / E4B | Smaller local brain or faster inference fallback | Research |
| P2 | Qwen3-VL 2B / 4B (Alibaba) | Lower-cost visual questions and grounding baseline | Research |
| P2 | IndicConformer (AI4Bharat) | Local Telugu and Indian-language STT | Research |
| P2 | IndicTrans2 distilled (AI4Bharat) | Lightweight Indian-language translation | Research |
| P2 | TranslateGemma (Google) | General multilingual local translation comparison | Research |
| P2 | IndicF5 (AI4Bharat) | Local Telugu speech synthesis | Research |
| P2 | PaddleOCR / PP-OCRv5 (Baidu) | Read labels, signs, documents without large VLM calls | Research |
| P3 | DeepFilterNet | Noise suppression; compare against raw audio | Research |
| P3 | SmolVLA 450M / LeRobot | Learn arm tasks from robot-specific demonstrations | After manipulation prerequisites |
| P3 | GR00T, pi0.5, MolmoAct 2, OpenVLA, Gemini Robotics | Compare other embodied/VLA approaches | Longer-term watchlist |

Keep Gemma 4 12B, EmbeddingGemma 2 and the existing navigation stack as baselines. Improve memory integration before adding redundant embedding models.

## 4. FunctionGemma — command intelligence (first experiment)

**Why:** Simple requests can require multiple 12B calls (routing, tool selection, response). A 270M function-calling model could select a typed tool for common commands locally. It is a model for structured action selection, not a replacement for open-ended conversation or a controller. Fine-tuning on KINO-specific tool schemas may be needed.

**Hypothesis:** A local classifier/function-caller can reduce end-to-end latency and Mac calls for common requests while preserving accuracy and graceful fallback.

**Proposed evaluation:** Use the existing BGE classifier and LangGraph tool registry as baselines. Replay anonymized examples for time, battery status, lists, reminders, music and memory queries in the stub bridge; include ambiguity, negation, unsupported requests and malformed arguments. Measure tool selection, exact argument match, rejection/abstention, p50/p95 latency, RAM and fallback rate. Keep permissions, schema validation, user authorization and safety policy independent of the model. All motion-related proposals remain simulation-only until reviewed and validated by a qualified supervisor; the model must never directly control actuators or bypass existing safety logic.

**Decision gate:** Only adopt if faster at comparable or better correctness, rejects unsupported requests, and does not degrade concurrent STT/ROS workloads. Complex or ambiguous requests stay with the existing brain or ask for clarification.

Source: [FunctionGemma model overview](https://ai.google.dev/gemma/docs/functiongemma).

## 5. SAM 3 / SAM 3.1 — precise eyesight

**Why:** YOLO and OWLv2 boxes include pixels from background and overlapping objects. Current RGB-D grounding can therefore select the wrong surface. The SAM family produces segmentation masks; SAM 3.1's Object Multiplex release (2026-03-27) improves joint multi-object video tracking through shared memory. It is not a physical reasoner.

**Potential benefits:** Better separation of overlapping objects, more reliable spatial memory, object shape estimates, tracking and a future perception input for manipulation research. A mask is not a guarantee of correct identity, complete geometry or usable depth.

**Proposed offline pipeline:** Recorded D555 color/depth/pose -> existing OWLv2 or text-prompted SAM segmentation -> mask verification against EmbeddingGemma 2 -> masked depth comparison against the current bounding-box baseline -> timestamped location and uncertainty. Preserve depth calibration, coordinate frames, and map-epoch handling. Compare SAM 3 and 3.1; test lighter segmentation alternatives if compute is prohibitive.

**Evaluation:** Reuse recorded keyframes and label masks for overlapping chair/bottle, small objects, reflective/transparent surfaces, absent objects and changing viewpoints. Measure mask IoU, depth error against independent reference measurements, false acceptance, tracking ID switches, p95 latency, peak memory and effect on navigation resources. Do not assume published H100 tracking speedups transfer to our hardware. No continuous deployment until measurements demonstrate value; an on-demand model may be sufficient.

Source: [Meta SAM 3 repository](https://github.com/facebookresearch/sam3), [SAM 3.1 release](https://github.com/facebookresearch/sam3/blob/main/RELEASE_SAM3p1.md).

## 6. Cosmos Reason 2 / Cosmos 3 Edge — physical reasoning

**Why:** Gemma is a general multimodal brain. We want to measure whether a physical-AI-specialized reasoner offers meaningful gains in spatial relationships, temporal changes, object affordances and scene interpretation. Reason 2 has 2B, 8B and 32B variants; evaluate the smallest first. NVIDIA's newer Cosmos 3 platform includes an Edge 4B tier with a 2B reasoner; it is also a candidate, not a confirmed drop-in replacement.

**Potential benefits:** Describe an occluded object, explain why a path appears obstructed, compare before/after frames, interpret object support/relationships, and offer higher-level context for an existing planner. Answers must be grounded in visible evidence with uncertainty, not treated as navigation instructions.

**Integration concept:** Add an optional physical-reasoning service callable by local_agent for hard image/video questions. Give it selected frames and calibrated perception results rather than making it the always-on brain. Existing Nav2, localization, collision monitor and safety controls remain authoritative.

**Evaluation:** Same held-out images/videos and questions for Gemma 4 12B, Qwen-VL, Cosmos Reason 2 2B and Cosmos 3 Edge reasoner. Include spatial relations, object occlusion, ambiguous scenes, changes over time, absent objects and physical plausibility. Score correctness, hallucination rate, appropriate uncertainty, latency and RAM/VRAM. Add a larger model only if justified. Do not use the reasoner's outputs as direct motor commands.

**Compute caveat:** NVIDIA's reference Reason 2 setup lists 24 GB GPU memory for 2B and 32 GB for 8B; verify latest requirements, licenses, backend and quantized implementations at experiment time. Cosmos 3 Edge lists AGX Orin among deployment targets, not proof that our existing Jetson or 6 GB laptop can run it. Start with supported evaluation infrastructure or a verified lightweight port; defer otherwise.

Sources: [Cosmos Reason 2](https://github.com/nvidia-cosmos/cosmos-reason2), [NVIDIA Cosmos](https://github.com/NVIDIA/Cosmos), [Cosmos model reference](https://github.com/NVIDIA/Cosmos/blob/main/docs/reference/models.md).

## 7. Smaller brain and visual alternatives

- **Gemma 4 E2B/E4B:** Test a local degraded-mode brain when the Mac is unavailable, or a smaller model for easy conversational requests. Measure exact tool correctness, fallback rate, response quality and memory alongside voice services. Do not assume a smaller model meets current capability requirements.
- **Qwen3-VL 2B/4B:** Compare short visual questions, text reading and grounding against current Gemma. A smaller VLM could reduce photo-query latency. Test held-out KINO frames, including absence questions. Only retain if it wins on accuracy/latency tradeoff.
- **PaddleOCR PP-OCRv5:** Test lightweight reading of household labels and signs, including Telugu/English recognition where supported. Measure character/word error and end-to-end speed; do not infer capabilities from model names.

Sources: [Gemma](https://deepmind.google/models/gemma/), [Qwen3-VL](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct), [PaddleOCR](https://www.paddleocr.ai/).

## 8. Offline multilingual voice

**Why:** The documented Mac Apple STT and Pi Parakeet fallback are English-oriented, while our Telugu spoken output uses Sarvam. KINO should eventually support local Telugu, English and mixed-language conversations with graceful cloud/offline behavior.

| Component | Candidate | Evaluation |
|---|---|---|
| Speech recognition | IndicConformer; existing Apple and Parakeet; Sarvam baseline | Telugu/English mixed speech, names, household vocabulary, noise; word error and latency |
| Translation | IndicTrans2 distilled; TranslateGemma 4B (larger variants only if justified); existing Gemma | Telugu/English meaning, names, numbers, negation, idiom, code-switching, time/RAM |
| Speech synthesis | IndicF5; Sarvam; existing Piper/Kokoro | Telugu intelligibility, naturalness, first-audio latency, real-time factor |
| Audio enhancement | DeepFilterNet vs raw mic audio | Word error and wake-word accuracy under fan/motor noise; reject if useful speech is removed |

TranslateGemma translates text, not audio; it cannot alone replace STT or TTS. Try IndicTrans2's smaller distilled models first for Telugu-specific translation and verify language coverage and licenses. Test translation inside the existing Gemma before adding a dedicated service. Do not clone anyone's voice without informed consent; use generic or licensed voices. Use consented recordings and avoid retaining private speech unnecessarily.

Sources: [IndicConformer](https://github.com/AI4Bharat/IndicConformerASR), [IndicTrans2](https://github.com/AI4Bharat/IndicTrans2), [IndicF5](https://github.com/AI4Bharat/IndicF5), [TranslateGemma](https://huggingface.co/google/translategemma-4b-it), [DeepFilterNet](https://github.com/Rikorose/DeepFilterNet).

## 9. Memory and environmental understanding

The existing EmbeddingGemma 2 pipeline already provides strong retrieval in a small test. Before changing models, unify verified object locations with frame memory and text facts; cache confirmed observations with timestamps and uncertainty; distinguish current sightings from last-seen records. Resolve retention consistency between Mac images and Jetson depth, map-frame identity across reboots, access control, and deletion of home imagery. Evaluate repeated queries, similar objects, room recognition, changing scenes and a labelled whole-house benchmark with absent objects. A future local environmental-sound classifier (e.g. YAMNet or a comparable model) is another exploratory idea; test ordinary household sounds with consent and avoid continuous private audio retention.

Reference: [FRAME_MEMORY.md](FRAME_MEMORY.md).

## 10. Arm and embodied AI — later research

SmolVLA (450M) and LeRobot are a sensible first comparison for a custom Feetech arm because a compact policy can be studied on robot-specific demonstration data. Compare future alternatives such as NVIDIA GR00T, Physical Intelligence pi0.5, Ai2 MolmoAct 2, OpenVLA and Gemini Robotics only when their access, licensing and hardware fit are verified.

Research prerequisites: validated arm description and joint feedback, reliable hardware, a reviewed motion-planning and collision-checking stack, and a virtual twin. Keep learned-policy experiments in simulation and offline replay first; supervised hardware validation is a separate decision. Model-generated actions are not permission to execute a physical task. No direct low-level motor control by language models.

Sources: [SmolVLA](https://huggingface.co/docs/lerobot/main/smolvla), [GR00T](https://github.com/NVIDIA/Isaac-GR00T), [pi0.5 / openpi](https://github.com/Physical-Intelligence/openpi), [MolmoAct](https://github.com/allenai/MolmoAct), [OpenVLA](https://github.com/openvla/openvla), [Gemini Robotics](https://deepmind.google/models/gemini-robotics/).

## 11. Hardware placement and constraints

| Host | Existing responsibility | Research strategy |
|---|---|---|
| Pi 5 | Brain, voice, BGE, bridges | Start with FunctionGemma and small CPU models; protect existing services |
| Mac Mini 16 GB | 12B LLM/VLM, STT, frame memory | Test on-demand alternatives individually, not simultaneous residency |
| Jetson | Perception, mapping, navigation | Preserve real-time resources; compare on recorded data before adding GPU work |
| RTX 4050 laptop 6 GB | Development and simulation | Small/quantized experiments where supported; larger models may not fit |
| Future larger GPU/Jetson | Optional | Purchase only after profiling and confirming a concrete benefit |

Do not assume all models fit or run concurrently. Measure peak RAM/VRAM, thermals, startup time, response time and contention; verify model access/license and compatible runtime before downloading or deploying. Keep each experimental model version and backend pinned when testing.

## 12. Suggested sequence and review gates

1. Recheck hardware reliability, network behavior and current baseline measurements.
2. Benchmark FunctionGemma on KINO's stub tools first.
3. Benchmark SAM on recorded RGB-D frames; evaluate whether masks fix the chair/bottle localization problem.
4. Benchmark Cosmos Reason 2 and Cosmos 3 Edge against Gemma on physical reasoning cases; compare Qwen-VL if useful.
5. Unify and evaluate frame/object/text memory.
6. Evaluate the offline voice chain (STT, translation, TTS), one stage at a time.
7. Research smaller offline brain fallback, OCR and audio enhancements as resources permit.
8. Revisit SmolVLA and other VLA models after manipulation prerequisites are satisfied.

For each experiment record: date, repo/commit, model/revision/license, hardware, runtime/quantization, test dataset, baseline, p50/p95 latency, accuracy/error rates, peak RAM/VRAM, regressions, decision (keep/reject/defer) and next steps. Store dated reports in `docs/reports/`. Use held-out examples; no training/test overlap; distinguish vendor benchmarks from measurements on KINO. Set quantitative acceptance thresholds before each experiment, rather than claiming expected speedups as facts.

## 13. Revisit later

- [ ] FunctionGemma — owner wishlist; benchmark pending
- [ ] SAM 3 / 3.1 — compare masked-depth localization and tracking
- [ ] Cosmos Reason 2 / Cosmos 3 Edge — compare physical reasoning
- [ ] Smaller Gemma fallback and Qwen-VL alternative
- [ ] IndicConformer, IndicTrans2, TranslateGemma, IndicF5
- [ ] PaddleOCR and DeepFilterNet
- [ ] Unified memory and environmental sound research
- [ ] SmolVLA / LeRobot; monitor other VLA families

This is a dated decision record, not a claim that these will still be the best models when revisited. Recheck upstream releases, licenses, current branches and ROS interface compatibility before starting work.
