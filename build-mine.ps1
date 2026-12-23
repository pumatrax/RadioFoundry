# SPDX-License-Identifier: MIT
# Copyright (c) 2026 pumatrax
# Personal build: bring new upstream code into your main branch, keeping your features, then build MD-UV380
# firmware with English only. Add -Push to also update main on your GitHub fork after a successful build.
param([switch]$Push)
Set-Location $PSScriptRoot

if ((git branch --show-current) -ne 'main') { Write-Host 'Switch to the main branch first.'; exit 1 }

# Your fork first, so edits made on GitHub are kept, then the original project.
foreach ($source in 'fork', 'upstream') {
	git fetch $source main
	if ($LASTEXITCODE) { Write-Host "Could not fetch from $source."; exit 1 }
	git merge --no-edit "$source/main"
	if ($LASTEXITCODE) {
		Write-Host 'The merge stopped. Resolve the conflicts and commit, or run "git merge --abort". Then run this again.'
		exit 1
	}
}
git submodule update --init
if ($LASTEXITCODE) { Write-Host 'Could not update the submodules.'; exit 1 }

$dir = wsl wslpath -a ($PSScriptRoot -replace '\\', '/')
$languages = 'CONFIG_LANG_ES=n CONFIG_LANG_IT=n CONFIG_LANG_FR=n CONFIG_LANG_PT=n CONFIG_LANG_ZH=n'
wsl -e bash -lc "cd '$dir' && make BOARD=mduv380 $languages -j8"
if ($LASTEXITCODE) { Write-Host 'The build failed. Nothing was pushed.'; exit 1 }
Write-Host "Firmware: $PSScriptRoot\build\mduv380\rfoundry_mduv380.bin"

if ($Push) {
	git push fork HEAD:main
	if ($LASTEXITCODE) { Write-Host 'Could not update main on GitHub.'; exit 1 }
}
