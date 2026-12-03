"""Testa a seleção segura de cartões de PS2 pelo PCSX2 portátil."""

import struct
from pathlib import Path

import pytest

from retrogame_lab.ps2_cards import prepare_ps2_card


@pytest.fixture
def pcsx2(tmp_path: Path) -> Path:
    """Cria um PCSX2 portátil de teste com o template antigo.

    Args:
        tmp_path: Diretório isolado para os arquivos de teste.

    Returns:
        Diretório do emulador de teste.
    """
    emulator = tmp_path / "bin" / "pcsx2"
    (emulator / "inis").mkdir(parents=True)
    (emulator / "cache").mkdir()
    (emulator / "portable.txt").touch()
    (emulator / "inis" / "PCSX2.ini").write_text(
        "[MemoryCards]\nSlot1_Enable = true\nSlot1_Filename =\nSlot1_Type = Folder\n"
        "[EmuCore/GS]\nUpscaleMultiplier = 4\n",
        encoding="utf-8",
    )
    return emulator


def _entry(rom: Path, serial: str, crc: int, title: str, *, stale: bool = False) -> bytes:
    """Serializa uma entrada de teste segundo o cache do PCSX2 v2.8.2.

    Args:
        rom: Mídia de teste que corresponde à entrada.
        serial: Identificador do jogo de teste.
        crc: CRC do executável do jogo de teste.
        title: Título registrado no cache.
        stale: Se o cache deve registrar uma data anterior à mídia.

    Returns:
        Entrada binária do cache.
    """
    fields = [str(rom), serial, title, "", ""]
    strings = b"".join(
        struct.pack("<I", len(value)) + value for value in (field.encode() for field in fields)
    )
    modified = int(rom.stat().st_mtime) - int(stale)
    return strings + struct.pack("<BBQQIB", 0, 0, rom.stat().st_size, modified, crc, 0)


def test_two_titles_use_distinct_cards_and_reapply_without_overwriting(
    tmp_path: Path, pcsx2: Path
) -> None:
    """Confirma isolamento, prévia sem escrita e preservação de um save existente.

    Args:
        tmp_path: Raiz do projeto de teste.
        pcsx2: Diretório do emulador de teste.
    """
    rom_one = tmp_path / "primeiro.chd"
    rom_two = tmp_path / "segundo.iso"
    rom_one.touch()
    rom_two.touch()
    (pcsx2 / "cache" / "gamelist.cache").write_bytes(
        struct.pack("<II", 0x45434C47, 34)
        + _entry(rom_one, "SLUS-20001", 0x12345678, "Primeiro")
        + _entry(rom_two, "SLUS-20002", 0x87654321, "Segundo")
    )
    cards = tmp_path / "data" / "saves" / "ps2"
    profile = pcsx2 / "gamesettings"
    prepare_ps2_card(tmp_path, rom_one, new_card=True)
    assert not cards.exists()
    assert not profile.exists()

    prepare_ps2_card(tmp_path, rom_one, apply=True, new_card=True)
    prepare_ps2_card(tmp_path, rom_two, apply=True, new_card=True)
    first_profile = profile / "SLUS-20001_12345678.ini"
    second_profile = profile / "SLUS-20002_87654321.ini"
    assert "Slot1_Filename = primeiro_slus-20001.ps2" in first_profile.read_text()
    assert "Slot1_Filename = segundo_slus-20002.ps2" in second_profile.read_text()
    assert "Slot2_Enable = false" in first_profile.read_text()
    global_ini = (pcsx2 / "inis" / "PCSX2.ini").read_text()
    assert "Slot1_Enable = false" in global_ini
    assert "Slot1_Type" not in global_ini
    assert "UpscaleMultiplier = 4" in global_ini

    first_card = cards / "primeiro_slus-20001.ps2"
    with first_card.open("wb") as existing:
        existing.write(b"save-for-first-game")
        existing.truncate(8650752)
    old = first_card.read_bytes()
    prepare_ps2_card(tmp_path, rom_one, apply=True)
    assert first_card.read_bytes() == old

    with pytest.raises(ValueError, match="Cartão ausente"):
        prepare_ps2_card(tmp_path, rom_two, apply=True, new_card=True)


def test_stale_cache_does_not_modify_the_installed_ini(tmp_path: Path, pcsx2: Path) -> None:
    """Impede que metadados de uma versão anterior da ROM definam o cartão.

    Args:
        tmp_path: Raiz do projeto de teste.
        pcsx2: Diretório do emulador de teste.
    """
    rom = tmp_path / "jogo.chd"
    rom.touch()
    cache = pcsx2 / "cache" / "gamelist.cache"
    cache.write_bytes(
        struct.pack("<II", 0x45434C47, 34) + _entry(rom, "SLUS-20001", 1, "PS2", stale=True)
    )
    ini = pcsx2 / "inis" / "PCSX2.ini"
    contents = ini.read_bytes()

    with pytest.raises(ValueError, match="Serial e CRC"):
        prepare_ps2_card(tmp_path, rom, apply=True, new_card=True)

    assert ini.read_bytes() == contents
