#!/bin/bash
# Tests everything in dist/ in clean containers, in parallel. Logs in build/test-*.log.
cd "$(dirname "$0")/.."; mkdir -p build/shots; rm -f build/test-*.log
v=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' kalavara/__init__.py)
run() { docker run --rm --device /dev/fuse --cap-add SYS_ADMIN --security-opt apparmor=unconfined -v "$PWD/dist:/dist:ro" -v "$PWD/tests:/tests:ro" \
  -v "$PWD/build/shots:/shots" "$1" bash /tests/distro.sh "$2" "$3" > "build/test-$3.log" 2>&1; echo "exit $?" >> "build/test-$3.log"; }
sd() { tests/systemd.sh "$1" > "build/test-systemd-$1.log" 2>&1; echo "exit $?" >> "build/test-systemd-$1.log"; }
run ubuntu:24.04 "kalavara_${v}_amd64.deb" ubuntu & run debian:13 "kalavara_${v}_amd64.deb" debian &
run fedora:latest "kalavara-$v-1.x86_64.rpm" fedora & run opensuse/tumbleweed "kalavara-$v-1.x86_64.rpm" opensuse &
run archlinux:base-devel "kalavara-$v-1-x86_64.pkg.tar.zst" arch & sd deb & sd appimage &
wait; grep -H "^exit" build/test-*.log
[ -z "$(grep -L "^exit 0" build/test-*.log)" ]     # fails if any test did
