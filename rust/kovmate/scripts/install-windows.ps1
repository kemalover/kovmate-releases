# kovmate Windows kurulumu (tek program; ek paket gerekmez, internete çıkmaz)
# Çalıştırma:  PowerShell'de bu klasörde ->
#   powershell -ExecutionPolicy Bypass -File .\install-windows.ps1 [-Channel 1|3] [-Lang tr|en]
# Fareyle: paketin en üstündeki Install-Windows.cmd'ye çift tıklayın (tarayıcıda kurulum, -Web).
# -Channel yalnızca ilk kurulumda (config yokken) kullanılır; verilmezse klavye/fare bu bilgisayara
# bağlıysa kanal cihazlardan algılanır.
# -Lang: mesajların ve config açıklamalarının dili; verilmezse kurulu olanın dili, o da yoksa Türkçe.
# Kuruluysa aynı komut günceller (paket daha yeni) ya da onarır (aynı sürüm); config korunur, sürüm
# değişiyorsa ya da Python sürümünün üstüne kuruluyorsa önce config_backup\before_v<sürüm>_<tarih>\
# altına kopyalanır. Paket kurulu sürümden eskiyse durur (çıkış kodu 3): -Force ile eski sürüme geçilir.
# Uygulamadan/servisten güncelleme (kv-update): KOVMATE_UPDATE=1; servis
# KOVMATE_UPDATE_SERVICE'e göre önceki durumuna döndürülür: enable | start | none.
# Kaldırma: -Uninstall [-Purge]  (-Purge: config ve config geçmişi de silinir)
param([int]$Channel = 0, [string]$Lang = "", [switch]$Web, [switch]$Gui,
      [switch]$Uninstall, [switch]$Purge, [switch]$Force)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
# Paket düzeni: program bin/, kurulum betikleri scripts/, veri dosyaları data/ altında
$DataDir = (Resolve-Path (Join-Path $PSScriptRoot "..\data")).Path
$BinDir = (Resolve-Path (Join-Path $PSScriptRoot "..\bin")).Path
$PkgExe = Join-Path $BinDir "kovmate.exe"
# Programın çıktısı UTF-8 (pencereli kurulumda ve yönlendirilmiş çıktıda Türkçe harfler bozulmasın)
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }

$AppDir = Join-Path $env:LOCALAPPDATA "kovmate"
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
# Program kökte (kovmate.exe, kovmatew.exe: penceresiz), veri data\, config dosyaları config\,
# settings.json settings\, günlükler logs\, geçmiş config_backup\
$AppData = Join-Path $AppDir "data"
$CfgDir = Join-Path $AppDir "config"
$SetDir = Join-Path $AppDir "settings"
$Exe = Join-Path $AppDir "kovmate.exe"
$ExeW = Join-Path $AppDir "kovmatew.exe"
$PyMx = Join-Path $AppDir "scripts\kovmate.py"      # Python sürümü kuruluysa

$L = $Lang
if (-not $L) { $L = $env:KOVMATE_LANG }
$SettingsFile = Join-Path $AppDir "settings\settings.json"
if (-not $L -and (Test-Path $SettingsFile) -and (Select-String -Path $SettingsFile -SimpleMatch '"app_moved": true' -Quiet)) {
    $L = if (Select-String -Path $SettingsFile -SimpleMatch '"language": "en"' -Quiet) { "en" } else { "tr" }
}
if (-not $L) {      # dil henüz yapılandırma dosyasında (26.12'nin ilk paketleri ve öncesi)
    $f = Join-Path $CfgDir "common_config.toml"
    if ((Test-Path $f) -and (Select-String -Path $f -Pattern '^\s*language\s*=\s*"en' -Quiet)) { $L = "en" }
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
    $inst = if (Test-Path -LiteralPath $verFile) { (Get-Content -LiteralPath $verFile -Raw).Trim() } else { $null }
    $py = Test-Path -LiteralPath $PyMx
    $prog = $py -or ((Test-Path -LiteralPath $Exe) -and (Test-Path -LiteralPath $ExeW))
    $broken = [bool]$inst -ne $prog
    $cfg = $false
    foreach ($n in "common_config.toml", "config.toml", "ortak.toml") {
        if ((Test-Path -LiteralPath (Join-Path $CfgDir $n)) -or (Test-Path -LiteralPath (Join-Path $AppDir $n))) { $cfg = $true }
    }
    return @{ installed = $inst; installed_build = (Get-KovmateBuild $AppData "$inst"); broken = [bool]$broken; config_found = $cfg }
}

# ---------------------------------------------------------------------------
# Tarayıcıdan kurulum (-Web; Install-Windows.cmd çift tıklanınca). Yalnız 127.0.0.1'de küçük bir
# HTTP sunucusu açılır ve install.html tarayıcıda açılır; dil ve kanal orada seçilir. Kurulum bu
# betiğin kendisi (penceresiz) çalıştırılarak yapılır, çıktısı sayfaya akar.
# API, Linux'taki kovmate install-server ile aynıdır (X-Token başlığı: adresteki ?t=).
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

# Kurulum günlükleri de kovmate'in günlük klasörüne (logs\) kopyalanır; kullanıcı o
# klasörü sıkıştırıp gönderince kurulumda ne olduğu da görülür. Program klasörü yoksa (kurulmadı
# ya da tamamen kaldırıldı) kopyalanmaz.
function Save-WebLogs($st, [string]$kind) {
    try {
        if (-not (Test-Path -LiteralPath $Exe)) { return }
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
    # Sunucu günlüğü (tanı için): alt sürecin bitişi ve çıkış kodu, sunucunun hataları ve 30 sn'de bir durum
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
                           "`$env:KOVMATE_WEB_CHILD = '1'; " +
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
                    # Başlat kısayolu oluşturulamadıysa uygulama doğrudan açılır
                    $lnk = Join-Path (Join-Path ([Environment]::GetFolderPath("Programs")) "kovmate") "kovmate.lnk"
                    if (Test-Path -LiteralPath $lnk) { Start-Process -FilePath $lnk; Send-Http $s 200 '{"ok":true}' }
                    elseif (Test-Path -LiteralPath $ExeW) {
                        WebLog $st "open: no shortcut, starting $ExeW directly"
                        Start-Process -FilePath $ExeW -WorkingDirectory $env:USERPROFILE -ArgumentList ('--config "' + $CfgDir + '" setup')
                        Send-Http $s 200 '{"ok":true}'
                    }
                    else { WebLog $st "open: kovmate not found ($lnk, $ExeW)"; Send-Http $s 400 '{"error":"kovmate is not installed"}' }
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

# Bir kovmate programını çalıştırır; stderr satırları da yazılır ama hata sayılmaz. (Windows PowerShell 5.1'de
# çıktı yönlendirilmişken stderr'e yazılan her satır, $ErrorActionPreference = "Stop" ile betiği
# durdurur.) $LASTEXITCODE korunur.
function Invoke-Kovmate([string]$prog, [string[]]$a) {
    $eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
        & $prog @a 2>&1 | ForEach-Object {
            if ($_ -is [System.Management.Automation.ErrorRecord]) { Write-Host $_.Exception.Message } else { Write-Host $_ }
        }
    } finally { $ErrorActionPreference = $eap }
}

# Paketteki programı yerine koyar. Çalışan dosyanın üzerine yazılamaz ama adı değiştirilebilir: .old olur, program
# sonraki açılışta siler.
function Install-Program([string]$name) {
    $dst = Join-Path $AppDir $name
    Copy-Item -LiteralPath (Join-Path $BinDir $name) -Destination "$dst.new" -Force
    if (Test-Path -LiteralPath $dst) {
        try { Remove-Item -LiteralPath $dst -Force -ErrorAction Stop }
        catch {
            for ($n = 0; $n -lt 20; $n++) {
                $old = "$dst.old" + $(if ($n) { "$n" } else { "" })
                Remove-Item -LiteralPath $old -Force -ErrorAction SilentlyContinue
                if (-not (Test-Path -LiteralPath $old)) { break }
            }
            Move-Item -LiteralPath $dst -Destination $old
        }
    }
    Move-Item -LiteralPath "$dst.new" -Destination $dst
}

# Kaldırma: kurulu programın kendi kaldırma komutu (yoksa paketteki) kullanılır
if ($Uninstall) {
    Progress 3
    Say "==> kovmate kaldırılıyor" "==> Uninstalling kovmate"
    # Python sürümü ya da eksik kurulum: paketteki program onların dosyalarını da siler
    $prog = if (Test-Path -LiteralPath $Exe) { $Exe } else { $PkgExe }
    $env:KOVMATE_LANG = $L
    $uArgs = @("--config", $AppDir, "uninstall", "-y")
    if ($Purge) { $uArgs += "--purge" }
    Invoke-Kovmate $prog $uArgs
    exit $LASTEXITCODE
}

$Version = (Get-Content (Join-Path $DataDir "VERSION") -Raw).Trim()
$Installed = (Get-InstallState).installed
$FromPython = Test-Path -LiteralPath $PyMx
# paket sürümü kurulu sürüme göre: newer | same | older | unknown (2.0-rc8 < 2.0 < 2.0.1)
$Cmp = $null
try { $Cmp = "$(& $PkgExe version-cmp $Version $(if ($Installed) { $Installed } else { "?" }))".Trim() } catch { Write-Host "    $($_.Exception.Message)" }
if (-not $Cmp) {
    Say "!! Paketteki program çalıştırılamadı. Güvenlik yazılımı şu dosyayı engelliyor olabilir: $PkgExe" "!! The program in the package could not be started. Security software may be blocking this file: $PkgExe" Red
    exit 1
}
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
# Sürüm değişiyorsa ya da Python sürümünün üstüne kuruluyorsa config önce yedeklenir
$tomls = @(Get-ChildItem -LiteralPath $CfgDir -Filter "*.toml" -File -ErrorAction SilentlyContinue)
if (($FromPython -or ($Installed -and $Cmp -ne "same")) -and $tomls.Count -gt 0) {
    $bk = Join-Path $AppDir ("config_backup\before_v" + $Version + "_" + (Get-Date -Format "yyyyMMdd-HHmmss"))
    New-Item -ItemType Directory -Force -Path $bk | Out-Null
    foreach ($t in $tomls) { Copy-Item -LiteralPath $t.FullName -Destination $bk }
    $sj = Join-Path $SetDir "settings.json"
    if (Test-Path -LiteralPath $sj) { Copy-Item -LiteralPath $sj -Destination $bk }
    Say "    yapılandırma yedeklendi: $bk" "    config backed up: $bk"
}

Progress 30
# Çalışan servis (Python sürümününki de) önce durdurulur: tuşları serbest bırakır, dosyalar kilitli kalmaz
if ($Installed -or $FromPython) { Invoke-Kovmate $PkgExe @("--config", $CfgDir, "stop") }

Progress 45
Say "==> Dosyalar: $AppDir" "==> Files: $AppDir"
New-Item -ItemType Directory -Force -Path $AppData, $SetDir | Out-Null
Install-Program "kovmate.exe"
Install-Program "kovmatew.exe"
Copy-Item -Force (Join-Path $DataDir "lang.tr_en.json"), (Join-Path $DataDir "setup_ui.html"), (Join-Path $DataDir "ui_layout.js"), (Join-Path $DataDir "VERSION") $AppData
# paketin çıkış zamanı; pakette yoksa eskisi de kalmasın
if (Test-Path (Join-Path $DataDir "BUILD")) { Copy-Item -Force (Join-Path $DataDir "BUILD") $AppData }
else { Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $AppData "BUILD") }
# logo ve simgeler (Başlat menüsü kısayolunun simgesi data\icons\kovmate-icon.ico)
$AppIcons = Join-Path $AppData "icons"
if (Test-Path (Join-Path $DataDir "icons")) {
    New-Item -ItemType Directory -Force -Path $AppIcons | Out-Null
    Copy-Item -Force (Join-Path $DataDir "icons\*") $AppIcons
}
$IconFile = Join-Path $AppIcons "kovmate-icon.ico"
# Açık kalan Python sürümü dosyalarını kilitler: yalnız buradan çalışanlar (bilgisayardaki Python'da: hidapi'yi buradan yükleyenler)
# kapatılır. Açık Rust sürümü kapatılmaz: adı değişen dosyadan çalışmayı sürdürür (güncelleme de onun içinden yapılır).
if ($FromPython) {
    $own = @("python", "data") | ForEach-Object { (Join-Path $AppDir $_) + [IO.Path]::DirectorySeparatorChar }
    foreach ($b in @(Get-Process -Name "python*" -ErrorAction SilentlyContinue)) {
        try {
            $files = @($b.Path)
            try { $files += @($b.Modules | ForEach-Object { $_.FileName }) } catch { }
            $hit = $files | Where-Object { $f = $_; $f -and ($own | Where-Object { $f.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }) }
            if ($hit) { $b.Kill(); [void]$b.WaitForExit(5000) }
        } catch { }
    }
}
# Python sürümünden kalan program dosyaları
foreach ($old in "scripts", "python", "python.new", "data\winlib", "kovmate.cmd", "settings\python-path.txt") {
    Remove-Item -LiteralPath (Join-Path $AppDir $old) -Recurse -Force -ErrorAction SilentlyContinue
}
if ($FromPython) {      # açılış kaydı silinen dosyaları göstermesin; aşağıda enable yenisini yazar
    Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "kovmate" -ErrorAction SilentlyContinue
}

# Komut (PowerShell ve komut isteminde):  kovmate <komut>
Progress 62
Say "==> Komut: kovmate" "==> Command: kovmate"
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
    UninstallString = "`"$Exe`" --config `"$CfgDir`" --pause uninstall"
}
foreach ($k in $props.Keys) { Set-ItemProperty -Path $UninstKey -Name $k -Value $props[$k] }
Set-ItemProperty -Path $UninstKey -Name NoModify -Value 1 -Type DWord
Set-ItemProperty -Path $UninstKey -Name NoRepair -Value 1 -Type DWord
Say "    Ayarlar -> Uygulamalar listesine 'kovmate' olarak eklendi" "    added to Settings -> Apps as 'kovmate'"

Progress 72
# Başlat menüsünde "kovmate" klasörü: "kovmate" (uygulama) ve "Uninstall kovmate" (kaldırma penceresi); kovmatew ile
# konsol penceresi görünmez. Kısayol ayrı bir kısa süreçte oluşturulur (en çok 20 sn): adım takılır ya da süreç
# kapatılırsa kurulum uyarıyla sürer.
$slnkDir = Join-Path ([Environment]::GetFolderPath("Programs")) "kovmate"
if (-not (Test-Path -LiteralPath $slnkDir)) { New-Item -ItemType Directory -Path $slnkDir -Force | Out-Null }
$slnk = Join-Path $slnkDir "kovmate.lnk"
$ulnk = Join-Path $slnkDir "Uninstall kovmate.lnk"
$shortcuts = @(@($slnk, "setup", "kovmate"), @($ulnk, "setup --uninstall", "Uninstall kovmate"))
Say "==> Başlat menüsü kısayolu: $slnk" "==> Start menu shortcut: $slnk"
$lnkPs = ""
foreach ($sc in $shortcuts) {
    $lnkPs += "`$s = (New-Object -ComObject WScript.Shell).CreateShortcut('" + ($sc[0] -replace "'", "''") + "'); " +
         "`$s.TargetPath = '" + ($ExeW -replace "'", "''") + "'; " +
         "`$s.Arguments = '--config `"" + ($CfgDir -replace "'", "''") + "`" " + $sc[1] + "'; " +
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
    # nedeni günlüğe yaz (ör. şirket bilgisayarında PowerShell'in COM nesnelerini kısıtlaması)
    $et = (Get-Content -LiteralPath $lnkErr -Raw -ErrorAction SilentlyContinue)
    if ($et) { foreach ($ln in ($et.Trim() -split "`r?`n" | Select-Object -First 6)) { Write-Host "    $ln" } }
}
Remove-Item -LiteralPath $lnkFile, $lnkErr -Force -ErrorAction SilentlyContinue
if (-not $lnkOk) {
    # ikinci yol: aynı kısayolu Windows Script Host (cscript, VBScript) ile oluştur
    $vbsFile = Join-Path $env:TEMP ("kovmate-shortcut-" + $lnkId + ".vbs")
    $q = { param($t) '"' + ($t -replace '"', '""') + '"' }
    $vbs = ""
    foreach ($sc in $shortcuts) {
        $vbs += "Set s = CreateObject(""WScript.Shell"").CreateShortcut(" + (& $q $sc[0]) + ")`r`n" +
           "s.TargetPath = " + (& $q $ExeW) + "`r`n" +
           "s.Arguments = " + (& $q ('--config "' + $CfgDir + '" ' + $sc[1])) + "`r`n" +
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
# Config varsa bu bilgisayarınki (kanala göre) settings.json'a yazılır ve donanımı denetlenir; yoksa uygulama
# ilk açılışta Masamı kur'u gösterir.
Progress 76
$hasCfg = (Test-Path (Join-Path $CfgDir "common_config.toml")) -or
          (@(Get-ChildItem -Path $CfgDir -Filter "config_*.toml" -ErrorAction SilentlyContinue).Count -gt 0)
if (-not $hasCfg -and $Channel -eq 0) {
    # Cihazlar bu bilgisayara bağlıysa kanalı onlardan oku
    $eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
        $out = & $Exe --config "$AppDir\__none__.toml" list 2>$null | Out-String
        if ($out -match "(cihazlara|from the devices)[^:]*: (\d)") { $Channel = [int]$Matches[2] }
    } catch { }
    $ErrorActionPreference = $eap
    if ($Channel -ne 0) { Say "    kanal cihazlardan algılandı: $Channel" "    channel detected from the devices: $Channel" }
}
$initArgs = @("--config", $AppDir, "init-config")
if ($Channel -ne 0) { $initArgs += @("--channel", "$Channel") }
if ($Lang) { $initArgs += @("--lang", $L) }
$env:KOVMATE_LANG = $L
Invoke-Kovmate $Exe $initArgs
Remove-Item Env:\KOVMATE_LANG -ErrorAction SilentlyContinue

Progress 84
Write-Host ""
Invoke-Kovmate $Exe @("--config", $CfgDir, "list")
Progress 90

# Açılışta başlatmayı aç ve servisi başlat.
# Bu bilgisayar için config yoksa enable hata vermez, servisi sihirbaza bırakır.
Write-Host ""
if ($env:KOVMATE_UPDATE) {
    # güncelleme servisi önceki durumuna döndürür (kapatılmış servis ya da açılış ayarı değişmez)
    if ($env:KOVMATE_UPDATE_SERVICE -in "enable", "start") { Invoke-Kovmate $Exe @("--config", $CfgDir, $env:KOVMATE_UPDATE_SERVICE) }
} else {
    Invoke-Kovmate $Exe @("--config", $CfgDir, "enable")
}
Write-Host ""
Progress 100
Say "Başlat menüsü → kovmate: servis, komutlar ve ayarlar tek uygulamada." "Start menu → kovmate: service, commands and settings in one app." Green
Say "Komut satırı da kullanılabilir (yeni açılan pencerede): kovmate --help" "The command line also works (in a newly opened window): kovmate --help"
Say "Kaldırmak için Ayarlar -> Uygulamalar -> kovmate de kullanılabilir." "To uninstall you can also use Settings -> Apps -> kovmate."
exit 0
