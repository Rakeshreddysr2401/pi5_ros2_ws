"""Tool set exports — each agent node binds only the tools it needs.

Keep these lists short. Every tool in a set is rendered into that agent's
system prompt (prompts.render_tools) and shipped as a JSON schema on every
single request to that agent, so an unused tool costs prompt tokens and
decode-time grammar on every turn, forever.

Speech has a single channel: each agent's reply text IS the speech, published
to TTS once by agent_node after the turn. There is deliberately no speak()
tool — see CLAUDE.md rule 3.
"""

from .look import look
from .look_toward import look_toward
from .locate import locate_object
from .photo_recall import ask_photos
from .frame_memory import last_seen
from .approach import (approach_described_object, list_saved_locations,
                       scan_surroundings)
from .movement import (PAN_TILT_ENABLED, move_robot, navigate_to_pose,
                       point_camera, save_location)
from .remember_object import remember_object
from .system import get_current_time, get_robot_status
from .audio import AUDIO_TOOLS
from .reminders import REMINDER_TOOLS
from .lists import LIST_TOOLS
from .memory import MEMORY_TOOLS
from .handover import handover
from .ask import ask_user
from .telegram import TELEGRAM_TOOLS, send_telegram_photo
from .room_voice import say_in_room
from .web import WEB_TOOLS
from .follow import FOLLOW_ENABLED, follow_person
from .faces import FACE_TOOLS, FACES_ENABLED, who_is_here

# Bound only when there are servos to drive. The ESP32 firmware has three
# subscriptions and none of them are servos (see movement.PAN_TILT_ENABLED), so
# on this robot the tool can only ever refuse — and an always-refusing tool is
# still shipped as a schema on every turn and still tempts the model into
# calling it. Set LANGROBO_PAN_TILT=1 once a mount exists and it reappears for
# both agents at once.
HEAD_TOOLS = [point_camera] if PAN_TILT_ENABLED else []

# "follow me" / "come to me" (tools/follow.py, Jetson follow_node). Off by
# default (LANGROBO_FOLLOW=1): with it off the schema is not shipped and every
# prompt stays byte-identical, so nothing changes for the KV cache or the model.
FOLLOW_TOOLS = [follow_person] if FOLLOW_ENABLED else []

# ── Per-agent tool sets ─────────────────────────────────────────────────────

# ask_user (tools/ask.py): a question the turn waits on -- said, on the screen with buttons, on Telegram.
# chat, navigate ("which bedroom?") and food; not local_agent, which only looks.

# chat — the default responder. Answers anything that is not a camera question
# or a movement command, and hands over when it is.
# ask_photos: "where did you see my bag?" answered here, from the photo log,
# with no handover (tools/photo_recall.py).
# AUDIO_TOOLS: volume, Bluetooth device, music (tools/audio.py, owner 2026-10-04).
# REMINDER_TOOLS: timers, alarms, reminders -- agent_node rings them (tools/reminders.py).
# LIST_TOOLS: shopping / to-do / named lists (tools/lists.py).
# MEMORY_TOOLS: facts people TELL the robot, across reboots (tools/memory.py).
# say_in_room: a Telegram sender's words said OUT LOUD (tools/room_voice.py) --
# chat only: Telegram turns and every [SYSTEM] arrival turn enter here.
CHAT_TOOLS = ([get_current_time, get_robot_status, last_seen, ask_photos, handover] + WEB_TOOLS
              + TELEGRAM_TOOLS + [say_in_room] + AUDIO_TOOLS + REMINDER_TOOLS + LIST_TOOLS
              + MEMORY_TOOLS + [ask_user] + FACE_TOOLS)

# local_agent — the only multimodal agent. look() puts the current camera
# frame into the conversation as an image; keep_images in its AgentSpec is
# what lets it still see that image on follow-up turns.
# locate_object() earns its schema cost: without it this agent has RGB
# pixels and nothing else, so every "how far is that?" is answered by
# invention. It is read-only and never turns the robot -- driving to a
# thing is navigate's job (approach_described_object).
# ask_photos: something seen EARLIER, from every photo of the session, read-only.
# who_is_here (tools/faces.py, LANGROBO_FACES=1): "who is in front of you?" names people by face.
LOCAL_AGENT_TOOLS = ([look, look_toward, locate_object, last_seen, ask_photos, handover] + HEAD_TOOLS
                     + TELEGRAM_TOOLS + ([who_is_here] if FACES_ENABLED else []))

# navigate — everything that moves the wheels.
# get_robot_status: "where are you now?" / "did you get there?" right after a
# drive -- the follow-up stays here (sticky), and without it the model guessed
# from its own earlier reply and sent a STOP to "check" (2026-10-04).
# Telegram: the photo only. "Go to the bag and send me a pic" needs it here --
# called mid-drive, it holds the photo until arrival (telegram.py). Messages
# are chat's job: navigate never sent one in 3 weeks of logs, and the schema
# cost ~150 tokens on every move (2026-10-02).
# remember_object: "remember the blue bottle" -- where a THING is (save_location: the robot).
NAVIGATE_TOOLS = ([move_robot, navigate_to_pose, approach_described_object,
                  scan_surroundings, save_location, remember_object, list_saved_locations,
                  get_robot_status, last_seen, ask_photos, handover] + HEAD_TOOLS + FOLLOW_TOOLS
                 + [send_telegram_photo, ask_user])

# The tools that MOVE the robot (wheels or the whole body), by name. While one
# of these runs, agent_node lets talk without a stop word wait instead of
# halting the motion (utils/stop_words.py). Names, so a tool switched off
# (follow_person, point_camera) still counts if it is ever bound.
MOTION_TOOL_NAMES = frozenset({
    move_robot.name, navigate_to_pose.name, approach_described_object.name,
    scan_surroundings.name, follow_person.name, point_camera.name, look_toward.name,
})
