"""Testes unitários para o módulo de sanitização de nomenclatura de ROMs e saves.

Valida a conversão de espaços em sublinhados '_', remoção de aspas e caracteres
especiais, e operações recursivas de renomeação em diretórios.
"""

from pathlib import Path

import pytest

from retrogame_lab.sanitizer import (
    sanitize_directory,
    sanitize_filename,
    sanitize_path,
)


def test_sanitize_filename_spaces_and_quotes() -> None:
    """Verifica a substituição de espaços por '_', remoção de aspas e conversão para minúsculas."""
    assert sanitize_filename("Super Mario World (USA).sfc") == "super_mario_world_(usa).sfc"
    assert sanitize_filename("Tony Hawk's Pro Skater 2.chd") == "tony_hawks_pro_skater_2.chd"
    assert sanitize_filename('Sonic\'s "Special" `Edition`!.iso') == "sonics_special_edition.iso"


def test_sanitize_filename_collapse_and_trim_underscores() -> None:
    """Verifica se múltiplos sublinhados são colapsados e extremidades são podadas."""
    assert sanitize_filename("___Game___Title___.chd") == "game_title.chd"
    assert sanitize_filename("  Final   Fantasy   VII  .chd") == "final_fantasy_vii.chd"


def test_sanitize_filename_compound_extension() -> None:
    """Verifica a preservação correta de extensões compostas (.nvram.bak)."""
    assert sanitize_filename("Legend of Zelda Save.nvram.bak") == "legend_of_zelda_save.nvram.bak"


def test_sanitize_filename_lowercase_normalization() -> None:
    """Verifica se títulos com maiúsculas são 100% normalizados para minúsculas."""
    assert (
        sanitize_filename("Choplifter_III_-_Rescue-Survive_(USA).sfc")
        == "choplifter_iii_-_rescue-survive_(usa).sfc"
    )
    assert (
        sanitize_filename("Contra_III_-_The_Alien_Wars_(USA).sfc")
        == "contra_iii_-_the_alien_wars_(usa).sfc"
    )
    assert sanitize_filename("Super-Mario-World.smc") == "super-mario-world.smc"
    assert sanitize_filename("donkey-kong-country.smc") == "donkey-kong-country.smc"


def test_sanitize_filename_empty_raises_error() -> None:
    """Verifica se string vazia levanta ValueError."""
    with pytest.raises(ValueError, match="não pode ser vazio"):
        sanitize_filename("")


def test_sanitize_path() -> None:
    """Verifica a higienização de um objeto Path completo."""
    original = Path("data/roms/ps1/Final Fantasy VII (Disc 1).chd")
    sanitized = sanitize_path(original)
    assert sanitized.name == "final_fantasy_vii_(disc_1).chd"
    assert sanitized.parent == original.parent


def test_sanitize_directory_dry_run_and_apply(tmp_path: Path) -> None:
    """Verifica o comportamento de simulação (dry_run) vs aplicação real em diretório.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    """
    subdir = tmp_path / "ps1"
    subdir.mkdir()

    file1 = subdir / "Final Fantasy VII (Disc 1).chd"
    file1.write_text("dummy", encoding="utf-8")

    file2 = subdir / "Castlevania - Symphony of the Night.chd"
    file2.write_text("dummy", encoding="utf-8")

    file_clean = subdir / "clean_game.chd"
    file_clean.write_text("dummy", encoding="utf-8")

    # 1. Modo Simulação (dry_run=True)
    changes_sim = sanitize_directory(tmp_path, dry_run=True)
    assert len(changes_sim) == 2
    assert file1.exists()
    assert file2.exists()

    # 2. Modo Real (dry_run=False)
    changes_real = sanitize_directory(tmp_path, dry_run=False)
    assert len(changes_real) == 2
    assert not file1.exists()
    assert not file2.exists()
    assert (subdir / "final_fantasy_vii_(disc_1).chd").exists()
    assert (subdir / "castlevania_-_symphony_of_the_night.chd").exists()
    assert file_clean.exists()


def test_sanitize_directory_invalid_path(tmp_path: Path) -> None:
    """Verifica exceções para caminhos inexistentes ou que não sejam pastas.

    Args:
        tmp_path: Diretório temporário.

    """
    with pytest.raises(FileNotFoundError, match="não encontrado"):
        sanitize_directory(tmp_path / "non_existent")

    regular_file = tmp_path / "file.txt"
    regular_file.write_text("hello", encoding="utf-8")
    with pytest.raises(NotADirectoryError, match="não é um diretório"):
        sanitize_directory(regular_file)


def test_sanitize_directory_ignores_dotfiles(tmp_path: Path) -> None:
    """Verifica se arquivos de sistema ou ocultos iniciados por '.' não são renomeados.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    """
    stignore = tmp_path / ".stignore"
    stignore.write_text("*.state*\n", encoding="utf-8")

    gitkeep = tmp_path / ".gitkeep"
    gitkeep.write_text("", encoding="utf-8")

    changes = sanitize_directory(tmp_path, dry_run=False)
    assert len(changes) == 0
    assert stignore.exists()
    assert gitkeep.exists()


def test_sanitize_directory_skips_collision(tmp_path: Path) -> None:
    """Garante que colisão entre arquivo existente e nome sanitizado não gere FileExistsError.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    """
    clean = tmp_path / "mario_world.sfc"
    clean.write_text("clean", encoding="utf-8")
    dirty = tmp_path / "mario world.sfc"
    dirty.write_text("dirty", encoding="utf-8")

    with pytest.warns(UserWarning, match="Colisão"):
        changes = sanitize_directory(tmp_path, dry_run=False)
    assert changes == []
    assert clean.exists()
    assert dirty.exists()


def test_preserves_native_saves_composite_media_and_associated_rom(tmp_path: Path) -> None:
    """Preserva dados sensíveis e descritores sem alterar seus arquivos associados."""
    data = tmp_path / "data"
    names = [
        "saves/psp/PSP/SAVEDATA/ULUS12345/PARAM.SFO",
        "saves/.stversions/ps1/Old Save.mcd",
        "saves/snes/Game Name.srm",
        "roms/snes/Game Name.sfc",
        "saves/ps1/Title_SLUS00000.mcd",
        "roms/ps1/Another Game.chd",
        "roms/ps1/Game Disc.cue",
        "roms/ps1/Track 01.bin",
    ]
    for name in names:
        path = data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('FILE "Track 01.bin" BINARY', encoding="utf-8")
    with pytest.warns(UserWarning):
        assert sanitize_directory(data, dry_run=False) == []
    assert all((data / name).is_file() for name in names)
    assert '"Track 01.bin"' in (data / names[-2]).read_text(encoding="utf-8")


def test_detects_collisions_between_planned_names_before_mutation(tmp_path: Path) -> None:
    """Duas origens com o mesmo destino são ambas preservadas."""
    first = tmp_path / "Game Name.sfc"
    second = tmp_path / "Game  Name.sfc"
    first.write_text("one", encoding="utf-8")
    second.write_text("two", encoding="utf-8")
    with pytest.warns(UserWarning, match="Colisão"):
        assert sanitize_directory(tmp_path, dry_run=False) == []
    assert first.read_text(encoding="utf-8") == "one"
    assert second.read_text(encoding="utf-8") == "two"


def test_sanitize_ignores_dotfiles_in_saves_and_chd_receipts(tmp_path: Path) -> None:
    """Dotfiles em saves/ não bloqueiam ROMs e recibos CHD são preservados.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
    """
    data = tmp_path / "data"
    (data / "saves" / "ps1").mkdir(parents=True)
    (data / "saves" / "ps1" / ".nomedia").write_text("", encoding="utf-8")
    (data / "roms" / "ps1").mkdir(parents=True)
    dirty_rom = data / "roms" / "ps1" / "Crash Bandicoot.chd"
    dirty_rom.write_bytes(b"chd")
    receipt = data / "roms" / "ps1" / "Keep Me.chd.retrogame.json"
    receipt.write_text("{}", encoding="utf-8")

    changes = sanitize_directory(data, dry_run=False)
    assert len(changes) == 1
    assert (data / "roms" / "ps1" / "crash_bandicoot.chd").is_file()
    assert receipt.is_file()
