#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import io
import os
import tarfile
import time
from pathlib import Path

PKG_NAME = "enigma2-plugin-extensions-iptvlineshare"
PKG_VERSION = "1.1.1"

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
OUT_IPK = ROOT_DIR / f"{PKG_NAME}_{PKG_VERSION}_all.ipk"

EXEC_NAMES = {"iptvlineshare", "relay_daemon.py", "slave_sync.py"}
TEXT_EXTS = {".py", ".sh"}


def _make_tar_gz(entries, mtime):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.USTAR_FORMAT) as tf:
        for arcname, data, mode, is_dir in entries:
            ti = tarfile.TarInfo(name=arcname)
            ti.mtime = mtime
            ti.uid = 0
            ti.gid = 0
            ti.uname = "root"
            ti.gname = "root"
            ti.mode = mode
            if is_dir:
                ti.type = tarfile.DIRTYPE
                ti.size = 0
                tf.addfile(ti)
            else:
                ti.type = tarfile.REGTYPE
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def _ar_entry(name, data, mtime):
    hdr = (
        f"{name:<16}"
        f"{mtime:<12}"
        f"{'0':<6}"
        f"{'0':<6}"
        f"{'100644':<8}"
        f"{len(data):<10}"
    ).encode("ascii") + b"`\n"
    if len(hdr) != 60:
        raise ValueError(f"Invalid ar header length: {len(hdr)}")
    pad = b"\n" if len(data) % 2 == 1 else b""
    return hdr + data + pad


def build_ipk():
    mtime = int(time.time())

    control_txt = (
        f"Package: {PKG_NAME}\n"
        f"Version: {PKG_VERSION}\n"
        "Description: Share a single IPTV subscription across up to 3 devices (Mirror and Sync)\n"
        "Section: extra\n"
        "Priority: optional\n"
        "Architecture: all\n"
        "Maintainer: joniale\n"
    ).encode("utf-8")

    postinst_txt = (
        "#!/bin/sh\n"
        "chmod 755 /etc/init.d/iptvlineshare\n"
        "chmod 755 /usr/lib/enigma2/python/Plugins/Extensions/IPTVLineShare/relay_daemon.py\n"
        "chmod 755 /usr/lib/enigma2/python/Plugins/Extensions/IPTVLineShare/slave_sync.py\n"
        "update-rc.d iptvlineshare defaults 99 >/dev/null 2>&1 || true\n"
        "/etc/init.d/iptvlineshare restart >/dev/null 2>&1 || true\n"
        "exit 0\n"
    ).encode("utf-8")

    prerm_txt = (
        "#!/bin/sh\n"
        "/etc/init.d/iptvlineshare stop >/dev/null 2>&1 || true\n"
        "update-rc.d -f iptvlineshare remove >/dev/null 2>&1 || true\n"
        "exit 0\n"
    ).encode("utf-8")

    control_tar = _make_tar_gz([
        (".", b"", 0o755, True),
        ("./control", control_txt, 0o644, False),
        ("./postinst", postinst_txt, 0o755, False),
        ("./prerm", prerm_txt, 0o755, False),
    ], mtime)

    data_entries = [(".", b"", 0o755, True)]
    for root, dirs, files in os.walk(SRC_DIR):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        rel_dir = Path(root).relative_to(SRC_DIR).as_posix()
        if rel_dir != ".":
            data_entries.append((f"./{rel_dir}", b"", 0o755, True))
        for fname in sorted(files):
            if fname.endswith((".pyc", ".pyo")):
                continue
            fpath = Path(root) / fname
            raw = fpath.read_bytes()
            if fpath.suffix in TEXT_EXTS or fname == "iptvlineshare":
                raw = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            mode = 0o755 if fname in EXEC_NAMES else 0o644
            arc = f"./{rel_dir}/{fname}" if rel_dir != "." else f"./{fname}"
            data_entries.append((arc, raw, mode, False))

    data_tar = _make_tar_gz(data_entries, mtime)

    ar_bytes = (
        b"!<arch>\n"
        + _ar_entry("debian-binary", b"2.0\n", mtime)
        + _ar_entry("control.tar.gz", control_tar, mtime)
        + _ar_entry("data.tar.gz", data_tar, mtime)
    )
    OUT_IPK.write_bytes(ar_bytes)
    print(f"Built IPK: {OUT_IPK} ({len(ar_bytes)} bytes)")


if __name__ == "__main__":
    build_ipk()