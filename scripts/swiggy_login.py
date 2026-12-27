#!/usr/bin/env python3
"""Log KINO in to Swiggy (phone + OTP in YOUR browser; this script never sees either).

On the laptop:   ssh -L 8976:localhost:8976 <the Pi>
then on the Pi:  python3 scripts/swiggy_login.py
and open the link it prints in the laptop's browser. Afterwards the brain renews the
login by itself; run this again only if KINO says the login has expired.
"""
import base64
import hashlib
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "langrobo_core"))
from langrobo_core.food.swiggy import BASE, save_tokens, token_path  # noqa: E402

PORT = 8976
REDIRECT = f"http://localhost:{PORT}/callback"
SCOPE = "mcp:tools mcp:resources mcp:prompts"      # all three: a 403 can mean "scope too narrow"


def main():
    r = httpx.post(f"{BASE}/auth/register", timeout=15, json={
        "client_name": "Home robot", "redirect_uris": [REDIRECT], "response_types": ["code"],
        "grant_types": ["authorization_code", "refresh_token"], "token_endpoint_auth_method": "none", "scope": SCOPE})
    if r.status_code not in (200, 201):
        sys.exit(f"Swiggy refused to register this robot ({r.status_code}). It may need their approval first: "
                 "https://mcp.swiggy.com/builders/access/")
    client_id = r.json()["client_id"]
    verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(16)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    got = {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            good = urlparse(self.path).path == "/callback" and q.get("state") == state
            if good:
                got.update(q)
            self.send_response(200 if good else 404)
            self.end_headers()
            self.wfile.write(b"Done. You can close this page." if "code" in q and good else b"Login failed.")

        def log_message(self, *_):       # the address holds the one-time code: never print it
            pass

    server = HTTPServer(("127.0.0.1", PORT), Callback)
    server.timeout = 1
    print("Open this link in your browser and log in:\n\n" + f"{BASE}/auth/authorize?" + urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "scope": SCOPE,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state}) + "\n")
    end = time.time() + 1500
    while not got and time.time() < end:
        server.handle_request()
    if "code" not in got:
        sys.exit("No login arrived: " + got.get("error", "waited 25 minutes") + ".")
    r = httpx.post(f"{BASE}/auth/token", timeout=15, json={
        "grant_type": "authorization_code", "code": got["code"], "code_verifier": verifier,
        "redirect_uri": REDIRECT, "client_id": client_id})
    if r.status_code != 200:
        sys.exit(f"Swiggy did not accept the login ({r.status_code}).")
    save_tokens(r.json())
    print(f"Logged in. Saved in {token_path()} (readable by you only).")


if __name__ == "__main__":
    main()
