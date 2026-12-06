# -*- coding: utf-8 -*-
import json
import os
import re
import shutil
import urllib.parse

ENIGMA2_DIR = "/etc/enigma2"


def list_iptv_bouquets(enigma2_dir=ENIGMA2_DIR):
    results = []
    if not os.path.isdir(enigma2_dir):
        return results
    for fname in sorted(os.listdir(enigma2_dir)):
        if fname.startswith("userbouquet.") and fname.endswith(".tv"):
            fpath = os.path.join(enigma2_dir, fname)
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                if "http%3A//" in content or "http%3a//" in content:
                    m_name = re.search(r"^#NAME\s+(.+)$", content, re.M)
                    title = m_name.group(1).strip() if m_name else fname
                    is_relay = bool(re.search(r"127\.0\.0\.1%3[aA]\d+/live/", content))
                    results.append({
                        "file": fname,
                        "path": fpath,
                        "name": title,
                        "is_relay": is_relay,
                    })
            except Exception:
                pass
    return results


def enable_relay_for_bouquets(bouquet_paths, relay_port, master_lan_ip, map_file, backup_dir, enigma2_dir=ENIGMA2_DIR):
    os.makedirs(backup_dir, exist_ok=True)
    os.makedirs(os.path.dirname(map_file), exist_ok=True)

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
        if not os.path.exists(bak_path):
            shutil.copy2(bpath, bak_path)

        with open(bpath, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()

        new_lines = []
        changed = False
        for line in lines:
            if line.startswith("#SERVICE "):
                m = re.match(r"^(#SERVICE\s+)([^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:)(http%3[aA]//[^:]+)(:.*)?$", line.rstrip("\r\n"))
                if m:
                    prefix, sref_hdr, enc_url, tail = m.groups()
                    tail = tail or ""
                    dec_url = urllib.parse.unquote(enc_url)
                    # Extraer stream_id al final de /live/.../12345.ts o .m3u8
                    m_id = re.search(r"/(\d+)\.(?:ts|m3u8)$", dec_url, re.I)
                    if m_id and f"127.0.0.1:{relay_port}/live/" not in dec_url:
                        sid = m_id.group(1)
                        ch_name = tail.lstrip(":")
                        solo_sref = f"{sref_hdr}http%3A//127.0.0.1%3A{relay_port}/live/{sid}.ts{tail}"
                        duo_sref = f"4097:0:1:0:0:{sid}:0:0:0:0:http%3A//{master_lan_ip}%3A{relay_port}/live/{sid}.ts{tail}"
                        channel_map[sid] = {
                            "url": dec_url,
                            "name": ch_name,
                            "solo": solo_sref,
                            "duo": duo_sref,
                        }
                        new_lines.append(f"{prefix}{solo_sref}\n")
                        changed = True
                        continue
            new_lines.append(line)

        if changed:
            with open(bpath, "w", encoding="utf-8") as f:
                f.writelines(new_lines)
            converted += 1

    with open(map_file, "w", encoding="utf-8") as f:
        json.dump(channel_map, f, indent=2, ensure_ascii=False)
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

        # Fallback: reconstruir desde channel_map
        with open(bpath, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
        new_lines = []
        changed = False
        for line in lines:
            m = re.match(r"^(#SERVICE\s+[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:)http%3[aA]//127\.0\.0\.1%3[aA]\d+/live/(\d+)\.ts(:.*)?$", line.rstrip("\r\n"))
            if m and m.group(2) in channel_map:
                hdr, sid, tail = m.groups()
                tail = tail or ""
                enc = urllib.parse.quote(channel_map[sid]["url"], safe="/")
                new_lines.append(f"{hdr}{enc}{tail}\n")
                changed = True
            else:
                new_lines.append(line)
        if changed:
            with open(bpath, "w", encoding="utf-8") as f:
                f.writelines(new_lines)
            restored += 1
    return restored