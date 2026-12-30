#!/bin/bash
# Installs for the current user only. No sudo. Safe to run again to update.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
app=~/.local/share/kalavara; units=~/.config/systemd/user; bin=~/.local/bin
rcv=v1.76.1; zip=rclone-$rcv-linux-amd64.zip
[ "$(uname -m)" = x86_64 ] || { echo "Only x86_64 is supported for now."; exit 1; }
command -v fusermount3 >/dev/null || { echo "Run first: sudo apt install fuse3"; exit 1; }
/usr/bin/python3 -c 'import gi; gi.require_version("Adw","1"); from gi.repository import Adw; assert Adw.MINOR_VERSION>=5' 2>/dev/null \
  || { echo "Run first: sudo apt install python3-gi python3-venv gir1.2-adw-1  (libadwaita 1.5 or newer)"; exit 1; }
mkdir -p "$app/bin" "$units" "$bin" ~/.local/share/applications; chmod 700 "$app"
if ! "$app/bin/rclone" version 2>/dev/null | grep -q "$rcv"; then
  t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
  curl -fsSL -o "$t/$zip" "https://downloads.rclone.org/$rcv/$zip"
  curl -fsSL "https://downloads.rclone.org/$rcv/SHA256SUMS" | grep " $zip\$" > "$t/sum"
  (cd "$t" && sha256sum -c --quiet sum && unzip -q "$zip")
  install -m755 "$t/rclone-$rcv-linux-amd64/rclone" "$app/bin/rclone"
fi
[ -x "$app/venv/bin/python" ] || /usr/bin/python3 -m venv --system-site-packages "$app/venv"
"$app/venv/bin/pip" -q install --upgrade --force-reinstall --no-deps "$here"
"$app/venv/bin/pip" -q install "$here"
for u in "$here"/packaging/units/*; do sed "s|@BIN@|$bin/kalavara|" "$u" > "$units/$(basename "$u")"; done
sed "s|^Exec=.*|Exec=$bin/kalavara|" "$here/packaging/io.github.mishabvibes.Kalavara.desktop" > ~/.local/share/applications/io.github.mishabvibes.Kalavara.desktop
printf '#!/bin/sh\nexec "%s/venv/bin/python" -P -m kalavara "$@"\n' "$app" > "$bin/kalavara"; chmod +x "$bin/kalavara"
install -Dm644 "$here/packaging/io.github.mishabvibes.Kalavara.svg" ~/.local/share/icons/hicolor/scalable/apps/io.github.mishabvibes.Kalavara.svg
rm -f ~/.local/share/applications/io.github.kalavara.Kalavara.desktop
systemctl --user daemon-reload
systemctl --user enable -q --now kalavara-backup.timer
echo "Installed. Open Kalavara from the app menu."
