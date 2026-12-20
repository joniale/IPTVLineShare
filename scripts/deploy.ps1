param(
    [string]$BoxIP = "192.168.1.169",
    [string]$User = "root",
    [switch]$RestartGUI
)

$PluginSrc = "$PSScriptRoot\..\src\usr\lib\enigma2\python\Plugins\Extensions\IPTVLineShare\"
$InitSrc = "$PSScriptRoot\..\src\etc\init.d\iptvlineshare"
$DestPlugin = "/usr/lib/enigma2/python/Plugins/Extensions/IPTVLineShare"

Write-Host "1. Uploading plugin to ${User}@${BoxIP}..." -ForegroundColor Cyan
ssh "${User}@${BoxIP}" "mkdir -p ${DestPlugin}"
scp -r "${PluginSrc}*" "${User}@${BoxIP}:${DestPlugin}/"
scp "${InitSrc}" "${User}@${BoxIP}:/etc/init.d/iptvlineshare"

Write-Host "2. Normalizing line endings, setting permissions and restarting daemon..." -ForegroundColor Cyan
ssh "${User}@${BoxIP}" "for F in ${DestPlugin}/*.py /etc/init.d/iptvlineshare; do tr -d '\r' < \"\$F\" > \"\$F.tmp\" && mv \"\$F.tmp\" \"\$F\"; done && chmod 755 /etc/init.d/iptvlineshare ${DestPlugin}/relay_daemon.py ${DestPlugin}/slave_sync.py && update-rc.d iptvlineshare defaults 99 >/dev/null 2>&1 || true && /etc/init.d/iptvlineshare restart"

if ($RestartGUI) {
    Write-Host "3. Restarting Enigma2 GUI..." -ForegroundColor Cyan
    ssh "${User}@${BoxIP}" "init 4; sleep 3; killall -9 enigma2 2>/dev/null; sleep 1; init 3"
}

Write-Host "Deployment complete." -ForegroundColor Green