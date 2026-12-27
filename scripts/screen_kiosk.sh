#!/bin/bash
# Shows KINO's face full screen on whatever display is connected. Any size, HDMI or DSI.
# Started by the kino-screen service (scripts/screen_install.sh); by hand works too.
URL="http://localhost:${LANGROBO_SCREEN_PORT:-8098}/"
PROFILE="$HOME/snap/firefox/common/kino-screen"      # the snap Firefox may only write here
connected() { grep -qx connected /sys/class/drm/card*-{HDMI,DSI,DP}*/status 2>/dev/null; }
until connected && curl -sf -m 2 -o /dev/null "$URL"; do sleep 3; done
mkdir -p "$PROFILE"
cat > "$PROFILE/user.js" <<'P'
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("dom.ipc.processCount", 1);
P
export MOZ_ENABLE_WAYLAND=1
exec firefox --kiosk --no-remote --profile "$PROFILE" "$URL"
