"""Testes unitários para o módulo de ingestão e importação de ROMs.

Valida a cópia/movimentação, verificação de extensões aceitas e proibidas,
higienização de nomes no ato da importação e processamento em lote.
"""

import stat
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from retrogame_lab import ingestion
from retrogame_lab.ingestion import import_rom, import_roms_batch


def test_import_rom_single_copy(tmp_path: Path, mock_repo_root: Path) -> None:
    """Verifica a importação de uma ROM individual no modo cópia (padrão).

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mock_repo_root: Fixture de raiz mockada do repositório.

    """
    source_file = tmp_path / "Super Mario World (USA).sfc"
    source_file.write_text("dummy", encoding="utf-8")

    dest = import_rom(source_file, "snes", move=False, repo_root=mock_repo_root)

    assert dest.exists()
    assert dest.name == "super_mario_world_(usa).sfc"
    assert dest.parent == mock_repo_root / "data" / "roms" / "snes"
    assert source_file.exists()  # Preservado no modo cópia


def test_import_rom_single_move(tmp_path: Path, mock_repo_root: Path) -> None:
    """Verifica a importação de uma ROM individual no modo movimentação (move=True).

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mock_repo_root: Fixture de raiz mockada do repositório.

    """
    source_file = tmp_path / "Tony Hawk's Pro Skater 2.chd"
    source_file.write_text("dummy", encoding="utf-8")

    dest = import_rom(source_file, "ps1", move=True, repo_root=mock_repo_root)

    assert dest.exists()
    assert dest.name == "tony_hawks_pro_skater_2.chd"
    assert not source_file.exists()  # Movido com sucesso


def test_import_rom_prohibited_extension(tmp_path: Path, mock_repo_root: Path) -> None:
    """Verifica se extensões proibidas para a plataforma levantam ValueError.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mock_repo_root: Fixture de raiz mockada do repositório.

    """
    # .chd é proibido no GameCube (exige .rvz)
    bad_gc = tmp_path / "smash_melee.chd"
    bad_gc.write_text("dummy", encoding="utf-8")

    with pytest.raises(ValueError, match="é proibida para a plataforma"):
        import_rom(bad_gc, "gc", repo_root=mock_repo_root)


def test_import_rom_unsupported_extension(tmp_path: Path, mock_repo_root: Path) -> None:
    """Verifica se extensão não catalogada levanta ValueError.

    Args:
        tmp_path: Diretório temporário.
        mock_repo_root: Fixture de raiz mockada.

    """
    bad_ext = tmp_path / "game.txt"
    bad_ext.write_text("dummy", encoding="utf-8")

    with pytest.raises(ValueError, match="não suportada"):
        import_rom(bad_ext, "snes", repo_root=mock_repo_root)


def test_import_rom_invalid_platform(tmp_path: Path, mock_repo_root: Path) -> None:
    """Verifica se código de plataforma inválido levanta ValueError.

    Args:
        tmp_path: Diretório temporário.
        mock_repo_root: Fixture de raiz mockada.

    """
    sample = tmp_path / "game.sfc"
    sample.write_text("dummy", encoding="utf-8")

    with pytest.raises(ValueError, match="não suportada"):
        import_rom(sample, "invalid_platform", repo_root=mock_repo_root)


def test_import_rom_missing_file_raises_error(mock_repo_root: Path) -> None:
    """Verifica se arquivo inexistente levanta FileNotFoundError.

    Args:
        mock_repo_root: Fixture de raiz mockada.

    """
    missing = Path("missing_game.sfc")
    with pytest.raises(FileNotFoundError, match="não encontrado"):
        import_rom(missing, "snes", repo_root=mock_repo_root)


def test_import_rom_directory_as_source_raises_error(tmp_path: Path, mock_repo_root: Path) -> None:
    """Verifica se passar pasta para import_rom levanta IsADirectoryError.

    Args:
        tmp_path: Diretório temporário.
        mock_repo_root: Fixture de raiz mockada.

    """
    folder = tmp_path / "my_games"
    folder.mkdir()

    with pytest.raises(IsADirectoryError, match="é um diretório"):
        import_rom(folder, "snes", repo_root=mock_repo_root)


def test_import_rom_target_already_exists(tmp_path: Path, mock_repo_root: Path) -> None:
    """Verifica se destino já existente levanta FileExistsError.

    Args:
        tmp_path: Diretório temporário.
        mock_repo_root: Fixture de raiz mockada.

    """
    target = mock_repo_root / "data" / "roms" / "snes" / "game.sfc"
    target.write_text("existing", encoding="utf-8")

    source = tmp_path / "game.sfc"
    source.write_text("new", encoding="utf-8")

    with pytest.raises(FileExistsError, match="já existe"):
        import_rom(source, "snes", repo_root=mock_repo_root)


def test_import_roms_batch(tmp_path: Path, mock_repo_root: Path) -> None:
    """Verifica a importação em lote filtrando apenas arquivos compatíveis.

    Args:
        tmp_path: Diretório temporário.
        mock_repo_root: Fixture de raiz mockada.

    """
    batch_dir = tmp_path / "batch_downloads"
    batch_dir.mkdir()

    (batch_dir / "Chrono Trigger.sfc").write_text("dummy", encoding="utf-8")
    (batch_dir / "Super Metroid.smc").write_text("dummy", encoding="utf-8")
    (batch_dir / "readme.txt").write_text("ignored", encoding="utf-8")

    imported = import_roms_batch(batch_dir, "snes", move=False, repo_root=mock_repo_root)

    assert len(imported) == 2
    assert (mock_repo_root / "data" / "roms" / "snes" / "chrono_trigger.sfc").exists()
    assert (mock_repo_root / "data" / "roms" / "snes" / "super_metroid.smc").exists()
    assert not (mock_repo_root / "data" / "roms" / "snes" / "readme.txt").exists()


def test_import_rom_wii_and_n64_and_switch(tmp_path: Path, mock_repo_root: Path) -> None:
    """Verifica a importação de títulos para Wii, N64 e Switch com sanitização.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mock_repo_root: Fixture de raiz mockada.

    """
    # 1. Wii com RVZ (válido) e CHD (proibido)
    wii_valid = tmp_path / "Super Mario Galaxy.rvz"
    wii_valid.write_text("rvz", encoding="utf-8")
    dest_wii = import_rom(wii_valid, "wii", repo_root=mock_repo_root)
    assert dest_wii.name == "super_mario_galaxy.rvz"
    assert dest_wii.parent == mock_repo_root / "data" / "roms" / "wii"

    wii_bad = tmp_path / "Mario Kart Wii.chd"
    wii_bad.write_text("chd", encoding="utf-8")
    with pytest.raises(ValueError, match="é proibida para a plataforma"):
        import_rom(wii_bad, "wii", repo_root=mock_repo_root)

    # 2. N64 com Z64
    n64_valid = tmp_path / "Legend of Zelda - Ocarina of Time.z64"
    n64_valid.write_text("z64", encoding="utf-8")
    dest_n64 = import_rom(n64_valid, "n64", repo_root=mock_repo_root)
    assert dest_n64.name == "legend_of_zelda_-_ocarina_of_time.z64"
    assert dest_n64.parent == mock_repo_root / "data" / "roms" / "n64"

    # 3. Switch com NSP
    switch_valid = tmp_path / "Super Mario Odyssey.nsp"
    switch_valid.write_text("nsp", encoding="utf-8")
    dest_switch = import_rom(switch_valid, "switch", repo_root=mock_repo_root)
    assert dest_switch.name == "super_mario_odyssey.nsp"
    assert dest_switch.parent == mock_repo_root / "data" / "roms" / "switch"


def test_import_rom_same_file_idempotent(mock_repo_root: Path) -> None:
    """Garante que reimportar um arquivo já no destino não gere SameFileError.

    Args:
        mock_repo_root: Fixture de raiz mockada.

    """
    existing = mock_repo_root / "data" / "roms" / "snes" / "chrono_trigger.sfc"
    existing.write_text("rom", encoding="utf-8")

    result = import_rom(existing, "snes", move=False, repo_root=mock_repo_root)
    assert result == existing
    assert existing.read_text(encoding="utf-8") == "rom"


@pytest.mark.parametrize("conflict", ["existing", "normalized"])
def test_batch_move_checks_all_destinations(
    tmp_path: Path, mock_repo_root: Path, conflict: str
) -> None:
    """Preserva as origens quando o último destino do lote colide.

    Args:
        tmp_path: Diretório isolado de origem.
        mock_repo_root: Biblioteca de teste.
        conflict: Tipo de colisão a criar.
    """
    sources = tmp_path / "batch"
    sources.mkdir()
    target = mock_repo_root / "data" / "roms" / "snes"
    source_names = ["a_first.sfc", "Z Game.sfc"]
    if conflict == "existing":
        (target / "z_game.sfc").write_bytes(b"original")
    else:
        source_names.append("Z_Game.sfc")
    for name in source_names:
        (sources / name).write_bytes(name.encode())

    with pytest.raises(FileExistsError):
        import_roms_batch(sources, "snes", move=True, repo_root=mock_repo_root)

    assert {path.name for path in sources.iterdir()} == set(source_names)
    assert not (target / "a_first.sfc").exists()
    if conflict == "existing":
        assert (target / "z_game.sfc").read_bytes() == b"original"


def test_import_rom_discards_partial_copy(
    tmp_path: Path, mock_repo_root: Path, mocker: MockerFixture
) -> None:
    """Descarta uma cópia incompleta sem publicar a ROM ou remover a origem.

    Args:
        tmp_path: Diretório isolado de origem.
        mock_repo_root: Biblioteca de teste.
        mocker: Fixture para simular falha de escrita.
    """
    source = tmp_path / "game.sfc"
    source.write_bytes(b"complete")
    target = mock_repo_root / "data" / "roms" / "snes"

    def fail_copy(_source: Path, staged: Path) -> None:
        """Interrompe a escrita após gravar parte do arquivo.

        Args:
            _source: Origem da cópia.
            staged: Arquivo parcial criado antes da falha.

        Raises:
            OSError: Simula disco cheio.
        """
        staged.write_bytes(b"incomplete")
        assert not (target / "game.sfc").exists()
        raise OSError("disco cheio")

    mocker.patch.object(ingestion.shutil, "copy2", side_effect=fail_copy)

    with pytest.raises(OSError, match="disco cheio"):
        import_rom(source, "snes", repo_root=mock_repo_root)

    assert source.read_bytes() == b"complete"
    assert list(target.iterdir()) == []


@pytest.mark.parametrize("read_only", [False, True])
def test_batch_move_rolls_back_late_collision(
    tmp_path: Path, mock_repo_root: Path, mocker: MockerFixture, read_only: bool
) -> None:
    """Preserva a origem e a publicação concorrente quando há colisão tardia.

    Args:
        tmp_path: Diretório isolado de origem.
        mock_repo_root: Biblioteca de teste.
        mocker: Fixture para introduzir a colisão entre as fases.
        read_only: Indica se a primeira origem é somente leitura.
    """
    sources = tmp_path / "batch"
    sources.mkdir()
    names = ("a.sfc", "z.sfc")
    for name in names:
        (sources / name).write_bytes(name.encode())
    first_source = sources / names[0]
    if read_only:
        first_source.chmod(stat.S_IREAD)
    target = mock_repo_root / "data" / "roms" / "snes"
    collision = target / "z.sfc"
    stage_file = ingestion._stage_file

    def stage_with_collision(source: Path, staged: Path, move: bool) -> None:
        """Publica o destino concorrente após preparar o último arquivo.

        Args:
            source: ROM a preparar.
            staged: Destino temporário da preparação.
            move: Indica que a operação é de movimento.
        """
        stage_file(source, staged, move)
        if source.name == "z.sfc":
            collision.write_bytes(b"concorrente")

    mocker.patch.object(ingestion, "_stage_file", side_effect=stage_with_collision)

    with pytest.raises(FileExistsError):
        import_roms_batch(sources, "snes", move=True, repo_root=mock_repo_root)

    assert {path.name for path in sources.iterdir()} == set(names)
    assert list(target.iterdir()) == [collision]
    assert collision.read_bytes() == b"concorrente"
    if read_only:
        assert not first_source.stat().st_mode & stat.S_IWRITE


def test_import_rom_move_read_only_source(tmp_path: Path, mock_repo_root: Path) -> None:
    """Move com sucesso uma origem marcada como somente leitura.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mock_repo_root: Biblioteca de teste.
    """
    source = tmp_path / "Read Only Game.sfc"
    source.write_bytes(b"romdata")
    source.chmod(stat.S_IREAD)

    dest = import_rom(source, "snes", move=True, repo_root=mock_repo_root)
    assert dest.name == "read_only_game.sfc"
    assert dest.read_bytes() == b"romdata"
    assert not source.exists()
