#!/bin/sh
set -e
PKG="enigma2-plugin-extensions-iptvlineshare"
VER="1.0.0"
WORK="/tmp/ipk_build_$$"
mkdir -p "$WORK/CONTROL" "$WORK/data"

cp -r ../src/* "$WORK/data/"
chmod 755 "$WORK/data/etc/init.d/iptvlineshare"
chmod 755 "$WORK/data/usr/lib/enigma2/python/Plugins/Extensions/IPTVLineShare/relay_daemon.py"

cat << EOF > "$WORK/CONTROL/control"
Package: $PKG
Version: $VER
Description: Compartir una linea IPTV con hasta 3 dispositivos (Mirror y Sync)
Section: extra
Priority: optional
Architecture: all
Maintainer: IPTVLineShare
EOF

echo "2.0" > "$WORK/debian-binary"
tar -czf "$WORK/control.tar.gz" -C "$WORK/CONTROL" .
tar -czf "$WORK/data.tar.gz" -C "$WORK/data" .
ar -r "../${PKG}_${VER}_all.ipk" "$WORK/debian-binary" "$WORK/control.tar.gz" "$WORK/data.tar.gz"
rm -rf "$WORK"
echo "Generado: ../${PKG}_${VER}_all.ipk"