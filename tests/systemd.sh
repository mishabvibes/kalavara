#!/bin/bash
# Host side: starts a systemd container and drives a packaged copy through its real user services.
# usage: systemd.sh appimage|deb
set -e
cd "$(dirname "$0")/.."
kind=$1 n=kalavara-test-$1
docker image inspect kalavara-systemd >/dev/null 2>&1 || docker build -q -t kalavara-systemd - >/dev/null <<'D'
FROM ubuntu:24.04
RUN apt-get -qq update && DEBIAN_FRONTEND=noninteractive apt-get -qq install -y systemd systemd-sysv dbus-user-session libpam-systemd fuse3 xvfb procps python3-pil curl && userdel -r ubuntu; useradd -m -u 1000 u
CMD ["/sbin/init"]
D
docker rm -f "$n" >/dev/null 2>&1 || true
docker run -d --name "$n" --device /dev/fuse --cap-add SYS_ADMIN --security-opt apparmor=unconfined --security-opt seccomp=unconfined \
  --security-opt writable-cgroups=true --cgroupns=private --tmpfs /run --tmpfs /tmp -v "$PWD/dist:/dist:ro" -v "$PWD/build/shots:/shots" kalavara-systemd >/dev/null
trap 'docker rm -f "$n" >/dev/null' EXIT
sleep 4
ct() { docker exec -i -u u -e HOME=/home/u -e XDG_RUNTIME_DIR=/run/user/1000 -e DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus -w /home/u "$n" "$@"; }
docker exec "$n" loginctl enable-linger u; sleep 3
if [ "$kind" = deb ]; then docker exec "$n" sh -c 'apt-get -qq update; DEBIAN_FRONTEND=noninteractive apt-get -qq install -y /dist/kalavara_*_amd64.deb' >/dev/null 2>&1; app=kalavara
else ct sh -c 'mkdir -p "My Apps"; cp /dist/Kalavara-*.AppImage "My Apps/Kalavara.AppImage"'; app="/home/u/My Apps/Kalavara.AppImage"; docker exec "$n" python3 -c 'import gi' 2>/dev/null && echo "note: gi exists"; fi
ct "$app" --version
ct sh -c 'Xvfb :5 -screen 0 760x700x24 >/dev/null 2>&1 & sleep 2; DISPLAY=:5 GDK_BACKEND=x11 timeout 15 "$0" >/tmp/gui 2>&1 & sleep 10; python3 -c "from PIL import ImageGrab; ImageGrab.grab(xdisplay=\":5\").save(\"/tmp/s.png\")"; sleep 6; grep -iE "traceback|error" /tmp/gui | head -5; true' "$app"
docker exec "$n" cat /tmp/s.png > "build/shots/$kind.png"
echo "backup timer: $(ct systemctl --user is-enabled kalavara-backup.timer)"
[ "$kind" = deb ] || ct grep ExecStart .config/systemd/user/kalavara-drive@.service
ct python3 - <<'P'
import json, os
c, d = "/home/u/.config/kalavara", "/home/u/.local/share/kalavara"
os.makedirs(c + "/remotes", exist_ok=True); os.makedirs("/home/u/cloud", exist_ok=True)
json.dump(dict(test_folder="/home/u/tg", test_delay=.05, token="tok", port=8765), open(c + "/telegram.json", "w"))
b = dict(cache_gb=1, auto=True, limit="", encrypted=False, backups=[])
json.dump([dict(b, id="tg", name="My Telegram", type="telegram"), dict(b, id="loc", name="Local", type="s3", backups=["/home/u/docs"])], open(c + "/drives.json", "w"))
os.makedirs("/home/u/docs", exist_ok=True); open("/home/u/docs/note.txt", "w").write("note")
open(c + "/remotes/tg.conf", "w").write("[base]\ntype = webdav\nurl = http://127.0.0.1:8765\nvendor = owncloud\nbearer_token = tok\n\n[drive]\ntype = alias\nremote = base:\n")
open(c + "/remotes/loc.conf", "w").write("[base]\ntype = local\n\n[drive]\ntype = alias\nremote = base:/home/u/cloud\n")
P
ok() { local t=$1; shift; if ct sh -c "$1" "$app"; then echo "PASS $t"; else echo "FAIL $t"; ct journalctl --user -n 25 --no-pager -o cat || true; exit 1; fi; }
ok "connect Telegram" '"$0" connect tg'; ok "connect second drive" '"$0" connect loc'
ok "both mounted with the trash-friendly type" '[ "$(grep -c "fuse.rclone-kalavara" /proc/mounts)" = 2 ]'
ok "write and upload" 'head -c 30M /dev/urandom > big; cp big "Drives/My Telegram/"; mkdir "Drives/My Telegram/d"; for i in $(seq 40); do echo $i > "Drives/My Telegram/d/$i"; done; cmp big "Drives/My Telegram/big"'
ok "trash" '"$0" trash "Drives/My Telegram/d/1"; ls "Drives/My Telegram/.Trash-1000/files/1" >/dev/null && ! ls "Drives/My Telegram/d/1" 2>/dev/null'
ok "bridge killed, comes back" 'systemctl --user kill -s KILL kalavara-telegram; sleep 13; systemctl --user is-active kalavara-telegram >/dev/null; echo again > "Drives/My Telegram/after"'
ok "mount killed, comes back" 'systemctl --user kill -s KILL kalavara-drive@tg; sleep 14; cmp big "Drives/My Telegram/big"'
ok "folder backup service" 'systemctl --user start kalavara-backup.service && grep -q note cloud/Backup/docs/note.txt'
ok "eject" '"$0" eject tg | tail -1 && ! grep -q "My.040Telegram" /proc/mounts && [ ! -e "Drives/My Telegram" ]'
ok "data survives a new index" 'systemctl --user stop kalavara-telegram; rm .local/share/kalavara/telegram-index.db*; rm -rf .cache/kalavara/tg; "$0" connect tg; cmp big "Drives/My Telegram/big" && [ "$(ls "Drives/My Telegram/d" | wc -l)" = 39 ]'
ok "list" '"$0" list'
[ "$kind" = deb ] && { docker exec "$n" apt-get -qq remove -y kalavara >/dev/null 2>&1; docker exec "$n" sh -c '! command -v kalavara' && echo "PASS uninstall"; }
echo done
