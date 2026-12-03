<#
.SYNOPSIS
    Validação e provisionamento automatizado do Syncthing (Windows 11 e Android).
.DESCRIPTION
    Executa a auditoria de conformidade das regras de sincronização, integridade do .stignore,
    presença de marcadores .stfolder, permissões Scoped Storage e Doze Mode no Android,
    além de aplicar o config.xml local e confirmar o pareamento pela API do app móvel.
.PARAMETER Apply
    Aplica correções automaticamente e provisiona os arquivos de configuração necessários.
.PARAMETER Start
    Inicia o Syncthing no Windows após a aplicação bem-sucedida ou durante a auditoria.
.PARAMETER NoAndroid
    Ignora as verificações no dispositivo Android conectado via ADB.
.PARAMETER NoWindows
    Ignora as verificações no host Windows.
.PARAMETER DeviceId
    Identificador específico de dispositivo Android no ADB (caso haja múltiplos conectados).
.PARAMETER Json
    Retorna o diagnóstico estruturado em formato JSON.
.EXAMPLE
    .\scripts\manage_syncthing.ps1
    .\scripts\manage_syncthing.ps1 -Apply
    .\scripts\manage_syncthing.ps1 -NoAndroid
#>
[CmdletBinding()]
param (
    [switch]$Apply = $false,
    [switch]$Start = $false,
    [switch]$NoAndroid = $false,
    [switch]$NoWindows = $false,
    [string]$DeviceId = "",
    [switch]$Json = $false
)

$ErrorActionPreference = "Stop"
$BaseDir = Split-Path -Parent $PSScriptRoot

$ArgsList = @("run", "retrogame-lab", "syncthing")

if ($Apply) {
    $ArgsList += "--apply"
}

if ($Start) {
    $ArgsList += "--start"
}

if ($NoAndroid) {
    $ArgsList += "--no-android"
}

if ($NoWindows) {
    $ArgsList += "--no-windows"
}

if ($DeviceId) {
    $ArgsList += @("--device-id", $DeviceId)
}

if ($Json) {
    $ArgsList += "--json"
}

Push-Location $BaseDir
try {
    & uv @ArgsList
    if ($LASTEXITCODE -ne $null -and $LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}
finally {
    Pop-Location
}
