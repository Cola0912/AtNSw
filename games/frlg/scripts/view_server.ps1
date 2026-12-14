<#
スマホ・PC のブラウザーで実機の画面と自動進行の表示を見るための debug_server を、裏で動かし続ける。

  powershell -ExecutionPolicy Bypass -File scripts\view_server.ps1 start    # 起動（落ちたら 3 秒後に起動し直す）
  powershell -ExecutionPolicy Bypass -File scripts\view_server.ps1 stop     # 止める
  powershell -ExecutionPolicy Bypass -File scripts\view_server.ps1 status   # 動いているか・見る URL

- debug_server.py --lan を 0.0.0.0:47812 で動かす。この PC 以外からは、合言葉なしで見るだけ（停止・再開には合言葉が要る）。
- 自動進行（runner）から画像が来ない間は、OBS WebSocket のスクリーンショットで画面を取る（カメラ・COM4 は開かない）。
- 記録は logs\debug_server.log。見張りの PID は logs\debug_server.pid。
#>
param([ValidateSet("start", "stop", "status", "keep")][string]$Action = "status")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot           # games\frlg
$Logs = Join-Path $Root "logs"
$PidFile = Join-Path $Logs "debug_server.pid"
$LogFile = Join-Path $Logs "debug_server.log"
$Port = 47812

function Get-Keeper {
    if (-not (Test-Path $PidFile)) { return $null }
    $id = [int](Get-Content $PidFile -Raw).Trim()
    $p = Get-CimInstance Win32_Process -Filter "ProcessId = $id" -ErrorAction SilentlyContinue
    if ($p -and $p.CommandLine -like "*view_server.ps1*keep*") { return $p }
    return $null
}

function Get-Servers {
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
        Where-Object { $_.CommandLine -like "*debug_server.py*" }
}

function Show-Urls {
    Write-Output "この PC:      http://127.0.0.1:$Port/"
    Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
        $_.IPAddress -like "192.168.0.*" -or $_.InterfaceAlias -like "Tailscale*"
    } | ForEach-Object {
        $kind = if ($_.InterfaceAlias -like "Tailscale*") { "外出先(Tailscale)" } else { "同じ Wi-Fi" }
        Write-Output ("{0}: http://{1}:{2}/" -f $kind, $_.IPAddress, $Port)
    }
    Write-Output "（見るだけなら合言葉は要らない。停止・再開もするときは画面の入力欄に data\debug_ui_token.txt の合言葉を入れる）"
}

switch ($Action) {
    "keep" {
        # 見張り: debug_server が終わったら 3 秒後に起動し直す（stop で見張りごと止める）
        Set-Location $Root
        while ($true) {
            Add-Content -Path $LogFile -Value ("==== {0} debug_server を起動 ====" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss")) -Encoding utf8
            $env:PYTHONIOENCODING = "utf-8"
            # cmd でつなぐ（Windows PowerShell 5 の *>> は UTF-16 で書いてしまう）
            & cmd.exe /c "python -u scripts\debug_server.py --lan >> `"$LogFile`" 2>&1"
            Add-Content -Path $LogFile -Value ("==== {0} debug_server が終わった（終了コード {1}）。3 秒後に起動し直す ====" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $LASTEXITCODE) -Encoding utf8
            Start-Sleep -Seconds 3
        }
    }
    "start" {
        if (Get-Keeper) { Write-Output "もう動いている"; Show-Urls; break }
        $other = Get-Servers
        if ($other) { Write-Output "見張りなしの debug_server が動いている（PID $($other.ProcessId -join ', ')）。止めてから起動し直す"; $other | ForEach-Object { Stop-Process -Id $_.ProcessId -Force } }
        New-Item -ItemType Directory -Force $Logs | Out-Null
        $p = Start-Process -FilePath "powershell.exe" -WindowStyle Hidden -PassThru -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $PSCommandPath, "keep")
        Set-Content -Path $PidFile -Value $p.Id
        Start-Sleep -Seconds 3
        if (Get-Servers) { Write-Output "起動した（見張り PID $($p.Id)）"; Show-Urls }
        else { Write-Output "起動できなかった。$LogFile を見る" }
    }
    "stop" {
        $k = Get-Keeper
        if ($k) { Stop-Process -Id $k.ProcessId -Force; Write-Output "見張りを止めた（PID $($k.ProcessId)）" }
        Get-Servers | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Output "debug_server を止めた（PID $($_.ProcessId)）" }
        Remove-Item $PidFile -ErrorAction SilentlyContinue
    }
    "status" {
        $k = Get-Keeper
        $s = Get-Servers
        Write-Output ("見張り: " + $(if ($k) { "動いている（PID $($k.ProcessId)）" } else { "なし" }))
        Write-Output ("debug_server: " + $(if ($s) { "動いている（PID $($s.ProcessId -join ', ')）" } else { "止まっている" }))
        if ($s) { Show-Urls }
    }
}
