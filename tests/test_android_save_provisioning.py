"""Verifica o provisionamento dos caminhos de save no Android."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
N64_OVERRIDE = "/storage/emulated/0/RetroArch/config/Mupen64Plus-Next/Mupen64Plus-Next.cfg"
FLYCAST_CONFIG = "/storage/emulated/0/Android/data/com.flycast.emulator/files/emu.cfg"


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="Requer PowerShell Core")
@pytest.mark.parametrize(
    ("storage_mode", "existing_n64_override", "force"),
    [("default", False, False), ("allow", True, False), ("allow", True, True)],
)
def test_android_setup_provisions_save_profiles(
    tmp_path: Path,
    storage_mode: str,
    existing_n64_override: bool,
    force: bool,
) -> None:
    """Confirma os destinos dos perfis e a proteção das configurações atuais.

    Args:
        tmp_path: Diretório do provisionamento isolado.
        storage_mode: Modo de acesso direto reportado para o Flycast.
        existing_n64_override: Indica se o RetroArch já tem um override.
        force: Indica se a sobrescrita de templates foi solicitada.
    """
    script_dir = tmp_path / "scripts"
    template_dir = tmp_path / "templates" / "android"
    script_dir.mkdir()
    template_dir.mkdir(parents=True)
    script = script_dir / "setup_android_emulators.ps1"
    shutil.copy2(ROOT / "scripts" / script.name, script)
    for template in ("retroarch.cfg", "Mupen64Plus-Next.cfg", "emu.cfg"):
        shutil.copy2(ROOT / "templates" / "android" / template, template_dir)

    log_path = tmp_path / "adb.jsonl"
    env = {
        **os.environ,
        "RETRO_TEST_SCRIPT": str(script),
        "RETRO_TEST_LOG": str(log_path),
        "RETRO_TEST_STORAGE_MODE": storage_mode,
        "RETRO_TEST_N64_EXISTS": str(existing_n64_override).lower(),
        "RETRO_TEST_FORCE": str(force).lower(),
    }
    command = r"""
function adb {
    $arguments = @($args)
    Add-Content -LiteralPath $env:RETRO_TEST_LOG -Value (
        ConvertTo-Json -Compress -InputObject $arguments
    )
    $global:LASTEXITCODE = 0
    if ($arguments[0] -eq 'devices') {
        return "List of devices attached`nserial`tdevice"
    }
    switch ($arguments[-1]) {
        'getprop ro.product.cpu.abi' { return 'arm64-v8a' }
        'getprop ro.build.version.sdk' { return '35' }
        'getprop ro.product.model' { return 'test-device' }
        'pm list packages' { return 'package:com.flycast.emulator' }
        'appops get --uid com.flycast.emulator MANAGE_EXTERNAL_STORAGE' {
            return "MANAGE_EXTERNAL_STORAGE: $env:RETRO_TEST_STORAGE_MODE"
        }
    }
    if ($arguments[-1] -like '*Mupen64Plus-Next.cfg*exists*' -and
        $env:RETRO_TEST_N64_EXISTS -eq 'true') { return 'exists' }
}
$force = $env:RETRO_TEST_FORCE -eq 'true'
& $env:RETRO_TEST_SCRIPT -SkipDownload -ForceTemplates:$force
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
    calls = [json.loads(line) for line in log_path.read_text(encoding="utf-8-sig").splitlines()]
    pushes = {call[-1] for call in calls if "push" in call}
    assert (N64_OVERRIDE in pushes) is (force or not existing_n64_override)
    assert (FLYCAST_CONFIG in pushes) is (storage_mode == "allow")
    mirrored = "/storage/emulated/0/RetroGames/config"
    assert f"{mirrored}/emu.cfg" in pushes
    assert f"{mirrored}/Mupen64Plus-Next.cfg" in pushes
