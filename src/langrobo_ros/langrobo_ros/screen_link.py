"""Joins the live robot to its screen (LANGROBO_SCREEN=1). Nothing here runs without the switch.

Robot -> screen: the topics that already say listening / thinking / speaking, and the words.
Screen -> robot: typed words go in like spoken ones; taps on food cards use the food tools' own gate.
"""
import json
import os
import threading
import time

from geometry_msgs.msg import Twist
from rclpy.qos import DurabilityPolicy, QoSProfile
from std_msgs.msg import Bool, String

from langrobo_core import screen
from langrobo_core.screen import tray
from langrobo_core.screen.state import Mood
from langrobo_core.utils.speech_stream import SPEECH_EOU


def watch(node, bridge=None, alarms_path=None, places=()):
    """Robot -> screen. Listens only; also used by scripts/screen_demo.py --live."""
    mood, moved = Mood(screen.SCREEN), [-9.0]

    def drive(msg):
        if abs(msg.linear.x) > 0.02 or abs(msg.linear.y) > 0.02 or abs(msg.angular.z) > 0.05:
            moved[0] = time.monotonic()
        screen.SCREEN.turn(msg.angular.z)

    def served():
        """The places the robot can drive to now (the bridge's own list), not every name in the file:
        one saved at another odom origin is not served until re-saved (ros2_bridge.get_known_locations)."""
        if bridge is None:
            return tray.places()
        try:
            names = bridge.get_known_locations()
        except Exception:
            return []
        return sorted(str(k).replace("_", " ") for k in names if not str(k).startswith("_") and k != "current_location")[:9]

    def look():
        """Once a second: small files and flags, no message is sent unless something changed."""
        screen.SCREEN.tray(timers=tray.timers(path=alarms_path), places=list(places) or served(),
                           going=tray.going(bridge.navigation_state() if bridge else None,
                                            time.monotonic() - moved[0] < 1.5))

    def cue(msg):
        """The little sounds already say it: "sorry" = woken but heard nothing, "too_quiet" = come closer."""
        if msg.data in ("sorry", "too_quiet"):
            screen.feel("confused")

    def ear(msg):
        """The voice node's running commentary (stt_node)."""
        if msg.data.startswith("utterance detected"):
            mood.caught()
        elif msg.data.startswith("dropped"):
            mood.missed()

    for name, topic in (("listening", "/voice/listening"), ("thinking", "/brain/thinking"),
                        ("speaking", "/voice/tts_speaking")):
        node.create_subscription(Bool, topic, lambda m, n=name: mood.signal(n, bool(m.data)), 10)
    node.create_subscription(String, "/voice/robot_speech", lambda m: m.data != SPEECH_EOU and mood.saying(m.data), 10)
    node.create_subscription(String, "/voice/user_input", lambda m: mood.heard(m.data), 10)
    node.create_subscription(String, "/voice/cue", cue, 10)
    node.create_subscription(String, "/voice/debug_vad", ear, 10)
    node.create_subscription(Twist, "/cmd_vel", drive, 10)
    node.create_subscription(String, "/audio/music_state", lambda m: screen.SCREEN.tray(music=tray.music(m.data)),
                             QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    node.create_timer(1.0, look)


def controls(node, alarms_path=None):
    """Screen -> robot: STOP (the same message as a spoken "stop"), music, timers."""
    stop, cmd = node.create_publisher(String, "/voice/tts_stop", 10), node.create_publisher(String, "/audio/music_cmd", 10)
    return tray.Controls(lambda s: stop.publish(String(data=s)), lambda s: cmd.publish(String(data=s)), alarms_path)


class ScreenLink:
    def __init__(self, node, on_result, bridge=None, on_answer=None):
        """on_result(asked, said): speak `said` and keep both in the conversation.
        on_answer(qid, text) -> bool: a tap on a question card (tools/ask.py); False = no longer asked."""
        import uvicorn

        from langrobo_core.screen.access import bind_host
        from langrobo_core.screen.server import make_app
        self._node, self._on_result, self._on_answer = node, on_result, on_answer
        watch(node, bridge)
        self._controls = controls(node)
        self._words = node.create_publisher(String, "/voice/user_input", 10)
        port = int(os.environ.get("LANGROBO_SCREEN_PORT", "8098"))
        server = uvicorn.Server(uvicorn.Config(make_app(self.tap), host=bind_host(), port=port, log_level="warning"))
        threading.Thread(target=self._serve, args=(server, port), daemon=True, name="screen").start()

    def _serve(self, server, port):
        try:
            self._node.get_logger().info(f"Screen on http://localhost:{port}")
            server.run()
        except (Exception, SystemExit) as e:       # a busy port must not take the brain down
            self._node.get_logger().error(f"Screen is off: {type(e).__name__}: {e}")

    def tap(self, action, value):
        if self._controls.tap(action, value):
            return
        if action == "say":                        # typed here = said to the robot, by name
            self._words.publish(String(data=f"Kino, {value}"))
        elif action == "answer":                   # a choice on a question card
            threading.Thread(target=self.answer, args=(value,), daemon=True, name="answer").start()
        else:
            threading.Thread(target=self.food, args=(action, value), daemon=True, name="tap").start()

    def answer(self, value):
        try:
            qid, text = json.loads(value)
        except (ValueError, TypeError):
            return
        if not (self._on_answer and self._on_answer(str(qid), str(text))):
            screen.show(None)
            self._on_result("", "That question is closed.")

    def food(self, action, value):
        """A tap on a food card."""
        from langrobo_core.agent_ids import AGENT_IDS
        if "food" not in AGENT_IDS:
            screen.show(None)
            return
        from langrobo_core.food import taps
        try:
            asked, said = taps.tap(action, value)
        except Exception as e:
            self._node.get_logger().error(f"tap {action} failed: {type(e).__name__}: {e}")
            asked, said = "", "Sorry, that did not work."
        if said:
            self._on_result(asked, said)
