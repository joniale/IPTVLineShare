# IPTVLineShare (Enigma2 / OpenViX)

An Enigma2 / OpenViX plugin (developed on Vu+ Solo 4K, Python 3) to share a single IPTV subscription line between a Master receiver and up to 3 Slave devices on your LAN (other Enigma2 boxes like Vu+ Duo, or passive players such as VLC / Smart TVs), featuring Mirror mode and synchronized zapping.

## Key Features
- Master-only installation: Slave Enigma2 receivers are controlled remotely via OpenWebif without installing any plugin on them.
- Up to 3 configurable Slave devices: independent IP, name, device type (Enigma2 or Passive), and permission to zap the Master.
- VPN-aware LAN IP detection & warning: avoids routing local slave mirror traffic to VPN tunnel interfaces (tun0, wg0).
- Crash-proof FFmpeg Relay Daemon: uses select() stream watchdog, process-group cleanup (os.killpg), immediate header flushing, and rotating logs (/tmp/iptvlineshare.log).
- Sync Policies:
  - bidirectional: any authorized box can zap all synced TVs.
  - slave_when_standby: slaves can freely zap when Master is in Standby; Master takes priority when awake.
  - master_only: strict Master mirror control.
- Safe Bouquet Switcher: toggles Enigma2 bouquets between Direct mode and Local Relay (127.0.0.1:8888) with automatic backups.
- Built-in Slave Exports: serves ready-to-use http://MASTER_LAN_IP:8888/slave/bouquet.tv and http://MASTER_LAN_IP:8888/slave.m3u.

## Development in Visual Studio 2026
1. Open C:\dev\IPTVLineShare in Visual Studio (with the Python development workload).
2. Run unit tests locally on Windows:
    python -m unittest discover -s tests -v

3. Deploy to your Master receiver:
    .\scripts\deploy.ps1 -BoxIP 192.168.1.169 -RestartGUI