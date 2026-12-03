"""Testes unitários para o módulo de busca e ingestão de ROMs (fetcher).

Valida a consulta de catálogo com cache local, filtragem de títulos,
download e extração de compactados e acionamento do pipeline de importação.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from pytest_mock import MockerFixture
from rich.console import Console

from retrogame_lab.fetcher import (
    ArchiveRomEntry,
    download_and_extract_rom,
    fetch_and_ingest_rom,
    get_archive_catalog,
    run_interactive_snes_fetcher,
    search_catalog,
)


def test_get_archive_catalog_cached(mock_repo_root: Path) -> None:
    """Verifica que o catálogo é lido diretamente do cache local quando disponível.

    Args:
        mock_repo_root: Fixture de raiz mockada do repositório.

    """
    scratch_dir = mock_repo_root / "scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    cache_file = scratch_dir / "cache_nointro-snes_files.json"

    dummy_data = [
        {"name": "Super Mario World (USA).zip", "size": "1048576"},
        {"name": "Chrono Trigger (USA).sfc", "size": "4194304"},
        {"name": "ignore_metadata.xml", "size": "123"},
    ]
    cache_file.write_text(json.dumps(dummy_data), encoding="utf-8")

    catalog = get_archive_catalog(repo_root=mock_repo_root)

    assert len(catalog) == 2
    titles = [item.title for item in catalog]
    assert "Super Mario World (USA)" in titles
    assert "Chrono Trigger (USA)" in titles


def test_get_archive_catalog_network_success(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica consulta de catálogo via rede e persistência no arquivo de cache.

    Args:
        mock_repo_root: Fixture de raiz mockada do repositório.
        mocker: Fixture do pytest-mock.

    """
    mock_response_data = {
        "result": [
            {"name": "Donkey Kong Country (USA).zip", "size": "2097152"},
            {"name": "ignore_me.sqlite", "size": "5000"},
        ]
    }
    mock_bytes = json.dumps(mock_response_data).encode("utf-8")

    mock_resp = mocker.MagicMock()
    mock_resp.read.return_value = mock_bytes
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    mocker.patch("urllib.request.urlopen", return_value=mock_resp)

    catalog = get_archive_catalog(repo_root=mock_repo_root)

    assert len(catalog) == 1
    assert catalog[0].title == "Donkey Kong Country (USA)"
    assert catalog[0].filename == "Donkey Kong Country (USA).zip"
    assert catalog[0].size_bytes == 2097152

    cache_file = mock_repo_root / "scratch" / "cache_nointro-snes_files.json"
    assert cache_file.exists()


def test_get_archive_catalog_network_error(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica lançamento de RuntimeError se houver falha de rede sem cache local.

    Args:
        mock_repo_root: Fixture de raiz mockada do repositório.
        mocker: Fixture do pytest-mock.

    """
    mocker.patch(
        "urllib.request.urlopen",
        side_effect=OSError("Falha de conexão com archive.org"),
    )

    with pytest.raises(RuntimeError, match="Falha ao consultar catálogo remoto"):
        get_archive_catalog(repo_root=mock_repo_root, force_refresh=True)


def test_search_catalog() -> None:
    """Verifica filtragem por múltiplos termos e limitação de resultados."""
    items = [
        ArchiveRomEntry("Super Mario World (USA).zip", "Super Mario World (USA)", 100, "url1"),
        ArchiveRomEntry("Super Mario Kart (USA).zip", "Super Mario Kart (USA)", 200, "url2"),
        ArchiveRomEntry("Chrono Trigger (USA).zip", "Chrono Trigger (USA)", 300, "url3"),
    ]

    all_res = search_catalog(items, query="", limit=10)
    assert len(all_res) == 3

    mario_res = search_catalog(items, query="mario", limit=10)
    assert len(mario_res) == 2

    kart_res = search_catalog(items, query="mario kart", limit=10)
    assert len(kart_res) == 1
    assert kart_res[0].title == "Super Mario Kart (USA)"

    empty_res = search_catalog(items, query="zelda", limit=10)
    assert len(empty_res) == 0


def test_download_and_extract_rom_uncompressed(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica download de arquivo de ROM já descompactado (.sfc).

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mocker: Fixture do pytest-mock.

    """
    entry = ArchiveRomEntry(
        filename="Sample_Game.sfc",
        title="Sample Game",
        size_bytes=10,
        download_url="https://archive.org/download/test/Sample_Game.sfc",
    )

    fake_bytes = b"SFC_HEADER_CONTENT"
    mock_resp = mocker.MagicMock()
    mock_resp.read.side_effect = [fake_bytes, b""]
    mock_resp.headers = {"Content-Length": str(len(fake_bytes))}
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    mocker.patch("urllib.request.urlopen", return_value=mock_resp)

    result_path = download_and_extract_rom(entry, tmp_path)

    assert result_path.exists()
    assert result_path.name == "Sample_Game.sfc"
    assert result_path.read_bytes() == fake_bytes


def test_download_and_extract_rom_zip(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica download e extração de ROM contida em arquivo compactado .zip.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mocker: Fixture do pytest-mock.

    """
    entry = ArchiveRomEntry(
        filename="Super Mario World (USA).zip",
        title="Super Mario World (USA)",
        size_bytes=100,
        download_url="https://archive.org/download/test/smw.zip",
    )

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w") as zf:
        zf.writestr("Super Mario World (USA).sfc", b"SFC_GAME_DATA")
    zip_bytes = zip_buffer.getvalue()

    mock_resp = mocker.MagicMock()
    mock_resp.read.side_effect = [zip_bytes, b""]
    mock_resp.headers = {"Content-Length": str(len(zip_bytes))}
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    mocker.patch("urllib.request.urlopen", return_value=mock_resp)

    result_path = download_and_extract_rom(entry, tmp_path)

    assert result_path.exists()
    assert result_path.name == "Super Mario World (USA).sfc"
    assert result_path.read_bytes() == b"SFC_GAME_DATA"
    # O arquivo .zip original deve ter sido removido
    assert not (tmp_path / entry.filename).exists()


def test_download_and_extract_rom_zip_no_rom(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica que RuntimeError é lançado quando o zip não contém arquivo .sfc ou .smc.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mocker: Fixture do pytest-mock.

    """
    entry = ArchiveRomEntry(
        filename="Invalid.zip",
        title="Invalid Game",
        size_bytes=100,
        download_url="https://archive.org/download/test/invalid.zip",
    )

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w") as zf:
        zf.writestr("readme.txt", b"NO ROM HERE")
    zip_bytes = zip_buffer.getvalue()

    mock_resp = mocker.MagicMock()
    mock_resp.read.side_effect = [zip_bytes, b""]
    mock_resp.headers = {"Content-Length": str(len(zip_bytes))}
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    mocker.patch("urllib.request.urlopen", return_value=mock_resp)

    with pytest.raises(RuntimeError, match="não contém arquivos"):
        download_and_extract_rom(entry, tmp_path, platform_code="snes")


def test_fetch_and_ingest_rom(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica o pipeline completo: download, extração e importação canônica com sanitização.

    Args:
        mock_repo_root: Fixture de raiz mockada do repositório.
        mocker: Fixture do pytest-mock.

    """
    entry = ArchiveRomEntry(
        filename="Chrono Trigger (USA).zip",
        title="Chrono Trigger (USA)",
        size_bytes=50,
        download_url="https://archive.org/download/test/ct.zip",
    )

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w") as zf:
        zf.writestr("Chrono Trigger (USA).sfc", b"CHRONO_TRIGGER_DATA")
    zip_bytes = zip_buffer.getvalue()

    mock_resp = mocker.MagicMock()
    mock_resp.read.side_effect = [zip_bytes, b""]
    mock_resp.headers = {"Content-Length": str(len(zip_bytes))}
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    mocker.patch("urllib.request.urlopen", return_value=mock_resp)

    final_path = fetch_and_ingest_rom(entry, platform_code="snes", repo_root=mock_repo_root)

    assert final_path.exists()
    assert final_path.name == "chrono_trigger_(usa).sfc"
    assert final_path.parent == mock_repo_root / "data" / "roms" / "snes"
    assert final_path.read_bytes() == b"CHRONO_TRIGGER_DATA"


def test_run_interactive_snes_fetcher_flow(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica a execução do loop interativo selecionando um jogo e saindo.

    Args:
        mock_repo_root: Fixture de raiz mockada do repositório.
        mocker: Fixture do pytest-mock.

    """
    catalog = [
        ArchiveRomEntry("Super Mario World (USA).zip", "Super Mario World (USA)", 100, "url1"),
    ]
    mocker.patch("retrogame_lab.fetcher.get_archive_catalog", return_value=catalog)

    # Simula seleção "1", confirmação "s", enter "", e saída "q"
    mocker.patch("rich.prompt.Prompt.ask", side_effect=["1", "s", "", "q"])

    dummy_dest = mock_repo_root / "data" / "roms" / "snes" / "Super_Mario_World_(USA).sfc"
    dummy_dest.parent.mkdir(parents=True, exist_ok=True)
    dummy_dest.write_text("dummy", encoding="utf-8")

    mocker.patch("retrogame_lab.fetcher.fetch_and_ingest_rom", return_value=dummy_dest)

    console = Console(record=True)
    imported = run_interactive_snes_fetcher(repo_root=mock_repo_root, console=console)

    assert len(imported) == 1
    assert imported[0] == dummy_dest


def test_fetch_and_ingest_ps1_chd(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica download e ingestão canônica direta de imagem .chd de PlayStation 1.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        mocker: Fixture do pytest-mock.

    """
    entry = ArchiveRomEntry(
        filename="Crash Bandicoot (USA).chd",
        title="Crash Bandicoot (USA)",
        size_bytes=100,
        download_url="https://archive.org/download/test/crash.chd",
    )

    fake_bytes = b"MOCK_CHD_FILE"
    mock_resp = mocker.MagicMock()
    mock_resp.read.side_effect = [fake_bytes, b""]
    mock_resp.headers = {"Content-Length": str(len(fake_bytes))}
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    mocker.patch("urllib.request.urlopen", return_value=mock_resp)

    final_path = fetch_and_ingest_rom(entry, platform_code="ps1", repo_root=mock_repo_root)

    assert final_path.exists()
    assert final_path.name == "crash_bandicoot_(usa).chd"
    assert final_path.parent == mock_repo_root / "data" / "roms" / "ps1"


def test_run_interactive_fetcher_invalid_platform(mock_repo_root: Path) -> None:
    """Verifica se ValueError é levantado quando a plataforma for desconhecida.

    Args:
        mock_repo_root: Fixture de raiz mockada.

    """
    from retrogame_lab.fetcher import run_interactive_fetcher

    with pytest.raises(ValueError, match="Plataforma 'xbox' inválida"):
        run_interactive_fetcher(platform_code="xbox", repo_root=mock_repo_root)


def test_parse_title_metadata() -> None:
    """Verifica a extração de título limpo, tag de região e informações adicionais."""
    from retrogame_lab.fetcher import parse_title_metadata

    title1, reg1, extra1 = parse_title_metadata("Resident Evil 2 (USA) (Disc 1) (Rev 1)")
    assert title1 == "Resident Evil 2"
    assert reg1 == "USA"
    assert "Disc 1" in extra1

    title2, reg2, _ = parse_title_metadata("Sonic Adventure (Japan)")
    assert title2 == "Sonic Adventure"
    assert reg2 == "JPN"

    title3, reg3, _ = parse_title_metadata("Top Gear 2 (Brazil)")
    assert title3 == "Top Gear 2"
    assert reg3 == "BRA"


def test_format_helpers() -> None:
    """Verifica renderizadores auxiliares de badges e tamanhos de arquivos."""
    from retrogame_lab.fetcher import format_file_size, format_region_badge

    assert "USA" in format_region_badge("USA")
    assert "EUR" in format_region_badge("EUR")
    assert "JPN" in format_region_badge("JPN")
    assert "BRA" in format_region_badge("BRA")
    assert "Global" in format_region_badge("Outro")

    assert "MB" in format_file_size(15 * 1024 * 1024)
    assert "GB" in format_file_size(2 * 1024 * 1024 * 1024)
    assert "KB" in format_file_size(500 * 1024)
    assert "-" in format_file_size(0)


def test_run_interactive_fetcher_pagination_and_search(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica navegação por páginas (n/p) e busca textual direta.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        mocker: Fixture do pytest-mock.

    """
    from retrogame_lab.fetcher import run_interactive_fetcher

    catalog = [
        ArchiveRomEntry(f"Game_{i} (USA).zip", f"Game {i} (USA)", 100, f"url{i}") for i in range(35)
    ]
    mocker.patch("retrogame_lab.fetcher.get_archive_catalog", return_value=catalog)

    # Simula: vai para próxima página 'n', volta para anterior 'p', busca 'Game 10', sai 'q'
    mocker.patch("rich.prompt.Prompt.ask", side_effect=["n", "p", "Game 10", "q"])

    console = Console(record=True)
    res = run_interactive_fetcher(platform_code="snes", repo_root=mock_repo_root, console=console)
    assert res == []


def test_resolve_initial_identifier() -> None:
    """Verifica a resolução dinâmica de coleções e partições por plataforma e termo."""
    from retrogame_lab.fetcher import resolve_initial_identifier

    # Identificador customizado tem precedência
    assert resolve_initial_identifier("snes", "mario", "custom-id") == "custom-id"

    # SNES padrão
    assert resolve_initial_identifier("snes", "mario") == "nointro-snes"

    # PS1 canônico
    assert resolve_initial_identifier("ps1", "resident") == "chd_psx"

    # PS2 roteamento de letras
    assert resolve_initial_identifier("ps2", "colossus") == "ps2-redump-usa-chd-part-C"
    assert resolve_initial_identifier("ps2", "shadow") == "ps2-redump-usa-chd-part-S"
    assert resolve_initial_identifier("ps2", "007 agent") == "ps2-redump-usa-chd-part-0"
    assert resolve_initial_identifier("ps2", "") == "ps2-redump-usa-chd-part-A"

    # PSP roteamento Part 1 (A-M) vs Part 2 (N-Z)
    assert resolve_initial_identifier("psp", "god of war") == "psp-chd-zstd-redump-part1"
    assert resolve_initial_identifier("psp", "persona 3") == "psp-chd-zstd-redump-part2"

    # Wii roteamento em partes
    assert resolve_initial_identifier("wii", "mario") == "Wii-p2-US-Arquivista"
    assert resolve_initial_identifier("wii", "zelda") == "Wii-p3-US-Arquivista"
    assert resolve_initial_identifier("wii", "donkey") == "Wii-p1-EU-Arquivista"
    assert resolve_initial_identifier("wii", "") == "Wii-p2-US-Arquivista"

    # N64 acervo TOSEC
    assert resolve_initial_identifier("n64", "mario") == "N64TOSEC"
    assert resolve_initial_identifier("n64", "") == "N64TOSEC"

    # PS3 roteamento alfabético
    assert resolve_initial_identifier("ps3", "uncharted") == "sony_playstation3_u_part1"
    assert resolve_initial_identifier("ps3", "") == "sony_playstation3_a_part1"

    # Xbox 360 roteamento alfabético
    assert resolve_initial_identifier("xbox360", "halo") == "microsoft_xbox360_h"
    assert resolve_initial_identifier("xbox360", "") == "microsoft_xbox360_a_part1"

    # Switch acervo de backups
    assert resolve_initial_identifier("switch", "mario") == "Switch-Backups"
    assert resolve_initial_identifier("switch", "") == "Switch-Backups"


def test_get_archive_catalog_subfolder_names(mock_repo_root: Path) -> None:
    """Verifica se arquivos dentro de subpastas do acervo têm o prefixo limpo no título.

    Args:
        mock_repo_root: Fixture de raiz mockada do repositório.

    """
    scratch_dir = mock_repo_root / "scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    cache_file = scratch_dir / "cache_chd_psx_files.json"

    dummy_data = [
        {"name": "CHD-PSX-USA/Resident Evil (USA).chd", "size": "318837841"},
        {"name": "CHD-PSX-USA/Silent Hill (USA).chd", "size": "350000000"},
    ]
    cache_file.write_text(json.dumps(dummy_data), encoding="utf-8")

    catalog = get_archive_catalog(
        identifier="chd_psx", platform_code="ps1", repo_root=mock_repo_root
    )

    assert len(catalog) == 2
    assert catalog[0].filename == "CHD-PSX-USA/Resident Evil (USA).chd"
    assert catalog[0].title == "Resident Evil (USA)"
    assert catalog[0].clean_title == "Resident Evil"
    assert catalog[0].region_tag == "USA"
    assert catalog[0].extension == ".chd"


def test_find_ps2_partition_with_matches_cache(mock_repo_root: Path) -> None:
    """Verifica localização rápida de títulos em partições de PS2 a partir do cache local.

    Args:
        mock_repo_root: Fixture de raiz mockada do repositório.

    """
    from retrogame_lab.fetcher import find_ps2_partition_with_matches

    scratch_dir = mock_repo_root / "scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    cache_s = scratch_dir / "cache_ps2-redump-usa-chd-part-S_files.json"

    dummy_s = [
        {"name": "Shadow of the Colossus (USA).chd", "size": "1110008023"},
        {"name": "Silent Hill 2 (USA).chd", "size": "2100000000"},
    ]
    cache_s.write_text(json.dumps(dummy_s), encoding="utf-8")

    found = find_ps2_partition_with_matches(query="colossus", repo_root=mock_repo_root)
    assert found == "ps2-redump-usa-chd-part-S"

    found_empty = find_ps2_partition_with_matches(query="", repo_root=mock_repo_root)
    assert found_empty is None


def test_run_interactive_fetcher_letra_and_parte_commands(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica os comandos interativos /letra (PS2) e /parte (PSP).

    Args:
        mock_repo_root: Fixture de raiz mockada.
        mocker: Fixture do pytest-mock.

    """
    from retrogame_lab.fetcher import run_interactive_fetcher

    catalog_s = [ArchiveRomEntry("Shadow (USA).chd", "Shadow (USA)", 100, "url1")]
    catalog_part2 = [ArchiveRomEntry("Tekken (USA).chd", "Tekken (USA)", 200, "url2")]

    def fake_catalog(identifier: str, platform_code: str, **kwargs: Any) -> list[ArchiveRomEntry]:
        if "part-S" in identifier:
            return catalog_s
        if "part2" in identifier:
            return catalog_part2
        return [ArchiveRomEntry("Default (USA).chd", "Default (USA)", 50, "url0")]

    mocker.patch("retrogame_lab.fetcher.get_archive_catalog", side_effect=fake_catalog)

    # Simula troca de letra no PS2: '/letra s', depois sai 'q'
    mocker.patch("rich.prompt.Prompt.ask", side_effect=["/letra s", "q"])
    console = Console(record=True)
    res_ps2 = run_interactive_fetcher(
        platform_code="ps2", repo_root=mock_repo_root, console=console
    )
    assert res_ps2 == []

    # Simula troca de parte no PSP: '/parte 2', depois sai 'q'
    mocker.patch("rich.prompt.Prompt.ask", side_effect=["/parte 2", "q"])
    res_psp = run_interactive_fetcher(
        platform_code="psp", repo_root=mock_repo_root, console=console
    )
    assert res_psp == []

    # Simula troca de parte no Wii: '/parte 1', depois sai 'q'
    mocker.patch("rich.prompt.Prompt.ask", side_effect=["/parte 1", "q"])
    res_wii = run_interactive_fetcher(
        platform_code="wii", repo_root=mock_repo_root, console=console
    )
    assert res_wii == []

    # Simula troca de letra no PS3: '/letra u', depois sai 'q'
    mocker.patch("rich.prompt.Prompt.ask", side_effect=["/letra u", "q"])
    res_ps3 = run_interactive_fetcher(
        platform_code="ps3", repo_root=mock_repo_root, console=console
    )
    assert res_ps3 == []


def test_download_and_extract_rom_http_auth_error(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """Verifica interceptação amigável de HTTP 401/403/500 com orientações sobre login e .env.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mocker: Fixture do pytest-mock.

    """
    import urllib.error

    entry = ArchiveRomEntry(
        filename="Tony Hawk's Pro Skater 2 (USA).chd",
        title="Tony Hawk's Pro Skater 2 (USA)",
        size_bytes=100,
        download_url="https://archive.org/download/chd_psx/thps2.chd",
    )

    fake_err_401 = urllib.error.HTTPError(
        url=entry.download_url,
        code=401,
        msg="Unauthorized",
        hdrs={},  # type: ignore[arg-type]
        fp=None,
    )
    mocker.patch("urllib.request.urlopen", side_effect=fake_err_401)

    with pytest.raises(RuntimeError, match="Acesso restrito no Internet Archive"):
        download_and_extract_rom(entry, tmp_path, platform_code="ps1")

    # HTTP 403 também exige autenticação
    fake_err_403 = urllib.error.HTTPError(
        url=entry.download_url,
        code=403,
        msg="Forbidden",
        hdrs={},  # type: ignore[arg-type]
        fp=None,
    )
    mocker.patch("urllib.request.urlopen", side_effect=fake_err_403)
    with pytest.raises(RuntimeError, match="Acesso restrito no Internet Archive"):
        download_and_extract_rom(entry, tmp_path, platform_code="ps1")

    # HTTP 500 é erro do servidor, não erro de autenticação
    fake_err_500 = urllib.error.HTTPError(
        url=entry.download_url,
        code=500,
        msg="Internal Server Error",
        hdrs={},  # type: ignore[arg-type]
        fp=None,
    )
    mocker.patch("urllib.request.urlopen", side_effect=fake_err_500)

    with pytest.raises(RuntimeError, match="Falha durante o download"):
        download_and_extract_rom(entry, tmp_path, platform_code="ps1")


def test_download_handles_non_numeric_content_length_and_cleans_unsupported(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """Trata Content-Length inválido e remove arquivo temporário de extensão não suportada.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mocker: Fixture do pytest-mock.
    """
    entry = ArchiveRomEntry(
        filename="archive.rar",
        title="Archive",
        size_bytes=10,
        download_url="https://archive.org/download/test/archive.rar",
    )
    mock_resp = mocker.MagicMock()
    mock_resp.read.side_effect = [b"DATA", b""]
    mock_resp.headers = {"Content-Length": "unknown"}
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None
    mocker.patch("urllib.request.urlopen", return_value=mock_resp)

    with pytest.raises(RuntimeError, match="Formato compactado não suportado"):
        download_and_extract_rom(entry, tmp_path, platform_code="snes")
    assert not (tmp_path / "archive.rar").exists()


def test_find_ps2_partition_creates_missing_scratch_dir(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Cria scratch/ automaticamente antes de gravar o cache da busca remota de PS2.

    Args:
        mock_repo_root: Raiz isolada sem diretório scratch/.
        mocker: Fixture do pytest-mock.
    """
    from retrogame_lab.fetcher import find_ps2_partition_with_matches

    payload = json.dumps({"result": [{"name": "God of War (USA).chd"}]}).encode("utf-8")
    mock_resp = mocker.MagicMock()
    mock_resp.read.return_value = payload
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None
    mocker.patch("urllib.request.urlopen", return_value=mock_resp)

    assert not (mock_repo_root / "scratch").exists()
    found = find_ps2_partition_with_matches("god of war", repo_root=mock_repo_root)
    assert found == "ps2-redump-usa-chd-part-g_202207"
    assert (
        mock_repo_root / "scratch" / "cache_ps2-redump-usa-chd-part-g_202207_files.json"
    ).is_file()


def test_load_env_credentials_and_headers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifica o carregamento de credenciais do .env e construção de headers HTTP.

    Args:
        tmp_path: Diretório temporário simulando repo_root.
        monkeypatch: Fixture do pytest para variáveis de ambiente.

    """
    from retrogame_lab.fetcher import get_ia_auth_headers, load_env_credentials

    # Limpa variáveis de ambiente para isolamento do teste
    monkeypatch.delenv("IA_ACCESS_KEY", raising=False)
    monkeypatch.delenv("IA_SECRET_KEY", raising=False)
    monkeypatch.delenv("IA_COOKIE", raising=False)

    # Cria arquivo .env simulado
    env_content = (
        "# Arquivo de configuracao\n"
        "IA_ACCESS_KEY=my_access_key_123\n"
        'IA_SECRET_KEY="my_secret_key_456"\n'
        "IA_COOKIE='logged-in-user=test@user; logged-in-sig=sig123'\n"
    )
    (tmp_path / ".env").write_text(env_content, encoding="utf-8")

    creds = load_env_credentials(repo_root=tmp_path)
    assert creds["IA_ACCESS_KEY"] == "my_access_key_123"
    assert creds["IA_SECRET_KEY"] == "my_secret_key_456"
    assert "logged-in-sig=sig123" in creds["IA_COOKIE"]

    headers = get_ia_auth_headers(repo_root=tmp_path)
    assert headers["Authorization"] == "LOW my_access_key_123:my_secret_key_456"
    assert "logged-in-sig=sig123" in headers["Cookie"]


def test_render_header_panel_platform_order() -> None:
    """Garante que o cabeçalho do fetcher exiba as plataformas em ordem cronológica por geração."""
    from rich.console import Console

    from retrogame_lab.fetcher import PLATFORM_ARCHIVE_CONFIGS, render_header_panel

    expected_order = [
        "SNES",
        "PS1",
        "N64",
        "DC",
        "PS2",
        "GC",
        "PSP",
        "XBOX360",
        "PS3",
        "WII",
        "SWITCH",
    ]
    assert [code.upper() for code in PLATFORM_ARCHIVE_CONFIGS] == expected_order

    panel = render_header_panel(
        platform_code="wii",
        identifier="Wii-p2-US-Arquivista",
        total_items=456,
        description="Redump Nintendo Wii",
    )
    console = Console(width=120, force_terminal=False)
    with console.capture() as capture:
        console.print(panel)
    rendered = capture.get()

    positions = [rendered.index(f" {label} ") for label in expected_order]
    assert positions == sorted(positions)


def test_render_controls_panel_shows_navigation_shortcuts() -> None:
    """Garante que os atalhos de paginação e seleção sejam renderizados sem perda pelo Rich."""
    from rich.console import Console

    from retrogame_lab.fetcher import render_controls_panel

    console = Console(width=140, force_terminal=False)
    with console.capture() as capture:
        console.print(render_controls_panel("switch"))
    rendered = capture.get()

    assert "[1-N]" in rendered
    assert "[n / p]" in rendered
    assert "Próxima / Anterior" in rendered


def test_get_archive_catalog_sanitizes_cache_identifier(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Garante que identificadores com '/' sejam sanitizados ao gravar cache local.

    Args:
        mock_repo_root: Fixture de raiz mockada do repositório.
        mocker: Fixture do pytest-mock.

    """
    mock_response_data = {"result": [{"name": "Game (USA).sfc", "size": "1024"}]}
    mock_resp = mocker.MagicMock()
    mock_resp.read.return_value = json.dumps(mock_response_data).encode("utf-8")
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None
    mocker.patch("urllib.request.urlopen", return_value=mock_resp)

    catalog = get_archive_catalog(
        identifier="custom/subcollection",
        platform_code="snes",
        repo_root=mock_repo_root,
    )

    assert len(catalog) == 1
    cache_file = mock_repo_root / "scratch" / "cache_custom_subcollection_files.json"
    assert cache_file.is_file()


def test_download_and_extract_rom_uses_copyfileobj(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """Garante extração de ZIP via stream com shutil.copyfileobj.

    Args:
        tmp_path: Diretório temporário do pytest.
        mocker: Fixture do pytest-mock.

    """
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w") as zf:
        zf.writestr("Super Metroid (USA).sfc", b"ROMDATA" * 16)
    zip_bytes = zip_buffer.getvalue()

    mock_resp = mocker.MagicMock()
    mock_resp.headers = {"Content-Length": str(len(zip_bytes))}
    mock_resp.read.side_effect = [zip_bytes, b""]
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None
    mocker.patch("urllib.request.urlopen", return_value=mock_resp)

    copy_spy = mocker.spy(
        __import__("retrogame_lab.fetcher", fromlist=["shutil"]).shutil,
        "copyfileobj",
    )

    entry = ArchiveRomEntry(
        filename="Super Metroid (USA).zip",
        title="Super Metroid (USA)",
        size_bytes=len(zip_bytes),
        download_url="https://archive.org/download/nointro-snes/Super%20Metroid%20(USA).zip",
    )
    out = download_and_extract_rom(entry, tmp_path, platform_code="snes")

    assert out.name == "Super Metroid (USA).sfc"
    assert out.read_bytes() == b"ROMDATA" * 16
    assert copy_spy.call_count == 1


def test_parse_title_metadata_avoids_substring_false_positives() -> None:
    """Garante que tags como (Encrypted) ou (Ninja) não sejam confundidas com BRA ou JPN."""
    from retrogame_lab.fetcher import parse_title_metadata

    clean, region, extra = parse_title_metadata("Game Title (Encrypted) (Ninja)")
    assert clean == "Game Title"
    assert region == "Global"
    assert extra == "Encrypted, Ninja"

    _, region_br, _ = parse_title_metadata("Super Bomberman (Pt-Br)")
    assert region_br == "BRA"

    _, region_jp, _ = parse_title_metadata("Chrono Trigger (JP)")
    assert region_jp == "JPN"


def test_run_interactive_fetcher_rollback_on_switch_error(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Garante que active_plat e catalog não fiquem dessincronizados em falha de /plat ou /colecao.

    Args:
        mock_repo_root: Fixture de raiz mockada do repositório.
        mocker: Fixture do pytest-mock.

    """
    from retrogame_lab.fetcher import run_interactive_fetcher

    snes_entries = [
        ArchiveRomEntry(
            filename="Super Mario World (USA).zip",
            title="Super Mario World (USA)",
            size_bytes=1024,
            download_url="https://archive.org/download/nointro-snes/smw.zip",
            clean_title="Super Mario World",
            region_tag="USA",
            extension=".zip",
        )
    ]

    def fake_catalog(
        identifier: str,
        platform_code: str,
        repo_root: Path | None = None,
        force_refresh: bool = False,
    ) -> list[ArchiveRomEntry]:
        if platform_code == "ps1" or identifier == "broken-col":
            raise RuntimeError("Erro de rede simulado")
        return snes_entries

    mocker.patch("retrogame_lab.fetcher.get_archive_catalog", side_effect=fake_catalog)
    mocker.patch(
        "rich.prompt.Prompt.ask",
        side_effect=["/plat ps1", "/colecao broken-col", "1, 99", "q"],
    )

    console = Console(record=True, width=120)
    result = run_interactive_fetcher(
        platform_code="snes",
        repo_root=mock_repo_root,
        console=console,
    )

    output = console.export_text()
    assert result == []
    assert "Falha ao carregar catálogo" in output
    assert "Erro ao consultar coleção" in output
    assert "Índice(s) inválido(s)" in output
    assert "Super Nintendo Entertainment System" in output


def test_search_alternative_partitions_psp_wii_ps3(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Valida busca automática em partições alternativas para PSP, Wii e PS3.

    Args:
        mock_repo_root: Fixture de raiz mockada do repositório.
        mocker: Fixture do pytest-mock.

    """
    from retrogame_lab.fetcher import _search_alternative_partitions

    def fake_catalog(
        identifier: str,
        platform_code: str,
        repo_root: Path | None = None,
        force_refresh: bool = False,
    ) -> list[ArchiveRomEntry]:
        if identifier == "psp-chd-zstd-redump-part2":
            return [
                ArchiveRomEntry(
                    filename="Tekken 6 (USA).chd",
                    title="Tekken 6 (USA)",
                    size_bytes=1024,
                    download_url="https://archive.org/download/psp/tekken6.chd",
                )
            ]
        if identifier == "Wii-p3-US-Arquivista":
            return [
                ArchiveRomEntry(
                    filename="Xenoblade Chronicles (USA).rvz",
                    title="Xenoblade Chronicles (USA)",
                    size_bytes=2048,
                    download_url="https://archive.org/download/wii/xeno.rvz",
                )
            ]
        if identifier == "sony_playstation3_g_part2":
            return [
                ArchiveRomEntry(
                    filename="God of War III (USA).iso",
                    title="God of War III (USA)",
                    size_bytes=4096,
                    download_url="https://archive.org/download/ps3/gow3.iso",
                )
            ]
        return []

    mocker.patch("retrogame_lab.fetcher.get_archive_catalog", side_effect=fake_catalog)
    console = Console(record=True)

    psp_res = _search_alternative_partitions(
        "psp", "psp-chd-zstd-redump-part1", "tekken", mock_repo_root, console
    )
    assert psp_res is not None
    assert psp_res[0] == "psp-chd-zstd-redump-part2"

    wii_res = _search_alternative_partitions(
        "wii", "Wii-p1-EU-Arquivista", "xenoblade", mock_repo_root, console
    )
    assert wii_res is not None
    assert wii_res[0] == "Wii-p3-US-Arquivista"

    ps3_res = _search_alternative_partitions(
        "ps3", "sony_playstation3_g_part1", "god of war", mock_repo_root, console
    )
    assert ps3_res is not None
    assert ps3_res[0] == "sony_playstation3_g_part2"
