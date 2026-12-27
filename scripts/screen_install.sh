#!/bin/bash
# The day the display arrives: plug it in, then run  scripts/screen_install.sh
# Undo:                                             scripts/screen_install.sh remove
set -e
UNIT="$HOME/.config/systemd/user/kino-screen.service"
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ "$1" = remove ]; then
  systemctl --user disable --now kino-screen.service || true
  rm -f "$UNIT"; systemctl --user daemon-reload
  echo "KINO's screen is off. The desktop is as before."; exit 0
fi
mkdir -p "$(dirname "$UNIT")"
cat > "$UNIT" <<U
[Unit]
Description=KINO face on the connected display
After=graphical-session.target
PartOf=graphical-session.target
[Service]
ExecStart=$HERE/screen_kiosk.sh
Restart=always
RestartSec=5
MemoryMax=1500M
[Install]
WantedBy=graphical-session.target
U
systemctl --user daemon-reload
systemctl --user enable --now kino-screen.service
gsettings set org.gnome.desktop.session idle-delay 0 || true     # the face must not go black
grep -q '^LANGROBO_SCREEN=1' "$HOME/ros2_ws/.env" || echo "Now add LANGROBO_SCREEN=1 to ~/ros2_ws/.env and restart the brain."
echo "Done. Upside down? Desktop Settings > Displays > Orientation."
