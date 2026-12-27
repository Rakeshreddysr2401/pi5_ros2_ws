#!/usr/bin/env python3
"""The private link that turns a phone on the home Wi-Fi into KINO's screen (LANGROBO_SCREEN_LAN=1).

  python3 scripts/screen_phone.py          # prints the link; keep it private
  python3 scripts/screen_phone.py --new    # makes a new key: every phone must open the new link
"""
import os
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src/langrobo_core"))
from langrobo_core.screen import access                       # noqa: E402
from langrobo_core.services.config import state_path          # noqa: E402

if "--new" in sys.argv and os.path.exists(state_path("screen.key")):
    os.remove(state_path("screen.key"))
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.connect(("192.0.2.1", 9))                                   # sends nothing: only picks the Wi-Fi address
print(f"http://{s.getsockname()[0]}:{os.environ.get('LANGROBO_SCREEN_PORT', '8098')}/?key={access.key()}")
