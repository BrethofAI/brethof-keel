# BRETHOF KEEL: start Keel on this Windows machine (Docker Desktop must be running):
#
#   irm https://downloads.brethof.ai/keel/get.ps1 | iex
#
# It makes .\keel (or $env:KEEL_DIR), downloads the embedding model (2.2 GB, once) and Keel's two images, writes your
# settings with a key made here, starts Keel, and prints the settings page address and the command that connects
# your agent app. Run it again to upgrade: your data and your settings stay.
#
# SIGNED: every file it downloads is listed in the release's SHA256SUMS, and SHA256SUMS is signed with Brethof's
# release key (below). The signature is checked with ssh-keygen (part of Windows' OpenSSH client) BEFORE any checksum
# is trusted; nothing is loaded or run if it fails.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$DL = if ($env:KEEL_DL_URL) { $env:KEEL_DL_URL } else { 'https://downloads.brethof.ai' }
$Base = "$DL/keel"
$Dir = if ($env:KEEL_DIR) { $env:KEEL_DIR } else { Join-Path (Get-Location) 'keel' }
$ModelFile = 'embeddinggemma-300m-fp32.tar.gz'
$ReleaseKey = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAMWziP5j9pewkjleK92idMEFPVblSDObzMUkXm9S8p0'
function Say($t) { Write-Host "`n== $t" }
# A program's own messages (curl's progress, docker's "Creating") must never stop the install: Windows PowerShell
# turns them into errors when the output is sent to a file or another program. Only the exit code decides.
function Native([scriptblock]$NativeBlock) { $ErrorActionPreference = 'Continue'; & $NativeBlock }
function Fail($t) { Write-Host "INSTALL FAILED: $t" -ForegroundColor Red; throw $t }
function Get-Signed($name) {
    $l = Get-Content SHA256SUMS | Where-Object { ($_ -split '\s+', 2)[1] -eq $name }
    if (-not $l) { Fail "$name is not in the signed SHA256SUMS" }
    ($l -split '\s+', 2)[0]
}
function Test-Signed($file, $name) {
    $want = Get-Signed $name
    if ((Get-FileHash -Algorithm SHA256 $file).Hash.ToLower() -ne $want) { Fail "$name does not match the signed checksum; it is not installed" }
}

New-Item -ItemType Directory -Force -Path $Dir | Out-Null
Set-Location $Dir
$Dir = (Get-Location).Path

Say 'runtime'
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Fail 'Keel needs Docker Desktop (https://www.docker.com/products/docker-desktop/). Install it, start it, and run this again.' }
Native { docker compose version 2>$null | Out-Null }
if ($LASTEXITCODE -ne 0) { Fail 'docker compose does not answer. Is Docker Desktop running?' }
Native { docker info 2>$null | Out-Null }
if ($LASTEXITCODE -ne 0) { Fail 'Docker does not answer. Start Docker Desktop and run this again.' }

# latest.txt is served as a plain file of bytes, so its content arrives as bytes, not as text
$Version = if ($env:KEEL_VERSION) { $env:KEEL_VERSION } else {
    $c = (Invoke-WebRequest -UseBasicParsing "$Base/latest.txt").Content
    if ($c -is [byte[]]) { $c = [Text.Encoding]::ASCII.GetString($c) }
    "$c".Trim() }
if (-not $Version) { Fail 'no version is published yet (set $env:KEEL_VERSION to try a build)' }
Write-Host "version $Version into $Dir"

Say 'release signature'
Invoke-WebRequest -UseBasicParsing "$Base/$Version/SHA256SUMS" -OutFile SHA256SUMS
Invoke-WebRequest -UseBasicParsing "$Base/$Version/SHA256SUMS.sig" -OutFile SHA256SUMS.sig
if (Get-Command ssh-keygen -ErrorAction SilentlyContinue) {
    Set-Content -Encoding ascii allowed_signers "release@brethof.ai $ReleaseKey"
    cmd /c "ssh-keygen -Y verify -f allowed_signers -I release@brethof.ai -n brethof-release -s SHA256SUMS.sig < SHA256SUMS >nul 2>nul"
    $ok = $LASTEXITCODE -eq 0
    Remove-Item allowed_signers
    if (-not $ok) { Fail 'the release signature does NOT verify: these files were not published by Brethof. Nothing was installed.' }
    Write-Host "signed by Brethof's release key: OK"
} elseif ($env:KEEL_SKIP_SIGNATURE) {
    Write-Host 'WARNING: ssh-keygen not found and KEEL_SKIP_SIGNATURE is set: checking checksums WITHOUT the signature'
} else {
    Fail 'ssh-keygen (the OpenSSH client, an optional feature of Windows) is needed to check the release signature. Add it, or set $env:KEEL_SKIP_SIGNATURE=1 to skip it.'
}

Say 'the pack'
Invoke-WebRequest -UseBasicParsing "$Base/$Version/docker-compose.yml" -OutFile docker-compose.yml.new
Test-Signed docker-compose.yml.new docker-compose.yml
Move-Item -Force docker-compose.yml.new docker-compose.yml
$EmbedderVersion = Get-Signed 'embedder.version'

Say 'embedding model (search by meaning runs on this machine; your text never leaves it)'
if (Test-Path model\embeddinggemma-300m-onnx) { Write-Host 'already present' } else {
    New-Item -ItemType Directory -Force -Path model | Out-Null
    Native { curl.exe -fL -C - -o "model\$ModelFile" "$DL/brain/models/$ModelFile" }
    if ($LASTEXITCODE -ne 0) { Fail 'model download' }
    Test-Signed "model\$ModelFile" "models/$ModelFile"
    Native { tar -xzf "model\$ModelFile" -C model }
    if ($LASTEXITCODE -ne 0) { Fail 'model unpack' }
    Remove-Item "model\$ModelFile"
}

Say 'images'
Native { docker image inspect "downloads.brethof.ai/keel:$Version" 2>$null | Out-Null }; $a = $LASTEXITCODE
Native { docker image inspect "downloads.brethof.ai/keel-embedder:$EmbedderVersion" 2>$null | Out-Null }; $b = $LASTEXITCODE
if ($a -eq 0 -and $b -eq 0) { Write-Host 'already loaded' } else {
    $B = "keel-images-$Version.tar.gz"
    Native { curl.exe -fL -C - -o $B "$Base/$Version/$B" }
    if ($LASTEXITCODE -ne 0) { Fail 'images download' }
    Test-Signed $B $B
    Native { docker load -i $B | Out-Null }
    if ($LASTEXITCODE -ne 0) { Fail 'image load' }
    Remove-Item $B
}

Say 'settings'
$Fwd = $Dir -replace '\\', '/'
$Name = if ($env:KEEL_NAME) { $env:KEEL_NAME } elseif (Test-Path .env) { ((Get-Content .env | Where-Object { $_ -like 'KEEL_NAME=*' }) -replace 'KEEL_NAME=', '') } else { '' }
if (-not $Name) { $Name = 'keel' }
# another Keel already on this machine under the same name must never be replaced by this one
$Other = Native { docker inspect $Name --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' 2>$null }
if ($LASTEXITCODE -eq 0 -and $Other -and ((Resolve-Path $Other -ErrorAction SilentlyContinue).Path -ne $Dir)) {
    Fail "a Keel named '$Name' already runs on this machine, from $Other. To upgrade it, run this with `$env:KEEL_DIR set to that folder. For a second Keel, give it its own name and port: `$env:KEEL_NAME='keel2'; `$env:KEEL_PORT='8701'"
}
if (-not (Test-Path .env)) {
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $Key = -join ($bytes | ForEach-Object { '{0:x2}' -f $_ })
    New-Item -ItemType Directory -Force -Path data | Out-Null
    $Port = if ($env:KEEL_PORT) { $env:KEEL_PORT } else { '8700' }
    Set-Content -Encoding ascii .env @(
        "# Brethof Keel: this install's settings. KEEL_KEY is the owner's key: it reaches everything. Keep this file private.",
        "KEEL_VERSION=$Version", "EMBEDDER_VERSION=$EmbedderVersion", "KEEL_KEY=$Key",
        "KEEL_DATA=$Fwd/data", "KEEL_MODEL_DIR=$Fwd/model/embeddinggemma-300m-onnx", "KEEL_PORT=$Port", "KEEL_NAME=$Name")
    [IO.File]::WriteAllText((Join-Path $Dir 'key'), $Key)
    Write-Host "written: $Dir\.env and $Dir\key (the owner's key, made on this machine)"
} else {
    $lines = Get-Content .env | ForEach-Object {
        if ($_ -like 'KEEL_VERSION=*') { "KEEL_VERSION=$Version" } elseif ($_ -like 'EMBEDDER_VERSION=*') { "EMBEDDER_VERSION=$EmbedderVersion" } else { $_ } }
    Set-Content -Encoding ascii .env $lines
    if (-not (Test-Path key)) { [IO.File]::WriteAllText((Join-Path $Dir 'key'), (($lines | Where-Object { $_ -like 'KEEL_KEY=*' }).Substring(9))) }
    Write-Host "kept: your settings and your key; the version is now $Version"
}

Say 'starting'
Native { docker compose up -d | Out-Null }
if ($LASTEXITCODE -ne 0) { Fail 'compose up' }
$Port = ((Get-Content .env | Where-Object { $_ -like 'KEEL_PORT=*' }) -replace 'KEEL_PORT=', ''); if (-not $Port) { $Port = '8700' }
$up = $false
foreach ($i in 1..150) {
    try { if ((Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$Port/health" -TimeoutSec 5).StatusCode -eq 200) { $up = $true; break } } catch { }
    Start-Sleep 2
}
if (-not $up) { Fail "Keel did not come up; see: cd $Dir; docker compose logs keel" }

Write-Host @"

  Brethof Keel $Version is running.

  Settings page:  http://127.0.0.1:$Port/settings
  Your key:       in the file $Dir\key (the owner's key; it opens the settings page and reaches everything)

  Connect your agent app, on this machine (pick yours; Python must be installed):
      (irm http://127.0.0.1:$Port/install/claude-code) | python - --key-file "$Dir\key"
      (irm http://127.0.0.1:$Port/install/hermes)      | python - --key-file "$Dir\key"
      (irm http://127.0.0.1:$Port/install/grok)        | python - --key-file "$Dir\key"
      (irm http://127.0.0.1:$Port/install/pi)          | python - --key-file "$Dir\key"
      (irm http://127.0.0.1:$Port/install/dsh)         | python - --key-file "$Dir\key"

  Everything Keel keeps is in $Dir\data: that folder is your backup.
  To upgrade later, run this command again. To stop Keel: cd $Dir; docker compose down
  Free for private use; a business needs the commercial licence: https://brethof.ai/keel/
"@
