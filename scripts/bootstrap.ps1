[CmdletBinding()]
param (
    [switch]$SkipWinget = $false,
    [switch]$DownloadEmulators = $false,
    [switch]$ForceTemplates = $false
)

$ErrorActionPreference = "Stop"
$BaseDir = Split-Path -Parent $PSScriptRoot
$BinDir   = Join-Path $BaseDir "bin"
$ToolsDir = Join-Path $BaseDir "tools"
$DataDir  = Join-Path $BaseDir "data"
$TplDir   = Join-Path $BaseDir "templates\config"

Write-Host "=== Provisionamento do Pipeline Retrogaming no Windows 11 ===" -ForegroundColor Green

# 1. Instalação de Runtimes e Ferramentas via Winget
if (-not $SkipWinget) {
    Write-Host "`n>>> Verificando Runtimes e Ferramentas via winget..." -ForegroundColor Cyan
    
    # Runtimes que exigem elevação (avisa se não for Administrador)
    $IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $IsAdmin) {
        Write-Warning "Aviso: Para instalar os runtimes de sistema (VCRedist e DirectX), execute este script como Administrador caso ainda não estejam presentes."
    }

    $Packages = @(
        "Microsoft.VCRedist.2015+.x64",
        "Microsoft.DirectX",
        "Microsoft.PowerShell",
        "Git.Git",
        "7zip.7zip",
        "Google.PlatformTools",
        "Syncthing.Syncthing",
        "Astral-sh.uv"
    )

    foreach ($Pkg in $Packages) {
        Write-Host "Verificando/Instalando: $Pkg..." -ForegroundColor Gray
        & winget install --id $Pkg -e --source winget --silent --accept-package-agreements --accept-source-agreements
        # 0 = sucesso; -1978335189 (0x8A15002B) = já instalado sem atualização disponível
        if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne -1978335189) {
            Write-Warning "winget retornou código $LASTEXITCODE ao processar '$Pkg'. Verifique se o terminal está elevado ou se o pacote exige atenção."
        }
    }
}

# 2. Criação da Estrutura de Diretórios
Write-Host "`n>>> Criando estrutura hierárquica..." -ForegroundColor Cyan
$Folders = @(
    "$DataDir\bios\ps1", "$DataDir\bios\ps2", "$DataDir\bios\dc", "$DataDir\bios\ps3", "$DataDir\bios\switch",
    "$DataDir\roms\snes", "$DataDir\roms\ps1", "$DataDir\roms\ps2", "$DataDir\roms\psp", "$DataDir\roms\gc", "$DataDir\roms\dc",
    "$DataDir\roms\wii", "$DataDir\roms\n64", "$DataDir\roms\ps3", "$DataDir\roms\xbox360", "$DataDir\roms\switch",
    "$DataDir\saves\snes", "$DataDir\saves\ps1", "$DataDir\saves\ps2", "$DataDir\saves\psp", "$DataDir\saves\gc", "$DataDir\saves\dc",
    "$DataDir\saves\wii", "$DataDir\saves\n64", "$DataDir\saves\ps3", "$DataDir\saves\xbox360", "$DataDir\saves\switch",
    "$DataDir\states",
    "$BinDir\retroarch", "$BinDir\duckstation", "$BinDir\pcsx2", "$BinDir\ppsspp", "$BinDir\dolphin", "$BinDir\flycast", "$BinDir\es-de",
    "$BinDir\rpcs3", "$BinDir\xenia", "$BinDir\ryujinx",
    $ToolsDir
)
foreach ($Folder in $Folders) {
    if (-not (Test-Path $Folder)) {
        New-Item -ItemType Directory -Path $Folder -Force | Out-Null
    }
}

# 3. Criação dos Marcadores de Portabilidade Oficiais
New-Item -ItemType File -Path (Join-Path $BinDir "duckstation\portable.txt") -Force | Out-Null
New-Item -ItemType File -Path (Join-Path $BinDir "pcsx2\portable.txt") -Force | Out-Null
New-Item -ItemType File -Path (Join-Path $BinDir "dolphin\portable.txt") -Force | Out-Null
New-Item -ItemType File -Path (Join-Path $BinDir "rpcs3\portable.txt") -Force | Out-Null
New-Item -ItemType File -Path (Join-Path $BinDir "xenia\portable.txt") -Force | Out-Null
$RyujinxPortable = Join-Path $BinDir "ryujinx\portable"
if (-not (Test-Path $RyujinxPortable)) { New-Item -ItemType Directory -Path $RyujinxPortable -Force | Out-Null }
$PpssppMemstick = Join-Path $BinDir "ppsspp\memstick"
New-Item -ItemType Directory -Path $PpssppMemstick -Force | Out-Null

# Confere junções após mover o projeto sem apagar diretórios ou saves existentes.
function Ensure-SaveJunction {
    param ([string]$LinkPath, [string]$TargetPath)
    $Item = Get-Item -LiteralPath $LinkPath -Force -ErrorAction SilentlyContinue
    if ($Item) {
        if ($Item.LinkType -ne 'Junction') {
            Write-Warning "Diretório de saves existente preservado em '$LinkPath'; migre seus dados manualmente."
            return
        }
        $CurrentTarget = [string]$Item.Target
        if ([System.IO.Path]::GetFullPath($CurrentTarget).TrimEnd('\') -ieq [System.IO.Path]::GetFullPath($TargetPath).TrimEnd('\')) { return }
        if (Test-Path -LiteralPath $CurrentTarget) {
            throw "Junção '$LinkPath' aponta para '$CurrentTarget', que ainda existe. Verifique os saves antes de migrar."
        }
        Remove-Item -LiteralPath $LinkPath -Force
    }
    New-Item -ItemType Junction -Path $LinkPath -Target $TargetPath -ErrorAction Stop | Out-Null
    $Created = Get-Item -LiteralPath $LinkPath -Force
    if ($Created.LinkType -ne 'Junction' -or -not (Test-Path -LiteralPath $LinkPath)) {
        throw "Falha ao validar junção '$LinkPath' -> '$TargetPath'."
    }
}

# Vincula a pasta SAVEDATA do PPSSPP ao diretório centralizado data\saves\psp\PSP\SAVEDATA via junção
$PpssppPsp = Join-Path $PpssppMemstick "PSP"
$PpssppSaveData = Join-Path $PpssppPsp "SAVEDATA"
$TargetPspSave = Join-Path $DataDir "saves\psp\PSP\SAVEDATA"
$LegacyPspSave = Join-Path $DataDir "saves\psp\SAVEDATA"

# Migração de retrocompatibilidade de layout legado caso necessário
if ((Test-Path $LegacyPspSave) -and -not (Test-Path $TargetPspSave)) {
    New-Item -ItemType Directory -Path (Split-Path -Parent $TargetPspSave) -Force | Out-Null
    Move-Item -Path $LegacyPspSave -Destination $TargetPspSave -Force
}

if (-not (Test-Path $TargetPspSave)) { New-Item -ItemType Directory -Path $TargetPspSave -Force | Out-Null }
if (-not (Test-Path $PpssppPsp)) { New-Item -ItemType Directory -Path $PpssppPsp -Force | Out-Null }
Ensure-SaveJunction $PpssppSaveData $TargetPspSave

# Vincula as pastas de saves do Dolphin (GC e Wii) aos diretórios centralizados via junção
$DolphinUser = Join-Path $BinDir "dolphin\User"
$DolphinGcSave = Join-Path $DolphinUser "GC"
$DolphinWiiSave = Join-Path $DolphinUser "Wii\title"
$TargetGcSave = Join-Path $DataDir "saves\gc"
$TargetWiiSave = Join-Path $DataDir "saves\wii"

if (-not (Test-Path $TargetGcSave)) { New-Item -ItemType Directory -Path $TargetGcSave -Force | Out-Null }
if (-not (Test-Path $TargetWiiSave)) { New-Item -ItemType Directory -Path $TargetWiiSave -Force | Out-Null }
if (-not (Test-Path $DolphinUser)) { New-Item -ItemType Directory -Path $DolphinUser -Force | Out-Null }
$DolphinWiiParent = Join-Path $DolphinUser "Wii"
if (-not (Test-Path $DolphinWiiParent)) { New-Item -ItemType Directory -Path $DolphinWiiParent -Force | Out-Null }

Ensure-SaveJunction $DolphinGcSave $TargetGcSave
Ensure-SaveJunction $DolphinWiiSave $TargetWiiSave

# 4. Injeção de Templates de Configuração Inicial (Cold Start Protection)
function Copy-TemplateIfNeeded {
    param (
        [string]$SourcePath,
        [string]$DestinationPath,
        [switch]$ForceOverwrite
    )
    if (-not (Test-Path $SourcePath)) { return }
    $DestDir = Split-Path -Parent $DestinationPath
    if (-not (Test-Path $DestDir)) {
        New-Item -ItemType Directory -Path $DestDir -Force | Out-Null
    }
    if (-not (Test-Path $DestinationPath) -or $ForceOverwrite) {
        Copy-Item $SourcePath $DestinationPath -Force
    }
}

if (Test-Path $TplDir) {
    Write-Host "`n>>> Injetando templates de configuração de saves e BIOS..." -ForegroundColor Cyan
    Copy-TemplateIfNeeded "$TplDir\retroarch.cfg" "$BinDir\retroarch\retroarch.cfg" -ForceOverwrite:$ForceTemplates
    Copy-TemplateIfNeeded "$TplDir\Mupen64Plus-Next.cfg" "$BinDir\retroarch\config\Mupen64Plus-Next\Mupen64Plus-Next.cfg" -ForceOverwrite:$ForceTemplates
    Copy-TemplateIfNeeded "$TplDir\duckstation_settings.ini" "$BinDir\duckstation\settings.ini" -ForceOverwrite:$ForceTemplates
    Copy-TemplateIfNeeded "$TplDir\PCSX2.ini" "$BinDir\pcsx2\inis\PCSX2.ini" -ForceOverwrite:$ForceTemplates
    Copy-TemplateIfNeeded "$TplDir\Dolphin.ini" "$BinDir\dolphin\User\Config\Dolphin.ini" -ForceOverwrite:$ForceTemplates
    Copy-TemplateIfNeeded "$TplDir\emu.cfg" "$BinDir\flycast\emu.cfg" -ForceOverwrite:$ForceTemplates
}

$EsDeTemplate = Join-Path $BaseDir "templates\es-de\es_systems.xml"
Copy-TemplateIfNeeded $EsDeTemplate "$BinDir\es-de\es_systems.xml" -ForceOverwrite:$ForceTemplates

# Garante filtros .stignore iniciais para ROMs e BIOS (isolamento desktop-only e recibos CHD)
$MediaIgnoreContent = "// Plataformas exclusivas do desktop e recibos locais de conversao`n(?i)/ps3`n(?i)/xbox360`n(?i)/switch`n*.retrogame.json`n"
foreach ($MediaDir in @("$DataDir\roms", "$DataDir\bios")) {
    $IgnoreFile = Join-Path $MediaDir ".stignore"
    if (-not (Test-Path -LiteralPath $IgnoreFile)) {
        [System.IO.File]::WriteAllText($IgnoreFile, $MediaIgnoreContent, [System.Text.UTF8Encoding]::new($false))
    }
}

# 5. Verificação de Utilitários de Linha de Comando (tools/)
$ChdmanExe = Join-Path $ToolsDir "chdman.exe"
$ChdmanInPath = Get-Command "chdman" -ErrorAction SilentlyContinue
if (-not (Test-Path $ChdmanExe) -and -not $ChdmanInPath) {
    Write-Host "`n[AVISO] chdman.exe não detectado em tools\ nem no PATH." -ForegroundColor Yellow
    Write-Host "Para compactar mídias de CD/DVD via scripts\convert_chd.ps1, extraia o 'chdman.exe' (distribuído no pacote oficial MAME) para a pasta '$ToolsDir'." -ForegroundColor Gray
}

# 6. Download Automático Opcional dos Emuladores Portáteis
if ($DownloadEmulators) {
    Write-Host "`n>>> Iniciando download automático de emuladores portáteis..." -ForegroundColor Cyan
    $DownloadScript = Join-Path $PSScriptRoot "download_emulators.ps1"
    if (Test-Path $DownloadScript) {
        & pwsh -NoProfile -File $DownloadScript
    }
} else {
    Write-Host "`n[DICA] Para baixar e provisionar automaticamente os emuladores portáteis em bin/, execute:" -ForegroundColor Cyan
    Write-Host "       .\retrogame download-emulators`n" -ForegroundColor Yellow
}

Write-Host "`n=== Provisionamento Concluído com Sucesso! ===" -ForegroundColor Green
