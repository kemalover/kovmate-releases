# kovmate Windows kurulumu
# Çalıştırma:  PowerShell'de bu klasörde ->
#   powershell -ExecutionPolicy Bypass -File .\install-windows.ps1 [-Channel 1|3] [-Lang tr|en]
# Fareyle: paketin en üstündeki Install-Windows.cmd'ye çift tıklayın (tarayıcıda kurulum, -Web).
# -Channel yalnızca ilk kurulumda (config yokken) şablon seçmek için kullanılır;
# verilmezse klavye/fare bu bilgisayara bağlıysa kanal cihazlardan algılanır.
# -Lang: mesajların ve config açıklamalarının dili; verilmezse mevcut config'teki dil, o da
# yoksa Türkçe. Verilirse config'e (common_config.toml) yazılır.
# Kuruluysa aynı komut günceller (paket daha yeni) ya da onarır (aynı sürüm); config korunur,
# sürüm değişiyorsa önce config_backup\before_v<sürüm>_<tarih>\ altına kopyalanır. Paket kurulu
# sürümden eskiyse durur: -Force ile eski sürüme geçilir.
# Uygulamadan/servisten güncelleme (kovmate_update.py): KOVMATE_UPDATE=1; servis
# KOVMATE_UPDATE_SERVICE'e göre önceki durumuna döndürülür: enable | start | none.
# Kaldırma: -Uninstall [-Purge]  (-Purge: config ve config geçmişi de silinir)
param([int]$Channel = 0, [string]$Lang = "", [switch]$Web, [switch]$Gui,
      [switch]$Uninstall, [switch]$Purge, [switch]$Force)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
# Paket düzeni: betikler scripts/, veri dosyaları data/ altında (eski düz düzende aynı klasör)
$DataDir = if (Test-Path (Join-Path $PSScriptRoot "..\data\VERSION")) { (Resolve-Path (Join-Path $PSScriptRoot "..\data")).Path } else { $PSScriptRoot }
# Python çıktısı UTF-8 (pencereli kurulumda ve yönlendirilmiş çıktıda Türkçe harfler bozulmasın)
$env:PYTHONIOENCODING = "utf-8"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }

$AppDir = Join-Path $env:LOCALAPPDATA "kovmate"
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
# 2.1-rc9 klasör düzeni: betikler scripts\, veri data\, config dosyaları config\, settings.json ve
# python-path.txt settings\, günlükler logs\, geçmiş config_backup\. Kökte yalnız kovmate.cmd.
$AppScripts = Join-Path $AppDir "scripts"
$AppData = Join-Path $AppDir "data"
$CfgDir = Join-Path $AppDir "config"
$SetDir = Join-Path $AppDir "settings"
$Mx = Join-Path $AppScripts "kovmate.py"

$L = $Lang
if (-not $L) { $L = $env:KOVMATE_LANG }
$SettingsFile = Join-Path $AppDir "settings\settings.json"
if (-not $L -and (Test-Path $SettingsFile) -and (Select-String -Path $SettingsFile -SimpleMatch '"app_moved": true' -Quiet)) {
    $L = if (Select-String -Path $SettingsFile -SimpleMatch '"language": "en"' -Quiet) { "en" } else { "tr" }
}
if (-not $L) {      # dil henüz yapılandırma dosyasında (26.12'nin ilk paketleri ve öncesi)
    foreach ($f in (Join-Path $CfgDir "common_config.toml"), (Join-Path $AppDir "common_config.toml"), (Join-Path $AppDir "ortak.toml"), (Join-Path $AppDir "config.toml")) {
        if ((Test-Path $f) -and (Select-String -Path $f -Pattern '^\s*language\s*=\s*"en' -Quiet)) { $L = "en"; break }
    }
}
$L = if ($L -and $L.ToLower().StartsWith("en")) { "en" } else { "tr" }
# Say "Türkçe" "English" [renk]
function Say([string]$Tr, [string]$En, [string]$Color = "") {
    $t = if ($L -eq "en") { $En } else { $Tr }
    if ($Color) { Write-Host $t -ForegroundColor $Color } else { Write-Host $t }
}
# Tarayıcıdan kurulumda ilerleme çubuğu için yüzde (install.html "##progress N" satırını
# çubuğa çevirir, ayrıntılarda göstermez); komut satırında hiçbir şey yazmaz.
function Progress([int]$Pct) { if ($env:KOVMATE_WEB_CHILD) { Write-Host "##progress $Pct" } }

# Sürüm sırası: 2.0-rc8 < 2.0 < 2.0.1. Paket sürümü kurulu sürüme göre: newer | same | older | unknown
function ConvertTo-KovmateVersion([string]$v) {
    if ($v -match '^\s*(\d+)\.(\d+)(?:\.(\d+))?(?:-rc(\d+))?') {
        $z = 0; if ($Matches[3]) { $z = [int]$Matches[3] }
        $rc = 1000000000; if ($Matches[4]) { $rc = [int]$Matches[4] }
        return , @([int]$Matches[1], [int]$Matches[2], $z, $rc)
    }
    return $null
}
function Compare-KovmateVersion([string]$pkg, [string]$inst) {
    $a = ConvertTo-KovmateVersion $pkg; $b = ConvertTo-KovmateVersion $inst
    if ($null -eq $a -or $null -eq $b) { return "unknown" }
    for ($i = 0; $i -lt 4; $i++) {
        if ($a[$i] -gt $b[$i]) { return "newer" }
        if ($a[$i] -lt $b[$i]) { return "older" }
    }
    return "same"
}

# data\BUILD ("<sürüm> <UTC zaman>"): paketin çıkış zamanı; yoksa ya da başka sürümden kaldıysa $null
function Get-KovmateBuild([string]$dir, [string]$version) {
    $f = Join-Path $dir "BUILD"
    if (-not (Test-Path -LiteralPath $f)) { return $null }
    $p = "$(Get-Content -LiteralPath $f -Raw)".Trim() -split " "
    if ($p.Count -eq 2 -and $p[0] -eq $version) { return $p[1] }
    return $null
}

# Kurulum durumu (sayfa için): kurulu sürüm, eksik/bozuk kurulum, önceki config
function Get-InstallState {
    $verFile = Join-Path $AppData "VERSION"
    if (-not (Test-Path -LiteralPath $verFile)) { $verFile = Join-Path $AppDir "VERSION" }   # 2.1-rc8 ve öncesi
    $inst = if (Test-Path -LiteralPath $verFile) { (Get-Content -LiteralPath $verFile -Raw).Trim() } else { $null }
    $prog = (Test-Path -LiteralPath $Mx) -or (Test-Path -LiteralPath (Join-Path $AppDir "kovmate.py"))
    $cmdOk = Test-Path -LiteralPath (Join-Path $AppDir "kovmate.cmd")
    $broken = ([bool]$inst -and (-not $prog -or -not $cmdOk)) -or ($prog -and -not $inst)
    $cfg = $false
    foreach ($n in "common_config.toml", "config.toml", "ortak.toml") {
        if ((Test-Path -LiteralPath (Join-Path $CfgDir $n)) -or (Test-Path -LiteralPath (Join-Path $AppDir $n))) { $cfg = $true }
    }
    return @{ installed = $inst; installed_build = (Get-KovmateBuild $AppData "$inst"); broken = [bool]$broken; config_found = $cfg }
}

# ---------------------------------------------------------------------------
# Tarayıcıdan kurulum (-Web; Install-Windows.cmd çift tıklanınca). Yalnız 127.0.0.1'de küçük bir
# HTTP sunucusu açılır ve install.html tarayıcıda açılır; dil ve kanal orada seçilir. Kurulum bu
# betiğin kendisi (penceresiz) çalıştırılarak yapılır, çıktısı sayfaya akar. Python gerekmez.
# API, Linux'taki scripts/install_server.py ile aynıdır (X-Token başlığı: adresteki ?t=).
# ---------------------------------------------------------------------------
function Read-HttpRequest($stream) {
    $stream.ReadTimeout = 1500
    $ms = New-Object System.IO.MemoryStream
    $chunk = New-Object byte[] 8192
    $hdrEnd = -1
    while ($hdrEnd -lt 0) {
        $n = $stream.Read($chunk, 0, $chunk.Length)
        if ($n -le 0 -or $ms.Length -gt 65536) { return $null }
        $ms.Write($chunk, 0, $n)
        $hdrEnd = [Text.Encoding]::ASCII.GetString($ms.ToArray()).IndexOf("`r`n`r`n")
    }
    $all = $ms.ToArray()
    $lines = [Text.Encoding]::ASCII.GetString($all, 0, $hdrEnd) -split "`r`n"
    $first = $lines[0] -split " "
    $h = @{}
    for ($i = 1; $i -lt $lines.Count; $i++) {
        $k = $lines[$i].IndexOf(":")
        if ($k -gt 0) { $h[$lines[$i].Substring(0, $k).Trim().ToLower()] = $lines[$i].Substring($k + 1).Trim() }
    }
    $len = 0; if ($h["content-length"]) { $len = [int]$h["content-length"] }
    $body = New-Object System.IO.MemoryStream
    $start = $hdrEnd + 4
    if ($all.Length -gt $start) { $body.Write($all, $start, $all.Length - $start) }
    while ($body.Length -lt $len) {
        $n = $stream.Read($chunk, 0, $chunk.Length); if ($n -le 0) { break }
        $body.Write($chunk, 0, $n)
    }
    return @{ method = $first[0]; target = $first[1]; headers = $h; body = [Text.Encoding]::UTF8.GetString($body.ToArray()) }
}

function Send-Http($stream, [int]$code, $body, [string]$ctype = "application/json; charset=utf-8") {
    if ($body -is [byte[]]) { $data = $body } else { $data = [Text.Encoding]::UTF8.GetBytes([string]$body) }
    $reason = @{ 200 = "OK"; 400 = "Bad Request"; 403 = "Forbidden"; 404 = "Not Found" }[$code]
    $hdr = "HTTP/1.1 $code $reason`r`nContent-Type: $ctype`r`nContent-Length: $($data.Length)`r`n" +
           "Cache-Control: no-store`r`nX-Content-Type-Options: nosniff`r`nConnection: close`r`n`r`n"
    $hb = [Text.Encoding]::ASCII.GetBytes($hdr)
    $stream.Write($hb, 0, $hb.Length); $stream.Write($data, 0, $data.Length); $stream.Flush()
}

function WebLog($st, [string]$msg) {
    if (-not $st.wlog) { return }
    try { Add-Content -LiteralPath $st.wlog -Value ((Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " " + $msg) -Encoding UTF8 } catch { }
}

# 2.1-rc8: kurulum günlükleri de kovmate'in günlük klasörüne (logs\) kopyalanır; kullanıcı o
# klasörü sıkıştırıp gönderince kurulumda ne olduğu da görülür. Program klasörü yoksa (kurulmadı
# ya da tamamen kaldırıldı) kopyalanmaz.
function Save-WebLogs($st, [string]$kind) {
    try {
        if (-not ((Test-Path -LiteralPath $Mx) -or (Test-Path -LiteralPath (Join-Path $AppDir "kovmate.py")))) { return }
        $ld = Join-Path $AppDir "logs"
        New-Item -ItemType Directory -Force -Path $ld | Out-Null
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        if ($kind -eq "install" -and $st.out -and (Test-Path -LiteralPath $st.out)) {
            Copy-Item -LiteralPath $st.out -Destination (Join-Path $ld ("install-$stamp-" + $st.action + ".log")) -Force
        }
        if ($kind -eq "web" -and $st.wlog -and (Test-Path -LiteralPath $st.wlog)) {
            Copy-Item -LiteralPath $st.wlog -Destination (Join-Path $ld "install-web-$stamp.log") -Force
        }
    } catch { WebLog $st "log copy failed: $($_.Exception.Message)" }
}

function Start-WebInstaller {
    $page = Join-Path $DataDir "install.html"
    $ver = if (Test-Path (Join-Path $DataDir "VERSION")) { (Get-Content (Join-Path $DataDir "VERSION") -Raw).Trim() } else { "?" }
    $token = [Guid]::NewGuid().ToString("N")
    $listener = New-Object System.Net.Sockets.TcpListener ([System.Net.IPAddress]::Loopback), 0
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
    $hosts = @("127.0.0.1:$port", "localhost:$port")
    $st = @{ proc = $null; out = $null; last = Get-Date; quit = $false; action = $null; purge = $false; wlog = $null }
    $url = "http://127.0.0.1:$port/?t=$token"
    # 2.1-rc7: sunucu günlüğü (tanı için). rc5'te bir bilgisayarda kurulum %72'de kesildi ve sayfa
    # sunucuya ulaşamadı; nedeni günlük olmadan anlaşılamadı. Alt sürecin bitişi ve çıkış kodu,
    # sunucunun hataları ve 30 sn'de bir durum yazılır: %TEMP%\kovmate-web-*.log
    $st.wlog = Join-Path $env:TEMP ("kovmate-web-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log")
    $st.beat = Get-Date; $st.exitSeen = $false
    WebLog $st "start version=$ver ps=$($PSVersionTable.PSVersion) port=$port pid=$PID"
    Write-Output $url
    Write-Output $st.wlog
    try { Start-Process $url } catch { WebLog $st "browser open failed: $($_.Exception.Message)" }
    try {
    while (-not $st.quit) {
        if ($st.proc -and -not $st.exitSeen -and $st.proc.HasExited) {
            $st.exitSeen = $true
            WebLog $st "child exited pid=$($st.proc.Id) rc=$($st.proc.ExitCode)"
            Save-WebLogs $st "install"
        }
        if (((Get-Date) - $st.beat).TotalSeconds -ge 30) {
            $st.beat = Get-Date
            $cs = if (-not $st.proc) { "none" } elseif ($st.proc.HasExited) { "exited" } else { "running" }
            $ol = if ($st.out -and (Test-Path -LiteralPath $st.out)) { (Get-Item -LiteralPath $st.out).Length } else { 0 }
            WebLog $st "alive child=$cs out=$ol idle=$([int]((Get-Date) - $st.last).TotalSeconds)s"
        }
        if (-not $listener.Pending()) {
            Start-Sleep -Milliseconds 40
            $running = $st.proc -and -not $st.proc.HasExited
            if (-not $running -and ((Get-Date) - $st.last).TotalSeconds -gt 180) { WebLog $st "idle timeout"; break }
            continue
        }
        $client = $listener.AcceptTcpClient()
        try {
            $s = $client.GetStream()
            $req = Read-HttpRequest $s
            if (-not $req) { continue }
            $st.last = Get-Date
            $path = ($req.target -split "\?")[0]
            if ($hosts -notcontains $req.headers["host"]) { Send-Http $s 403 '{"error":"forbidden"}'; continue }
            if ($req.method -eq "GET" -and ($path -eq "/" -or $path -eq "/install.html")) {
                Send-Http $s 200 ([IO.File]::ReadAllBytes($page)) "text/html; charset=utf-8"; continue
            }
            if ($req.headers["x-token"] -ne $token) { Send-Http $s 403 '{"error":"token"}'; continue }
            $running = [bool]($st.proc -and -not $st.proc.HasExited)
            $done = [bool]($st.proc -and $st.proc.HasExited)
            $rc = if ($done) { $st.proc.ExitCode } else { $null }
            switch ("$($req.method) $path") {
                "GET /api/state" {
                    $is = Get-InstallState
                    Send-Http $s 200 (@{ os = "windows"; version = $ver; build = (Get-KovmateBuild $DataDir $ver); installed = $is.installed; installed_build = $is.installed_build; broken = $is.broken;
                                         config_found = $is.config_found; config_dir = $AppDir; lang = $L; needs_password = $false;
                                         running = $running; done = $done; rc = $rc; action = $st.action; purge = $st.purge;
                                         app_dir = $AppDir; web_log = $st.wlog; out_log = $st.out } | ConvertTo-Json -Compress)
                }
                "GET /api/log" {
                    $pos = 0
                    if ($req.target -match "[?&]pos=(\d+)") { $pos = [long]$Matches[1] }
                    $text = ""
                    if ($st.out -and (Test-Path $st.out)) {
                        $fs = [IO.File]::Open($st.out, "Open", "Read", "ReadWrite")
                        try {
                            if ($pos -gt $fs.Length) { $pos = 0 }
                            [void]$fs.Seek($pos, "Begin")
                            $buf = New-Object byte[] ($fs.Length - $pos)
                            $n = $fs.Read($buf, 0, $buf.Length); $pos += $n
                            $text = [Text.Encoding]::UTF8.GetString($buf, 0, $n) -replace [string][char]0xFEFF, ""
                        } finally { $fs.Close() }
                    }
                    Send-Http $s 200 (@{ text = $text; pos = $pos; done = $done; rc = $rc } | ConvertTo-Json -Compress)
                }
                { $_ -in "POST /api/install", "POST /api/uninstall" } {
                    if ($running) { Send-Http $s 400 '{"error":"busy"}'; break }
                    $b = $req.body | ConvertFrom-Json
                    $langArg = $(if ("$($b.lang)".StartsWith("en")) { "en" } else { "tr" })
                    if ($path -eq "/api/uninstall") {
                        $st.action = "uninstall"; $st.purge = ($b.purge -eq $true)
                        $scriptArgs = "-Lang $langArg -Uninstall" + $(if ($st.purge) { " -Purge" } else { "" })
                    } else {
                        $chArg = 0; [void][int]::TryParse("$($b.channel)", [ref]$chArg)
                        if ($chArg -lt 0 -or $chArg -gt 3) { $chArg = 0 }
                        $st.action = "install"; $st.purge = $false
                        $scriptArgs = "-Lang $langArg -Channel $chArg" + $(if ($b.force -eq $true) { " -Force" } else { "" })
                    }
                    $st.out = Join-Path $env:TEMP ("kovmate-install-" + [Guid]::NewGuid().ToString("N") + ".log")
                    $q = ($st.out -replace "'", "''")
                    # alt süreç: çıktı UTF-8 olarak dosyaya; betik bir hatayla durursa nedeni de yazılır
                    $cmd = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; `$OutputEncoding = [Text.Encoding]::UTF8; " +
                           "`$env:KOVMATE_WEB_CHILD = '1'; `$env:PYTHONUNBUFFERED = '1'; " +
                           "try { & '" + ($PSCommandPath -replace "'", "''") + "' $scriptArgs *>&1 | " +
                           "ForEach-Object { Add-Content -LiteralPath '$q' -Value `$_.ToString() -Encoding UTF8 }; `$rc = `$LASTEXITCODE } " +
                           "catch { Add-Content -LiteralPath '$q' -Value ('!! ' + `$_.Exception.Message + ' (' + `$_.InvocationInfo.PositionMessage + ')') -Encoding UTF8; `$rc = 1 }; " +
                           "exit `$rc"
                    $psi = New-Object System.Diagnostics.ProcessStartInfo
                    $psi.FileName = "powershell.exe"
                    $psi.Arguments = "-NoProfile -ExecutionPolicy Bypass -Command `"" + ($cmd -replace '"', '\"') + "`""
                    $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
                    $psi.WorkingDirectory = $PSScriptRoot
                    $st.proc = [System.Diagnostics.Process]::Start($psi); $st.exitSeen = $false
                    WebLog $st "child started pid=$($st.proc.Id) args=$scriptArgs out=$($st.out)"
                    Send-Http $s 200 '{"ok":true}'
                }
                "POST /api/open" {
                    # 2.1-rc12: Başlat kısayolu yoksa (oluşturulamadıysa) uygulama doğrudan pythonw ile açılır;
                    # eskiden "not installed" hatası veriyordu (rc11).
                    $lnk = Join-Path (Join-Path ([Environment]::GetFolderPath("Programs")) "kovmate") "kovmate.lnk"
                    $pyw = $null
                    $pp = Join-Path $SetDir "python-path.txt"
                    if (Test-Path -LiteralPath $pp) {
                        $py = (Get-Content -LiteralPath $pp -Raw).Trim()
                        if ($py) { $pyw = Join-Path (Split-Path $py) "pythonw.exe"; if (-not (Test-Path -LiteralPath $pyw)) { $pyw = $py } }
                    }
                    if (Test-Path -LiteralPath $lnk) { Start-Process -FilePath $lnk; Send-Http $s 200 '{"ok":true}' }
                    elseif ($pyw -and (Test-Path -LiteralPath $pyw) -and (Test-Path -LiteralPath $Mx)) {
                        WebLog $st "open: no shortcut, starting $pyw directly"
                        Start-Process -FilePath $pyw -WorkingDirectory $env:USERPROFILE -WindowStyle Hidden `
                            -ArgumentList ('"' + $Mx + '" --config "' + $CfgDir + '" setup')
                        Send-Http $s 200 '{"ok":true}'
                    }
                    else { WebLog $st "open: kovmate not found ($lnk, $pp)"; Send-Http $s 400 '{"error":"kovmate is not installed (Start menu shortcut and Python path not found)"}' }
                }
                "POST /api/quit" { $st.quit = $true; WebLog $st "quit requested"; Send-Http $s 200 '{"ok":true}' }
                default { Send-Http $s 404 '{"error":"not found"}' }
            }
        } catch { WebLog $st "request error: $($_.Exception.Message)" } finally { $client.Close() }
    }
    } catch {
        WebLog $st "server error: $($_.Exception.Message) ($($_.InvocationInfo.PositionMessage))"
        throw
    } finally {
        WebLog $st "server stopped"
        Save-WebLogs $st "web"
        $listener.Stop()
    }
}
if ($Web -or $Gui) { Start-WebInstaller; exit 0 }

# Python'u çalıştırır; stderr satırları da yazılır ama hata sayılmaz. (Windows PowerShell 5.1'de
# çıktı yönlendirilmişken stderr'e yazılan her satır, $ErrorActionPreference = "Stop" ile betiği
# durdurur; pencereli kurulum çıktıyı yönlendirdiği için böyle durabiliyordu.) $LASTEXITCODE korunur.
function Invoke-Py {
    $eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
        & $pyExe @args 2>&1 | ForEach-Object {
            if ($_ -is [System.Management.Automation.ErrorRecord]) { Write-Host $_.Exception.Message } else { Write-Host $_ }
        }
    } finally { $ErrorActionPreference = $eap }
}

# ---------------------------------------------------------------------------
# Python: kurulum internete çıkmaz (kullanıcı: "kurulumda hic internete cikis yapmasin")
# Bilgisayarda uyumlu Python varsa o kullanılır (kullanıcı: "uyumlu bir python var ise ekstra python kurmaya gerek olmamali");
# hidapi iki pakette de data\winlib'de gelir. Yoksa kurulum paketindeki runtime\python-win-amd64.zip (Python + hidapi + cryptography;
# tools/make_runtime.py) %LOCALAPPDATA%\kovmate\python'a açılır. Sistemdeki Python'lara hiçbir şey kurulmaz.
# ---------------------------------------------------------------------------
$PrivPy = Join-Path $AppDir "python"
$Runtime = Join-Path (Split-Path $PSScriptRoot) "runtime\python-win-amd64.zip"
$WinLib = Join-Path $DataDir "winlib"
# Uçan pano şifrelemesi açıksa Python'da cryptography de olmalı (yalnız paketteki Python'la gelir)
$NeedMods = "hid"
$sj = Join-Path $SetDir "settings.json"
if ((Test-Path -LiteralPath $sj) -and (Get-Content -LiteralPath $sj -Raw) -match '"clipboard_key"\s*:\s*"[^"]') { $NeedMods = "hid, cryptography.fernet" }

function Test-PythonExe($exe) {
    # 3.11+ ise sys.executable yolunu döndür, değilse $null
    try {
        $out = & $exe -c "import sys; print(sys.executable if sys.version_info >= (3,11) else '')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { return ([string]$out).Trim() }
    } catch { }
    return $null
}

function Find-Python {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        try {
            $out = & py -3 -c "import sys; print(sys.executable if sys.version_info >= (3,11) else '')" 2>$null
            # Microsoft Store'un Python'u AppData'ya yazılanları kendi klasörüne yönlendirir; kovmate dosyalarını bulamaz
            if ($LASTEXITCODE -eq 0 -and $out -and "$out" -notlike "*\WindowsApps\*") { return ([string]$out).Trim() }
        } catch { }
    }
    foreach ($c in @(Get-Command python, python3 -All -ErrorAction SilentlyContinue)) {
        # Microsoft Store'un sahte python.exe kısayolunu atla (WindowsApps)
        if ($c.Source -like "*\WindowsApps\*") { continue }
        $p = Test-PythonExe $c.Source
        if ($p) { return $p }
    }
    $dirs = @(Get-ChildItem -Directory -ErrorAction SilentlyContinue `
                "$env:LOCALAPPDATA\Programs\Python\Python3*", "$env:ProgramFiles\Python3*") |
            Sort-Object Name -Descending
    foreach ($d in $dirs) {
        $exe = Join-Path $d.FullName "python.exe"
        if (Test-Path $exe) {
            $p = Test-PythonExe $exe
            if ($p) { return $p }
        }
    }
    return $null
}

function Test-PyReady($exe) {
    # Python 3.11+ ve hidapi (kendisinde ya da data\winlib'de) yükleniyorsa yolu, değilse $null
    if (-not $exe -or -not (Test-Path -LiteralPath $exe)) { return $null }
    $p = Test-PythonExe $exe
    if (-not $p) { return $null }
    try { & $p -c "import sys; sys.path.append(sys.argv[1]); import $NeedMods" $WinLib 2>$null | Out-Null; if ($LASTEXITCODE -eq 0) { return $p } } catch { }
    return $null
}

function Test-RuntimeNewer {
    # Paketteki Python, kovmate'in kendi klasöründekinden farklı sürümdeyse yenilenir (RUNTIME: sürümlerin listesi)
    $have = Join-Path $PrivPy "RUNTIME"
    if (-not (Test-Path -LiteralPath $Runtime) -or -not (Test-Path -LiteralPath $have)) { return $false }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $z = [System.IO.Compression.ZipFile]::OpenRead($Runtime)
    try {
        $e = $z.GetEntry("RUNTIME")
        if (-not $e) { return $false }
        $r = New-Object System.IO.StreamReader($e.Open())
        return ($r.ReadToEnd().Trim() -ne (Get-Content -LiteralPath $have -Raw).Trim())
    } finally { $z.Dispose() }
}

function Expand-Runtime {
    # Önce yan klasöre açılır ve denenir: yarım kalan açma çalışır sanılmasın, yenisi çalışmıyorsa eskisi silinmesin
    $new = "$PrivPy.new"
    if (Test-Path -LiteralPath $new) { Remove-Item -LiteralPath $new -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($Runtime, $new)
    if (-not (Test-PyReady (Join-Path $new "python.exe"))) { Remove-Item -LiteralPath $new -Recurse -Force; return $null }
    Remove-PrivPython
    Rename-Item -LiteralPath $new -NewName "python"
    return (Test-PyReady (Join-Path $PrivPy "python.exe"))
}

function Remove-PrivPython {
    # Açık kalan servis ya da uygulama klasörü kilitler ("Access to the path 'libcrypto-3.dll' is denied"): yalnız buradan çalışanlar kapatılır
    $busy = @(Get-Process -Name "python*" -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path.StartsWith($PrivPy + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase) })
    foreach ($b in $busy) { try { $b.Kill(); [void]$b.WaitForExit(5000) } catch { } }
    if (Test-Path -LiteralPath $PrivPy) { Remove-Item -LiteralPath $PrivPy -Recurse -Force }
}

# Kaldırma: kurulu programın kendi kaldırma komutu (yoksa paketteki) kullanılır
if ($Uninstall) {
    Progress 3
    Say "==> kovmate kaldırılıyor" "==> Uninstalling kovmate"
    $pyExe = $null
    foreach ($pp in (Join-Path $SetDir "python-path.txt"), (Join-Path $AppDir "python-path.txt")) {
        if (-not $pyExe -and (Test-Path -LiteralPath $pp)) { $pyExe = Test-PythonExe ((Get-Content -LiteralPath $pp -Raw).Trim()) }
    }
    if (-not $pyExe) { $pyExe = Test-PythonExe (Join-Path $PrivPy "python.exe") }
    if (-not $pyExe) { $pyExe = Find-Python }
    if (-not $pyExe) {
        Say "!! Python 3.11+ bulunamadı; kaldırma yapılamadı." "!! Python 3.11+ was not found; could not uninstall." Red
        exit 1
    }
    $mx = $Mx
    if (-not (Test-Path -LiteralPath $mx)) { $mx = Join-Path $AppDir "kovmate.py" }   # 2.1-rc8 ve öncesi
    if (-not (Test-Path -LiteralPath $mx)) { $mx = Join-Path $PSScriptRoot "kovmate.py" }
    $env:KOVMATE_LANG = $L
    $uArgs = @($mx, "--config", $AppDir, "uninstall", "-y")
    if ($Purge) { $uArgs += "--purge" }
    Invoke-Py @uArgs
    exit $LASTEXITCODE
}

$Version = if (Test-Path (Join-Path $DataDir "VERSION")) { (Get-Content (Join-Path $DataDir "VERSION") -Raw).Trim() } else { "?" }
$Installed = (Get-InstallState).installed
$Cmp = if ($Installed) { Compare-KovmateVersion $Version $Installed } else { "unknown" }
if ($Cmp -eq "older" -and -not $Force) {
    Say "!! Kurulu sürüm (v$Installed) bu paketten (v$Version) daha yeni; kurulum yapılmadı." "!! The installed version (v$Installed) is newer than this package (v$Version); nothing was installed." Red
    Say "   Yine de eski sürüme geçmek için -Force ekleyin (yapılandırma önce yedeklenir)." "   To install the older version anyway, add -Force (the config is backed up first)."
    exit 3
}
Progress 3
Say "==> kovmate v$Version kuruluyor" "==> Installing kovmate v$Version"
switch ($Cmp) {
    "newer" { Say "    güncelleme: v$Installed → v$Version" "    update: v$Installed → v$Version" }
    "same" { Say "    onarım: aynı sürüm yeniden kuruluyor" "    repair: reinstalling the same version" }
    "older" { Say "    eski sürüme geçiş: v$Installed → v$Version" "    downgrade: v$Installed → v$Version" }
}
Progress 5
Write-Host "==> Python"
# Sıra: kurulu kovmate'in çalışan Python'u; bilgisayardaki uyumlu Python; kurulum paketindeki. Kovmate'in kendi klasöründeki Python
# kurulum paketindekinden eskiyse bırakılır (yerine geçen yoksa kalır)
$pyExe = Test-PyReady (Join-Path $PrivPy "python.exe")
foreach ($pp in (Join-Path $SetDir "python-path.txt"), (Join-Path $AppDir "python-path.txt")) {
    if (-not $pyExe -and (Test-Path -LiteralPath $pp)) { $pyExe = Test-PyReady ((Get-Content -LiteralPath $pp -Raw).Trim()) }
}
$old = $pyExe
if ($pyExe -and $pyExe.StartsWith($PrivPy + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase) -and (Test-RuntimeNewer)) { $pyExe = $null }
if (-not $pyExe) { $sysPy = Find-Python; $pyExe = Test-PyReady $sysPy }
if (-not $pyExe -and (Test-Path -LiteralPath $Runtime)) {
    Say "    paketteki Python kuruluyor (internet gerekmez)..." "    installing the Python in the package (no internet needed)..."
    Progress 8
    try { $pyExe = Expand-Runtime } catch { Write-Host "    $($_.Exception.Message)" }
    if (-not $pyExe) { $pyExe = Test-PyReady $old }
}
if (-not $pyExe) {
    if (Test-Path -LiteralPath $Runtime) {
        Say "!! Python çalıştırılamadı. Güvenlik yazılımı şu dosyayı engelliyor olabilir: $PrivPy\python.exe" "!! Python could not be started. Security software may be blocking this file: $PrivPy\python.exe" Red
    } else {
        if ($sysPy) { Say "!! Bu bilgisayardaki Python kovmate ile uyumlu değil: $sysPy" "!! The Python on this computer is not compatible with kovmate: $sysPy" Red }
        else { Say "!! Bu bilgisayarda Python 3.11 ya da üstü bulunamadı ve bu pakette Python yok." "!! Python 3.11 or later was not found on this computer, and this package does not contain Python." Red }
        $vers = @(Get-ChildItem -LiteralPath $WinLib -Filter "hid.cp3*.pyd" -ErrorAction SilentlyContinue | ForEach-Object { if ($_.Name -match "cp3(\d+)-") { [int]$Matches[1] } } | Sort-Object)
        $span = if ($vers) { "3.$($vers[0]) - 3.$($vers[-1])" } else { "3.11+" }
        Say "   Adı kovmate-setup ile başlayan paketi kullanın (Python içindedir) ya da 64 bit Python ($span) kurup yeniden deneyin." "   Use the package whose name starts with kovmate-setup (it contains Python), or install 64-bit Python ($span) and try again."
    }
    exit 1
}
Progress 30
$pywExe = Join-Path (Split-Path $pyExe) "pythonw.exe"
Say "    kullanılan: $pyExe" "    using: $pyExe"

# Sürüm değişiyorsa config önce yedeklenir (config_backup\before_v<sürüm>_<tarih>\). 2.1-rc9'dan beri
# config dosyaları config\, settings.json settings\ altında; eski düzende kökte.
$tomls = @(Get-ChildItem -LiteralPath $CfgDir -Filter "*.toml" -File -ErrorAction SilentlyContinue) +
         @(Get-ChildItem -LiteralPath $AppDir -Filter "*.toml" -File -ErrorAction SilentlyContinue)
if ($Installed -and $Cmp -ne "same" -and $tomls.Count -gt 0) {
    $bk = Join-Path $AppDir ("config_backup\before_v" + $Version + "_" + (Get-Date -Format "yyyyMMdd-HHmmss"))
    New-Item -ItemType Directory -Force -Path $bk | Out-Null
    foreach ($t in $tomls) { Copy-Item -LiteralPath $t.FullName -Destination $bk }
    foreach ($sj in (Join-Path $SetDir "settings.json"), (Join-Path $AppDir "settings.json")) {
        if (Test-Path -LiteralPath $sj) { Copy-Item -LiteralPath $sj -Destination $bk; break }
    }
    Say "    yapılandırma yedeklendi: $bk" "    config backed up: $bk"
}

Progress 52
# Çalışan servis önce durdurulur (tuşları serbest bırakır): dosyalar taşınırken eski yerlere yazmasın.
# 2.1-rc8 ve öncesi kuruluysa onun kendi komutu kullanılır (servis dosyalarını o bilir).
$oldMx = Join-Path $AppDir "kovmate.py"
if ($Installed -and (Test-Path -LiteralPath $oldMx)) { Invoke-Py $oldMx --config $AppDir stop }
elseif ($Installed -and (Test-Path -LiteralPath $Mx)) { Invoke-Py $Mx --config $CfgDir stop }

# bilgisayardaki Python'a geçildiyse kovmate'in eski Python'u gereksiz
if ($old -and $pyExe -ne $old -and (Test-Path -LiteralPath $PrivPy) -and -not $pyExe.StartsWith($PrivPy + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    try { Remove-PrivPython } catch { Write-Host "    $($_.Exception.Message)" }
}

Progress 55
Say "==> Dosyalar: $AppDir" "==> Files: $AppDir"
New-Item -ItemType Directory -Force -Path $AppScripts, $AppData, $SetDir | Out-Null
Copy-Item -Force kovmate.py, kovmate_monitor.py, kovmate_setup.py, kovmate_history.py, kovmate_i18n.py, kovmate_update.py, kovmate_clipboard.py, kovmate_shared.py, kovmate_profile.py, kovmate_brief.py $AppScripts
Copy-Item -Force (Join-Path $DataDir "lang.tr_en.json"), (Join-Path $DataDir "setup_ui.html"), (Join-Path $DataDir "ui_layout.js"), (Join-Path $DataDir "VERSION") $AppData
# paketin çıkış zamanı (2.2); pakette yoksa eskisi de kalmasın
if (Test-Path (Join-Path $DataDir "BUILD")) { Copy-Item -Force (Join-Path $DataDir "BUILD") $AppData }
else { Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $AppData "BUILD") }
# hidapi: açık uygulama yüklediği dosyayı kilitler, değişmeyen dosya yeniden yazılmaz
if (Test-Path -LiteralPath $WinLib) {
    New-Item -ItemType Directory -Force -Path (Join-Path $AppData "winlib") | Out-Null
    foreach ($f in Get-ChildItem -LiteralPath $WinLib -File) {
        $to = Join-Path $AppData "winlib\$($f.Name)"
        if (-not (Test-Path -LiteralPath $to) -or (Get-FileHash -LiteralPath $to).Hash -ne (Get-FileHash -LiteralPath $f.FullName).Hash) { Copy-Item -Force -LiteralPath $f.FullName -Destination $to }
    }
}
# 2.1-rc25: logo ve simgeler (Başlat menüsü kısayolunun simgesi data\icons\kovmate-icon.ico)
$AppIcons = Join-Path $AppData "icons"
if (Test-Path (Join-Path $DataDir "icons")) {
    New-Item -ItemType Directory -Force -Path $AppIcons | Out-Null
    Copy-Item -Force (Join-Path $DataDir "icons\*") $AppIcons
}
$IconFile = Join-Path $AppIcons "kovmate-icon.ico"
# 2.1-rc8 ve öncesinde program dosyaları kökteydi (v2.0-rc4 ve öncesi lang_en.json)
foreach ($old in "kovmate.py", "kovmate_monitor.py", "kovmate_setup.py", "kovmate_history.py", "kovmate_i18n.py",
                 "lang.tr_en.json", "lang_en.json", "setup_ui.html", "VERSION", "python-path.txt", "log.old.txt") {
    Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $AppDir $old)
}
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $AppDir "__pycache__")
# 2.1-rc5: pakette hazır config yok (config yoksa uygulama kurulum sihirbazını açar)
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $AppDir "templates")
# Servis ve komut aynı Python'u kullansın
[System.IO.File]::WriteAllText((Join-Path $SetDir "python-path.txt"), $pyExe)
# v1.2 ve öncesinden kalan ayrı betikler artık 'kovmate <komut>' içinde
foreach ($old in "check_config.py", "restart-windows.ps1", "uninstall-windows.ps1") {
    Remove-Item (Join-Path $AppDir $old) -Force -ErrorAction SilentlyContinue
}

# Komut (PowerShell ve komut isteminde):  kovmate <komut>
Progress 62
Say "==> Komut: kovmate" "==> Command: kovmate"
# .cmd dosyası ASCII yazılır; kullanıcı adında Türkçe karakter olabileceği için Python
# yolunu ortam değişkeniyle (%LOCALAPPDATA% vb.) ifade et, cmd çalışırken doğru açar.
$pyCmd = $pyExe
foreach ($v in "LOCALAPPDATA", "APPDATA", "USERPROFILE", "ProgramFiles") {
    $val = [Environment]::GetEnvironmentVariable($v)
    if ($val -and $pyExe.StartsWith($val, [StringComparison]::OrdinalIgnoreCase)) {
        $pyCmd = "%$v%" + $pyExe.Substring($val.Length); break
    }
}
$ascii = New-Object System.Text.ASCIIEncoding
[System.IO.File]::WriteAllText((Join-Path $AppDir "kovmate.cmd"),
    "@`"$pyCmd`" `"%~dp0scripts\kovmate.py`" --config `"%~dp0config`" %*`r`n", $ascii)
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
$inPath = $userPath -and ($userPath.Split(";") | Where-Object { $_.TrimEnd("\") -eq $AppDir.TrimEnd("\") })
if (-not $inPath) {
    $newPath = if ($userPath) { "$($userPath.TrimEnd(';'));$AppDir" } else { $AppDir }
    [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    Say "    $AppDir kullanıcı PATH'ine eklendi (yeni açılan pencerelerde geçerli)" "    $AppDir added to the user PATH (applies to newly opened windows)"
}
if (-not (($env:Path.Split(";")) -contains $AppDir)) { $env:Path = "$env:Path;$AppDir" }

Progress 68
# Ayarlar -> Uygulamalar listesine kayıt (yönetici izni gerekmez)
$UninstKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\kovmate"
New-Item -Path $UninstKey -Force | Out-Null
$verText = $Version
$props = @{
    DisplayName     = "kovmate"
    DisplayVersion  = $verText
    Publisher       = "kovmate"
    InstallLocation = $AppDir
    UninstallString = "`"$pyExe`" `"$Mx`" --config `"$CfgDir`" --pause uninstall"
}
foreach ($k in $props.Keys) { Set-ItemProperty -Path $UninstKey -Name $k -Value $props[$k] }
Set-ItemProperty -Path $UninstKey -Name NoModify -Value 1 -Type DWord
Set-ItemProperty -Path $UninstKey -Name NoRepair -Value 1 -Type DWord
Say "    Ayarlar -> Uygulamalar listesine 'kovmate' olarak eklendi" "    added to Settings -> Apps as 'kovmate'"

# Başlat menüsünde tek kısayol: "kovmate". Eski kısayollar silinir.
# 2.1-rc39: kısayollar artık Başlat menüsünde "kovmate" klasöründe; üst düzeydeki eski "kovmate.lnk" de silinir
foreach ($old in "kovmate.lnk") {
    $op = Join-Path ([Environment]::GetFolderPath("Programs")) $old
    if (Test-Path -LiteralPath $op) { Remove-Item -LiteralPath $op -Force }
}

Progress 72
# Başlat menüsü: "kovmate" (tarayıcıda uygulama: servis, komutlar, ayarlar).
# pythonw ile açılır: konsol / PowerShell penceresi görünmez.
# 2.1-rc6: kısayol ayrı bir kısa süreçte oluşturulur (en çok 20 sn). Tarayıcıdan kurulumda (rc5)
# bir bilgisayarda kurulum bu adımda sessizce kesildi; adım takılır ya da süreç kapatılırsa kurulum
# uyarıyla devam eder, kısayol sonra kovmate'i yeniden kurarak (Onar) oluşturulur.
# 2.1-rc39 (kullanıcı: "Baslat menusunde KoVMate sub folder olusturup icerisinde kovmate ve uninstall kovmate artifcatleri
# olsun"): Başlat menüsünde "kovmate" klasörü; içinde "kovmate" (uygulama) ve "Uninstall kovmate" (kaldırma penceresi)
$slnkDir = Join-Path ([Environment]::GetFolderPath("Programs")) "kovmate"
if (-not (Test-Path -LiteralPath $slnkDir)) { New-Item -ItemType Directory -Path $slnkDir -Force | Out-Null }
$slnk = Join-Path $slnkDir "kovmate.lnk"
$ulnk = Join-Path $slnkDir "Uninstall kovmate.lnk"
$shortcuts = @(@($slnk, "setup", "kovmate"), @($ulnk, "setup --uninstall", "Uninstall kovmate"))
# 2.1-rc12: adım ve yol her zaman yazılır (bir iş bilgisayarında rc11 günlüğünde bu adımdan hiç satır yoktu)
Say "==> Başlat menüsü kısayolu: $slnk" "==> Start menu shortcut: $slnk"
$lnkPs = ""
foreach ($sc in $shortcuts) {
    $lnkPs += "`$s = (New-Object -ComObject WScript.Shell).CreateShortcut('" + ($sc[0] -replace "'", "''") + "'); " +
         "`$s.TargetPath = '" + ($pywExe -replace "'", "''") + "'; " +
         "`$s.Arguments = '`"" + ($Mx -replace "'", "''") + "`" --config `"" + ($CfgDir -replace "'", "''") + "`" " + $sc[1] + "'; " +
         "`$s.WorkingDirectory = '" + ($env:USERPROFILE -replace "'", "''") + "'; `$s.Description = '" + $sc[2] + "'; " +
         $(if (Test-Path -LiteralPath $IconFile) { "`$s.IconLocation = '" + ($IconFile -replace "'", "''") + ",0'; " } else { "" }) + "`$s.Save()`r`n"
}
$lnkOk = $false
$lnkId = [Guid]::NewGuid().ToString("N")
$lnkFile = Join-Path $env:TEMP ("kovmate-shortcut-" + $lnkId + ".ps1")
$lnkErr = Join-Path $env:TEMP ("kovmate-shortcut-" + $lnkId + ".err.txt")
try {
    [IO.File]::WriteAllText($lnkFile, $lnkPs + "`r`n", (New-Object System.Text.UTF8Encoding $true))
    $lp = Start-Process -FilePath "powershell.exe" -WindowStyle Hidden -PassThru -RedirectStandardError $lnkErr `
        -ArgumentList "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$lnkFile`""
    if ($lp.WaitForExit(20000)) { $lnkOk = Test-Path -LiteralPath $slnk }
    else { try { $lp.Kill() } catch { }; Say "    kısayol adımı 20 sn'de bitmedi" "    the shortcut step did not finish in 20 s" }
} catch { Say "    kısayol: $($_.Exception.Message)" "    shortcut: $($_.Exception.Message)" }
if (-not $lnkOk -and (Test-Path -LiteralPath $lnkErr)) {
    # 2.1-rc12: nedeni günlüğe yaz (ör. şirket bilgisayarında PowerShell'in COM nesnelerini kısıtlaması)
    $et = (Get-Content -LiteralPath $lnkErr -Raw -ErrorAction SilentlyContinue)
    if ($et) { foreach ($ln in ($et.Trim() -split "`r?`n" | Select-Object -First 6)) { Write-Host "    $ln" } }
}
Remove-Item -LiteralPath $lnkFile, $lnkErr -Force -ErrorAction SilentlyContinue
if (-not $lnkOk) {
    # 2.1-rc12: ikinci yol: aynı kısayolu Windows Script Host (cscript, VBScript) ile oluştur
    $vbsFile = Join-Path $env:TEMP ("kovmate-shortcut-" + $lnkId + ".vbs")
    $q = { param($t) '"' + ($t -replace '"', '""') + '"' }
    $vbs = ""
    foreach ($sc in $shortcuts) {
        $vbs += "Set s = CreateObject(""WScript.Shell"").CreateShortcut(" + (& $q $sc[0]) + ")`r`n" +
           "s.TargetPath = " + (& $q $pywExe) + "`r`n" +
           "s.Arguments = " + (& $q ('"' + $Mx + '" --config "' + $CfgDir + '" ' + $sc[1])) + "`r`n" +
           "s.WorkingDirectory = " + (& $q $env:USERPROFILE) + "`r`n" +
           $(if (Test-Path -LiteralPath $IconFile) { "s.IconLocation = " + (& $q ($IconFile + ",0")) + "`r`n" } else { "" }) +
           "s.Description = " + (& $q $sc[2]) + "`r`ns.Save`r`n"
    }
    try {
        [IO.File]::WriteAllText($vbsFile, $vbs, (New-Object System.Text.UnicodeEncoding $false, $true))
        $vp = Start-Process -FilePath "cscript.exe" -WindowStyle Hidden -PassThru -ArgumentList "//nologo //B `"$vbsFile`""
        if ($vp.WaitForExit(20000)) { $lnkOk = Test-Path -LiteralPath $slnk }
        else { try { $vp.Kill() } catch { } }
        if ($lnkOk) { Say "    kısayol ikinci yolla (cscript) oluşturuldu" "    shortcut created the second way (cscript)" }
    } catch { Say "    kısayol (cscript): $($_.Exception.Message)" "    shortcut (cscript): $($_.Exception.Message)" }
    Remove-Item -LiteralPath $vbsFile -Force -ErrorAction SilentlyContinue
}
if ($lnkOk) {
    Say "    Başlat menüsüne 'kovmate' klasörü eklendi: kovmate, Uninstall kovmate (pencere açmadan tarayıcıda açılır)" "    'kovmate' folder added to the Start menu: kovmate, Uninstall kovmate (opens in the browser without a console window)"
} else {
    Say "!! Başlat menüsü kısayolu oluşturulamadı (güvenlik yazılımı engellemiş olabilir). Uygulamayı komutla açın: kovmate setup" "!! Could not create the Start menu shortcut (security software may have blocked it). Open the app with: kovmate setup" Yellow
}
# Config: v1.x düzeni (config.toml, ortak.toml) dönüştürülür; config varsa
# bu bilgisayarınki (kanala göre) settings.json'a yazılır ve donanımı denetlenir; yoksa uygulama
# kurulum sihirbazını açar (2.1-rc5).
Progress 76
$hasCfg = (Test-Path (Join-Path $AppDir "config.toml")) -or (Test-Path (Join-Path $AppDir "common_config.toml")) -or
          (Test-Path (Join-Path $CfgDir "common_config.toml")) -or
          (@(Get-ChildItem -Path $AppDir -Filter "config_*.toml" -ErrorAction SilentlyContinue).Count -gt 0) -or
          (@(Get-ChildItem -Path $CfgDir -Filter "config_*.toml" -ErrorAction SilentlyContinue).Count -gt 0)
if (-not $hasCfg -and $Channel -eq 0) {
    # Cihazlar bu bilgisayara bağlıysa kanalı onlardan oku
    $eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    $env:PYTHONIOENCODING = "utf-8"
    try {
        $out = & $pyExe $Mx --config "$AppDir\__none__.toml" list 2>$null | Out-String
        if ($out -match "(cihazlara|from the devices)[^:]*: (\d)") { $Channel = [int]$Matches[2] }
    } catch { }
    $ErrorActionPreference = $eap
    if ($Channel -ne 0) { Say "    kanal cihazlardan algılandı: $Channel" "    channel detected from the devices: $Channel" }
}
# --config kovmate klasörü: eski tek klasör düzeni config\ ve settings\ altına taşınır (2.1-rc9)
$initArgs = @($Mx, "--config", $AppDir, "init-config")
if ($Channel -ne 0) { $initArgs += @("--channel", "$Channel") }
if ($Lang) { $initArgs += @("--lang", $L) }
$env:KOVMATE_LANG = $L
Invoke-Py @initArgs
Remove-Item Env:\KOVMATE_LANG -ErrorAction SilentlyContinue

Progress 84
Write-Host ""
Invoke-Py $Mx --config $CfgDir list
Progress 90

# Eski sürüm çalışıyorsa durdur (tuşları serbest bırakır), sonra açılışta başlatmayı açıp başlat.
# Bu bilgisayar için config yoksa enable hata vermez, servisi sihirbaza bırakır (2.1-rc12).
Write-Host ""
if ($env:KOVMATE_UPDATE) {
    # güncelleme servisi önceki durumuna döndürür (kapatılmış servis ya da açılış ayarı değişmez)
    if ($env:KOVMATE_UPDATE_SERVICE -in "enable", "start") { Invoke-Py $Mx --config $CfgDir $env:KOVMATE_UPDATE_SERVICE }
} else {
    Invoke-Py $Mx --config $CfgDir stop
    Invoke-Py $Mx --config $CfgDir enable
}
Write-Host ""
Progress 100
Say "Başlat menüsü → kovmate: servis, komutlar ve ayarlar tek uygulamada." "Start menu → kovmate: service, commands and settings in one app." Green
Say "Komut satırı da kullanılabilir (yeni açılan pencerede): kovmate --help" "The command line also works (in a newly opened window): kovmate --help"
Say "Kaldırmak için Ayarlar -> Uygulamalar -> kovmate de kullanılabilir." "To uninstall you can also use Settings -> Apps -> kovmate."
exit 0
