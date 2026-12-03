"""Testes isolados dos caminhos críticos dos scripts PowerShell no Windows."""

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or shutil.which("pwsh") is None,
    reason="Requer Windows e PowerShell Core",
)


@pytest.fixture
def chd_converter(
    tmp_path: Path,
) -> tuple[Callable[..., subprocess.CompletedProcess[str]], Path, Path]:
    """Fornece o conversor com um chdman isolado e registro de invocações.

    Args:
        tmp_path: Diretório de teste.

    Returns:
        Função para executar o script, diretório de mídia e caminho do registro.
    """
    script_dir = tmp_path / "project" / "scripts"
    script_dir.mkdir(parents=True)
    script = script_dir / "convert_chd.ps1"
    shutil.copy2(ROOT / "scripts" / "convert_chd.ps1", script)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "chdman.ps1").write_text(
        """param($Command, $i, $o)
Add-Content -LiteralPath $env:RETRO_TEST_LOG -Value $Command
switch ($Command) {
    verify {
        if ((Get-Content -Raw -LiteralPath $i) -match '^create') {
            'Overall SHA1 verification successful!'
        } else {
            'No verification to be done; CHD has no checksum'
        }
    }
    info { "SHA1: $((Get-FileHash -LiteralPath $i -Algorithm SHA1).Hash)" }
    default {
        $Hash = (Get-FileHash -LiteralPath $i).Hash
        Set-Content -LiteralPath $o -Value "$Command $Hash"
    }
}
$global:LASTEXITCODE = 0
""",
        encoding="utf-8",
    )
    media = tmp_path / "media [original]"
    media.mkdir()
    log = tmp_path / "calls.txt"
    env = os.environ.copy()
    env["PATH"] = str(fake_bin) + os.pathsep + env["PATH"]
    env["RETRO_TEST_LOG"] = str(log)

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        """Executa a cópia isolada do conversor.

        Args:
            *args: Opções adicionais do script.

        Returns:
            Resultado do subprocesso.
        """
        return subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-File",
                str(script),
                "-SourceDirectory",
                str(media),
                *args,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
        )

    return run, media, log


def test_convert_chd_resumes_verified_outputs(
    chd_converter: tuple[Callable[..., subprocess.CompletedProcess[str]], Path, Path],
) -> None:
    """Retoma uma conversão, valida CHD legado e recusa uma origem diferente.

    Args:
        chd_converter: Conversor e arquivos isolados para o teste.
    """
    run, media, log = chd_converter
    source = media / "Game.iso"
    source.write_bytes(b"test")
    assert run().returncode != 0
    assert not log.exists()
    result = run("-MediaType", "dvd")
    assert result.returncode == 0, result.stderr
    assert log.read_text().splitlines() == ["createdvd", "verify"]
    existing = media / "game.chd"
    original = existing.read_bytes()
    (media / "game.chd.partial_previous").write_bytes(b"partial")
    (media / "Next.iso").write_bytes(b"another disc")

    result = run("-MediaType", "dvd")
    assert result.returncode == 0, result.stderr
    assert log.read_text().splitlines() == ["createdvd", "verify"] * 2
    assert (media / "next.chd").is_file()
    assert existing.read_bytes() == original

    receipt = media / "game.chd.retrogame.json"
    receipt.unlink()
    result = run("-MediaType", "dvd")
    assert result.returncode == 0, result.stderr
    assert receipt.is_file()
    assert log.read_text().splitlines()[-5:] == [
        "verify",
        "createdvd",
        "verify",
        "info",
        "info",
    ]

    source.write_bytes(b"different image")
    result = run("-MediaType", "dvd")
    assert result.returncode != 0
    assert "diverge da origem atual" in result.stderr
    assert existing.read_bytes() == original


def test_convert_chd_rejects_dolphin_discs_by_header(
    chd_converter: tuple[Callable[..., subprocess.CompletedProcess[str]], Path, Path],
) -> None:
    """Detecta GameCube e Wii pelo cabeçalho, inclusive em faixa CD bruta.

    Args:
        chd_converter: Conversor e arquivos isolados para o teste.
    """
    run, media, log = chd_converter
    (media / "Unlabeled.iso").write_bytes(bytes(0x18) + bytes.fromhex("5D1C9EA3"))
    raw_sector = b"\x00" + b"\xff" * 10 + b"\x00" + b"\x00" * 3 + b"\x01"
    (media / "Track 01.bin").write_bytes(raw_sector + bytes(0x1C) + bytes.fromhex("C2339F3D"))
    (media / "Tracks.cue").write_text(
        'FILE "Track 01.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n',
        encoding="utf-8",
    )
    named_wii = media / "wii"
    named_wii.mkdir()
    (named_wii / "Dvd.iso").write_bytes(b"valid for the stub")

    result = run("-MediaType", "dvd")
    assert result.returncode == 0, result.stderr
    assert log.read_text().splitlines() == ["createdvd", "verify"]
    assert (named_wii / "dvd.chd").is_file()
    assert {item.name for item in media.rglob("*.chd")} == {"dvd.chd"}


def test_convert_chd_refuses_existing_file_without_checksum(
    chd_converter: tuple[Callable[..., subprocess.CompletedProcess[str]], Path, Path],
) -> None:
    """Recusa CHD cujo verificador retorna zero sem validar o checksum.

    Args:
        chd_converter: Conversor e arquivos isolados para o teste.
    """
    run, media, log = chd_converter
    (media / "Movie.iso").write_bytes(b"raw")
    existing = media / "movie.chd"
    existing.write_bytes(b"unchecked")

    result = run("-MediaType", "dvd")
    assert result.returncode != 0
    assert "Falha na verificação do CHD" in result.stderr
    assert log.read_text().splitlines() == ["verify"]
    assert existing.read_bytes() == b"unchecked"


def test_staged_install_rolls_back_if_a_later_file_cannot_be_installed(tmp_path: Path) -> None:
    """Restaura arquivos anteriores quando uma junção bloqueia a aplicação."""
    stage = tmp_path / "stage"
    destination = tmp_path / "destination"
    backup = tmp_path / "backup"
    (stage / "zlink").mkdir(parents=True)
    destination.mkdir()
    (stage / "a.txt").write_text("new", encoding="utf-8")
    (stage / "zlink" / "file.txt").write_text("new", encoding="utf-8")
    (destination / "a.txt").write_text("old", encoding="utf-8")
    external = tmp_path / "external"
    external.mkdir()
    env = os.environ.copy()
    env.update(
        RETRO_TEST_SCRIPT=str(ROOT / "scripts" / "download_emulators.ps1"),
        RETRO_TEST_STAGE=str(stage),
        RETRO_TEST_DEST=str(destination),
        RETRO_TEST_BACKUP=str(backup),
        RETRO_TEST_EXTERNAL=str(external),
    )
    command = r"""
$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:RETRO_TEST_SCRIPT, [ref]$tokens, [ref]$errors)
$fn = $ast.Find({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -eq 'Install-StagedFiles'
}, $true)
Invoke-Expression $fn.Extent.Text
New-Item -ItemType Junction -Path (Join-Path $env:RETRO_TEST_DEST 'zlink') `
    -Target $env:RETRO_TEST_EXTERNAL | Out-Null
try {
    Install-StagedFiles $env:RETRO_TEST_STAGE $env:RETRO_TEST_DEST $env:RETRO_TEST_BACKUP
    exit 2
} catch {
    if ((Get-Content -Raw (Join-Path $env:RETRO_TEST_DEST 'a.txt')) -ne 'old') { exit 3 }
    if (Test-Path (Join-Path $env:RETRO_TEST_EXTERNAL 'file.txt')) { exit 4 }
}
"""
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_junction_repair_preserves_existing_old_saves(tmp_path: Path) -> None:
    """Recusa desviar uma junção se o destino anterior ainda existir."""
    old = tmp_path / "old"
    new = tmp_path / "new"
    missing = tmp_path / "missing"
    old.mkdir()
    new.mkdir()
    missing.mkdir()
    (old / "save.dat").write_text("progress", encoding="utf-8")
    link = tmp_path / "link"
    env = os.environ.copy()
    env.update(
        RETRO_TEST_SCRIPT=str(ROOT / "scripts" / "bootstrap.ps1"),
        RETRO_TEST_OLD=str(old),
        RETRO_TEST_NEW=str(new),
        RETRO_TEST_LINK=str(link),
        RETRO_TEST_MISSING=str(missing),
    )
    command = r"""
$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:RETRO_TEST_SCRIPT, [ref]$tokens, [ref]$errors)
$fn = $ast.Find({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -eq 'Ensure-SaveJunction'
}, $true)
Invoke-Expression $fn.Extent.Text
New-Item -ItemType Junction -Path $env:RETRO_TEST_LINK -Target $env:RETRO_TEST_OLD | Out-Null
try { Ensure-SaveJunction $env:RETRO_TEST_LINK $env:RETRO_TEST_NEW; exit 2 } catch { }
if ((Get-Content -Raw (Join-Path $env:RETRO_TEST_LINK 'save.dat')) -ne 'progress') { exit 3 }
$broken = $env:RETRO_TEST_LINK + '2'
New-Item -ItemType Junction -Path $broken -Target $env:RETRO_TEST_MISSING | Out-Null
Remove-Item -LiteralPath $env:RETRO_TEST_MISSING
Ensure-SaveJunction $broken $env:RETRO_TEST_NEW
if (-not (Test-Path -LiteralPath $broken)) { exit 4 }
if ((Get-Item -LiteralPath $broken).Target -ne $env:RETRO_TEST_NEW) { exit 5 }
"""
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (old / "save.dat").read_text(encoding="utf-8") == "progress"


def test_convert_chd_sanitizes_backtick_and_unnamed_stem(
    chd_converter: tuple[Callable[..., subprocess.CompletedProcess[str]], Path, Path],
) -> None:
    """Remove crases do nome e aplica fallback 'unnamed' quando o stem fica vazio.

    Args:
        chd_converter: Conversor e arquivos isolados para o teste.
    """
    run, media, _ = chd_converter
    (media / "Game`Title.iso").write_bytes(b"backtick-disc")
    (media / "!!!.iso").write_bytes(b"empty-stem")

    result = run("-MediaType", "dvd")
    assert result.returncode == 0, result.stderr
    assert (media / "gametitle.chd").is_file()
    assert (media / "unnamed.chd").is_file()


def test_launch_sanitizes_backtick_ignores_save_dotfiles_and_passes_dolphin_windowed(
    tmp_path: Path,
) -> None:
    """Valida crase na trava pré-voo, dotfiles em saves/ e -Windowed no Dolphin.

    Args:
        tmp_path: Diretório temporário isolado.
    """
    project = tmp_path / "repo"
    (project / "scripts").mkdir(parents=True)
    (project / "data" / "roms" / "gc").mkdir(parents=True)
    (project / "data" / "saves" / "gc").mkdir(parents=True)
    (project / "bin" / "dolphin").mkdir(parents=True)
    script = project / "scripts" / "launch.ps1"
    shutil.copy2(ROOT / "scripts" / "launch.ps1", script)

    (project / "data" / "saves" / "gc" / ".nomedia").write_text("", encoding="utf-8")
    rom = project / "data" / "roms" / "gc" / "Metroid`Prime.rvz"
    rom.write_bytes(b"rvz")
    (project / "bin" / "dolphin" / "DolphinTool.exe").write_bytes(b"")
    (project / "bin" / "dolphin" / "Dolphin.exe").write_bytes(b"")

    log_path = tmp_path / "launch.json"
    env = {
        **os.environ,
        "RETRO_TEST_SCRIPT": str(script),
        "RETRO_TEST_ROM": str(rom),
        "RETRO_TEST_LOG": str(log_path),
    }
    command = r"""
$ErrorActionPreference = 'Stop'
function Set-ItemProperty { param($Path, $Name, $Value) }
function Start-Process {
    param([string]$FilePath, [object]$ArgumentList, [switch]$PassThru)
    @{ FilePath = $FilePath; Args = @($ArgumentList) } |
        ConvertTo-Json -Compress |
        Set-Content -LiteralPath $env:RETRO_TEST_LOG -Encoding utf8
    $proc = [PSCustomObject]@{ ExitCode = 0 }
    $proc | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { }
    return $proc
}
& $env:RETRO_TEST_SCRIPT -Platform gc -RomPath $env:RETRO_TEST_ROM -Windowed -GpuMode igpu
"""
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (project / "data" / "roms" / "gc" / "metroidprime.rvz").is_file()
    import json

    launched = json.loads(log_path.read_text(encoding="utf-8-sig"))
    assert Path(launched["FilePath"]).name == "Dolphin.exe"
    assert "Dolphin.Display.Fullscreen=False" in launched["Args"]


def test_android_setup_refuses_ambiguous_multi_device_and_pushes_media_stignore(
    tmp_path: Path,
) -> None:
    """Recusa múltiplos dispositivos sem -DeviceId e envia .stignore de roms/ e bios/.

    Args:
        tmp_path: Diretório temporário isolado.
    """
    script_dir = tmp_path / "scripts"
    script_dir.mkdir()
    script = script_dir / "setup_android_emulators.ps1"
    shutil.copy2(ROOT / "scripts" / "setup_android_emulators.ps1", script)

    env = {**os.environ, "RETRO_TEST_SCRIPT": str(script)}
    multi_cmd = r"""
function adb {
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'devices') {
        return "List of devices attached`nphone-a`tdevice`nphone-b`tdevice"
    }
}
& $env:RETRO_TEST_SCRIPT -SkipDownload
"""
    multi_res = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", multi_cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    assert multi_res.returncode != 0
    assert "vários aparelhos autorizados" in multi_res.stderr

    log_path = tmp_path / "adb_single.jsonl"
    env["RETRO_TEST_LOG"] = str(log_path)
    single_cmd = r"""
function adb {
    $arguments = @($args)
    Add-Content -LiteralPath $env:RETRO_TEST_LOG -Value (
        ConvertTo-Json -Compress -InputObject $arguments
    )
    $global:LASTEXITCODE = 0
    if ($arguments[0] -eq 'devices') { return "List of devices attached`nphone-a`tdevice" }
    switch ($arguments[-1]) {
        'getprop ro.product.cpu.abi' { return 'arm64-v8a' }
        'getprop ro.product.model' { return 'test-device' }
        'pm list packages' { return '' }
    }
}
& $env:RETRO_TEST_SCRIPT -SkipDownload -DeviceId phone-a
"""
    single_res = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", single_cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    assert single_res.returncode == 0, single_res.stderr
    import json

    pushes = {
        json.loads(line)[-1]
        for line in log_path.read_text(encoding="utf-8-sig").splitlines()
        if "push" in json.loads(line)
    }
    assert "/storage/emulated/0/RetroGames/saves/.stignore" in pushes
    assert "/storage/emulated/0/RetroGames/roms/.stignore" in pushes
    assert "/storage/emulated/0/RetroGames/bios/.stignore" in pushes
