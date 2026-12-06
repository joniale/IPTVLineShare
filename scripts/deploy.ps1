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

Write-Host "2. Setting permissions and restarting daemon..." -ForegroundColor Cyan
ssh "${User}@${BoxIP}" "chmod +x /etc/init.d/iptvlineshare ${DestPlugin}/relay_daemon.py && update-rc.d iptvlineshare defaults 99 >/dev/null 2>&1 || true && /etc/init.d/iptvlineshare restart"

if ($RestartGUI) {
    Write-Host "3. Restarting Enigma2 GUI..." -ForegroundColor Cyan
    ssh "${User}@${BoxIP}" "init 4 && sleep 2 && init 3"
}

Write-Host "Deployment complete." -ForegroundColor Green