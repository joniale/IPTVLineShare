#!/bin/sh
set -e

PKG="enigma2-plugin-extensions-iptvlineshare"
VER="1.1.1"
WORK="/tmp/ipk_build_$$"
OUT="../${PKG}_${VER}_all.ipk"

rm -rf "$WORK" "$OUT"
mkdir -p "$WORK/CONTROL" "$WORK/data"
cp -r ../src/* "$WORK/data/"

find "$WORK/data" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find "$WORK/data" -type f \( -name "*.pyc" -o -name "*.pyo" \) -exec rm -f {} + 2>/dev/null || true
find "$WORK/data" -type f \( -name "*.py" -o -name "*.sh" -o -name "iptvlineshare" \) -exec sh -c 'tr -d "\r" < "$1" > "$1.tmp" && mv "$1.tmp" "$1"' _ {} \;

find "$WORK/data" -type d -exec chmod 755 {} \;
find "$WORK/data" -type f -exec chmod 644 {} \;
chmod 755 "$WORK/data/etc/init.d/iptvlineshare"
chmod 755 "$WORK/data/usr/lib/enigma2/python/Plugins/Extensions/IPTVLineShare/relay_daemon.py"
chmod 755 "$WORK/data/usr/lib/enigma2/python/Plugins/Extensions/IPTVLineShare/slave_sync.py"

cat << EOF > "$WORK/CONTROL/control"
Package: $PKG
Version: $VER
Description: Share a single IPTV line across up to 3 devices (Mirror and Sync)
Section: extra
Priority: optional
Architecture: all
Maintainer: joniale
EOF

cat << 'EOF' > "$WORK/CONTROL/postinst"
#!/bin/sh
chmod 755 /etc/init.d/iptvlineshare
chmod 755 /usr/lib/enigma2/python/Plugins/Extensions/IPTVLineShare/relay_daemon.py
chmod 755 /usr/lib/enigma2/python/Plugins/Extensions/IPTVLineShare/slave_sync.py
update-rc.d iptvlineshare defaults 99 >/dev/null 2>&1 || true
/etc/init.d/iptvlineshare restart >/dev/null 2>&1 || true
exit 0
EOF

cat << 'EOF' > "$WORK/CONTROL/prerm"
#!/bin/sh
/etc/init.d/iptvlineshare stop >/dev/null 2>&1 || true
update-rc.d -f iptvlineshare remove >/dev/null 2>&1 || true
exit 0
EOF

chmod 755 "$WORK/CONTROL/postinst" "$WORK/CONTROL/prerm"
chmod 644 "$WORK/CONTROL/control"

if [ "$(id -u)" -eq 0 ]; then
    chown -R 0:0 "$WORK"
fi

echo "2.0" > "$WORK/debian-binary"
tar -czf "$WORK/control.tar.gz" -C "$WORK/CONTROL" .
tar -czf "$WORK/data.tar.gz" -C "$WORK/data" .
ar rcs "$OUT" "$WORK/debian-binary" "$WORK/control.tar.gz" "$WORK/data.tar.gz"

rm -rf "$WORK"
echo "Built: $OUT"