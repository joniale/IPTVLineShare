# -*- coding: utf-8 -*-
import json
import os
import re
import shutil
import urllib.parse

ENIGMA2_DIR = "/etc/enigma2"

_SERVICE_URL_RE = re.compile(
    r"^(#SERVICE\s+)([^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:)(https?(?:%3[aA]|%253[aA])//[^:]+)(:.*)?$"
)
_STREAM_ID_RE = re.compile(r"/(\d+)\.(?:ts|m3u8)(?:\?.*)?$", re.I)


def _unquote_iterative(value, max_passes=4):
    cur = value or ""
    for _ in range(max_passes):
        nxt = urllib.parse.unquote(cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


def _atomic_write_text(path, content):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp, path)


def _atomic_write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _content_has_convertible_direct(content, relay_port=8888):
    for line in content.splitlines():
        if not line.startswith("#SERVICE "):
            continue
        m = _SERVICE_URL_RE.match(line.strip())
        if not m:
            continue
        dec_url = _unquote_iterative(m.group(3))
        if f"127.0.0.1:{int(relay_port)}/live/" in dec_url:
            continue
        if _STREAM_ID_RE.search(dec_url):
            return True
    return False


def _content_has_relay(content, relay_port=None):
    if relay_port is None:
        return bool(re.search(r"127\.0\.0\.1(?:%3[aA]|%253[aA]|:)\d+/live/", content))
    return bool(re.search(rf"127\.0\.0\.1(?:%3[aA]|%253[aA]|:){int(relay_port)}/live/", content))


def bouquet_needs_relay(bouquet_path, relay_port=8888):
    try:
        with open(bouquet_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        return _content_has_convertible_direct(content, relay_port)
    except Exception:
        return False


def list_iptv_bouquets(enigma2_dir=ENIGMA2_DIR, relay_port=None):
    results = []
    if not os.path.isdir(enigma2_dir):
        return results
    check_port = int(relay_port) if relay_port is not None else 8888
    for fname in sorted(os.listdir(enigma2_dir)):
        if fname.startswith("userbouquet.") and fname.endswith(".tv"):
            fpath = os.path.join(enigma2_dir, fname)
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                clow = content.lower()
                if "http%3a//" in clow or "https%3a//" in clow or "http%253a//" in clow:
                    m_name = re.search(r"^#NAME\s+(.+)$", content, re.M)
                    title = m_name.group(1).strip() if m_name else fname
                    has_relay = _content_has_relay(content, relay_port)
                    has_direct = _content_has_convertible_direct(content, check_port)
                    is_relay = has_relay and not has_direct
                    results.append({
                        "file": fname,
                        "path": fpath,
                        "name": title,
                        "is_relay": is_relay,
                        "has_direct": has_direct,
                    })
            except Exception:
                pass
    return results


def enable_relay_for_bouquets(bouquet_paths, relay_port, master_lan_ip, map_file, backup_dir):
    os.makedirs(backup_dir, exist_ok=True)
    os.makedirs(os.path.dirname(map_file), exist_ok=True)
    relay_port = int(relay_port)

    channel_map = {}
    if os.path.exists(map_file):
        try:
            with open(map_file, "r", encoding="utf-8") as f:
                channel_map = json.load(f)
        except Exception:
            channel_map = {}

    converted = 0
    for bpath in bouquet_paths:
        bname = os.path.basename(bpath)
        bak_path = os.path.join(backup_dir, bname)

        with open(bpath, "r", encoding="utf-8", errors="ignore") as f:
            raw_content = f.read()

        # Refresh direct backup whenever source file still has direct URLs (e.g. fresh BMX update)
        if _content_has_convertible_direct(raw_content, relay_port) or not os.path.exists(bak_path):
            if not _content_has_relay(raw_content, relay_port) or not os.path.exists(bak_path):
                shutil.copy2(bpath, bak_path)

        lines = raw_content.splitlines(keepends=True)
        new_lines = []
        changed = False
        for line in lines:
            if line.startswith("#SERVICE "):
                m = _SERVICE_URL_RE.match(line.rstrip("\r\n"))
                if m:
                    prefix, sref_hdr, enc_url, tail = m.groups()
                    tail = tail or ""
                    dec_url = _unquote_iterative(enc_url)
                    m_id = _STREAM_ID_RE.search(dec_url)
                    if m_id and f"127.0.0.1:{relay_port}/live/" not in dec_url:
                        sid = m_id.group(1)
                        ch_name = tail.lstrip(":")
                        solo_sref = f"{sref_hdr}http%3A//127.0.0.1%3A{relay_port}/live/{sid}.ts{tail}"
                        duo_sref = f"4097:0:1:0:0:{sid}:0:0:0:0:http%3A//{master_lan_ip}%3A{relay_port}/live/{sid}.ts{tail}"
                        channel_map[sid] = {
                            "name": ch_name,
                            "url": dec_url,
                            "solo": solo_sref,
                            "duo": duo_sref,
                        }
                        new_lines.append(f"{prefix}{solo_sref}\n")
                        changed = True
                        continue
            new_lines.append(line)

        if changed:
            _atomic_write_text(bpath, "".join(new_lines))
            converted += 1

    _atomic_write_json(map_file, channel_map)
    return converted, len(channel_map)


def restore_direct_bouquets(bouquet_paths, map_file, backup_dir):
    channel_map = {}
    if os.path.exists(map_file):
        try:
            with open(map_file, "r", encoding="utf-8") as f:
                channel_map = json.load(f)
        except Exception:
            pass

    restored = 0
    for bpath in bouquet_paths:
        bname = os.path.basename(bpath)
        bak_path = os.path.join(backup_dir, bname)
        if os.path.exists(bak_path):
            shutil.copy2(bak_path, bpath)
            restored += 1
            continue

        with open(bpath, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
        new_lines = []
        changed = False
        for line in lines:
            m = re.match(
                r"^(#SERVICE\s+[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:)http%3[aA]//127\.0\.0\.1%3[aA]\d+/live/(\d+)\.ts(:.*)?$",
                line.rstrip("\r\n"),
            )
            if m and m.group(2) in channel_map and channel_map[m.group(2)].get("url"):
                hdr, sid, tail = m.groups()
                tail = tail or ""
                enc = urllib.parse.quote(channel_map[sid]["url"], safe="/")
                new_lines.append(f"{hdr}{enc}{tail}\n")
                changed = True
            else:
                new_lines.append(line)
        if changed:
            _atomic_write_text(bpath, "".join(new_lines))
            restored += 1
    return restored