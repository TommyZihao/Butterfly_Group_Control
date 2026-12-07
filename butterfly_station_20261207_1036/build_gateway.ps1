param([string]$CliPath, [string]$ConfigFile, [string]$ToolchainIncludePath)
$ErrorActionPreference = 'Stop'
if (-not $CliPath) {
    $stationCli = Get-Command arduino-cli -ErrorAction SilentlyContinue
    if ($stationCli) { $CliPath = $stationCli.Source }
    else { $CliPath = Join-Path $env:LOCALAPPDATA 'Programs/Arduino IDE/resources/app/lib/backend/resources/arduino-cli.exe' }
}
if (-not (Test-Path -LiteralPath $CliPath)) { throw 'Arduino CLI not found; pass -CliPath.' }
if (-not $ConfigFile) {
    $stationIdeConfig = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.arduinoIDE/arduino-cli.yaml'
    if (Test-Path -LiteralPath $stationIdeConfig) { $ConfigFile = $stationIdeConfig }
}
$stationArgs = @('compile', '--fqbn', 'esp32:esp32:esp32s3', '--build-path', (Join-Path $PSScriptRoot 'build_gateway'))
if ($ConfigFile) { $stationArgs += @('--config-file', $ConfigFile) }
if ($ToolchainIncludePath) {
    $stationIncludes = (Resolve-Path -LiteralPath $ToolchainIncludePath).Path.Replace('\','/')
    $stationArgs += @('--build-property', ('compiler.cpp.extra_flags=-I"' + $stationIncludes + '"'))
    $stationArgs += @('--build-property', ('compiler.c.extra_flags=-I"' + $stationIncludes + '"'))
}
$stationArgs += (Join-Path $PSScriptRoot 'gateway_bridge')
& $CliPath @stationArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Output (Join-Path $PSScriptRoot 'build_gateway/gateway_bridge.ino.merged.bin')
