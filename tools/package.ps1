# Makes the release zip from the built app: release\<version>\llama-runner-v<version>_x64.zip (or in -OutDir).
# Run build.bat first. The version is VERSION in launcher.py; dist\LlamaRunner.exe must carry it.
# Only the exe and runtime\ come from dist\. Everything else is taken from the last commit, so that your own
# config (paths, mcp.json with keys, workflows) never gets into a release.
param([string]$OutDir)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$m = [regex]::Match([IO.File]::ReadAllText("$root\launcher.py"), '(?m)^VERSION = "v(\d+\.\d+\.\d+)"')
if (!$m.Success) { throw 'VERSION not found in launcher.py' }
$ver = $m.Groups[1].Value
$v = (Get-Item "$root\dist\LlamaRunner.exe").VersionInfo.ProductVersion
if ($v -ne "$ver.0") { throw "dist\LlamaRunner.exe has version '$v', launcher.py has ${ver}: build it again" }
if (!(Test-Path "$root\dist\runtime\lib.zip")) { throw 'dist\runtime\lib.zip is missing: build with build.bat' }
if (!$OutDir) { $OutDir = "$root\release\$ver" }
$OutDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutDir)
$zip = "$OutDir\llama-runner-v${ver}_x64.zip"
if (Test-Path $zip) { throw "$zip exists already" }
$tar = "$env:SystemRoot\System32\tar.exe"
$st = Join-Path ([IO.Path]::GetTempPath()) ('llamarunner-pkg-' + [guid]::NewGuid().ToString('N'))
try {
    [void](New-Item -ItemType Directory $st)
    # the app's self-update accepts the files in the zip root or in one top folder
    & git -C $root archive --prefix=Llama-Runner/ -o "$st\src.tar" HEAD README.md LICENSE config docs llama-server
    if ($LASTEXITCODE) { throw 'git archive failed' }
    & $tar -xf "$st\src.tar" -C $st
    if ($LASTEXITCODE) { throw 'cannot unpack the committed files' }
    Copy-Item "$root\dist\LlamaRunner.exe" "$st\Llama-Runner"
    Copy-Item "$root\dist\runtime" "$st\Llama-Runner" -Recurse
    [void](New-Item -ItemType Directory -Force $OutDir)
    & $tar -a -cf $zip -C $st Llama-Runner
    if ($LASTEXITCODE) { throw 'tar failed' }
}
finally { if (Test-Path $st) { Remove-Item -Recurse -Force $st } }
"$zip"
"SHA-256 $((Get-FileHash $zip -Algorithm SHA256).Hash.ToLower())"
