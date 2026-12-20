# IPTVLineShare (Enigma2 / OpenViX)

An **Enigma2 / OpenViX** plugin (Python 3) installed **only on the Master receiver** to share **a single IPTV subscription (`max_connections: 1`)** between the Master box and up to **3 Slave devices** on your LAN (other Enigma2 receivers—including older Python 2.7 boxes without installing any plugin on them—and passive players such as VLC or Smart TVs), featuring **Mirror mode** and **synchronized zapping**.

---

## Overview & Architecture

Instead of letting each TV open its own connection to the IPTV provider (which triggers freezes or `HTTP 509` errors on single-connection accounts), the **Master** receiver runs a local HTTP relay daemon (`relay_daemon.py` on port `8888`):

1. **Single upstream connection:** the Master keeps at most **1 active connection** to the IPTV provider and distributes the MPEG-TS stream in memory to all connected local clients (`/live/<id>.ts` and `/mirror.ts`).
2. **Zero installation on Enigma2 slaves:** the plugin runs exclusively on the Master. Slave receivers are controlled remotely via **OpenWebif** (`/web/getcurrent`, `/web/powerstate`, `/web/zap`) and receive their bouquets from the Master over **FTP + OpenWebif**.
3. **Mirror Mode (`/mirror.ts`):** any slave tuned to the Mirror channel watches whatever the Master is currently watching in real time—both **IPTV** and **Satellite** (proxied from the Master's local tuner stream on port `8001`).
4. **Bidirectional zapping & sync policies:** when an authorized slave requests a different channel (`/live/<id>.ts`), the Master switches its upstream feed and automatically syncs the Master TV (when watching IPTV) and all other connected slaves.

---

## Key Features

- **Resilient Relay Daemon (`relay_daemon.py`):**
  - Supports continuous `.ts` upstream (`prefer_ts_upstream: true`) with automatic FFmpeg reconnection that keeps local clients alive across brief upstream drops, plus an optional `direct_http` mode.
  - Configurable `select()` stream watchdog (`watchdog_sec: 18` default), process-group cleanup (`os.killpg`), asynchronous `stderr` draining, and rotating logs at `/tmp/iptvlineshare.log`.
  - Configurable socket release delay (`upstream_release_delay: 1.2` s) during channel switches so `max_connections: 1` panels cleanly close the previous slot before opening the next one.
  - Anti ping-pong zap protection (`zap_guard` and `master_zap_guard`) preventing rapid `ExtEPlayer3` (`5002`) or slave `4097` retries from reverting the channel mid-zap.
  - Iterative OpenWebif URL unquoting (handles double-encoded `%253a` -> `%3a` -> `:`).
  - Active in-memory tracking of Mirror clients, ensuring older OpenWebif builds (such as OpenViX 5.1) where `/web/getcurrent` returns an empty service reference for `4097` streams still get re-zapped properly using `STOP_SREF` first with an extended `12 s` timeout for legacy GStreamer teardown, plus clean IPTV <-> Satellite transitions.
- **Automatic Bouquet Watcher & Debounce (`bouquet_watcher.py`):**
  - Monitors `/etc/enigma2/userbouquet.*.tv` and `bouquets.tv` via lightweight VFS `stat` polling (`os.scandir`, zero HDD spin-up) inside Enigma2's session (`WHERE_AUTOSTART` / `WHERE_SESSIONSTART`).
  - Applies a configurable settle/debounce delay (`bouquet_debounce_sec: 10` s default, range `5–60` s) so tools like **BouquetMakerXtream (BMX)** finish writing all categories before conversion begins, avoiding race conditions or half-written bouquets.
  - Atomically converts updated BMX/managed IPTV bouquets back to local Relay mode, refreshes pre-relay backups in `/etc/enigma2/iptvlineshare/backups/`, updates `channel_map.json`, reloads `relay_daemon` (`/control/reload`), optionally pushes updated bouquets to Enigma2 slaves (`auto_sync_slaves_mode`), and calls `eDVBDB.getInstance().reloadBouquets()` safely on Enigma2's main thread without interrupting TV playback.
  - Respects bouquets manually restored to `[DIRECT]` mode via `excluded_bouquets`.
- **Configurable Sync Policies (`sync_policy`):**
  - `bidirectional`: both the Master and authorized slaves (`allow_zap_master`) can switch channels and sync all other devices.
  - `slave_when_standby`: slaves can zap only while the Master is in Standby.
  - `master_only`: only the Master controls channel switching; slaves operate in strict mirror mode.
- **VPN-Aware LAN IP Detection (`config_store.py`):**
  - Automatically ignores VPN tunnel interfaces (`tun0`, `tap`, `wg0`, `ppp`, etc.) when detecting the Master LAN IP and warns in the UI if a VPN or loopback IP is entered.
- **Master Bouquet Manager (`bouquet_manager.py` / `bouquet_screen.py`):**
  - Toggles Master IPTV bouquets between Direct mode and Local Relay mode (`127.0.0.1:8888`), building `/etc/enigma2/iptvlineshare/channel_map.json` with automatic backups in `/etc/enigma2/iptvlineshare/backups/`.
- **Remote Slave Bouquet Sync & Cleanup (`slave_sync.py` / `slave_push_screen.py`):**
  - Available both in the Master OpenViX UI and as a standalone CLI script, connecting over FTP (`:21`) + OpenWebif (`:80`) with zero software installed on the slave.
  - Separates two independent operations:
    1. **Clean slave bouquets** (automatically backed up on the slave under `/etc/enigma2/iptvlineshare_backup/<timestamp>/`):
       - `iptv_remote`: removes only IPTV / Mirror / RemoteStreamConverter bouquets while keeping local satellite bouquets.
       - `all`: removes all user bouquets, leaving only `Favourites`.
    2. **Push/update Master bouquets to slave** (non-destructive to unrelated bouquets):
       - `mirror_only`: pushes only `00 - VER SALON (ESPEJO)` pointing to `/mirror.ts`.
       - `mirror_and_iptv`: pushes Mirror plus the Master's IPTV bouquets rewritten to `4097` + Master LAN IP, converting section headers (e.g. `▬ ... ▬`) into non-playable `1:64:` Enigma2 markers.
- **Built-in HTTP Endpoints (port `8888`):**
  - `/live/<stream_id>.ts` — Shared IPTV channel stream.
  - `/mirror.ts` — Dynamic Mirror stream (IPTV or Satellite depending on Master state).
  - `/slave/bouquet.tv` — Auto-generated Enigma2 slave bouquet (filtering out `1:64:` markers).
  - `/slave.m3u` — Auto-generated M3U playlist for VLC / Smart TVs.
  - `/status` — Live JSON status (active channel, FFmpeg state, bytes transferred, connected clients).
  - `/control/reload` — Reloads configuration and channel map without dropping the daemon.

---

## Tested Environment

This project has been tested and verified in a live setup with:

- **Master Receiver:** Vu+ Solo 4K (ARM), OpenViX 6.9, Python 3.14.7, FFmpeg (`Lavf62.12.102`), active VPN interface (`tun0`) alongside local LAN IP, `5002` (`ServiceApp` / `ExtEPlayer3`) bouquets managed by `BouquetMakerXtream`.
- **Slave Enigma2 Receiver:** Vu+ Duo (legacy MIPS), OpenViX 5.1.006 (`2017-12-20`), Python 2.7.13, `4097` player, FTP (`:21`) and OpenWebif (`:80`), **with no plugin installed on the slave**.
- **Passive Test Client (PC):** Windows with VLC Media Player and `curl.exe`.
- **IPTV Provider:** Xtream panel with `max_connections: 1` (continuous `.ts` and `.m3u8` streams).

---

## Installation

### Prerequisites on the Master Receiver
- Python 3-based Enigma2 image (OpenViX recommended) with `ffmpeg` installed (`which ffmpeg`).
- SSH access to the Master receiver and OpenWebif enabled on port `80` (open or configured with credentials in `config.json`).

### Option A: Direct Deployment from Windows (PowerShell)
From the repository root (`C:\dev\IPTVLineShare`):

    .\scripts\deploy.ps1 -BoxIP 192.168.1.169 -RestartGUI

If any `.py` file or `/etc/init.d/iptvlineshare` was edited with Windows CRLF line endings, convert them to LF on the receiver before compiling or starting:

    for F in /usr/lib/enigma2/python/Plugins/Extensions/IPTVLineShare/*.py /etc/init.d/iptvlineshare; do
        tr -d '\r' < "$F" > "$F.tmp" && mv "$F.tmp" "$F"
    done

### Option B: Build and Install `.ipk` Package
You can build the `.ipk` directly on Windows/Linux using Python:

    python scripts/build_ipk.py

Or on the receiver / Linux using `build_ipk.sh` (requires `ar` from `binutils`):

    ssh root@192.168.1.169 "mkdir -p /tmp/IPTVLineShare"
    scp -r .\src .\scripts root@192.168.1.169:/tmp/IPTVLineShare/
    find /tmp/IPTVLineShare -type f \( -name "*.py" -o -name "*.sh" -o -name "iptvlineshare" \) -exec sh -c 'tr -d "\r" < "$1" > "$1.tmp" && mv "$1.tmp" "$1"' _ {} \;
    cd /tmp/IPTVLineShare/scripts && sh build_ipk.sh

This builds `enigma2-plugin-extensions-iptvlineshare_1.1.1_all.ipk`. Install on the Master with:

    opkg install /tmp/enigma2-plugin-extensions-iptvlineshare_1.1.1_all.ipk
    update-rc.d iptvlineshare defaults 99
    /etc/init.d/iptvlineshare start

---

## Initial Setup on the Master

1. Open **Menu -> Plugins -> IPTVLineShare** on the Master receiver.
2. Go to **Settings**:
   - Ensure **Master LAN IP** is your local router IP (e.g. `192.168.1.169`), **never** a VPN tunnel IP (`172.20.x.x`). Use **Blue (`Auto-Detect LAN IP`)** if needed.
   - Set **Sync Policy** (`bidirectional`, `slave_when_standby`, or `master_only`) and **Watchdog Freeze Timeout** (`18` s recommended).
   - Enable **Auto-Convert Updated IPTV Bouquets (BMX)** (`Yes` recommended) and **Bouquet Settle Delay** (`10` s recommended) so automatic or manual BouquetMakerXtream updates stay in Relay mode automatically.
   - Enable **Slave 1** (e.g. Vu+ Duo), set its LAN IP, type `Enigma2 (OpenWebif)`, `Allow Zap Master`, and its **FTP User / FTP Password** (required for pushing/cleaning bouquets from the Master).
   - Press **Green (`Save`)**.
3. Open **Manage Bouquets (Switch Relay / Restore Direct)**, select your Master IPTV bouquets, and press **Green (`Switch to Relay Mode`)** to rewrite them to `127.0.0.1:8888` and generate `channel_map.json`.
4. Restart Enigma2 GUI after installing or updating UI screens.

### Provisioning an Enigma2 Slave (without installing a plugin on it)
From the Master plugin menu, open **Push / Clean Slave Bouquets (Enigma2)**:
- **Blue (`Clean Slave Bouquets`):** removes old slave bouquets (`iptv_remote` or `all`) after saving a backup to `/etc/enigma2/iptvlineshare_backup/`.
- **Green (`Push Mirror Only`):** pushes only `00 - VER SALON (ESPEJO)` (`/mirror.ts`).
- **Yellow (`Push Mirror + IPTV`):** pushes Mirror along with all converted Master IPTV bouquets.

Or run via SSH on the Master:

    python3 /usr/lib/enigma2/python/Plugins/Extensions/IPTVLineShare/slave_sync.py --slave 192.168.1.184 --clean all --push mirror_only

---

## Testing & Verification

### 1. Local Unit Tests (Windows / Linux)

    cd C:\dev\IPTVLineShare
    python -m unittest discover -s tests -v

### 2. Inspect Live Daemon Status & Logs
- Status JSON: `http://<MASTER_LAN_IP>:8888/status`
- Live log on the Master:

    tail -f /tmp/iptvlineshare.log

### 3. Testing with VLC on PC
- **Mirror Mode in VLC:** clear VLC's playlist (`Ctrl+L` -> Clear), open **only** `http://<MASTER_LAN_IP>:8888/mirror.ts`, and enable **Repeat One (`1`)** so VLC automatically reconnects when the Master changes channels.
  Note: do not keep `/slave.m3u` loaded for passive Mirror testing if the PC has `Allow Zap Master` enabled, because when the current stream closes, VLC auto-advances to the next item in the playlist and triggers a zap on the Master.
- **Testing PC -> Master Zapping (PowerShell):** while an IPTV channel is playing on the Master, run:

    curl.exe -s -m 12 -o NUL -w "HTTP=%{http_code} bytes=%{size_download} time=%{time_total}s\n" http://192.168.1.169:8888/live/174995.ts

  The Master will switch channels automatically and both clients will receive the stream.

### 4. Testing with Vu+ Duo (Mirror & Auto-Follow)
1. Tune an IPTV channel on the Solo 4K.
2. On the Vu+ Duo, open bouquet **`00 - VER SALON (ESPEJO)`** and select **`MIRROR LIVING ROOM (Master)`**.
3. Zap channels using the Solo 4K remote (IPTV -> IPTV, and IPTV <-> Satellite). On legacy boxes like the Vu+ Duo, GStreamer takes ~7 s to complete its internal `STOP` before automatically reconnecting to the new channel (`Re-zapping Mirror` + `Mirror re-zap response: OK` in the log).

## Support & Donations
If this project saves your single-connection IPTV line, feel free to support development:
* **Ko-fi:** https://ko-fi.com/joniale

---

## Troubleshooting
- **Stream drops every 20–30 s (`HTTP error 509` or `EOF`):** check your provider's `active_cons` when idle; another device (or an unconverted direct bouquet) is likely competing for `max_connections: 1`.
- **Slaves fail to connect:** verify in **Settings** that `Master LAN IP` is your local LAN IP (`192.168.x.x`), not the VPN IP.
- **Legacy slave shows an empty channel list after cleaning all old bouquets:** `/etc/enigma2/settings` (`config.tv.lastroot`) still points to a deleted bouquet; press the **Blue** button in the slave's channel list to open `Bouquets`, or zap once to the Mirror service via OpenWebif.