[CmdletBinding()]
param (
    [switch]$Json = $false,
    [switch]$Strict = $false
)

$ErrorActionPreference = "Stop"
$BaseDir = Split-Path -Parent $PSScriptRoot

Push-Location $BaseDir
try {
    $AuditOptions = @()
    if ($Json) { $AuditOptions += "--json-output" }
    if ($Strict) { $AuditOptions += "--strict" }
    uv run python -m retrogame_lab.cli audit @AuditOptions
    if ($LASTEXITCODE -ne $null -and $LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}
finally {
    Pop-Location
}
