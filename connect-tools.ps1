param(
    [string]$Server = '10.193.230.174',
    [string]$User = 'xd132',
    [string]$KeyPath = (Join-Path $env:USERPROFILE '.ssh\sacvft_server_ed25519'),
    [ValidateRange(1, 65535)][int]$SshPort = 22,
    [ValidateRange(1, 65535)][int]$LocalPort = 8101,
    [ValidateRange(1, 65535)][int]$RemotePort = 8101,
    [switch]$Check
)

# Run on the LOCAL Windows computer. Keep this terminal open while using MFT.
$ErrorActionPreference = 'Stop'
try {
    $health = Invoke-RestMethod -Uri "http://127.0.0.1:$LocalPort/health" -TimeoutSec 5
    if ($health.ready -eq $true -and $health.model -eq 'mft-houston') {
        Write-Host "MFT remote tool is ready on localhost:$LocalPort."
        return
    }
} catch {
    # Distinguish a missing forward from an occupied port before starting SSH.
}
if ($Check) {
    throw "MFT is unreachable at localhost:$LocalPort. Check the SSH tunnel and server worker."
}
$listener = [System.Net.Sockets.TcpClient]::new()
try {
    $listener.Connect('127.0.0.1', $LocalPort)
    throw "Local port $LocalPort is occupied but MFT health failed. Check the existing process first."
} catch [System.Net.Sockets.SocketException] {
    # No local listener: the forward can be started.
} finally {
    $listener.Dispose()
}
if (-not (Test-Path -LiteralPath $KeyPath -PathType Leaf)) { throw "SSH key not found: $KeyPath" }
$ssh = (Get-Command ssh -ErrorAction Stop).Source
$sshArgs = @('-i', $KeyPath, '-p', "$SshPort", '-N',
    '-L', "127.0.0.1:${LocalPort}:127.0.0.1:${RemotePort}",
    '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=30',
    '-o', 'ServerAliveCountMax=3', '-o', 'BatchMode=yes',
    '-o', 'ConnectTimeout=15', '-o', 'StrictHostKeyChecking=yes', "${User}@${Server}")
Write-Host "Forwarding localhost:$LocalPort to ${Server}:$RemotePort. Keep this terminal open; Ctrl+C stops it."
Write-Host 'SSH must already trust this server host key. Run with -Check in another terminal to verify MFT.'
while ($true) {
    & $ssh @sshArgs
    Write-Warning "SSH exited (code $LASTEXITCODE). Retrying in 5 seconds; Ctrl+C to stop."
    Start-Sleep -Seconds 5
}
