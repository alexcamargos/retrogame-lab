[CmdletBinding()]
param (
    [string[]]$Emulators = @("retroarch", "duckstation", "pcsx2", "ppsspp", "dolphin", "flycast", "rpcs3", "xenia", "ryujinx", "nethersx2"),
    [switch]$CheckOnly = $false,
    [switch]$Update = $false,
    [switch]$Force = $false,
    [switch]$ForceTemplates = $false
)

$ErrorActionPreference = "Stop"
$BaseDir = Split-Path -Parent $PSScriptRoot
$BinDir  = Join-Path $BaseDir "bin"
$DataDir = Join-Path $BaseDir "data"
$ApkCacheDir = Join-Path $BaseDir "tools\android_apks"
$TempDir = Join-Path (Join-Path $BaseDir 'scratch') ("downloads_" + [guid]::NewGuid().ToString('N'))
$VersionsFile = Join-Path $BinDir ".versions.json"

if (-not (Test-Path $TempDir)) {
    New-Item -ItemType Directory -Path $TempDir -Force | Out-Null
}

# 1. Localização do 7-Zip para descompactação (.7z e .zip)
$7zExe = $null
$7zCmd = Get-Command "7z.exe" -ErrorAction SilentlyContinue
if (-not $7zCmd) { $7zCmd = Get-Command "7z" -ErrorAction SilentlyContinue }

if ($7zCmd) {
    $7zExe = $7zCmd.Source
} elseif (Test-Path "C:\Program Files\7-Zip\7z.exe") {
    $7zExe = "C:\Program Files\7-Zip\7z.exe"
} elseif (Test-Path "C:\Program Files (x86)\7-Zip\7z.exe") {
    $7zExe = "C:\Program Files (x86)\7-Zip\7z.exe"
}

function Expand-ArchivePortable {
    param (
        [string]$ArchiveFile,
        [string]$DestinationPath
    )

    if (-not (Test-Path $DestinationPath)) {
        New-Item -ItemType Directory -Path $DestinationPath -Force | Out-Null
    }

    if ($7zExe) {
        & $7zExe x -y "-o$DestinationPath" $ArchiveFile | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "Erro ao descompactar '$ArchiveFile' com 7-Zip (código: $LASTEXITCODE)."
        }
    } else {
        if ($ArchiveFile.EndsWith(".zip", [System.StringComparison]::OrdinalIgnoreCase)) {
            Expand-Archive -Path $ArchiveFile -DestinationPath $DestinationPath -Force
        } else {
            throw "7-Zip não encontrado. Necessário para descompactar arquivos .7z. Execute 'winget install 7zip.7zip' ou '.\retrogame bootstrap'."
        }
    }
}

function Flatten-SingleDirectory {
    param (
        [string]$DirectoryPath
    )

    $Items = Get-ChildItem -Path $DirectoryPath -Force
    # Ignora arquivos de controle de portabilidade já criados pelo bootstrap
    $FilteredItems = $Items | Where-Object { $_.Name -notin @("portable.txt", "settings.ini", "PCSX2.ini", "inis", "memstick", "cores", "User") }

    if ($FilteredItems.Count -eq 1 -and $FilteredItems[0].PSIsContainer) {
        $SubDir = $FilteredItems[0].FullName
        Get-ChildItem -Path $SubDir -Force | ForEach-Object {
            $TargetItem = Join-Path $DirectoryPath $_.Name
            if (Test-Path $TargetItem) {
                Remove-Item -Path $TargetItem -Recurse -Force -ErrorAction SilentlyContinue
            }
            Move-Item -Path $_.FullName -Destination $DirectoryPath -Force
        }
        Remove-Item -Path $SubDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Install-StagedFiles {
    param ([string]$Stage, [string]$Destination, [string]$Backup)
    $Journal = [System.Collections.Generic.List[object]]::new()
    try {
        foreach ($File in (Get-ChildItem -LiteralPath $Stage -File -Recurse)) {
            $Relative = [IO.Path]::GetRelativePath($Stage, $File.FullName)
            $Target = Join-Path $Destination $Relative
            # Configurações e dados existentes pertencem ao usuário.
            if ((Test-Path -LiteralPath $Target) -and ($Relative -match '^(?i)(User|memstick|inis|portable)[\\/]' -or $Relative -match '^(?i)(settings\.ini|retroarch\.cfg|emu\.cfg)$')) { continue }
            $Parent = Split-Path -Parent $Target
            $Cursor = $Parent
            while ($Cursor -and $Cursor.Length -ge $Destination.Length) {
                $Existing = Get-Item -LiteralPath $Cursor -Force -ErrorAction SilentlyContinue
                if ($Existing -and ($Existing.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                    throw "Atualização recusada: caminho atravessa junção '$Cursor'."
                }
                if ($Cursor -ieq $Destination) { break }
                $Cursor = Split-Path -Parent $Cursor
            }
            New-Item -ItemType Directory -Path $Parent -Force | Out-Null
            $Old = Join-Path $Backup $Relative
            $HadOld = Test-Path -LiteralPath $Target
            if ($HadOld) {
                New-Item -ItemType Directory -Path (Split-Path -Parent $Old) -Force | Out-Null
                Copy-Item -LiteralPath $Target -Destination $Old -Force
            }
            $Journal.Add([PSCustomObject]@{ Target = $Target; Old = $Old; HadOld = $HadOld })
            Copy-Item -LiteralPath $File.FullName -Destination $Target -Force
        }
    } catch {
        $Failure = $_
        for ($Index = $Journal.Count - 1; $Index -ge 0; $Index--) {
            $Entry = $Journal[$Index]
            try {
                if ($Entry.HadOld) { Copy-Item -LiteralPath $Entry.Old -Destination $Entry.Target -Force }
                elseif (Test-Path -LiteralPath $Entry.Target) { Remove-Item -LiteralPath $Entry.Target -Force }
            } catch {
                $script:PreserveTempOnFailure = $true
                Write-Warning "Restauração falhou para '$($Entry.Target)'; backup preservado em '$Backup'."
            }
        }
        throw $Failure
    }
}

function Install-RetroArchCores {
    param (
        [string]$RetroArchFolder,
        [string[]]$CoreNames = @("snes9x", "mupen64plus_next"),
        [switch]$ForceDownload = $false
    )

    $CoreDir = Join-Path $RetroArchFolder "cores"
    if (-not (Test-Path $CoreDir)) {
        New-Item -ItemType Directory -Path $CoreDir -Force | Out-Null
    }

    foreach ($Core in $CoreNames) {
        $CoreDll = Join-Path $CoreDir "${Core}_libretro.dll"
        if ((Test-Path $CoreDll) -and -not $ForceDownload) {
            Write-Host "Core Libretro '${Core}' já presente em '$CoreDll'." -ForegroundColor Gray
            continue
        }

        Write-Host "Baixando e instalando Core Libretro oficial: ${Core}..." -ForegroundColor Yellow
        $CoreUrl = "https://buildbot.libretro.com/nightly/windows/x86_64/latest/${Core}_libretro.dll.zip"
        $ZipPath = Join-Path $TempDir "${Core}_libretro.dll.zip"

        try {
            Invoke-WebRequest -Uri $CoreUrl -OutFile $ZipPath -MaximumRedirection 10 -UserAgent "Mozilla/5.0"
            Expand-ArchivePortable -ArchiveFile $ZipPath -DestinationPath $CoreDir
            if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force -ErrorAction SilentlyContinue }
            Write-Host ">>> Core '${Core}' instalado com sucesso em '$CoreDir'!" -ForegroundColor Green
        } catch {
            Write-Warning "Falha ao baixar core '${Core}': $($_.Exception.Message)"
        }
    }
}

function Get-InstalledVersionsManifest {
    if (Test-Path $VersionsFile) {
        try {
            $Content = Get-Content $VersionsFile -Raw -ErrorAction SilentlyContinue
            if ($Content) {
                return ($Content | ConvertFrom-Json)
            }
        } catch {
            Write-Warning "Manifesto .versions.json corrompido. Será regerado."
        }
    }
    return [PSCustomObject]@{}
}

function Save-InstalledVersionEntry {
    param (
        [string]$EmuKey,
        [string]$VersionString
    )

    $Manifest = Get-InstalledVersionsManifest
    $Now = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")

    if ($Manifest.PSObject.Properties[$EmuKey]) {
        $Manifest.$EmuKey.version = $VersionString
        $Manifest.$EmuKey.updated_at = $Now
    } else {
        $Manifest | Add-Member -MemberType NoteProperty -Name $EmuKey -Value ([PSCustomObject]@{
            version = $VersionString
            updated_at = $Now
        }) -Force
    }

    $Manifest | ConvertTo-Json -Depth 5 | Set-Content -Path $VersionsFile -Force
}

$Headers = @{ "User-Agent" = "RetroGameLab-Bootstrap/1.0" }

# Normaliza lista de emuladores permitindo separação por vírgula ou array
$ParsedEmulators = @()
foreach ($Entry in $Emulators) {
    if ($Entry -match ",") {
        $ParsedEmulators += ($Entry -split ",") | ForEach-Object { $_.Trim() } | Where-Object { $_ }
    } else {
        $ParsedEmulators += $Entry.Trim()
    }
}
$Emulators = $ParsedEmulators

# Carrega manifesto local
$LocalManifest = Get-InstalledVersionsManifest

Write-Host "=== RetroGame Lab: Gerenciador de Emuladores e Atualizações ===" -ForegroundColor Green

# 2. Resolução Dinâmica de Metadados Remotos
$RemoteCatalog = [ordered]@{}
$MetadataFailures = @()

Write-Host "`n>>> Consultando repositórios e buildbots oficiais..." -ForegroundColor Cyan

foreach ($Emu in $Emulators) {
    $EmuName = $Emu.ToLower().Trim()
    $TargetFolder = Join-Path $BinDir $EmuName

    if ($EmuName -eq "nethersx2") {
        $ExistingExe = Get-ChildItem -Path $ApkCacheDir -Filter "*nether*.apk" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
    } else {
        $ExistingExe = Get-ChildItem -Path $TargetFolder -Filter "*.exe" -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch "updater|setup|unins|vcredist" } |
            Select-Object -First 1
    }

    $InstalledVer = if ($LocalManifest.PSObject.Properties[$EmuName]) {
        $LocalManifest.$EmuName.version
    } elseif ($ExistingExe) {
        "instalado (versão não registrada)"
    } else {
        "não instalado"
    }

    try {
        switch ($EmuName) {
            "duckstation" {
                $Release = Invoke-RestMethod -Uri "https://api.github.com/repos/stenzek/duckstation/releases/latest" -Headers $Headers
                $Asset = $Release.assets | Where-Object { $_.name -match "duckstation-windows-x64-release\.zip" } | Select-Object -First 1
                if (-not $Asset) {
                    $Asset = $Release.assets | Where-Object { $_.name -match "windows.*x64.*zip" } | Select-Object -First 1
                }
                $DateTag = if ($Asset.updated_at -is [System.DateTime]) { 
                    $Asset.updated_at.ToString("yyyy-MM-dd") 
                } elseif ($Asset.updated_at) { 
                    $Asset.updated_at.ToString().Substring(0, 10) 
                } else { 
                    "latest" 
                }
                $RemoteVer = "latest ($DateTag)"
                $RemoteCatalog[$EmuName] = [ordered]@{
                    Name = "DuckStation (PS1)"
                    RemoteVersion = $RemoteVer
                    InstalledVersion = $InstalledVer
                    Url = $Asset.browser_download_url
                    Archive = "duckstation.zip"
                    Type = "zip"
                    ExistingExe = $ExistingExe
                }
            }

            "pcsx2" {
                $Release = Invoke-RestMethod -Uri "https://api.github.com/repos/PCSX2/pcsx2/releases/latest" -Headers $Headers
                $Asset = $Release.assets | Where-Object { $_.name -match "windows-x64-Qt\.7z" -and $_.name -notmatch "symbols" } | Select-Object -First 1
                if (-not $Asset) {
                    $Asset = $Release.assets | Where-Object { $_.name -match "windows.*Qt.*7z" -and $_.name -notmatch "symbols" } | Select-Object -First 1
                }
                $RemoteCatalog[$EmuName] = [ordered]@{
                    Name = "PCSX2 v2.x (PS2)"
                    RemoteVersion = $Release.tag_name
                    InstalledVersion = $InstalledVer
                    Url = $Asset.browser_download_url
                    Archive = "pcsx2.7z"
                    Type = "7z"
                    ExistingExe = $ExistingExe
                }
            }

            "ppsspp" {
                $Release = Invoke-RestMethod -Uri "https://api.github.com/repos/hrydgard/ppsspp/releases/latest" -Headers $Headers
                $Asset = $Release.assets | Where-Object { $_.name -match "Windows-x64\.zip" } | Select-Object -First 1
                if (-not $Asset) {
                    $Asset = $Release.assets | Where-Object { $_.name -match "Windows.*zip" -and $_.name -notmatch "ARM64" } | Select-Object -First 1
                }
                $RemoteCatalog[$EmuName] = [ordered]@{
                    Name = "PPSSPP (PSP)"
                    RemoteVersion = $Release.tag_name
                    InstalledVersion = $InstalledVer
                    Url = $Asset.browser_download_url
                    Archive = "ppsspp.zip"
                    Type = "zip"
                    ExistingExe = $ExistingExe
                }
            }

            "dolphin" {
                $DolphinMeta = Invoke-RestMethod -Uri "https://dolphin-emu.org/update/latest/beta" -Headers $Headers
                $Asset = $DolphinMeta.artifacts | Where-Object { $_.system -eq "Windows x64" } | Select-Object -First 1
                $RemoteCatalog[$EmuName] = [ordered]@{
                    Name = "Dolphin (GameCube/Wii)"
                    RemoteVersion = $DolphinMeta.shortrev
                    InstalledVersion = $InstalledVer
                    Url = $Asset.url
                    Archive = "dolphin.7z"
                    Type = "7z"
                    ExistingExe = $ExistingExe
                }
            }

            "flycast" {
                $Release = Invoke-RestMethod -Uri "https://api.github.com/repos/flyinghead/flycast/releases/latest" -Headers $Headers
                $Asset = $Release.assets | Where-Object { $_.name -match "win64.*\.zip" } | Select-Object -First 1
                $RemoteCatalog[$EmuName] = [ordered]@{
                    Name = "Flycast (Dreamcast)"
                    RemoteVersion = $Release.tag_name
                    InstalledVersion = $InstalledVer
                    Url = $Asset.browser_download_url
                    Archive = "flycast.zip"
                    Type = "zip"
                    ExistingExe = $ExistingExe
                }
            }

            "retroarch" {
                $RaRelease = Invoke-RestMethod -Uri "https://api.github.com/repos/libretro/RetroArch/releases/latest" -Headers $Headers
                $RemoteVer = if ($RaRelease.tag_name) { $RaRelease.tag_name } else { "nightly" }
                $RaUrl = if ($RaRelease.tag_name -match '^v?(\d+\.\d+\.\d+)$') {
                    "https://buildbot.libretro.com/stable/$($Matches[1])/windows/x86_64/RetroArch.7z"
                } else {
                    "https://buildbot.libretro.com/nightly/windows/x86_64/RetroArch.7z"
                }
                $RemoteCatalog[$EmuName] = [ordered]@{
                    Name = "RetroArch (SNES/N64/2D)"
                    RemoteVersion = $RemoteVer
                    InstalledVersion = $InstalledVer
                    Url = $RaUrl
                    Archive = "retroarch.7z"
                    Type = "7z"
                    ExistingExe = $ExistingExe
                }
            }

            "rpcs3" {
                $Release = Invoke-RestMethod -Uri "https://api.github.com/repos/RPCS3/rpcs3-binaries-win/releases/latest" -Headers $Headers
                $Asset = $Release.assets | Where-Object { $_.name -match "win64.*\.7z$" } | Select-Object -First 1
                $RemoteCatalog[$EmuName] = [ordered]@{
                    Name = "RPCS3 (PS3 - Windows)"
                    RemoteVersion = $Release.tag_name
                    InstalledVersion = $InstalledVer
                    Url = $Asset.browser_download_url
                    Archive = "rpcs3.7z"
                    Type = "7z"
                    ExistingExe = $ExistingExe
                }
            }

            "xenia" {
                $Release = Invoke-RestMethod -Uri "https://api.github.com/repos/xenia-canary/xenia-canary-releases/releases/latest" -Headers $Headers
                $Asset = $Release.assets | Where-Object { $_.name -match "xenia_canary\.zip$" } | Select-Object -First 1
                if (-not $Asset) {
                    $Asset = $Release.assets | Where-Object { $_.name -match "xenia.*\.zip$" } | Select-Object -First 1
                }
                $RemoteCatalog[$EmuName] = [ordered]@{
                    Name = "Xenia (Xbox 360 - Windows)"
                    RemoteVersion = $Release.tag_name
                    InstalledVersion = $InstalledVer
                    Url = $Asset.browser_download_url
                    Archive = "xenia.zip"
                    Type = "zip"
                    ExistingExe = $ExistingExe
                }
            }

            "ryujinx" {
                $Release = Invoke-RestMethod -Uri "https://git.ryujinx.app/api/v1/repos/Ryubing/Ryujinx/releases/latest" -Headers $Headers
                $Asset = $Release.assets | Where-Object { $_.name -match "win_x64\.zip$" } | Select-Object -First 1
                if (-not $Asset) {
                    $Asset = $Release.assets | Where-Object { $_.name -match "windows.*x64.*\.zip$" } | Select-Object -First 1
                }
                $RemoteCatalog[$EmuName] = [ordered]@{
                    Name = "Ryujinx (Switch - Windows)"
                    RemoteVersion = $Release.tag_name
                    InstalledVersion = $InstalledVer
                    Url = $Asset.browser_download_url
                    Archive = "ryujinx.zip"
                    Type = "zip"
                    ExistingExe = $ExistingExe
                }
            }

            "nethersx2" {
                $Release = Invoke-RestMethod -Uri "https://api.github.com/repos/Trixarian/NetherSX2-classic/releases/latest" -Headers $Headers
                $Asset = $Release.assets | Where-Object { $_.name -match "\.apk$" } | Select-Object -First 1
                if (-not $Asset) {
                    throw "Nenhum arquivo .apk encontrado na release '$($Release.tag_name)' de Trixarian/NetherSX2-classic."
                }
                $RemoteCatalog[$EmuName] = [ordered]@{
                    Name = "NetherSX2 Classic (PS2 - Android APK)"
                    RemoteVersion = $Release.tag_name
                    InstalledVersion = $InstalledVer
                    Url = $Asset.browser_download_url
                    Archive = $Asset.name
                    Type = "apk"
                    ExistingExe = $ExistingExe
                }
            }
        }
        if ($RemoteCatalog.Contains($EmuName) -and -not $RemoteCatalog[$EmuName].Url) {
            $RemoteCatalog.Remove($EmuName)
            throw "URL de download ausente nos metadados remotos de '$EmuName'."
        }
    } catch {
        Write-Warning "Falha ao obter metadados de '$EmuName': $($_.Exception.Message)"
        $MetadataFailures += $EmuName
    }
}

# 3. Exibição da Tabela de Auditoria de Versões
Write-Host "`nStatus Comparativo de Versões:" -ForegroundColor Cyan
$Report = @()
$UpdatesAvailable = 0
$PendingInstall = 0

foreach ($Key in $RemoteCatalog.Keys) {
    $Info = $RemoteCatalog[$Key]
    $Status = "Atualizado"
    $NeedsWork = $false

    if (-not $Info.ExistingExe) {
        $Status = "Não Instalado"
        $NeedsWork = $true
        $PendingInstall++
    } elseif ($Info.InstalledVersion -eq "instalado (versão não registrada)") {
        $Status = "Versão instalada desconhecida"
        $NeedsWork = $true
        $PendingInstall++
    } elseif ($Info.InstalledVersion -ne $Info.RemoteVersion) {
        $Status = "Atualização Disponível"
        $NeedsWork = $true
        $UpdatesAvailable++
    }

    $Info["Status"] = $Status
    $Info["NeedsWork"] = $NeedsWork

    $Report += [PSCustomObject]@{
        "Emulador"         = $Info.Name
        "Versão Instalada" = $Info.InstalledVersion
        "Versão Remota"    = $Info.RemoteVersion
        "Status"           = $Status
    }
}

$Report | Format-Table -AutoSize | Out-String | Write-Host -ForegroundColor Gray

# Se foi solicitado apenas checagem, exibe orientações e encerra
if ($CheckOnly) {
    if ($MetadataFailures.Count -gt 0) {
        Write-Error "Não foi possível consultar metadados remotos de: $($MetadataFailures -join ', ')"
    }
    if ($UpdatesAvailable -gt 0) {
        Write-Host "Há $UpdatesAvailable emulador(es) com atualização disponível!" -ForegroundColor Yellow
        Write-Host "Para atualizar, execute: .\retrogame update-emulators`n" -ForegroundColor Cyan
    } elseif ($PendingInstall -gt 0) {
        Write-Host "Há $PendingInstall emulador(es) pendente(s) de instalação ou registro de versão." -ForegroundColor Yellow
        Write-Host "Para provisionar, execute: .\retrogame download-emulators`n" -ForegroundColor Cyan
    } else {
        Write-Host "Todos os emuladores instalados estão na versão mais recente homologada.`n" -ForegroundColor Green
    }
    exit 0
}

# 4. Execução de Download / Atualização
Write-Host "`n>>> Processando instalação/atualização de emuladores..." -ForegroundColor Cyan
$FailedEmulators = @()
$PreserveTempOnFailure = $false

foreach ($EmuName in $RemoteCatalog.Keys) {
    $Info = $RemoteCatalog[$EmuName]
    $TargetFolder = Join-Path $BinDir $EmuName

    $ShouldDownload = $false
    if ($Force) {
        $ShouldDownload = $true
    } elseif ($Update) {
        if ($Info.NeedsWork) { $ShouldDownload = $true }
    } else {
        # Modo padrão de download-emulators: instala se faltar, atualiza se versão não registrada ou desatualizada
        if ($Info.NeedsWork) { $ShouldDownload = $true }
    }

    if (-not $ShouldDownload) {
        Write-Host "`n--- ${EmuName}: Já está na versão mais recente ($($Info.InstalledVersion)) ---" -ForegroundColor Gray
        if ($EmuName -eq "retroarch") {
            Install-RetroArchCores -RetroArchFolder $TargetFolder
        }
        continue
    }

    Write-Host "`n--- Processando: $EmuName ($($Info.Status)) ---" -ForegroundColor Yellow
    $ArchiveFile = Join-Path $TempDir $Info.Archive

    try {
        if ($Info.Type -eq "apk") {
            if (-not (Test-Path $ApkCacheDir)) {
                New-Item -ItemType Directory -Path $ApkCacheDir -Force | Out-Null
            }
            $TargetApk = Join-Path $ApkCacheDir $Info.Archive
            Write-Host "Baixando $($Info.Name) ($($Info.RemoteVersion))..." -ForegroundColor Cyan
            Invoke-WebRequest -Uri $Info.Url -OutFile $ArchiveFile -MaximumRedirection 10 -UserAgent "Mozilla/5.0"
            if (-not (Test-Path $ArchiveFile) -or (Get-Item $ArchiveFile).Length -lt 1024) {
                throw "Download do APK '$($Info.Archive)' falhou ou resultou em arquivo inválido."
            }
            Move-Item -Path $ArchiveFile -Destination $TargetApk -Force
        } else {
            Write-Host "Baixando $($Info.Name) ($($Info.RemoteVersion))..." -ForegroundColor Cyan
            Invoke-WebRequest -Uri $Info.Url -OutFile $ArchiveFile -MaximumRedirection 10 -UserAgent "Mozilla/5.0"
            $HeadBytes = Get-Content -Path $ArchiveFile -AsByteStream -TotalCount 64 -ErrorAction SilentlyContinue
            $HeadText = if ($HeadBytes) { [System.Text.Encoding]::UTF8.GetString($HeadBytes).TrimStart() } else { "" }
            if ($HeadText -match "^(?i)(<!doctype|<html)") {
                Remove-Item -Path $ArchiveFile -Force -ErrorAction SilentlyContinue
                throw "O servidor retornou uma página HTML (possível verificação anti-bot) em vez do arquivo binário. Baixe manualmente pelo navegador em '$($Info.Url)' e extraia em '$TargetFolder'."
            }
            $Stage = Join-Path $TempDir "stage_$EmuName"
            $Backup = Join-Path $TempDir "backup_$EmuName"
            if (Test-Path -LiteralPath $Stage) { throw "Área temporária já existe: $Stage" }
            Expand-ArchivePortable -ArchiveFile $ArchiveFile -DestinationPath $Stage
            Flatten-SingleDirectory -DirectoryPath $Stage
            $ExpectedExe = switch ($EmuName) {
                'retroarch' { 'retroarch*.exe' } 'duckstation' { 'duckstation*.exe' }
                'pcsx2' { 'pcsx2*.exe' } 'ppsspp' { 'PPSSPP*.exe' }
                'dolphin' { 'Dolphin*.exe' } 'flycast' { 'flycast*.exe' }
                'rpcs3' { 'rpcs3*.exe' } 'xenia' { 'xenia*.exe' } 'ryujinx' { 'Ryujinx*.exe' }
            }
            if (-not (Get-ChildItem -LiteralPath $Stage -Filter $ExpectedExe -File -Recurse | Where-Object { $_.Name -notmatch 'updater|setup|unins' } | Select-Object -First 1)) {
                throw "Executável esperado ausente no arquivo de $EmuName."
            }
            Install-StagedFiles -Stage $Stage -Destination $TargetFolder -Backup $Backup

            # Marcadores de portabilidade e ações específicas
            $TplConfigDir = Join-Path $BaseDir "templates\config"
            if ($EmuName -in @("duckstation", "pcsx2", "dolphin", "xenia", "rpcs3")) {
                New-Item -ItemType File -Path (Join-Path $TargetFolder "portable.txt") -Force | Out-Null
                if ($EmuName -eq "dolphin") {
                    $DolphinUserCfg = Join-Path $TargetFolder "User\Config"
                    if (-not (Test-Path $DolphinUserCfg)) { New-Item -ItemType Directory -Path $DolphinUserCfg -Force | Out-Null }
                    $DolphinTpl = Join-Path $TplConfigDir "Dolphin.ini"
                    $DolphinIniDest = Join-Path $DolphinUserCfg "Dolphin.ini"
                    if ((Test-Path $DolphinTpl) -and (-not (Test-Path $DolphinIniDest) -or $ForceTemplates)) {
                        Copy-Item $DolphinTpl $DolphinIniDest -Force
                    }
                } elseif ($EmuName -eq "duckstation") {
                    $DuckTpl = Join-Path $TplConfigDir "duckstation_settings.ini"
                    $DuckDest = Join-Path $TargetFolder "settings.ini"
                    if ((Test-Path $DuckTpl) -and (-not (Test-Path $DuckDest) -or $ForceTemplates)) {
                        Copy-Item $DuckTpl $DuckDest -Force
                    }
                } elseif ($EmuName -eq "pcsx2") {
                    $Pcsx2Inis = Join-Path $TargetFolder "inis"
                    if (-not (Test-Path $Pcsx2Inis)) { New-Item -ItemType Directory -Path $Pcsx2Inis -Force | Out-Null }
                    $Pcsx2Tpl = Join-Path $TplConfigDir "PCSX2.ini"
                    $Pcsx2Dest = Join-Path $Pcsx2Inis "PCSX2.ini"
                    if ((Test-Path $Pcsx2Tpl) -and (-not (Test-Path $Pcsx2Dest) -or $ForceTemplates)) {
                        Copy-Item $Pcsx2Tpl $Pcsx2Dest -Force
                    }
                }
            } elseif ($EmuName -eq "ryujinx") {
                $RyujinxPortable = Join-Path $TargetFolder "portable"
                if (-not (Test-Path $RyujinxPortable)) { New-Item -ItemType Directory -Path $RyujinxPortable -Force | Out-Null }
            } elseif ($EmuName -eq "ppsspp") {
                $PpssppMemstick = Join-Path $TargetFolder "memstick"
                New-Item -ItemType Directory -Path $PpssppMemstick -Force | Out-Null
            } elseif ($EmuName -eq "flycast") {
                $FlycastTpl = Join-Path $TplConfigDir "emu.cfg"
                $FlycastDest = Join-Path $TargetFolder "emu.cfg"
                if ((Test-Path $FlycastTpl) -and (-not (Test-Path $FlycastDest) -or $ForceTemplates)) {
                    Copy-Item $FlycastTpl $FlycastDest -Force
                }
            } elseif ($EmuName -eq "retroarch") {
                $RaTpl = Join-Path $TplConfigDir "retroarch.cfg"
                $RaDest = Join-Path $TargetFolder "retroarch.cfg"
                if ((Test-Path $RaTpl) -and (-not (Test-Path $RaDest) -or $ForceTemplates)) {
                    Copy-Item $RaTpl $RaDest -Force
                }
                $N64Tpl = Join-Path $TplConfigDir "Mupen64Plus-Next.cfg"
                $N64Dir = Join-Path $TargetFolder "config\Mupen64Plus-Next"
                $N64Dest = Join-Path $N64Dir "Mupen64Plus-Next.cfg"
                if ((Test-Path $N64Tpl) -and (-not (Test-Path $N64Dest) -or $ForceTemplates)) {
                    New-Item -ItemType Directory -Path $N64Dir -Force | Out-Null
                    Copy-Item $N64Tpl $N64Dest -Force
                }
                Install-RetroArchCores -RetroArchFolder $TargetFolder -ForceDownload:$Force
            }
        }

        # Registra a versão instalada no manifesto local
        Save-InstalledVersionEntry -EmuKey $EmuName -VersionString $Info.RemoteVersion
        Write-Host ">>> $($Info.Name) atualizado para $($Info.RemoteVersion) com sucesso!" -ForegroundColor Green

    } catch {
        Write-Warning "Falha ao processar o emulador '$EmuName': $($_.Exception.Message)"
        $FailedEmulators += $EmuName
    }
}

# 5. Limpeza de arquivos temporários de download
if ((Test-Path $TempDir) -and -not $PreserveTempOnFailure) {
    Remove-Item -Path $TempDir -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host "`n=== Verificação Final dos Executáveis em bin/ e APKs ===" -ForegroundColor Green
$UpdatedManifest = Get-InstalledVersionsManifest
foreach ($Emu in @("retroarch", "duckstation", "pcsx2", "ppsspp", "dolphin", "flycast", "rpcs3", "xenia", "ryujinx", "nethersx2")) {
    $Ver = if ($UpdatedManifest.PSObject.Properties[$Emu]) { $UpdatedManifest.$Emu.version } else { "presente" }

    if ($Emu -eq "nethersx2") {
        $Apk = Get-ChildItem -Path $ApkCacheDir -Filter "*nether*.apk" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
        if ($Apk) {
            Write-Host "  [OK] $Emu ($Ver) -> $($Apk.Name) (Android APK)" -ForegroundColor Green
        } else {
            Write-Host "  [PENDENTE] $Emu -> Nenhum APK encontrado em '$ApkCacheDir'" -ForegroundColor Yellow
        }
        continue
    }

    $Folder = Join-Path $BinDir $Emu
    $Exe = Get-ChildItem -Path $Folder -Filter "*.exe" -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notmatch "updater|setup|unins|vcredist" } |
        Select-Object -First 1

    if ($Exe) {
        if ($Emu -eq "retroarch") {
            $CoreSnes = Join-Path $Folder "cores\snes9x_libretro.dll"
            $CoreN64  = Join-Path $Folder "cores\mupen64plus_next_libretro.dll"
            $SnesOk   = if (Test-Path $CoreSnes) { "snes9x: OK" } else { "snes9x: ausente" }
            $N64Ok    = if (Test-Path $CoreN64) { "mupen64plus: OK" } else { "mupen64plus: ausente" }
            Write-Host "  [OK] $Emu ($Ver) -> $($Exe.Name) (Cores: $SnesOk, $N64Ok)" -ForegroundColor Green
        } else {
            Write-Host "  [OK] $Emu ($Ver) -> $($Exe.Name)" -ForegroundColor Green
        }
    } else {
        Write-Host "  [PENDENTE] $Emu -> Nenhum executável encontrado em '$Folder'" -ForegroundColor Yellow
    }
}

if ($FailedEmulators.Count -gt 0) {
    Write-Error "Falha no download/atualização de: $($FailedEmulators -join ', ')"
}
