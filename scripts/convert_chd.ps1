[CmdletBinding()]
param (
    [Parameter(Mandatory = $true)]
    [string]$SourceDirectory,

    [ValidateSet("cd", "dvd", "auto")]
    [string]$MediaType = "auto"
)

$ErrorActionPreference = "Stop"
$BaseDir = Split-Path -Parent $PSScriptRoot
$Chdman = Join-Path $BaseDir "tools\chdman.exe"

if (-not (Test-Path $Chdman)) {
    # Fallback transparente para chdman presente no PATH do sistema
    $ChdmanCmd = Get-Command "chdman.exe" -ErrorAction SilentlyContinue
    if (-not $ChdmanCmd) {
        $ChdmanCmd = Get-Command "chdman" -ErrorAction SilentlyContinue
    }
    if ($ChdmanCmd) {
        $Chdman = $ChdmanCmd.Source
    } else {
        Write-Error "chdman.exe não encontrado em tools\ nem no PATH do sistema. Copie chdman.exe (do pacote MAME) para tools\ ou adicione-o ao PATH."
    }
}

if (-not (Test-Path -LiteralPath $SourceDirectory -PathType Container)) {
    Write-Error "Diretório de origem não encontrado: $SourceDirectory"
}

function Get-TrackPaths {
    param ([System.IO.FileInfo]$Descriptor)

    $Pattern = if ($Descriptor.Extension -eq '.cue') {
        '^\s*FILE\s+(?:"([^"]+)"|(\S+))\s+\S+'
    } else {
        '^\s*\d+\s+\d+\s+\d+\s+\d+\s+(?:"([^"]+)"|(\S+))'
    }
    $TrackPaths = foreach ($Line in Get-Content -LiteralPath $Descriptor.FullName) {
        if ($Line -match $Pattern) {
            $TrackName = if ($Matches[1]) { $Matches[1] } else { $Matches[2] }
            [System.IO.Path]::GetFullPath($TrackName, $Descriptor.DirectoryName)
        }
    }
    if (-not $TrackPaths) {
        throw "Nenhuma faixa encontrada no descritor '$($Descriptor.FullName)'."
    }
    $TrackPaths | Select-Object -Unique
}

function Test-DolphinDisc {
    param ([string]$Path)

    # O magic de Wii fica em 0x18 e o de GameCube em 0x1c.
    # Faixas com setores brutos podem preceder o cabeçalho por 16 ou 24 bytes.
    $Reader = [System.IO.BinaryReader]::new([System.IO.File]::OpenRead($Path))
    try {
        $Bytes = $Reader.ReadBytes(56)
    } finally {
        $Reader.Dispose()
    }
    $Offsets = @(0)
    if (
        $Bytes.Length -ge 16 -and
        [BitConverter]::ToString($Bytes, 0, 12) -eq '00-FF-FF-FF-FF-FF-FF-FF-FF-FF-FF-00'
    ) {
        if ($Bytes[15] -eq 1) { $Offsets += 16 }
        if ($Bytes[15] -eq 2) { $Offsets += 24 }
    }
    foreach ($Offset in $Offsets) {
        if (
            ($Bytes.Length -ge ($Offset + 28) -and
                [BitConverter]::ToString($Bytes, $Offset + 24, 4) -eq '5D-1C-9E-A3') -or
            ($Bytes.Length -ge ($Offset + 32) -and
                [BitConverter]::ToString($Bytes, $Offset + 28, 4) -eq 'C2-33-9F-3D')
        ) {
            return $true
        }
    }
    return $false
}

function Get-SourceHashes {
    param ([string[]]$Paths)

    foreach ($Path in $Paths) {
        (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    }
}

function Assert-VerifiedChd {
    param ([string]$Path)

    $Result = (& $Chdman verify -i $Path 2>&1 | Out-String)
    # O chdman também devolve zero quando não há checksum ou o SHA-1 diverge.
    if (
        $LASTEXITCODE -ne 0 -or
        $Result -notmatch '(?m)^Overall SHA1 verification successful!\s*$'
    ) {
        throw "Falha na verificação do CHD '$Path'. $($Result.Trim())"
    }
}

function Get-ChdSha1 {
    param ([string]$Path)

    $Info = (& $Chdman info -i $Path 2>&1 | Out-String)
    if ($LASTEXITCODE -ne 0 -or $Info -notmatch '(?m)^SHA1:\s+([0-9a-f]{40})\s*$') {
        throw "Não foi possível ler o SHA-1 do CHD '$Path'."
    }
    return $Matches[1]
}

# Localiza candidatos válidos para conversão preservando a integridade de faixas multi-track
$Candidates = Get-ChildItem -LiteralPath $SourceDirectory -File -Recurse | Where-Object {
    $Ext = $_.Extension.ToLower()
    $Dir = $_.DirectoryName

    # Previne corrupção e CHDs órfãos: se for .bin, verifica se há descritor .cue/.gdi associado na pasta
    if ($Ext -eq ".bin") {
        $HasDescriptor = Get-ChildItem -LiteralPath $Dir -File | Where-Object {
            $_.Extension -in @('.cue', '.gdi')
        } | Select-Object -First 1
        if (-not $HasDescriptor) {
            Write-Warning "Ignorando $($_.Name): arquivo .bin sem descritor .cue/.gdi associado."
        }
    }

    return ($Ext -in @('.cue', '.gdi', '.iso'))
}

$Conversions = @()
$OutputPaths = @{}
foreach ($File in $Candidates) {
    $Ext = $File.Extension.ToLowerInvariant()
    $DescriptorHash = $null
    $Images = if ($Ext -eq '.iso') {
        $File.FullName
    } else {
        $DescriptorHash = (Get-FileHash -LiteralPath $File.FullName).Hash
        Get-TrackPaths $File
    }
    $DolphinImages = $Images | Where-Object { Test-DolphinDisc $_ } | Select-Object -First 1
    if ($DolphinImages) {
        Write-Warning "Ignorando '$($File.Name)': imagem de GameCube/Wii. Use RVZ via Dolphin."
        continue
    }

    # Higieniza o nome do arquivo de saída (converte para minúsculas, substitui espaços por '_' e remove aspas e caracteres especiais)
    $BaseName = [System.IO.Path]::GetFileNameWithoutExtension($File.FullName).ToLower()
    $SanitizedBase = $BaseName -replace '[''"`~^!?\:;*<>|#]', ""
    $SanitizedBase = $SanitizedBase -replace "\s+", "_"
    $SanitizedBase = $SanitizedBase -replace "_+", "_"
    $SanitizedBase = $SanitizedBase.Trim("_")
    if (-not $SanitizedBase) {
        $SanitizedBase = "unnamed"
    }

    $OutFile = Join-Path $File.DirectoryName "$SanitizedBase.chd"
    if ($MediaType -eq 'auto' -and $Ext -eq '.iso') {
        throw "Tipo de mídia ambíguo para '$($File.FullName)'. Informe -MediaType cd ou dvd."
    }
    if ($MediaType -eq 'dvd' -and $Ext -ne '.iso') {
        throw "DVD exige ISO de dados, não '$($File.Name)'."
    }
    $Command = if ($MediaType -eq 'dvd') { 'createdvd' } else { 'createcd' }
    $OutputKey = $OutFile.ToLowerInvariant()
    if ($OutputPaths.ContainsKey($OutputKey)) {
        throw "Colisão de saída entre '$($OutputPaths[$OutputKey])' e '$($File.FullName)': $OutFile"
    }
    $OutputPaths[$OutputKey] = $File.FullName
    if (Test-Path -LiteralPath $OutFile -PathType Container) {
        throw "O destino do CHD já é um diretório: $OutFile"
    }
    $Conversions += [PSCustomObject]@{
        File     = $File
        Inputs   = @($File.FullName) + @($Images | Where-Object { $_ -ne $File.FullName })
        DescriptorHash = $DescriptorHash
        OutFile  = $OutFile
        Command  = $Command
        Existing = Test-Path -LiteralPath $OutFile -PathType Leaf
    }
}

foreach ($Conversion in ($Conversions | Sort-Object -Property Existing -Descending -Stable)) {
    $File = $Conversion.File
    $OutFile = $Conversion.OutFile
    $Command = $Conversion.Command
    $RecordPath = "$OutFile.retrogame.json"
    $SourceHashes = @(Get-SourceHashes $Conversion.Inputs)
    if ($Conversion.DescriptorHash -and $Conversion.DescriptorHash -ne $SourceHashes[0]) {
        throw "O descritor mudou durante a preparação: $($File.FullName)"
    }
    $Existing = Test-Path -LiteralPath $OutFile -PathType Leaf
    if ($Existing -and (Test-Path -LiteralPath $RecordPath -PathType Leaf)) {
        $RecordText = Get-Content -Raw -LiteralPath $RecordPath
        try {
            $Record = $RecordText | ConvertFrom-Json -ErrorAction Stop
        } catch [System.Management.Automation.RuntimeException], [System.ArgumentException] {
            Write-Warning "Registro de conversão inválido: $RecordPath"
            $Record = $null
        }
        if (
            $Record.version -eq 1 -and $Record.command -eq $Command -and
            ($Record.source_hashes -join ',') -eq ($SourceHashes -join ',') -and
            (Get-FileHash -LiteralPath $OutFile -Algorithm SHA256).Hash -eq $Record.chd_sha256
        ) {
            Write-Host ">>> CHD já verificado para esta origem: $OutFile" -ForegroundColor Green
            continue
        }
    }

    $TempId = [Guid]::NewGuid().ToString('N')
    $TempOut = "$OutFile.partial_$TempId"
    $TempRecord = "$RecordPath.partial_$TempId"
    try {
        if ($Existing) {
            $ChdHash = (Get-FileHash -LiteralPath $OutFile -Algorithm SHA256).Hash
            Assert-VerifiedChd $OutFile
            Write-Host ">>> Comparando CHD existente com '$($File.Name)'..." -ForegroundColor Cyan
        } else {
            Write-Host ">>> Comprimindo ($Command): $($File.Name) -> $(Split-Path $OutFile -Leaf)" -ForegroundColor Cyan
        }
        & $Chdman $Command -i $File.FullName -o $TempOut
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $TempOut -PathType Leaf)) {
            throw "Falha ao converter '$($File.Name)' (código: $LASTEXITCODE)."
        }
        Assert-VerifiedChd $TempOut
        if ((@(Get-SourceHashes $Conversion.Inputs) -join ',') -ne ($SourceHashes -join ',')) {
            throw "Os arquivos de origem mudaram durante a conversão de '$($File.Name)'."
        }
        if ($Existing) {
            if ((Get-ChdSha1 $OutFile) -ne (Get-ChdSha1 $TempOut)) {
                throw "CHD existente diverge da origem atual: $OutFile"
            }
            if ((Get-FileHash -LiteralPath $OutFile -Algorithm SHA256).Hash -ne $ChdHash) {
                throw "O CHD existente foi modificado durante a comparação: $OutFile"
            }
        } else {
            $ChdHash = (Get-FileHash -LiteralPath $TempOut -Algorithm SHA256).Hash
        }

        @{
            version       = 1
            command       = $Command
            source_hashes = $SourceHashes
            chd_sha256    = $ChdHash
        } | ConvertTo-Json -Compress | Set-Content -LiteralPath $TempRecord -Encoding utf8
        if (-not $Existing) {
            [System.IO.File]::Move($TempOut, $OutFile)
        }
        [System.IO.File]::Move($TempRecord, $RecordPath, $true)
    } finally {
        foreach ($Temporary in @($TempOut, $TempRecord)) {
            if (Test-Path -LiteralPath $Temporary) {
                Remove-Item -LiteralPath $Temporary -Force
            }
        }
    }
}
