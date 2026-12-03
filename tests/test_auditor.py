"""Testes unitários para o módulo auditor do RetroGame Lab.

Valida cálculo de somas SHA-256, detecção de violações de formato de ROMs,
firmwares de BIOS e regras anti-conflito de salvamentos.
"""

import hashlib
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from retrogame_lab.auditor import (
    KNOWN_BIOS_HASHES,
    Severity,
    audit_bios,
    audit_roms,
    audit_saves,
    compute_sha256,
    run_full_audit,
)


def test_compute_sha256_real_file(tmp_path: Path) -> None:
    """Verifica o cálculo exato do hash SHA-256 para um arquivo real.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    """
    sample = tmp_path / "sample.bin"
    content = b"RetroGame Lab Test Content 12345"
    sample.write_bytes(content)

    expected = hashlib.sha256(content).hexdigest()
    actual = compute_sha256(sample)
    assert actual == expected


def test_compute_sha256_missing_file(tmp_path: Path) -> None:
    """Verifica se compute_sha256 levanta FileNotFoundError para arquivo inexistente.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    """
    non_existent = tmp_path / "missing.bin"
    with pytest.raises(FileNotFoundError, match="Arquivo não localizado"):
        compute_sha256(non_existent)


def test_compute_sha256_is_directory(tmp_path: Path) -> None:
    """Verifica se compute_sha256 levanta IsADirectoryError quando apontado para pasta.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    """
    folder = tmp_path / "subfolder"
    folder.mkdir()
    with pytest.raises(IsADirectoryError, match="Caminho é um diretório"):
        compute_sha256(folder)


def test_compute_sha256_with_mock(tmp_path: Path, mocker: MockerFixture) -> None:
    """Valida o cálculo de hash utilizando mock do stream de leitura via pytest-mock.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mocker: Fixture de espionagem e mock do pytest-mock.

    """
    target_file = tmp_path / "mocked.bin"
    target_file.write_bytes(b"placeholder")

    mock_hasher = mocker.MagicMock()
    mock_hasher.hexdigest.return_value = "mockedhash1234567890"
    mocker.patch("hashlib.sha256", return_value=mock_hasher)

    result = compute_sha256(target_file)
    assert result == "mockedhash1234567890"
    assert mock_hasher.update.called


def test_audit_bios_missing_directory(tmp_path: Path) -> None:
    """Verifica alerta emitido quando a pasta de BIOS não existe.

    Args:
        tmp_path: Diretório temporário.

    """
    missing_dir = tmp_path / "non_existent_bios"
    summary = audit_bios(missing_dir)

    assert summary.is_healthy
    assert len(summary.issues) == 1
    assert summary.issues[0].severity == Severity.WARNING


def test_audit_bios_empty_directory(tmp_path: Path) -> None:
    """Verifica aviso informativo quando a pasta de BIOS está vazia.

    Args:
        tmp_path: Diretório temporário.

    """
    empty_dir = tmp_path / "bios"
    empty_dir.mkdir()
    summary = audit_bios(empty_dir)

    assert summary.is_healthy
    assert len(summary.issues) == 1
    assert summary.issues[0].severity == Severity.INFO


def test_audit_bios_valid_and_invalid_hash(tmp_path: Path, mocker: MockerFixture) -> None:
    """Verifica a correta validação de hashes conhecidos vs corrompidos de BIOS.

    Args:
        tmp_path: Diretório temporário.
        mocker: Fixture do pytest-mock para isolamento de estado global.

    """
    bios_dir = tmp_path / "bios" / "ps1"
    bios_dir.mkdir(parents=True)

    # 1. Arquivo com hash válido de scph5501.bin
    valid_file = bios_dir / "scph5501.bin"
    valid_file.write_bytes(b"dummy")

    # 2. Arquivo com hash inválido de scph7001.bin
    invalid_file = bios_dir / "scph7001.bin"
    invalid_file.write_bytes(b"corrupted dump")

    # Mapeamos o hash do dummy para ser aceito sem mutar permanentemente o dicionário
    dummy_hash = hashlib.sha256(b"dummy").hexdigest()
    mocker.patch.dict(KNOWN_BIOS_HASHES, {"scph5501.bin": dummy_hash})

    summary = audit_bios(tmp_path / "bios")
    # scph7001.bin deve gerar um ERROR
    error_issues = [i for i in summary.issues if i.severity == Severity.ERROR]
    assert len(error_issues) == 1
    assert "scph7001.bin" in error_issues[0].message


def test_audit_roms_gamecube_rules(tmp_path: Path) -> None:
    """Verifica a proibição estrita de .chd e recomendação de .rvz para GameCube.

    Args:
        tmp_path: Diretório temporário.

    """
    gc_dir = tmp_path / "roms" / "gc"
    gc_dir.mkdir(parents=True)

    # CHD no GameCube é proibido e gera ERROR
    (gc_dir / "smash_melee.chd").write_text("dummy", encoding="utf-8")
    # ISO no GameCube gera WARNING (recomendando RVZ)
    (gc_dir / "mario_sunshine.iso").write_text("dummy", encoding="utf-8")
    # RVZ no GameCube é válido e limpo
    (gc_dir / "zelda_windwaker.rvz").write_text("dummy", encoding="utf-8")

    summary = audit_roms(tmp_path / "roms")
    assert summary.total_scanned == 3

    errors = [i for i in summary.issues if i.severity == Severity.ERROR]
    warnings = [i for i in summary.issues if i.severity == Severity.WARNING]

    assert len(errors) == 1
    assert "smash_melee.chd" in errors[0].message
    assert len(warnings) == 1
    assert "mario_sunshine.iso" in warnings[0].message


def test_audit_roms_ps1_and_ps2_rules(tmp_path: Path) -> None:
    """Verifica recomendações de conversão para PS1 (.cue/.bin -> .chd) e PS2 (.iso).

    Args:
        tmp_path: Diretório temporário.

    """
    roms_dir = tmp_path / "roms"
    ps1_dir = roms_dir / "ps1"
    ps2_dir = roms_dir / "ps2"
    ps1_dir.mkdir(parents=True)
    ps2_dir.mkdir(parents=True)

    (ps1_dir / "mgs_disc1.cue").write_text("dummy", encoding="utf-8")
    (ps1_dir / "mgs_disc1.bin").write_text("dummy", encoding="utf-8")
    (ps2_dir / "shadow_of_colossus.iso").write_text("dummy", encoding="utf-8")

    summary = audit_roms(roms_dir)
    assert summary.total_scanned == 3

    warnings = [i for i in summary.issues if i.severity == Severity.WARNING]
    infos = [i for i in summary.issues if i.severity == Severity.INFO]

    assert len(warnings) == 2  # .cue e .bin no PS1
    assert len(infos) == 1  # .iso no PS2


def test_audit_saves_violations(tmp_path: Path) -> None:
    """Verifica a detecção de savestates proibidos, locks e memory cards compartilhados.

    Args:
        tmp_path: Diretório temporário.

    """
    saves_dir = tmp_path / "saves"
    ps1_saves = saves_dir / "ps1"
    ps1_saves.mkdir(parents=True)

    # 1. Savestate proibido -> ERROR
    (ps1_saves / "crash_bandicoot.state").write_text("state", encoding="utf-8")
    (ps1_saves / "metal_gear.s01").write_text("state", encoding="utf-8")
    (ps1_saves / "crisis_core.ppst").write_text("state", encoding="utf-8")
    (ps1_saves / "god_of_war.p2s").write_text("state", encoding="utf-8")
    # 2. Arquivo de lock -> WARNING
    (ps1_saves / "duckstation.lock").write_text("lock", encoding="utf-8")
    # 3. Memory Card global compartilhado -> ERROR
    (ps1_saves / "shared_card_1.mcd").write_text("card", encoding="utf-8")
    (ps1_saves / "mcd002.ps2").write_text("card", encoding="utf-8")
    # 4. Saves válidos por título (incluindo nomes com .s0 no meio) -> Válido
    (ps1_saves / "Tekken_3_SCUS-94238.mcd").write_text("valid", encoding="utf-8")
    (ps1_saves / "megaman_s01.srm").write_text("valid", encoding="utf-8")

    summary = audit_saves(saves_dir)
    assert summary.total_scanned == 9

    errors = [i for i in summary.issues if i.severity == Severity.ERROR]
    warnings = [i for i in summary.issues if i.severity == Severity.WARNING]

    # crash_bandicoot.state, metal_gear.s01, crisis_core.ppst,
    # god_of_war.p2s, shared_card_1.mcd, mcd002.ps2
    assert len(errors) == 6
    assert len(warnings) == 1  # lock


def test_audit_roms_loose_file_in_root(tmp_path: Path) -> None:
    """Verifica aviso para arquivo de ROM colocado solto na raiz de data/roms/.

    Args:
        tmp_path: Diretório temporário.

    """
    roms_dir = tmp_path / "roms"
    roms_dir.mkdir()

    (roms_dir / "loose_game.sfc").write_text("dummy", encoding="utf-8")

    summary = audit_roms(roms_dir)
    assert summary.total_scanned == 1
    assert len(summary.issues) == 1
    assert summary.issues[0].severity == Severity.WARNING
    assert "Arquivo solto na raiz" in summary.issues[0].message


def test_audit_roms_dreamcast_gdi_and_cdi(tmp_path: Path) -> None:
    """Verifica recomendações de conversão para mídias desmembradas de Dreamcast.

    Args:
        tmp_path: Diretório temporário.

    """
    dc_dir = tmp_path / "roms" / "dc"
    dc_dir.mkdir(parents=True)

    (dc_dir / "sonic_adventure.gdi").write_text("dummy", encoding="utf-8")
    (dc_dir / "crazy_taxi.cdi").write_text("dummy", encoding="utf-8")

    summary = audit_roms(tmp_path / "roms")
    assert summary.total_scanned == 2

    warnings = [i for i in summary.issues if i.severity == Severity.WARNING]
    assert len(warnings) == 2


def test_audit_roms_special_characters_and_unsupported_extensions(tmp_path: Path) -> None:
    """Verifica detecção de caracteres especiais e extensões não homologadas ou proibidas.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    """
    roms_dir = tmp_path / "roms"
    snes_dir = roms_dir / "snes"
    ps1_dir = roms_dir / "ps1"
    snes_dir.mkdir(parents=True)
    ps1_dir.mkdir(parents=True)

    # 1. SNES com ponto de exclamação no nome -> WARNING de nomenclatura
    (snes_dir / "mario_[!].sfc").write_text("dummy", encoding="utf-8")
    # 2. SNES com .state -> ERROR de extensão proibida
    (snes_dir / "mario.state").write_text("dummy", encoding="utf-8")
    # 3. PS1 com .zip -> WARNING de extensão não suportada
    (ps1_dir / "crash.zip").write_text("dummy", encoding="utf-8")

    summary = audit_roms(roms_dir)
    errors = [i for i in summary.issues if i.severity == Severity.ERROR]
    warnings = [i for i in summary.issues if i.severity == Severity.WARNING]

    assert any("Extensão proibida '.state'" in i.message for i in errors)
    assert any("Nomenclatura fora do padrão" in i.message for i in warnings)
    assert any("Extensão não suportada '.zip'" in i.message for i in warnings)


def test_audit_saves_special_characters(tmp_path: Path) -> None:
    """Verifica detecção de caracteres especiais em nomes de saves.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    """
    saves_dir = tmp_path / "saves"
    snes_saves = saves_dir / "snes"
    snes_saves.mkdir(parents=True)

    (snes_saves / "mario_save_#1.srm").write_text("dummy", encoding="utf-8")
    summary = audit_saves(saves_dir)

    warnings = [i for i in summary.issues if i.severity == Severity.WARNING]
    assert any("Nome de save fora do padrão" in i.message for i in warnings)


def test_audit_ignores_syncthing_and_dotfiles(tmp_path: Path) -> None:
    """Verifica que arquivos de controle e backups do Syncthing são ignorados.

    Garante que arquivos em .stversions, .stignore e .nomedia não disparem
    falsos positivos de nomenclatura ou soltura de arquivos.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    """
    saves_dir = tmp_path / "saves"
    syncthing_versions = saves_dir / ".stversions" / "psp"
    syncthing_versions.mkdir(parents=True)
    (syncthing_versions / "ppsspp~20261102-084111.ini").write_text("dummy", encoding="utf-8")
    (saves_dir / ".stignore").write_text("*.state*", encoding="utf-8")
    (saves_dir / "psp" / ".nomedia").parent.mkdir(parents=True, exist_ok=True)
    (saves_dir / "psp" / ".nomedia").write_text("", encoding="utf-8")

    # Save válido na mesma árvore
    (saves_dir / "snes" / "super_mario.srm").parent.mkdir(parents=True, exist_ok=True)
    (saves_dir / "snes" / "super_mario.srm").write_text("srm", encoding="utf-8")

    saves_summary = audit_saves(saves_dir)
    assert len(saves_summary.issues) == 0

    roms_dir = tmp_path / "roms"
    (roms_dir / ".gitkeep").parent.mkdir(parents=True, exist_ok=True)
    (roms_dir / ".gitkeep").write_text("", encoding="utf-8")
    (roms_dir / "snes" / "mario.sfc").parent.mkdir(parents=True, exist_ok=True)
    (roms_dir / "snes" / "mario.sfc").write_text("sfc", encoding="utf-8")

    roms_summary = audit_roms(roms_dir)
    assert len(roms_summary.issues) == 0


def test_audit_roms_wii_and_new_platforms(tmp_path: Path) -> None:
    """Verifica regras de auditoria para Wii (.rvz), N64 (.z64) e plataformas desktop.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    """
    roms_dir = tmp_path / "roms"
    wii_dir = roms_dir / "wii"
    n64_dir = roms_dir / "n64"
    switch_dir = roms_dir / "switch"

    wii_dir.mkdir(parents=True)
    n64_dir.mkdir(parents=True)
    switch_dir.mkdir(parents=True)

    # Wii: CHD é proibido (ERROR), RVZ é canônico (OK)
    (wii_dir / "mario_kart_wii.chd").write_text("dummy", encoding="utf-8")
    (wii_dir / "xenoblade.rvz").write_text("dummy", encoding="utf-8")

    # N64: Z64 é canônico (OK)
    (n64_dir / "super_mario_64.z64").write_text("dummy", encoding="utf-8")

    # Switch: NSP é canônico (OK), state é proibido (ERROR)
    (switch_dir / "zelda_botw.nsp").write_text("dummy", encoding="utf-8")
    (switch_dir / "zelda_botw.state").write_text("dummy", encoding="utf-8")

    summary = audit_roms(roms_dir)
    errors = [i for i in summary.issues if i.severity == Severity.ERROR]

    assert len(errors) == 2
    error_files = [e.file_path.name for e in errors if e.file_path]
    assert "mario_kart_wii.chd" in error_files
    assert "zelda_botw.state" in error_files


def test_run_full_audit(mock_repo_root: Path) -> None:
    """Verifica a execução integrada do relatório de auditoria completa.

    Args:
        mock_repo_root: Fixture com a estrutura completa mockada.

    """
    report = run_full_audit(mock_repo_root)
    assert report.bios.category == "BIOS"
    assert report.roms.category == "ROMs"
    assert report.saves.category == "Saves"
    assert not report.has_errors


def test_audit_empty_and_uppercase_media(mock_repo_root: Path) -> None:
    """Erros de tamanho e capitalização são reportados em ROMs e BIOS.

    Args:
        mock_repo_root: Biblioteca isolada para o teste.
    """
    roms = mock_repo_root / "data" / "roms" / "snes"
    bios = mock_repo_root / "data" / "bios" / "ps1"
    empty_rom = roms / "empty.sfc"
    uppercase_rom = roms / "Mario.SFC"
    unknown_bios = bios / "unknown.bin"
    uppercase_bios = bios / "Unknown_Firmware.bin"
    empty_rom.touch()
    uppercase_rom.write_bytes(b"rom")
    unknown_bios.touch()
    uppercase_bios.write_bytes(b"firmware")
    (bios / ".gitkeep").touch()

    report = run_full_audit(mock_repo_root)

    assert report.has_errors
    assert not report.has_warnings
    errors = {
        issue.file_path: issue.message
        for issue in report.roms.issues + report.bios.issues
        if issue.severity == Severity.ERROR
    }
    assert set(errors) == {empty_rom, uppercase_rom, unknown_bios, uppercase_bios}
    assert "0 bytes" in errors[empty_rom]
    assert "0 bytes" in errors[unknown_bios]
    assert "maiúsculas" in errors[uppercase_rom]
    assert "maiúsculas" in errors[uppercase_bios]


def test_audit_flags_active_syncthing_conflicts(mock_repo_root: Path) -> None:
    """Detecta ambos os estilos de conflito na árvore sincronizada.

    Args:
        mock_repo_root: Biblioteca isolada para o teste.
    """
    data = mock_repo_root / "data"
    files = [
        data / "roms" / "snes" / "game.sync-conflict-20261130-120000-abcd.sfc",
        data / "bios" / "ps1" / "scph5501.bin.sync-conflict",
        data / "saves" / "snes" / "game.SYNC-CONFLICT-20261130-120000-ABCD.srm",
    ]
    for path in files:
        path.write_bytes(b"conflict")
    archive = data / "saves" / ".stversions"
    archive.mkdir()
    (archive / "old.sync-conflict-20261130-120000-abcd.srm").touch()
    (data / "saves" / "snes" / "sync-conflicting.srm").write_bytes(b"save")

    report = run_full_audit(mock_repo_root)

    summaries = (report.roms, report.bios, report.saves)
    for summary, path in zip(summaries, files, strict=True):
        assert len(summary.issues) == 1
        issue = summary.issues[0]
        assert issue.file_path == path
        assert issue.severity == Severity.ERROR
        assert "Cópia de conflito do Syncthing" in issue.message
        assert path.read_bytes() == b"conflict"


def test_audit_treats_chd_receipt_as_metadata(mock_repo_root: Path) -> None:
    """Aceita o registro de conversão quando o CHD correspondente existe.

    Args:
        mock_repo_root: Biblioteca isolada para o teste.
    """
    roms = mock_repo_root / "data" / "roms"
    ps1 = roms / "ps1"
    (ps1 / "game.chd").write_bytes(b"chd")
    (ps1 / "game.chd.retrogame.json").write_bytes(b"{}")
    orphan = ps1 / "orphan.chd.retrogame.json"
    orphan.write_bytes(b"{}")

    summary = audit_roms(roms)

    assert len(summary.issues) == 1
    assert summary.issues[0].file_path == orphan
    assert summary.issues[0].severity == Severity.WARNING


def test_audit_reports_unknown_platform_and_combined_name_extension_issues(
    mock_repo_root: Path,
) -> None:
    """Reporta pastas desconhecidas e não oculta extensão inválida por erro de nome.

    Args:
        mock_repo_root: Biblioteca isolada para o teste.
    """
    roms = mock_repo_root / "data" / "roms"
    unknown_dir = roms / "psx"
    unknown_dir.mkdir(parents=True)
    (unknown_dir / "crash.chd").write_bytes(b"chd")
    (roms / "ps1" / "meu jogo.txt").write_bytes(b"notes")

    summary = audit_roms(roms)
    messages = [issue.message for issue in summary.issues]
    assert any("Subpasta de plataforma desconhecida 'psx'" in m for m in messages)
    assert any("Nomenclatura fora do padrão" in m for m in messages)
    assert any("Extensão não suportada '.txt'" in m for m in messages)


def test_audit_saves_matches_stignore_patterns_and_guidance(tmp_path: Path) -> None:
    """Detecta PPSSPP_STATE e variantes de savestate/lock sem sugerir sanitize para saves.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
    """
    saves_dir = tmp_path / "saves"
    psp_state = saves_dir / "psp" / "PPSSPP_STATE"
    psp_state.mkdir(parents=True)
    (psp_state / "slot0.dat").write_bytes(b"state")
    (saves_dir / "psp" / "game.ppst.bak").write_bytes(b"state")
    (saves_dir / "psp" / "game.p2s.01").write_bytes(b"state")
    (saves_dir / "psp" / "temp.tmp_1234").write_bytes(b"tmp")
    (saves_dir / "psp" / "save.lock.1").write_bytes(b"lock")
    (saves_dir / "psp" / "My Save!.dat").write_bytes(b"save")

    summary = audit_saves(saves_dir)
    errors = [i for i in summary.issues if i.severity == Severity.ERROR]
    warnings = [i for i in summary.issues if i.severity == Severity.WARNING]
    assert len(errors) == 3
    assert len(warnings) == 3
    assert all("sanitize --apply" not in i.message for i in summary.issues)
