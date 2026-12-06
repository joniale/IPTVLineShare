#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import argparse
import base64
import datetime
import ftplib
import io
import os
import re
import sys
import urllib.parse
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from config_store import load_config

MIRROR_BOUQUET_FILE = "userbouquet.iptvlineshare_mirror.tv"
FAVOURITES_FILE = "userbouquet.favourites.tv"
BOUQUETS_TV_HEADER = "#NAME User - bouquets (TV)"


class FTPEnigma2Transport:
    """FTP + OpenWebif transport to manage bouquets on a remote Enigma2 slave."""

    def __init__(self, ip, ftp_port=21, ftp_user="root", ftp_pass="",
                 owif_port=80, owif_user="", owif_pass="", timeout=8):
        self.ip = ip
        self.ftp_port = int(ftp_port or 21)
        self.ftp_user = ftp_user or "root"
        self.ftp_pass = ftp_pass or ""
        self.owif_port = int(owif_port or 80)
        self.owif_user = owif_user or ""
        self.owif_pass = owif_pass or ""
        self.timeout = timeout
        self.ftp = None

    def __enter__(self):
        self.ftp = ftplib.FTP()
        self.ftp.connect(self.ip, self.ftp_port, timeout=self.timeout)
        self.ftp.login(self.ftp_user, self.ftp_pass)
        self.ftp.cwd("/etc/enigma2")
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.ftp:
            try:
                self.ftp.quit()
            except Exception:
                try:
                    self.ftp.close()
                except Exception:
                    pass
            self.ftp = None

    def list_files(self):
        names = []
        for entry in self.ftp.nlst():
            name = entry.rsplit("/", 1)[-1]
            if name and name not in (".", ".."):
                names.append(name)
        return sorted(names)

    def read_text(self, filename):
        buf = io.BytesIO()
        try:
            self.ftp.retrbinary(f"RETR {filename}", buf.write)
            return buf.getvalue().decode("utf-8", errors="ignore")
        except ftplib.error_perm:
            return None

    def write_text(self, filename, content):
        data = content.replace("\r\n", "\n").encode("utf-8")
        self.ftp.storbinary(f"STOR {filename}", io.BytesIO(data))

    def delete_file(self, filename):
        try:
            self.ftp.delete(filename)
        except ftplib.error_perm:
            pass

    def ensure_dir(self, remote_path):
        cur = ""
        for part in remote_path.strip("/").split("/"):
            cur += "/" + part
            try:
                self.ftp.mkd(cur)
            except ftplib.error_perm:
                pass

    def backup_files(self, filenames, backup_subdir):
        target_dir = f"/etc/enigma2/{backup_subdir.strip('/')}"
        self.ensure_dir(target_dir)
        saved = 0
        for fname in filenames:
            txt = self.read_text(fname)
            if txt is not None:
                data = txt.encode("utf-8")
                self.ftp.storbinary(f"STOR {target_dir}/{fname}", io.BytesIO(data))
                saved += 1
        return saved, target_dir

    def reload_bouquets(self):
        url = f"http://{self.ip}:{self.owif_port}/web/servicelistreload?mode=2"
        req = urllib.request.Request(url)
        if self.owif_user:
            token = base64.b64encode(f"{self.owif_user}:{self.owif_pass}".encode("utf-8")).decode("ascii")
            req.add_header("Authorization", f"Basic {token}")
        with urllib.request.urlopen(req, timeout=4) as resp:
            return resp.read().decode("utf-8", errors="ignore")


def _bouquet_ref_line(filename):
    return f'#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "{filename}" ORDER BY bouquet'


def _extract_bouquet_filename(line):
    m = re.search(r'FROM BOUQUET\s+"([^"]+)"', line)
    return m.group(1) if m else None


def _is_iptv_or_remote_bouquet(filename, content):
    low = filename.lower()
    if any(tag in low for tag in ("bouquetmakerxtream", "iptvlineshare", "espejo", "rcsc")):
        return True
    if content:
        clow = content.lower()
        if "http%3a//" in clow or "http://" in clow or "%3a8001/" in clow:
            return True
    return False


def _is_marker_channel_name(name):
    s = (name or "").strip()
    if not s:
        return False
    if s.startswith(("▬", "---", "===", "***")) or s.endswith(("▬", "---", "===")):
        return True
    return False


def _slugify(name):
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "").strip()).strip("_").lower()
    return slug[:40] or "iptv"


def clean_slave_bouquets(slave_cfg, clean_mode="iptv_remote", keep_favourites=True,
                         backup=True, transport_factory=FTPEnigma2Transport):
    """
    Remove old bouquets from an Enigma2 slave (with automatic backup).
    clean_mode: 'iptv_remote' (only IPTV/Mirror/Remote bouquets) or 'all' (all userbouquets).
    """
    if clean_mode not in ("iptv_remote", "all"):
        raise ValueError(f"Unsupported clean_mode: {clean_mode}")

    ip = slave_cfg["ip"]
    with transport_factory(
        ip,
        ftp_port=slave_cfg.get("ftp_port", 21),
        ftp_user=slave_cfg.get("ftp_user", "root"),
        ftp_pass=slave_cfg.get("ftp_pass", ""),
        owif_port=slave_cfg.get("owif_port", 80),
        owif_user=slave_cfg.get("owif_user", ""),
        owif_pass=slave_cfg.get("owif_pass", ""),
    ) as tr:
        all_files = tr.list_files()
        tv_files = [f for f in all_files if f.startswith("userbouquet.") and f.endswith(".tv")]
        backup_dir = None
        if backup:
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            to_backup = (["bouquets.tv"] if "bouquets.tv" in all_files else []) + tv_files
            _, backup_dir = tr.backup_files(to_backup, f"iptvlineshare_backup/{ts}")

        deleted = []
        for fname in tv_files:
            if keep_favourites and fname == FAVOURITES_FILE:
                continue
            if clean_mode == "all":
                tr.delete_file(fname)
                deleted.append(fname)
            else:
                content = tr.read_text(fname) or ""
                if _is_iptv_or_remote_bouquet(fname, content):
                    tr.delete_file(fname)
                    deleted.append(fname)

        if clean_mode == "all":
            lines = [BOUQUETS_TV_HEADER]
            if keep_favourites:
                if FAVOURITES_FILE not in all_files:
                    tr.write_text(FAVOURITES_FILE, "#NAME Favourites (TV)\n")
                lines.append(_bouquet_ref_line(FAVOURITES_FILE))
            tr.write_text("bouquets.tv", "\n".join(lines) + "\n")
        else:
            existing = tr.read_text("bouquets.tv") or f"{BOUQUETS_TV_HEADER}\n"
            deleted_set = set(deleted)
            new_lines = []
            for raw in existing.splitlines():
                bname = _extract_bouquet_filename(raw)
                if bname and bname in deleted_set:
                    continue
                if raw.strip():
                    new_lines.append(raw)
            if not new_lines or not new_lines[0].startswith("#NAME"):
                new_lines.insert(0, BOUQUETS_TV_HEADER)
            tr.write_text("bouquets.tv", "\n".join(new_lines) + "\n")

        tr.reload_bouquets()
        return {"deleted": deleted, "backup_dir": backup_dir}


def _build_slave_bouquets_from_master(cfg, enigma2_dir="/etc/enigma2", skip_markers=True):
    ip = cfg.get("master_lan_ip", "127.0.0.1")
    port = int(cfg.get("port", 8888))
    results = []
    if not os.path.isdir(enigma2_dir):
        return results

    for fname in sorted(os.listdir(enigma2_dir)):
        if not (fname.startswith("userbouquet.") and fname.endswith(".tv")):
            continue
        if fname == MIRROR_BOUQUET_FILE:
            continue
        fpath = os.path.join(enigma2_dir, fname)
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except Exception:
            continue

        if not re.search(rf"127\.0\.0\.1(?:%3[aA]|%253[aA]|:){port}/live/", content):
            continue

        m_name = re.search(r"^#NAME\s+(.+)$", content, re.M)
        b_title = m_name.group(1).strip() if m_name else fname
        out_lines = [f"#NAME {b_title}"]
        ch_count = 0

        for line in content.splitlines():
            if not line.startswith("#SERVICE "):
                continue
            m = re.match(
                r"^#SERVICE\s+[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:[^:]+:(http[^:]+)(?::(.*))?$",
                line.strip(),
            )
            if not m:
                if line.startswith("#SERVICE 1:64:"):
                    out_lines.append(line.strip())
                continue
            enc_url, ch_name = m.group(1), (m.group(2) or "").strip()
            dec_url = urllib.parse.unquote(urllib.parse.unquote(enc_url))
            m_id = re.search(rf"127\.0\.0\.1:{port}/live/(\d+)", dec_url)
            if not m_id:
                continue
            sid = m_id.group(1)
            ch_name = ch_name or f"Channel {sid}"
            if skip_markers and _is_marker_channel_name(ch_name):
                out_lines.append(f"#SERVICE 1:64:0:0:0:0:0:0:0:0::{ch_name}")
                continue
            out_lines.append(
                f"#SERVICE 4097:0:1:0:0:{sid}:0:0:0:0:http%3A//{ip}%3A{port}/live/{sid}.ts:{ch_name}"
            )
            ch_count += 1

        if ch_count > 0:
            target_name = f"userbouquet.iptvlineshare_{_slugify(b_title)}.tv"
            results.append((target_name, "\n".join(out_lines) + "\n", ch_count))

    return results


def push_master_bouquets(cfg, slave_cfg, push_mode="mirror_only", skip_markers=True,
                         enigma2_dir="/etc/enigma2", transport_factory=FTPEnigma2Transport):
    """
    Create/update IPTVLineShare bouquets on an Enigma2 slave without deleting unrelated bouquets.
    push_mode: 'mirror_only' or 'mirror_and_iptv'.
    """
    if push_mode not in ("mirror_only", "mirror_and_iptv"):
        raise ValueError(f"Unsupported push_mode: {push_mode}")

    master_ip = cfg.get("master_lan_ip", "127.0.0.1")
    port = int(cfg.get("port", 8888))
    mirror_name = cfg.get("mirror_channel_name", "MIRROR LIVING ROOM (Master)")

    mirror_content = (
        "#NAME 00 - VER SALON (ESPEJO)\n"
        f"#SERVICE 4097:0:1:0:9999:9999:0:0:0:0:http%3A//{master_ip}%3A{port}/mirror.ts:{mirror_name}\n"
    )

    to_upload = [(MIRROR_BOUQUET_FILE, mirror_content)]
    total_channels = 1
    if push_mode == "mirror_and_iptv":
        converted = _build_slave_bouquets_from_master(cfg, enigma2_dir=enigma2_dir, skip_markers=skip_markers)
        for fname, content, cnt in converted:
            to_upload.append((fname, content))
            total_channels += cnt

    with transport_factory(
        slave_cfg["ip"],
        ftp_port=slave_cfg.get("ftp_port", 21),
        ftp_user=slave_cfg.get("ftp_user", "root"),
        ftp_pass=slave_cfg.get("ftp_pass", ""),
        owif_port=slave_cfg.get("owif_port", 80),
        owif_user=slave_cfg.get("owif_user", ""),
        owif_pass=slave_cfg.get("owif_pass", ""),
    ) as tr:
        for fname, content in to_upload:
            tr.write_text(fname, content)

        existing = tr.read_text("bouquets.tv") or f"{BOUQUETS_TV_HEADER}\n"
        uploaded_names = [fname for fname, _ in to_upload]
        uploaded_set = set(uploaded_names)

        preserved = []
        header = BOUQUETS_TV_HEADER
        for raw in existing.splitlines():
            s = raw.strip()
            if not s:
                continue
            if s.startswith("#NAME"):
                header = s
                continue
            bname = _extract_bouquet_filename(s)
            if bname and bname in uploaded_set:
                continue
            preserved.append(s)

        final_lines = [header] + [_bouquet_ref_line(n) for n in uploaded_names] + preserved
        tr.write_text("bouquets.tv", "\n".join(final_lines) + "\n")
        tr.reload_bouquets()

    return {"bouquets_pushed": uploaded_names, "channels": total_channels}


def _select_slaves(cfg, target):
    slaves = [s for s in cfg.get("slaves", []) if s.get("type") == "enigma2" and s.get("ip")]
    if target == "all":
        return [s for s in slaves if s.get("enabled")]
    for idx, s in enumerate(cfg.get("slaves", [])):
        if str(idx + 1) == str(target) or s.get("ip") == target:
            return [s]
    return []


def main():
    parser = argparse.ArgumentParser(description="Push or clean IPTVLineShare bouquets on Enigma2 slaves from Master.")
    parser.add_argument("--slave", required=True, help="Slave index (1-3), IP address, or 'all'")
    parser.add_argument("--password", default=None, help="Override FTP password for slave")
    parser.add_argument("--clean", choices=["none", "iptv_remote", "all"], default="none",
                        help="Clean existing bouquets on slave (backup is always created)")
    parser.add_argument("--push", choices=["none", "mirror_only", "mirror_and_iptv"], default="none",
                        help="Push Mirror or Mirror+IPTV bouquets from Master to slave")
    parser.add_argument("--no-backup", action="store_true", help="Skip FTP backup before clean")
    args = parser.parse_args()

    if args.clean == "none" and args.push == "none":
        parser.error("Specify at least --clean and/or --push")

    cfg = load_config()
    targets = _select_slaves(cfg, args.slave)
    if not targets:
        print(f"No matching Enigma2 slave found for '{args.slave}'", file=sys.stderr)
        sys.exit(1)

    for sl in targets:
        scfg = dict(sl)
        if args.password is not None:
            scfg["ftp_pass"] = args.password
        print(f"Target slave: {scfg.get('name')} ({scfg.get('ip')})")
        if args.clean != "none":
            res_c = clean_slave_bouquets(scfg, clean_mode=args.clean, backup=not args.no_backup)
            print(f"  Cleaned ({args.clean}): {len(res_c['deleted'])} deleted, backup={res_c['backup_dir']}")
        if args.push != "none":
            res_p = push_master_bouquets(cfg, scfg, push_mode=args.push)
            print(f"  Pushed ({args.push}): {res_p['bouquets_pushed']} ({res_p['channels']} entries)")


if __name__ == "__main__":
    main()