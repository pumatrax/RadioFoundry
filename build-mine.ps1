# SPDX-License-Identifier: MIT
# Copyright (c) 2026 pumatrax
# Personal build: bring in the latest upstream main, then build MD-UV380 firmware with English only.
Set-Location $PSScriptRoot

git fetch upstream main
if ($LASTEXITCODE) { Write-Host 'Could not fetch upstream main.'; exit 1 }
git merge --no-edit upstream/main
if ($LASTEXITCODE) {
	Write-Host 'The merge stopped. Resolve the conflicts and commit, or run "git merge --abort". Then run this again.'
	exit 1
}
git submodule update --init
if ($LASTEXITCODE) { Write-Host 'Could not update the submodules.'; exit 1 }

$dir = wsl wslpath -a ($PSScriptRoot -replace '\\', '/')
$languages = 'CONFIG_LANG_ES=n CONFIG_LANG_IT=n CONFIG_LANG_FR=n CONFIG_LANG_PT=n CONFIG_LANG_ZH=n'
wsl -e bash -lc "cd '$dir' && make BOARD=mduv380 $languages -j8"
if ($LASTEXITCODE) { Write-Host 'The build failed.'; exit 1 }
Write-Host "Firmware: $PSScriptRoot\build\mduv380\rfoundry_mduv380.bin"
