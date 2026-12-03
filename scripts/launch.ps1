[CmdletBinding()]
param (
    [Parameter(Mandatory = $true)]
    [ValidateSet("snes", "ps1", "ps2", "psp", "gc", "dc", "wii", "n64", "ps3", "xbox360", "switch")]
    [string]$Platform,

    [Parameter(Mandatory = $true)]
    [string]$RomPath,

    [switch]$Fullscreen,
    [switch]$Windowed,

    [ValidateSet("auto", "igpu", "dgpu")]
    [string]$GpuMode = "auto",

    [switch]$NewPs2Card
)

$ErrorActionPreference = "Stop"
$BaseDir = Split-Path -Parent $PSScriptRoot
$BinDir  = Join-Path $BaseDir "bin"
$DataDir = Join-Path $BaseDir "data"

# Resolução de modo de tela: fullscreen ativo por padrão a menos que -Windowed seja acionado
$IsFullscreen = $true
if ($Windowed) {
    $IsFullscreen = $false
} elseif ($PSBoundParameters.ContainsKey('Fullscreen')) {
    $IsFullscreen = [bool]$Fullscreen
}

if (-not (Test-Path $RomPath)) {
    Write-Error "Arquivo de ROM não encontrado: $RomPath"
}
$ResolvedRom = (Resolve-Path $RomPath).Path

# 0. Trava de Pré-Voo e Segurança Ativa: Normalização mandatória de nomenclatura (minúsculas, sem espaços/especiais)
$RomItem = Get-Item $ResolvedRom
$RomLeaf = $RomItem.Name
$InvalidNamePattern = '[\s''"`~^!?\:;*<>|#]'
$InvalidCharPattern = '[''"`~^!?\:;*<>|#]'
if ($RomLeaf -match $InvalidNamePattern -or $RomLeaf -cne $RomLeaf.ToLower()) {
    if ($RomItem.Extension -in @('.cue', '.gdi', '.bin')) {
        throw "Mídia composta não pode ser renomeada isoladamente: $ResolvedRom. Converta o conjunto antes de lançar."
    }
    $SaveDir = Join-Path $DataDir "saves\$Platform"
    $PotentialSaves = if (Test-Path $SaveDir) {
        Get-ChildItem -LiteralPath $SaveDir -File -Recurse | Where-Object {
            $Rel = [System.IO.Path]::GetRelativePath($SaveDir, $_.FullName)
            -not (($Rel -split '[\\/]') | Where-Object { $_.StartsWith('.') })
        }
    }
    if ($PotentialSaves | Where-Object { $Platform -notin @('snes', 'n64') -or $_.BaseName -ieq $RomItem.BaseName }) {
        throw "ROM possui save associado: preserve o nome ou migre ROM e save juntos após fazer backup."
    }
    $Stem = [System.IO.Path]::GetFileNameWithoutExtension($RomLeaf).ToLower()
    $Ext = [System.IO.Path]::GetExtension($RomLeaf).ToLower()

    # Limpeza de caracteres especiais e conversão de espaços para sublinhado
    $CleanStem = $Stem -replace $InvalidCharPattern, ""
    $CleanStem = $CleanStem -replace "\s+", "_"
    $CleanStem = $CleanStem -replace "_+", "_"
    $CleanStem = $CleanStem.Trim("_")
    if (-not $CleanStem) {
        $CleanStem = "unnamed"
    }

    $NewLeaf = "$CleanStem$Ext"
    $NewRomPath = Join-Path $RomItem.DirectoryName $NewLeaf

    Write-Host ">>> [SEGURANÇA ATIVA] Nome fora do padrão detectado ('$RomLeaf')." -ForegroundColor Yellow
    Write-Host ">>> Normalizando automaticamente para: '$NewLeaf'..." -ForegroundColor Cyan

    if ($RomLeaf -cne $NewLeaf) {
        if (($RomLeaf -ine $NewLeaf) -and (Test-Path -LiteralPath $NewRomPath)) {
            Write-Warning "Colisão ao normalizar '$RomLeaf': '$NewLeaf' já existe. Mantendo nome original."
        } else {
            if ($RomLeaf -ieq $NewLeaf) {
                $TempLeaf = "$RomLeaf.tmp_$PID"
                Rename-Item -LiteralPath $ResolvedRom -NewName $TempLeaf
                Rename-Item -LiteralPath (Join-Path $RomItem.DirectoryName $TempLeaf) -NewName $NewLeaf
            } else {
                Rename-Item -LiteralPath $ResolvedRom -NewName $NewLeaf
            }
            $ResolvedRom = (Resolve-Path $NewRomPath).Path
        }
    }
}

# 1. Resolução Dinâmica de Executáveis e Montagem de Argumentos
$ArgList = @()
switch ($Platform) {
    "snes" {
        $Emulator = Join-Path $BinDir "retroarch\retroarch.exe"
        $CoreDir = Join-Path $BinDir "retroarch\cores"
        $Core = Join-Path $CoreDir "snes9x_libretro.dll"
        if (-not (Test-Path $Core)) {
            Write-Host ">>> [AUTO-PROVISIONAMENTO] Core Libretro ausente ('$Core')." -ForegroundColor Yellow
            Write-Host ">>> Baixando 'snes9x_libretro.dll' automaticamente do Buildbot oficial..." -ForegroundColor Cyan
            if (-not (Test-Path $CoreDir)) { New-Item -ItemType Directory -Path $CoreDir -Force | Out-Null }
            $TempZip = Join-Path $env:TEMP "snes9x_libretro.dll.zip"
            try {
                Invoke-WebRequest -Uri "https://buildbot.libretro.com/nightly/windows/x86_64/latest/snes9x_libretro.dll.zip" -OutFile $TempZip -MaximumRedirection 10 -UserAgent "Mozilla/5.0"
                Expand-Archive -Path $TempZip -DestinationPath $CoreDir -Force
                if (Test-Path $TempZip) { Remove-Item $TempZip -Force -ErrorAction SilentlyContinue }
                Write-Host ">>> Core snes9x instalado com sucesso em '$Core'!" -ForegroundColor Green
            } catch {
                Write-Error "Falha ao provisionar core Libretro snes9x automaticamente: $($_.Exception.Message)"
            }
        }
        $SaveDir = Join-Path $DataDir "saves\snes"
        $ArgList += @("-L", $Core, "-s", $SaveDir, $ResolvedRom)
        if ($IsFullscreen) { $ArgList += "--fullscreen" }
    }
    "ps1" {
        $DuckBin = Get-ChildItem -Path (Join-Path $BinDir "duckstation") -Filter "duckstation*.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch "updater|setup|unins" } |
            Select-Object -First 1
        if (-not $DuckBin) {
            $Emulator = Join-Path $BinDir "duckstation\duckstation-qt.exe"
        } else {
            $Emulator = $DuckBin.FullName
        }
        $ArgList += @("-batch", $ResolvedRom)
        if ($IsFullscreen) { $ArgList += "-fullscreen" }
    }
    "ps2" {
        # Localiza executável Qt moderno (pcsx2-qt.exe ou pcsx2-qtx64.exe), ignorando updaters
        $Pcsx2Bin = Get-ChildItem -Path (Join-Path $BinDir "pcsx2") -Filter "pcsx2*.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch "updater|setup|unins" } |
            Select-Object -First 1
        if (-not $Pcsx2Bin) {
            $Emulator = Join-Path $BinDir "pcsx2\pcsx2-qt.exe"
        } else {
            $Emulator = $Pcsx2Bin.FullName
        }
        $ArgList += @("-batch")
        if ($IsFullscreen) { $ArgList += "-fullscreen" }
        $ArgList += @("--", $ResolvedRom)
    }
    "psp" {
        $PreferredPpsspp = Join-Path $BinDir "ppsspp\PPSSPPWindows64.exe"
        if (Test-Path -LiteralPath $PreferredPpsspp) {
            $Emulator = $PreferredPpsspp
        } else {
            $PpssppBin = Get-ChildItem -Path (Join-Path $BinDir "ppsspp") -Filter "PPSSPP*.exe" -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -notmatch "updater|setup|unins" } |
                Sort-Object { $_.Name -notmatch "64" }, Name |
                Select-Object -First 1
            $Emulator = if ($PpssppBin) { $PpssppBin.FullName } else { $PreferredPpsspp }
        }
        $ArgList += $ResolvedRom
        if ($IsFullscreen) { $ArgList += "--fullscreen" }
    }
    "gc" {
        $PreferredDolphin = Join-Path $BinDir "dolphin\Dolphin.exe"
        if (Test-Path -LiteralPath $PreferredDolphin) {
            $Emulator = $PreferredDolphin
        } else {
            $DolphinBin = Get-ChildItem -Path (Join-Path $BinDir "dolphin") -Filter "Dolphin*.exe" -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -notmatch "updater|setup|unins|tool|nogui" } |
                Sort-Object Name |
                Select-Object -First 1
            $Emulator = if ($DolphinBin) { $DolphinBin.FullName } else { $PreferredDolphin }
        }
        $DolphinFullscreen = if ($IsFullscreen) { "True" } else { "False" }
        $ArgList += @("-b", "-C", "Dolphin.Display.Fullscreen=$DolphinFullscreen", "-e", $ResolvedRom)
    }
    "dc" {
        $FlycastBin = Get-ChildItem -Path (Join-Path $BinDir "flycast") -Filter "flycast*.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch "updater|setup|unins" } |
            Select-Object -First 1
        if (-not $FlycastBin) {
            $Emulator = Join-Path $BinDir "flycast\flycast.exe"
        } else {
            $Emulator = $FlycastBin.FullName
        }
        $ArgList += $ResolvedRom
        if ($IsFullscreen) { $ArgList += "--fullscreen" }
    }
    "wii" {
        $PreferredDolphin = Join-Path $BinDir "dolphin\Dolphin.exe"
        if (Test-Path -LiteralPath $PreferredDolphin) {
            $Emulator = $PreferredDolphin
        } else {
            $DolphinBin = Get-ChildItem -Path (Join-Path $BinDir "dolphin") -Filter "Dolphin*.exe" -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -notmatch "updater|setup|unins|tool|nogui" } |
                Sort-Object Name |
                Select-Object -First 1
            $Emulator = if ($DolphinBin) { $DolphinBin.FullName } else { $PreferredDolphin }
        }
        $DolphinFullscreen = if ($IsFullscreen) { "True" } else { "False" }
        $ArgList += @("-b", "-C", "Dolphin.Display.Fullscreen=$DolphinFullscreen", "-e", $ResolvedRom)
    }
    "n64" {
        $Emulator = Join-Path $BinDir "retroarch\retroarch.exe"
        $CoreDir = Join-Path $BinDir "retroarch\cores"
        $Core = Join-Path $CoreDir "mupen64plus_next_libretro.dll"
        if (-not (Test-Path $Core)) {
            Write-Host ">>> [AUTO-PROVISIONAMENTO] Core Libretro ausente ('$Core')." -ForegroundColor Yellow
            Write-Host ">>> Baixando 'mupen64plus_next_libretro.dll' automaticamente do Buildbot oficial..." -ForegroundColor Cyan
            if (-not (Test-Path $CoreDir)) { New-Item -ItemType Directory -Path $CoreDir -Force | Out-Null }
            $TempZip = Join-Path $env:TEMP "mupen64plus_next_libretro.dll.zip"
            try {
                Invoke-WebRequest -Uri "https://buildbot.libretro.com/nightly/windows/x86_64/latest/mupen64plus_next_libretro.dll.zip" -OutFile $TempZip -MaximumRedirection 10 -UserAgent "Mozilla/5.0"
                Expand-Archive -Path $TempZip -DestinationPath $CoreDir -Force
                if (Test-Path $TempZip) { Remove-Item $TempZip -Force -ErrorAction SilentlyContinue }
                Write-Host ">>> Core mupen64plus_next instalado com sucesso em '$Core'!" -ForegroundColor Green
            } catch {
                Write-Error "Falha ao provisionar core Libretro mupen64plus_next automaticamente: $($_.Exception.Message)"
            }
        }
        $SaveDir = Join-Path $DataDir "saves\n64"
        $ArgList += @("-L", $Core, "-s", $SaveDir, $ResolvedRom)
        if ($IsFullscreen) { $ArgList += "--fullscreen" }
    }
    "ps3" {
        $Rpcs3Bin = Get-ChildItem -Path (Join-Path $BinDir "rpcs3") -Filter "rpcs3*.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch "updater|setup|unins" } |
            Select-Object -First 1
        if (-not $Rpcs3Bin) {
            $Emulator = Join-Path $BinDir "rpcs3\rpcs3.exe"
        } else {
            $Emulator = $Rpcs3Bin.FullName
        }
        $ArgList += $ResolvedRom
        if ($IsFullscreen) { $ArgList += "--no-gui" }
    }
    "xbox360" {
        $XeniaBin = Get-ChildItem -Path (Join-Path $BinDir "xenia") -Filter "xenia*.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch "updater|setup|unins" } |
            Select-Object -First 1
        if (-not $XeniaBin) {
            $Emulator = Join-Path $BinDir "xenia\xenia.exe"
        } else {
            $Emulator = $XeniaBin.FullName
        }
        $ArgList += $ResolvedRom
        if ($IsFullscreen) { $ArgList += "--fullscreen" }
    }
    "switch" {
        $RyujinxBin = Get-ChildItem -Path (Join-Path $BinDir "ryujinx") -Filter "Ryujinx*.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch "updater|setup|unins" } |
            Select-Object -First 1
        if (-not $RyujinxBin) {
            $Emulator = Join-Path $BinDir "ryujinx\Ryujinx.exe"
        } else {
            $Emulator = $RyujinxBin.FullName
        }
        $ArgList += $ResolvedRom
        if ($IsFullscreen) { $ArgList += "--fullscreen" }
    }
}

# 2. Detecção Dinâmica de GPU (dGPU vs iGPU)
$GpuRegPath = "HKCU:\Software\Microsoft\DirectX\UserGpuPreferences"
if (-not (Test-Path $GpuRegPath)) {
    New-Item -Path $GpuRegPath -Force | Out-Null
}

$GpuPrefValue = $null
if ($GpuMode -eq "dgpu") {
    $GpuPrefValue = "GpuPreference=2;"
} elseif ($GpuMode -eq "igpu") {
    $GpuPrefValue = "GpuPreference=1;"
} elseif ($GpuMode -eq "auto") {
    $Gpus = Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue
    if ($Gpus | Where-Object { $_.Name -match "NVIDIA|Radeon RX|Intel Arc|GeForce" }) {
        $GpuPrefValue = "GpuPreference=2;"
    }
}

if ($GpuPrefValue -and (Test-Path $Emulator)) {
    Set-ItemProperty -Path $GpuRegPath -Name (Resolve-Path $Emulator).Path -Value $GpuPrefValue -ErrorAction SilentlyContinue
    if ($GpuPrefValue -eq "GpuPreference=2;") {
        Write-Host ">>> GPU de Alto Desempenho (dGPU) ativada para o processo." -ForegroundColor Gray
    } else {
        Write-Host ">>> GPU Integrada (iGPU / Economia de Energia) selecionada para o processo." -ForegroundColor Gray
    }
}

# 3. Execução com Isolamento de CWD e Afinidade Protegida de CPU
if (-not (Test-Path $Emulator)) {
    Write-Error "Executável do emulador não encontrado: $Emulator. Execute o provisionamento ou verifique a pasta bin/."
}

$Ps2Lock = $null
Push-Location (Split-Path $Emulator)
try {
    if ($Platform -eq 'ps2') {
        $Scratch = Join-Path $BaseDir 'scratch'
        New-Item -ItemType Directory -Path $Scratch -Force | Out-Null
        try {
            $Ps2Lock = [System.IO.File]::Open(
                (Join-Path $Scratch 'pcsx2-launch.lock'), 'OpenOrCreate', 'ReadWrite', 'None'
            )
        } catch [System.IO.IOException] {
            throw "Já há um lançamento de PS2 em execução ou a trava local está indisponível."
        }
        $EmulatorFullPath = (Resolve-Path -LiteralPath $Emulator).Path
        $ActivePcsx2 = Get-Process -Name ([System.IO.Path]::GetFileNameWithoutExtension($Emulator)) `
            -ErrorAction SilentlyContinue | Where-Object Path -EQ $EmulatorFullPath
        if ($ActivePcsx2) {
            throw "Feche o PCSX2 antes de preparar o cartão do jogo."
        }
        $CardArgs = @('ps2-card', '--path', $BaseDir, '--rom', $ResolvedRom, '--apply')
        if ($NewPs2Card) { $CardArgs += '--new-card' }
        & uv run --project $BaseDir --locked retrogame-lab @CardArgs
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }

    Write-Host ">>> Executando $Platform [$ResolvedRom]..." -ForegroundColor Cyan

    # Encapsula argumentos que contêm espaços para evitar fragmentação no Start-Process
    $EscapedArgs = $ArgList | ForEach-Object {
        if ($_ -match '\s' -and $_ -notmatch '^".*"$') {
            "`"$_`""
        } else {
            $_
        }
    }

    $Process = Start-Process -FilePath $Emulator -ArgumentList $EscapedArgs -PassThru

    # Sem identificação confiável da topologia, o escalonador controla a afinidade.

    $Process.WaitForExit()
    if ($Process.ExitCode -ne 0) {
        exit $Process.ExitCode
    }
}
finally {
    if ($Ps2Lock) { $Ps2Lock.Dispose() }
    Pop-Location
}
