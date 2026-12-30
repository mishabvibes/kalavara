#!/bin/bash
# Runs inside a fresh distro container: install the package, mount a drive, open the window.
# usage: distro.sh <package in /dist>
set -e
pkg=$1
case $pkg in
  *.deb) export DEBIAN_FRONTEND=noninteractive; apt-get -qq update >/dev/null; apt-get -qq install -y "/dist/$pkg" xvfb libglib2.0-bin python3-pil procps >/dev/null 2>&1; dpkg -s kalavara | grep Status ;;
  *.rpm) if command -v zypper >/dev/null; then zypper -qn --no-gpg-checks install --allow-unsigned-rpm "/dist/$pkg" xorg-x11-server-Xvfb glib2-tools python3-Pillow procps >/tmp/i 2>&1 || { tail -20 /tmp/i; exit 1; }
         else dnf -yq install "/dist/$pkg" xorg-x11-server-Xvfb glib2 python3-pillow procps-ng >/tmp/i 2>&1 || { tail -20 /tmp/i; exit 1; }; fi; rpm -q kalavara ;;
  *.zst) pacman -Syu --noconfirm >/dev/null 2>&1; pacman -U --noconfirm "/dist/$pkg" >/tmp/i 2>&1 || { tail /tmp/i; exit 1; }; pacman -S --noconfirm --needed xorg-server-xvfb glib2 python-pillow >/dev/null 2>&1; pacman -Q kalavara ;;
esac
export HOME=/root XDG_RUNTIME_DIR=/tmp/run LANG=C.UTF-8; mkdir -p /tmp/run; chmod 700 /tmp/run
. /etc/os-release; echo "$PRETTY_NAME, $(python3 --version)"
kalavara --version
Xvfb :5 -screen 0 760x700x24 >/dev/null 2>&1 & sleep 2
(cd /; DISPLAY=:5 GDK_BACKEND=x11 GSK_RENDERER=cairo timeout 12 kalavara >/tmp/gui 2>&1 || true) & g=$!
sleep 7; python3 -c "from PIL import ImageGrab; im=ImageGrab.grab(xdisplay=':5'); im.save('/shots/${2:-shot}.png'); n=len(im.convert('RGB').getcolors(1<<24)); print('window colours', n); raise SystemExit(n < 100 and 'FAIL: no window')"
grep -iE 'error|traceback' /tmp/gui | grep -v -iE 'egl|dri|vulkan|portal|dbus|a11y' | head -5 || true
export PYTHONPATH=/usr/lib/kalavara:/usr/lib/kalavara/vendor
python3 - <<'P'
import cryptg, telethon, aiohttp, segno; from telethon.crypto import AES; print("fast crypto", bool(cryptg)); import aiohttp.http_parser as h; print("fast http", h.HttpRequestParser.__module__)
P
cp -r /tests /tmp/tests; python3 /tmp/tests/e2e.py > /tmp/e2e 2>&1 || true
if grep -E 'FAIL|Error' /tmp/e2e; then exit 1; fi; echo "e2e passed: $(grep -c ^PASS /tmp/e2e)"; wait $g || true
