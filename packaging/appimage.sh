#!/bin/bash
# Runs inside ubuntu:24.04. Packs Python, GTK 4 and libadwaita with their own C library,
# so the AppImage does not depend on the version of anything on the host.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get -qq update >/dev/null
apt-get -qq install -y --no-install-recommends python3 python3-gi gir1.2-adw-1 gir1.2-gtk-4.0 librsvg2-common adwaita-icon-theme libglib2.0-bin \
  shared-mime-info ca-certificates curl file libgdk-pixbuf2.0-bin >/dev/null 2>&1
A=/A; L=$A/usr/lib; M=/usr/lib/x86_64-linux-gnu; id=io.github.mishabvibes.Kalavara
mkdir -p $A/usr/{bin,share/glib-2.0} $L $A/etc
cp -a /tree/usr/lib/kalavara $A/app; mkdir $A/app/units; for f in /p/units/*; do cp "$f" $A/app/units/; done
cp /usr/bin/python3.12 $A/usr/bin/python3; cp -a /usr/lib/python3.12 $L/python3.12; mkdir -p $L/python3.12/dist-packages; cp -a /usr/lib/python3/dist-packages/gi $L/python3.12/dist-packages/
rm -rf $L/python3.12/{test,idlelib,tkinter,ensurepip,lib2to3,config-3.12*}; find $A -name __pycache__ -prune -exec rm -rf {} +
cp -a $M/girepository-1.0 $L/; cp -a $M/gdk-pixbuf-2.0 $L/
cp -a /usr/share/glib-2.0/schemas $A/usr/share/glib-2.0/; glib-compile-schemas $A/usr/share/glib-2.0/schemas
mkdir -p $A/usr/share/icons $A/usr/share/mime; cp -a /usr/share/icons/{Adwaita,hicolor} $A/usr/share/icons/; cp -a /usr/share/mime/. $A/usr/share/mime/
mkdir -p $A/usr/share/icons/hicolor/scalable/apps; cp /p/$id.svg $A/usr/share/icons/hicolor/scalable/apps/
# every library reachable from Python, the typelibs' libraries and the picture loaders
for i in 1 2 3; do
  { find $A -name '*.so*' -type f; echo $A/usr/bin/python3; echo $M/libgtk-4.so.1; echo $M/libadwaita-1.so.0; echo $M/libgirepository-1.0.so.1; } | sort -u | xargs -n40 ldd 2>/dev/null \
    | awk '$2=="=>" && $3 ~ /^\// {print $3}' | sort -u | while read -r f; do [ -e "$L/$(basename "$f")" ] || cp -L "$f" $L/; done
  for f in libgtk-4.so.1 libadwaita-1.so.0 libgirepository-1.0.so.1 libssl.so.3 libcrypto.so.3; do [ -e $L/$f ] || cp -L $M/$f $L/; done
done
cp -L /lib64/ld-linux-x86-64.so.2 $L/
sed "s|$M/|@HERE@/usr/lib/|" $M/gdk-pixbuf-2.0/2.10.0/loaders.cache > $L/loaders.cache
mkdir -p $A/usr/share/doc; for p in $(dpkg-query -W -f '${Package}\n'); do [ -f /usr/share/doc/$p/copyright ] && install -D -m644 /usr/share/doc/$p/copyright $A/usr/share/doc/$p/copyright; done
cp /p/$id.desktop /p/$id.svg $A/; ln -s $id.svg $A/.DirIcon
cat > $A/AppRun <<'R'
#!/bin/sh
here=$(dirname "$(readlink -f "$0")")
run=${XDG_RUNTIME_DIR:-/tmp}/kalavara-gtk-$(id -u); mkdir -p "$run"; chmod 700 "$run"
sed "s|@HERE@|$here|" "$here/usr/lib/loaders.cache" > "$run/loaders.$$" && mv "$run/loaders.$$" "$run/loaders.cache"
export KALAVARA_BUNDLE=1 PYTHONHOME="$here/usr" PYTHONDONTWRITEBYTECODE=1 GSK_RENDERER="${GSK_RENDERER:-cairo}"
export GI_TYPELIB_PATH="$here/usr/lib/girepository-1.0" GDK_PIXBUF_MODULE_FILE="$run/loaders.cache" GSETTINGS_SCHEMA_DIR="$here/usr/share/glib-2.0/schemas"
export XDG_DATA_DIRS="$here/usr/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
exec "$here/usr/lib/ld-linux-x86-64.so.2" --library-path "$here/usr/lib" "$here/usr/bin/python3" "$here/app/run.py" "$@"
R
chmod 755 $A/AppRun; chmod -R go=u,go-w $A
curl -fsSL -o /t https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage; chmod +x /t
cd / && ARCH=x86_64 /t --appimage-extract-and-run --no-appstream $A /out/Kalavara-$1-x86_64.AppImage 2>&1 | tail -3
chown "$2" /out/*.AppImage
