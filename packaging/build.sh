#!/bin/bash
# Builds every package into dist/. Needs: python3 + pip, dpkg-deb, docker, unzip, curl.
#   packaging/build.sh            everything
#   packaging/build.sh tree|deb|rpm|arch|appimage   one step (tree first)
set -euo pipefail
cd "$(dirname "$0")/.."
ver=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' kalavara/__init__.py)
id=io.github.mishabvibes.Kalavara; rcv=v1.76.1; w=build/pkg; out=dist
deps=(aiohttp==3.14.5 telethon==1.46.0 cryptg==0.6.1 segno==1.6.6)
pip=${PIP:-.venv/bin/pip}
mkdir -p $w $out

tree() {    # $1 = amd64|arm64 -> build/pkg/<arch>/usr
  local a=$1 m; [ $a = amd64 ] && m=x86_64 || m=aarch64
  local r=$w/$a l=$w/$a/usr/lib/kalavara
  rm -rf $r; mkdir -p $l/bin $l/vendor $r/usr/{bin,lib/systemd/user,share/applications,share/metainfo,share/icons/hicolor/scalable/apps,share/doc/kalavara}
  $pip -q wheel --no-deps -w $w/pure pyaes==1.6.1
  # One folder serves Python 3.11 to 3.15: compiled files carry the version in their name.
  for py in 311 312 313 314 315; do
    $pip -q install --target $w/v-$a-$py --find-links $w/pure --only-binary=:all: --implementation cp --python-version $py --abi cp$py --abi abi3 --abi none \
      --platform manylinux2014_$m --platform manylinux_2_17_$m --platform manylinux_2_28_$m --upgrade "${deps[@]}"
    cp -a $w/v-$a-$py/. $l/vendor/
  done
  rm -rf $l/vendor/{bin,share}; find $l/vendor -name __pycache__ -prune -exec rm -rf {} +
  local z=rclone-$rcv-linux-$a
  [ -f $w/$z.zip ] || curl -fsSL -o $w/$z.zip https://downloads.rclone.org/$rcv/$z.zip
  (cd $w && curl -fsSL https://downloads.rclone.org/$rcv/SHA256SUMS | grep " $z.zip\$" | sha256sum -c --quiet && unzip -qo $z.zip)
  install -m755 $w/$z/rclone $l/bin/rclone
  mkdir $l/kalavara; cp kalavara/*.py $l/kalavara/; cp packaging/run.py $l/
  printf '#!/bin/sh\nexec /usr/bin/python3 /usr/lib/kalavara/run.py "$@"\n' > $r/usr/bin/kalavara; chmod 755 $r/usr/bin/kalavara
  for u in packaging/units/*; do sed 's|@BIN@|/usr/bin/kalavara|' "$u" > "$r/usr/lib/systemd/user/$(basename "$u")"; done
  cp packaging/$id.desktop $r/usr/share/applications/; cp packaging/$id.metainfo.xml $r/usr/share/metainfo/
  cp packaging/$id.svg $r/usr/share/icons/hicolor/scalable/apps/
  { cat LICENSE; echo; echo "Bundled: rclone (MIT), Telethon (MIT), aiohttp (Apache-2.0), cryptg (CC0), segno (BSD) and their dependencies."; echo "Their licence files are in /usr/lib/kalavara/vendor/*.dist-info."; echo; echo "--- rclone ---"; curl -fsSL https://raw.githubusercontent.com/rclone/rclone/$rcv/COPYING; } > $r/usr/share/doc/kalavara/copyright
  chmod -R u=rwX,go=rX $r
}

deb() {
  local a=$1 d=$w/deb-$1; rm -rf $d; cp -a $w/$a $d; mkdir -p $d/DEBIAN
  cat > $d/DEBIAN/control <<C
Package: kalavara
Version: $ver
Architecture: $a
Maintainer: Mishab NK <137687994+mishabvibes@users.noreply.github.com>
Installed-Size: $(du -sk $d/usr | cut -f1)
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.5), fuse3, systemd
Section: utils
Priority: optional
Homepage: https://github.com/mishabvibes/kalavara
Description: Use cloud storage like an external drive
 Connects Telegram, Google Drive, OneDrive, Dropbox, Oracle Cloud and S3
 storage as normal drives, with encryption, backup, trash and search.
C
  dpkg-deb --root-owner-group -Zxz --build $d $out/kalavara_${ver}_$a.deb >/dev/null
}

rpm() {
  cat > $w/kalavara.spec <<C
%global debug_package %{nil}
%global __os_install_post %{nil}
%global __requires_exclude .*
%global __provides_exclude .*
Name: kalavara
Version: $ver
Release: 1
Summary: Use cloud storage like an external drive
License: MIT
URL: https://github.com/mishabvibes/kalavara
Requires: python3 >= 3.11
Requires: python3-gobject
Requires: (libadwaita >= 1.5 or typelib-1_0-Adw-1 >= 1.5)
Requires: (typelib-1_0-Adw-1 if libadwaita-1-0)
Requires: (typelib-1_0-Gtk-4_0 if libadwaita-1-0)
Requires: fuse3
Requires: systemd
AutoReqProv: no
%description
Connects Telegram, Google Drive, OneDrive, Dropbox, Oracle Cloud and S3
storage as normal drives, with encryption, backup, trash and search.
%install
cp -a /src/tree/%{_target_cpu}/usr %{buildroot}/
%files
/usr/bin/kalavara
/usr/lib/kalavara
/usr/lib/systemd/user/kalavara-*
/usr/share/applications/$id.desktop
/usr/share/metainfo/$id.metainfo.xml
/usr/share/icons/hicolor/scalable/apps/$id.svg
/usr/share/doc/kalavara
C
  docker run --rm -v "$PWD/$w:/w:ro" -v "$PWD/$out:/out" fedora:latest bash -ec "
    dnf -yq install rpm-build >/dev/null 2>&1; mkdir -p /src/tree; cp -a /w/amd64 /src/tree/x86_64; cp -a /w/arm64 /src/tree/aarch64
    chown -R root:root /src; for t in x86_64 aarch64; do rpmbuild -bb --quiet --target \$t /w/kalavara.spec; done
    cp /root/rpmbuild/RPMS/*/*.rpm /out/; chown $(id -u):$(id -g) /out/*.rpm"
}

arch() {
  cat > $w/PKGBUILD <<C
pkgname=kalavara
pkgver=$ver
pkgrel=1
pkgdesc='Use cloud storage like an external drive'
arch=(x86_64)
url=https://github.com/mishabvibes/kalavara
license=(MIT)
depends=(python python-gobject gtk4 libadwaita fuse3 systemd)
options=(!strip !debug)
package() { cp -a /tree/usr "\$pkgdir/"; install -Dm644 /tree/usr/share/doc/kalavara/copyright "\$pkgdir/usr/share/licenses/kalavara/LICENSE"; }
C
  docker run --rm -v "$PWD/$w/amd64:/tree:ro" -v "$PWD/$w/PKGBUILD:/PKGBUILD:ro" -v "$PWD/$out:/out" archlinux:base-devel bash -ec "
    useradd -m b; mkdir /b; cp /PKGBUILD /b; chown -R b /b; cd /b; su b -c 'makepkg -fd --noconfirm' >/dev/null 2>&1; cp *.pkg.tar.zst /out/; chown $(id -u):$(id -g) /out/*.zst"
}

appimage() {
  docker run --rm -v "$PWD/$w/amd64:/tree:ro" -v "$PWD/packaging:/p:ro" -v "$PWD/$out:/out" ubuntu:24.04 bash /p/appimage.sh "$ver" "$(id -u):$(id -g)"
}

case ${1:-all} in
  tree) tree amd64 & tree arm64 & wait %1; wait %2 ;;
  deb) deb amd64; deb arm64 ;;
  rpm|arch|appimage) $1 ;;
  all) "$0" tree; pids=(); for s in deb rpm arch appimage; do "$0" $s & pids+=($!); done; for p in "${pids[@]}"; do wait $p; done
       (cd $out && rm -f SHA256SUMS && sha256sum kalavara* Kalavara* > SHA256SUMS); ls -lh $out ;;
esac
