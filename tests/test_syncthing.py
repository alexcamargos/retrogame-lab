"""Testes unitários e de integração para o subsistema de validação e provisionamento do Syncthing.

Valida regras de .stignore, detecção do executável, parse do config.xml, testes de API REST,
auditoria no Android via ADB, geração de configurações portáteis e comandos CLI.
"""

import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from pytest_mock import MockerFixture
from typer.testing import CliRunner

from retrogame_lab.cli import app
from retrogame_lab.syncthing import (
    ANDROID_SYNCTHING_API_KEY_ENV,
    DESKTOP_MEDIA_IGNORE_PATTERNS,
    MANDATORY_IGNORE_PATTERNS,
    STIGNORE_MEDIA_RULES,
    STIGNORE_SAVE_RULES,
    AndroidSyncthingIdentity,
    SyncthingDeviceInfo,
    SyncthingFolderConfig,
    SyncthingValidationReport,
    ValidationItem,
    ValidationStatus,
    WindowsSyncthingSetup,
    apply_android_syncthing_setup,
    apply_windows_syncthing_config,
    audit_android_syncthing,
    audit_windows_syncthing,
    check_syncthing_rest_api,
    find_windows_syncthing_binary,
    find_windows_syncthing_config,
    get_connected_adb_devices,
    is_valid_syncthing_device_id,
    is_windows_syncthing_running,
    parse_windows_syncthing_config,
    read_android_syncthing_identity,
    render_syncthing_report,
    run_adb_command,
    run_syncthing_validation,
    start_windows_syncthing_daemon,
    validate_stignore_content,
)

runner = CliRunner()
ANDROID_SYNCTHING_ID = "AFMVTPS-CB2OY5G-NQ55K45-6LCQIU2-YAMHTS2-C4PGASG-QJB3RIY-DEUAHAM"
OTHER_SYNCTHING_ID = "P56IOI7-MZJNU2Y-IQGDREY-DM2MGTI-MGL3BXN-PQ6W5BM-TBBZ4TJ-XZWICQ2"
WINDOWS_SYNCTHING_ID = "MFZWI3D-BONSGYC-YLTMRWG-C43ENR5-QXGZDMM-FZWI3DP-BONSGYY-LTMRWAD"


@pytest.fixture
def windows_config(
    tmp_path: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Isola o diretório Windows e simula a geração da identidade pelo binário.

    Args:
        tmp_path: Diretório temporário do teste.
        mocker: Fixture para simular os subcomandos do Syncthing.
        monkeypatch: Fixture para selecionar o diretório de configuração.

    Returns:
        Caminho esperado do config.xml gerado no teste.
    """
    home = tmp_path / "st-home"
    config = home / "config.xml"
    binary = tmp_path / "syncthing.exe"
    monkeypatch.delenv("STCONFDIR", raising=False)
    monkeypatch.setenv("STHOMEDIR", str(home))
    mocker.patch("retrogame_lab.syncthing.find_windows_syncthing_binary", return_value=binary)
    mocker.patch("retrogame_lab.syncthing.is_windows_syncthing_running", return_value=False)

    def generate(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        """Simula a criação dos arquivos locais esperados pelo provisionamento.

        Args:
            command: Comando Syncthing executado.
            **kwargs: Opções de execução usadas na chamada.

        Returns:
            Processo concluído com sucesso.
        """
        assert command == [str(binary), "generate", "--home", str(home)]
        assert kwargs["check"] is True
        home.mkdir(exist_ok=True)
        config.write_text(
            f'<configuration><device id="{WINDOWS_SYNCTHING_ID}"/></configuration>',
            encoding="utf-8",
        )
        (home / "cert.pem").touch()
        (home / "key.pem").touch()
        return subprocess.CompletedProcess(command, 0)

    def device_id(command: list[str], **kwargs: object) -> str:
        """Confere que o ID é lido do mesmo diretório gerado.

        Args:
            command: Comando Syncthing executado.
            **kwargs: Opções de execução usadas na chamada.

        Returns:
            ID local simulado.
        """
        assert command == [str(binary), "device-id", "--home", str(home)]
        assert kwargs["timeout"] == 5
        return WINDOWS_SYNCTHING_ID

    mocker.patch("retrogame_lab.syncthing.subprocess.run", side_effect=generate)
    mocker.patch("retrogame_lab.syncthing.subprocess.check_output", side_effect=device_id)
    return config


def test_validate_stignore_content_valid(tmp_path: Path) -> None:
    """Verifica se um .stignore completo com todas as regras é validado como True.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    Returns:
        None.

    Raises:
        None.
    """
    stignore = tmp_path / ".stignore"
    stignore.write_text("\n".join(STIGNORE_SAVE_RULES), encoding="utf-8")

    is_valid, missing = validate_stignore_content(stignore)
    assert is_valid is True
    assert missing == []


def test_validate_stignore_content_missing_rules(tmp_path: Path) -> None:
    """Verifica a detecção de regras ausentes no arquivo .stignore.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    Returns:
        None.

    Raises:
        None.
    """
    stignore = tmp_path / ".stignore"
    stignore.write_text("*.state*\n*.tmp*\n", encoding="utf-8")

    is_valid, missing = validate_stignore_content(stignore)
    assert is_valid is False
    assert "*.s[0-9][0-9]" in missing
    assert "*.ppst*" in missing
    assert "PPSSPP_STATE/" in missing
    assert "ps3/" in missing


def test_validate_stignore_content_missing_file(tmp_path: Path) -> None:
    """Verifica o comportamento quando o arquivo .stignore não existe fisicamente.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    Returns:
        None.

    Raises:
        None.
    """
    stignore = tmp_path / "non_existent_.stignore"
    is_valid, missing = validate_stignore_content(stignore)
    assert is_valid is False
    assert len(missing) == len(MANDATORY_IGNORE_PATTERNS)


def test_find_windows_syncthing_binary_in_path(mocker: MockerFixture, tmp_path: Path) -> None:
    """Verifica a localização do binário syncthing.exe quando presente no PATH.

    Args:
        mocker: Fixture do pytest-mock.
        tmp_path: Diretório temporário fornecido pelo pytest.

    Returns:
        None.

    Raises:
        None.
    """
    fake_bin = tmp_path / "syncthing.exe"
    fake_bin.touch()
    mocker.patch("shutil.which", return_value=str(fake_bin))

    found = find_windows_syncthing_binary()
    assert found == fake_bin.resolve()


def test_find_windows_syncthing_binary_via_winget(
    mocker: MockerFixture,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifica a localização do syncthing.exe no link simbólico do WinGet.

    Args:
        mocker: Fixture do pytest-mock.
        tmp_path: Diretório temporário fornecido pelo pytest.
        monkeypatch: Fixture de variáveis de ambiente.

    Returns:
        None.

    Raises:
        None.
    """
    mocker.patch("shutil.which", return_value=None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    winget_dir = tmp_path / "Microsoft" / "WinGet" / "Links"
    winget_dir.mkdir(parents=True, exist_ok=True)
    winget_bin = winget_dir / "syncthing.exe"
    winget_bin.touch()

    found = find_windows_syncthing_binary()
    assert found == winget_bin


def test_is_windows_syncthing_running(mocker: MockerFixture) -> None:
    """Verifica a identificação do processo do Syncthing em execução e parado.

    Args:
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mocker.patch(
        "subprocess.check_output",
        return_value='"syncthing.exe","1234","Console","1","45.000 K"',
    )
    assert is_windows_syncthing_running() is True

    mocker.patch(
        "subprocess.check_output",
        return_value="INFO: No tasks are running which match the specified criteria.",
    )
    assert is_windows_syncthing_running() is False

    mocker.patch("subprocess.check_output", side_effect=Exception("tasklist error"))
    assert is_windows_syncthing_running() is False


def test_is_valid_syncthing_device_id() -> None:
    """Verifica a validação rigorosa de formato de Device ID do Syncthing.

    Args:
        None.

    Returns:
        None.

    Raises:
        None.
    """
    valid_id = "AFMVTPS-CB2OY5G-NQ55K45-6LCQIU2-YAMHTS2-C4PGASG-QJB3RIY-DEUAHAM"
    assert is_valid_syncthing_device_id(valid_id) is True

    valid_raw = valid_id.replace("-", "")
    assert is_valid_syncthing_device_id(valid_raw) is True

    assert is_valid_syncthing_device_id("0091208971") is False
    assert is_valid_syncthing_device_id("emulator-5554") is False
    assert is_valid_syncthing_device_id("") is False
    assert is_valid_syncthing_device_id(None) is False


def test_start_windows_syncthing_daemon(mocker: MockerFixture) -> None:
    """Verifica a inicialização desacoplada do processo do Syncthing.

    Args:
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mocker.patch("retrogame_lab.syncthing.is_windows_syncthing_running", return_value=True)
    assert start_windows_syncthing_daemon() is True

    mocker.patch("retrogame_lab.syncthing.is_windows_syncthing_running", return_value=False)
    mocker.patch("retrogame_lab.syncthing.find_windows_syncthing_binary", return_value=None)
    assert start_windows_syncthing_daemon() is False

    mocker.patch(
        "retrogame_lab.syncthing.find_windows_syncthing_binary",
        return_value=Path("C:/bin/syncthing.exe"),
    )
    mock_popen = mocker.patch("subprocess.Popen")
    assert start_windows_syncthing_daemon() is True
    assert mock_popen.called


def test_find_windows_syncthing_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica a localização prioritária do config.xml em LOCALAPPDATA ou APPDATA.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        monkeypatch: Fixture de variáveis de ambiente.

    Returns:
        None.

    Raises:
        None.
    """
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))

    cfg_dir = tmp_path / "local" / "Syncthing"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = cfg_dir / "config.xml"
    cfg_file.touch()

    found = find_windows_syncthing_config()
    assert found == cfg_file


def test_parse_windows_syncthing_config(tmp_path: Path, mocker: MockerFixture) -> None:
    """Verifica o parse de config.xml, extraindo chave de API, pastas e dispositivos.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    (tmp_path / "cert.pem").touch()
    (tmp_path / "key.pem").touch()
    mocker.patch("retrogame_lab.syncthing.find_windows_syncthing_binary", return_value=tmp_path)
    mocker.patch("subprocess.check_output", return_value=WINDOWS_SYNCTHING_ID)


    xml_content = """<configuration version="44">
    <folder id="retrogames-saves" label="retrogames-saves" path="c:\\data\\saves"
            type="sendreceive" fsWatcherEnabled="true" fsWatcherDelayS="10">
        <device id="DEVICE-PHONE" />
        <versioning type="simple">
            <param key="keep" val="5" />
        </versioning>
    </folder>
    <device id="LOCAL-DEV-ID-12345" name="PC-Local" introducer="false" autoAcceptFolders="true" />
    <device id="DEVICE-PHONE" name="Smartphone" introducer="false" autoAcceptFolders="false" />
    <gui enabled="true">
        <address>127.0.0.1:8384</address>
        <apikey>test-api-key-12345</apikey>
    </gui>
</configuration>"""
    cfg_file = tmp_path / "config.xml"
    cfg_file.write_text(xml_content, encoding="utf-8")

    api_key, local_id, folders, devices = parse_windows_syncthing_config(cfg_file)
    assert api_key == "test-api-key-12345"
    assert local_id == WINDOWS_SYNCTHING_ID
    assert len(folders) == 1
    assert folders[0].id == "retrogames-saves"
    assert folders[0].watcher_enabled is True
    assert folders[0].versioning_type == "simple"
    assert "DEVICE-PHONE" in folders[0].devices
    assert len(devices) == 2


def test_parse_windows_syncthing_config_missing_file(tmp_path: Path) -> None:
    """Verifica que FileNotFoundError é lançado ao analisar arquivo inexistente.

    Args:
        tmp_path: Diretório temporário fornecido pelo pytest.

    Returns:
        None.

    Raises:
        None.
    """
    with pytest.raises(FileNotFoundError):
        parse_windows_syncthing_config(tmp_path / "nao_existe.xml")


def test_check_syncthing_rest_api(mocker: MockerFixture) -> None:
    """Verifica a consulta da API REST com sucesso e tratamento de erros.

    Args:
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    assert check_syncthing_rest_api(None) is None

    mock_resp = mocker.MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = json.dumps({"uptime": 3600, "myID": "DEV-123"}).encode("utf-8")
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    mocker.patch("urllib.request.urlopen", return_value=mock_resp)
    status = check_syncthing_rest_api("test-key")
    assert status is not None
    assert status["uptime"] == 3600

    mocker.patch("urllib.request.urlopen", side_effect=Exception("Connection refused"))
    assert check_syncthing_rest_api("test-key") is None


def test_audit_windows_syncthing(mock_repo_root: Path, mocker: MockerFixture) -> None:
    """Verifica a auditoria completa do ambiente Windows em um repositório mockado.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    saves_dir = mock_repo_root / "data" / "saves"
    roms_dir = mock_repo_root / "data" / "roms"
    bios_dir = mock_repo_root / "data" / "bios"

    (saves_dir / ".stfolder").mkdir(parents=True, exist_ok=True)
    (roms_dir / ".stfolder").mkdir(parents=True, exist_ok=True)
    (bios_dir / ".stfolder").mkdir(parents=True, exist_ok=True)
    (saves_dir / ".stignore").write_text("\n".join(STIGNORE_SAVE_RULES), encoding="utf-8")

    mocker.patch(
        "retrogame_lab.syncthing.find_windows_syncthing_binary",
        return_value=Path("C:/bin/syncthing.exe"),
    )
    mocker.patch("retrogame_lab.syncthing.is_windows_syncthing_running", return_value=True)

    fake_folders = [
        SyncthingFolderConfig(
            id="retrogames-saves",
            label="retrogames-saves",
            path=str(saves_dir),
            folder_type="sendreceive",
            watcher_enabled=True,
            watcher_delay_s=10,
            versioning_type="simple",
        ),
        SyncthingFolderConfig(
            id="retrogames-roms",
            label="retrogames-roms",
            path=str(roms_dir),
            folder_type="sendreceive",
            watcher_enabled=True,
            watcher_delay_s=10,
        ),
        SyncthingFolderConfig(
            id="retrogames-bios",
            label="retrogames-bios",
            path=str(bios_dir),
            folder_type="sendreceive",
            watcher_enabled=True,
            watcher_delay_s=10,
        ),
    ]

    mocker.patch(
        "retrogame_lab.syncthing.parse_windows_syncthing_config",
        return_value=("fake-key", "LOCAL-ID", fake_folders, []),
    )
    fake_cfg = mock_repo_root / "config.xml"
    fake_cfg.touch()
    mocker.patch("retrogame_lab.syncthing.find_windows_syncthing_config", return_value=fake_cfg)
    mocker.patch("retrogame_lab.syncthing.check_syncthing_rest_api", return_value={"uptime": 120})

    items, meta = audit_windows_syncthing(mock_repo_root)
    assert any(i.category == "Binário" and i.status == ValidationStatus.OK for i in items)
    assert any(i.category == "Processo" and i.status == ValidationStatus.OK for i in items)
    assert any(i.category == "Saves" and "conformidade" in i.message for i in items)
    direction_errors = [
        item for item in items if item.category == "Direção da sincronização"
    ]
    assert len(direction_errors) == 2
    assert all(item.status == ValidationStatus.ERROR for item in direction_errors)
    assert all("Esperado: sendonly" in item.details for item in direction_errors)
    assert meta["is_running"] is True


def test_run_adb_command(mocker: MockerFixture) -> None:
    """Verifica a execução resiliente de comandos ADB e captura de exceções.

    Args:
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mock_proc = mocker.MagicMock()
    mock_proc.returncode = 0
    mock_proc.stdout = "12345 device"
    mock_proc.stderr = ""
    mocker.patch("subprocess.run", return_value=mock_proc)

    code, out, _ = run_adb_command(["devices"])
    assert code == 0
    assert "12345 device" in out

    mocker.patch("subprocess.run", side_effect=FileNotFoundError("adb not found"))
    code_err, _, err = run_adb_command(["devices"])
    assert code_err == -1
    assert "não encontrado" in err


def test_get_connected_adb_devices(mocker: MockerFixture) -> None:
    """Verifica o parsing de dispositivos autorizados no comando adb devices.

    Args:
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mocker.patch(
        "retrogame_lab.syncthing.run_adb_command",
        return_value=(
            0,
            "List of devices attached\nemulator-5554\tdevice\nphone-1234\tunauthorized\n",
            "",
        ),
    )
    devices = get_connected_adb_devices()
    assert devices == ["emulator-5554"]

    mocker.patch(
        "retrogame_lab.syncthing.run_adb_command",
        return_value=(1, "", "daemon not running"),
    )
    assert get_connected_adb_devices() == []


@pytest.mark.parametrize(
    ("status", "payload", "error"),
    [
        (200, {"myID": ANDROID_SYNCTHING_ID}, None),
        (200, {"myID": "not-a-syncthing-id"}, "myID"),
        (403, {}, "recusou a chave"),
    ],
)
def test_read_android_identity_uses_and_closes_the_selected_tunnel(
    mocker: MockerFixture, status: int, payload: dict[str, str], error: str | None
) -> None:
    """Confirma o alvo do túnel e seu fechamento em sucesso e erro.

    Args:
        mocker: Fixture para isolar a comunicação com ADB e Syncthing.
        status: Código HTTP retornado pelo daemon Android.
        payload: Resposta JSON retornada pelo daemon.
        error: Trecho do erro esperado, quando aplicável.
    """
    adb = mocker.patch(
        "retrogame_lab.syncthing.run_adb_command",
        side_effect=[(0, "45123\n", ""), (0, "", "")],
    )
    https = mocker.patch("retrogame_lab.syncthing.http.client.HTTPSConnection")
    connection = https.return_value
    response = connection.getresponse.return_value
    response.status = status
    response.read.return_value = json.dumps(payload).encode("utf-8")

    if error:
        with pytest.raises(RuntimeError, match=error):
            read_android_syncthing_identity("phone-001", "test-key")
    else:
        identity = read_android_syncthing_identity("phone-001", "test-key")
        assert identity == AndroidSyncthingIdentity("phone-001", ANDROID_SYNCTHING_ID)

    assert adb.call_args_list == [
        mocker.call(["forward", "tcp:0", "tcp:8384"], "phone-001"),
        mocker.call(["forward", "--remove", "tcp:45123"], "phone-001"),
    ]
    assert https.call_args.args == ("127.0.0.1", 45123)
    connection.request.assert_called_once_with(
        "GET", "/rest/system/status", headers={"X-API-Key": "test-key"}
    )
    connection.close.assert_called_once()


def test_audit_android_syncthing_connected(
    mock_repo_root: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica a auditoria no Android quando o dispositivo e permissões estão íntegros.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        mocker: Fixture do pytest-mock.
        monkeypatch: Fixture para configurar a chave de teste.

    Returns:
        None.

    Raises:
        None.
    """
    mocker.patch("retrogame_lab.syncthing.get_connected_adb_devices", return_value=["phone-001"])
    monkeypatch.setenv(ANDROID_SYNCTHING_API_KEY_ENV, "fake-key")
    get_identity = mocker.patch(
        "retrogame_lab.syncthing.read_android_syncthing_identity",
        return_value=AndroidSyncthingIdentity("phone-001", ANDROID_SYNCTHING_ID),
    )

    def mock_adb(args: list[str], dev: str = "") -> tuple[int, str, str]:
        cmd_str = " ".join(args)
        if "getprop ro.product.model" in cmd_str:
            return 0, "Pixel 8 Pro", ""
        if "getprop ro.product.cpu.abi" in cmd_str:
            return 0, "arm64-v8a", ""
        if "pm list packages" in cmd_str:
            return 0, "package:com.github.catfriend1.syncthingandroid", ""
        if "appops get" in cmd_str:
            return 0, "allow", ""
        if "dumpsys deviceidle whitelist" in cmd_str:
            return 0, "com.github.catfriend1.syncthingandroid", ""
        if "echo 'exists'" in cmd_str:
            return 0, "exists", ""
        if "cat" in cmd_str and ".stignore" in cmd_str:
            rules = STIGNORE_SAVE_RULES if "/saves/" in cmd_str else STIGNORE_MEDIA_RULES
            return 0, "\n".join(rules), ""
        return 0, "", ""

    mocker.patch("retrogame_lab.syncthing.run_adb_command", side_effect=mock_adb)

    items, meta = audit_android_syncthing(mock_repo_root)
    assert meta["model"] == "Pixel 8 Pro"
    assert meta["has_storage_perm"] is True
    assert meta["is_doze_whitelisted"] is True
    assert meta["stignore_ok"] is True
    assert meta["identity"] == AndroidSyncthingIdentity("phone-001", ANDROID_SYNCTHING_ID)
    get_identity.assert_called_once_with("phone-001", "fake-key")
    warnings = [item for item in items if item.status != ValidationStatus.OK]
    assert len(warnings) == 1
    assert "não verificados" in warnings[0].message


def test_audit_android_syncthing_disconnected(mock_repo_root: Path, mocker: MockerFixture) -> None:
    """Verifica que um aviso é registrado quando nenhum dispositivo Android está conectado.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mocker.patch("retrogame_lab.syncthing.get_connected_adb_devices", return_value=[])
    items, meta = audit_android_syncthing(mock_repo_root)
    assert meta["adb_serial"] is None
    assert any(i.category == "Conexão" and i.status == ValidationStatus.WARNING for i in items)


def test_apply_windows_syncthing_config(
    mock_repo_root: Path,
    windows_config: Path,
) -> None:
    """Verifica a auto-configuração no Windows criando .stfolder, .stignore e config.xml.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        windows_config: Configuração do Syncthing isolada com binário simulado.

    Returns:
        None.

    Raises:
        None.
    """
    result = apply_windows_syncthing_config(mock_repo_root, android_device_id=ANDROID_SYNCTHING_ID)

    saves_dir = mock_repo_root / "data" / "saves"
    roms_dir = mock_repo_root / "data" / "roms"
    bios_dir = mock_repo_root / "data" / "bios"

    assert (saves_dir / ".stfolder").is_dir()
    assert (roms_dir / ".stfolder").is_dir()
    assert (bios_dir / ".stfolder").is_dir()

    stignore = saves_dir / ".stignore"
    assert stignore.is_file()
    assert "*.state*" in stignore.read_text(encoding="utf-8")

    _, _, folders, devices = parse_windows_syncthing_config(windows_config)
    assert len(folders) == 3
    assert any(d.id == ANDROID_SYNCTHING_ID for d in devices)

    saves_f = next(f for f in folders if f.label == "retrogames-saves")
    assert saves_f.versioning_type == "simple"
    assert saves_f.watcher_enabled is True
    assert ANDROID_SYNCTHING_ID in saves_f.devices
    assert saves_f.folder_type == "sendreceive"
    for label, path in (("roms", roms_dir), ("bios", bios_dir)):
        folder = next(f for f in folders if f.label == f"retrogames-{label}")
        assert folder.folder_type == "sendonly"
        assert validate_stignore_content(path / ".stignore", DESKTOP_MEDIA_IGNORE_PATTERNS)[0]
    assert result.device_id == WINDOWS_SYNCTHING_ID
    assert len(result.folder_ids) == 3
    assert result.actions


def test_apply_windows_syncthing_config_preserves_unrelated_invalid_id(
    mock_repo_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preserva dispositivos existentes mesmo quando seu ID é inválido.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        monkeypatch: Fixture de variáveis de ambiente.

    Returns:
        None.

    Raises:
        None.
    """
    monkeypatch.setenv("LOCALAPPDATA", str(mock_repo_root))
    monkeypatch.setattr("retrogame_lab.syncthing.is_windows_syncthing_running", lambda: False)
    monkeypatch.setattr("retrogame_lab.syncthing.find_windows_syncthing_binary", lambda: None)
    cfg_dir = mock_repo_root / "Syncthing"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = cfg_dir / "config.xml"

    bad_xml = """<configuration version="44">
    <folder id="retrogames-saves" label="retrogames-saves" path="c:\\saves" type="sendreceive">
        <device id="0091208971" />
    </folder>
    <device id="0091208971" name="Dispositivo-Android" />
    <gui enabled="true"><address>127.0.0.1:8384</address><apikey>key</apikey></gui>
</configuration>"""
    cfg_file.write_text(bad_xml, encoding="utf-8")

    actions = apply_windows_syncthing_config(mock_repo_root, android_device_id="0091208971")

    _, _, folders, devices = parse_windows_syncthing_config(cfg_file)
    assert any(d.id == "0091208971" for d in devices)
    assert any("0091208971" in f.devices for f in folders)
    assert not any("Removido identificador inválido" in action for action in actions.actions)


def test_apply_preserves_ignore_rules_and_shares_only_selected_device(
    mock_repo_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Proteções precedem exceções sem compartilhar com dispositivos não selecionados."""
    monkeypatch.setenv("LOCALAPPDATA", str(mock_repo_root))
    monkeypatch.setattr("retrogame_lab.syncthing.is_windows_syncthing_running", lambda: False)
    monkeypatch.setattr(
        "retrogame_lab.syncthing._read_windows_syncthing_id",
        lambda config_path, binary: WINDOWS_SYNCTHING_ID,
    )
    selected = "AFMVTPS-CB2OY5G-NQ55K45-6LCQIU2-YAMHTS2-C4PGASG-QJB3RIY-DEUAHAM"
    other = "ABCDEFG-ABCDEFG-ABCDEFG-ABCDEFG-ABCDEFG-ABCDEFG-ABCDEFG-ABCDEFG"
    cfg = mock_repo_root / "Syncthing" / "config.xml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        f'<configuration><device id="{other}" name="outro"/>'
        '<gui><apikey>key</apikey></gui></configuration>', encoding="utf-8"
    )
    ignore = mock_repo_root / "data" / "saves" / ".stignore"
    ignore.parent.mkdir(parents=True, exist_ok=True)
    ignore.write_text("!*.state*\nprivate/\n", encoding="utf-8")
    apply_windows_syncthing_config(mock_repo_root, android_device_id=selected)
    content = ignore.read_text(encoding="utf-8")
    assert content.index("*.state*") < content.index("!*.state*")
    assert "private/" in content
    assert "*.ppst*" in content and "*.p2s*" in content
    assert validate_stignore_content(ignore)[0]
    root = ET.parse(cfg).getroot()
    for folder in root.findall("./folder"):
        ids = [device.get("id") for device in folder.findall("device")]
        assert selected in ids
        assert other not in ids
    apply_windows_syncthing_config(mock_repo_root, android_device_id=selected)
    assert ignore.read_text(encoding="utf-8") == content


def test_apply_refuses_to_edit_running_syncthing(
    mock_repo_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Evita perder configuração mantida em memória pelo daemon."""
    monkeypatch.setenv("LOCALAPPDATA", str(mock_repo_root))
    monkeypatch.setattr("retrogame_lab.syncthing.is_windows_syncthing_running", lambda: True)
    cfg = mock_repo_root / "Syncthing" / "config.xml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    original = "<configuration><gui><apikey>key</apikey></gui></configuration>"
    cfg.write_text(original, encoding="utf-8")
    with pytest.raises(RuntimeError, match="Pare o Syncthing"):
        apply_windows_syncthing_config(mock_repo_root)
    assert cfg.read_text(encoding="utf-8") == original


def test_apply_migrates_existing_folder_types_and_keeps_bindings(
    mock_repo_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Migra os tipos sem recriar pastas e preserva diretivas e regras de exclusão.

    Args:
        mock_repo_root: Raiz temporária do repositório.
        monkeypatch: Fixture para isolar a configuração do Syncthing.
    """
    monkeypatch.setenv("LOCALAPPDATA", str(mock_repo_root))
    monkeypatch.setattr("retrogame_lab.syncthing.is_windows_syncthing_running", lambda: False)
    monkeypatch.setattr("retrogame_lab.syncthing.find_windows_syncthing_binary", lambda: None)
    cfg = mock_repo_root / "Syncthing" / "config.xml"
    cfg.parent.mkdir()
    root = ET.Element("configuration")
    labels = ("saves", "roms", "bios")
    for name in labels:
        folder = ET.SubElement(
            root, "folder", id=f"existing-{name}", label=f"retrogames-{name}",
            type="sendreceive", paused="true",
        )
        ET.SubElement(folder, "device", id="existing-peer")
    ET.ElementTree(root).write(cfg, encoding="utf-8")
    custom_rules = "// comentário local\n#escape=\\\n# include local\n(?i)!/ps3\nprivate/\n"
    roms_path = mock_repo_root / "data" / "roms"
    roms_path.mkdir(parents=True, exist_ok=True)
    ignore_path = roms_path / ".stignore"
    ignore_path.write_text(custom_rules, encoding="utf-8")

    apply_windows_syncthing_config(mock_repo_root)

    migrated = ET.parse(cfg).getroot()
    assert [folder.get("id") for folder in migrated.findall("folder")] == [
        f"existing-{name}" for name in labels
    ]
    assert [folder.get("type") for folder in migrated.findall("folder")] == [
        "sendreceive", "sendonly", "sendonly"
    ]
    for folder in migrated.findall("folder"):
        assert folder.get("paused") == "true"
        assert [device.get("id") for device in folder.findall("device")] == ["existing-peer"]
    updated = ignore_path.read_text(encoding="utf-8")
    assert updated.startswith("// comentário local\n#escape=\\\n")
    assert updated.endswith("# include local\n(?i)!/ps3\nprivate/\n")
    assert updated.index("(?i)/ps3") < updated.index("(?i)!/ps3")
    assert validate_stignore_content(ignore_path, DESKTOP_MEDIA_IGNORE_PATTERNS)[0]
    apply_windows_syncthing_config(mock_repo_root)
    assert ignore_path.read_text(encoding="utf-8") == updated


def test_apply_android_syncthing_setup(mock_repo_root: Path, mocker: MockerFixture) -> None:
    """Verifica o provisionamento no Android disparando criação de pastas e push de configs.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mocker.patch("retrogame_lab.syncthing.get_connected_adb_devices", return_value=["phone-001"])
    adb_calls: list[list[str]] = []

    def mock_adb(args: list[str], dev: str = "") -> tuple[int, str, str]:
        adb_calls.append(args)
        if "pm list packages" in " ".join(args):
            return 0, "package:com.github.catfriend1.syncthingfork", ""
        return 0, "", ""

    mocker.patch("retrogame_lab.syncthing.run_adb_command", side_effect=mock_adb)

    actions = apply_android_syncthing_setup(mock_repo_root)
    assert len(actions) > 0
    call_strs = [" ".join(c) for c in adb_calls]
    assert any("mkdir -p /storage/emulated/0/RetroGames/saves" in c for c in call_strs)
    for name in ("saves", "roms", "bios"):
        assert any(
            call.startswith("push ") and call.endswith(f"/RetroGames/{name}/.stignore")
            for call in call_strs
        )
    assert not any("monkey -p" in call for call in call_strs)
    assert any("appops set com.github.catfriend1.syncthingfork" in c for c in call_strs)
    assert any("dumpsys deviceidle whitelist" in c for c in call_strs)


def test_android_apply_merges_remote_ignore_and_rejects_wrong_device(
    mock_repo_root: Path, mocker: MockerFixture
) -> None:
    """Preserva regras remotas e nunca usa outro aparelho quando o serial é inválido."""
    mocker.patch("retrogame_lab.syncthing.get_connected_adb_devices", return_value=["phone-001"])
    pushed: dict[str, str] = {}

    def mock_adb(args: list[str], dev: str = "") -> tuple[int, str, str]:
        """Simula leitura e escrita do .stignore no aparelho selecionado."""
        assert dev == "phone-001"
        if args[:2] == ["shell", "cat"]:
            initial = "!*.state*\ncustom/\n" if "/saves/" in args[-1] else "(?i)!/ps3\ncustom/\n"
            return 0, pushed.get(args[-1], initial), ""
        if args[0] == "push" and args[-1].endswith("/.stignore"):
            pushed[args[-1]] = Path(args[1]).read_text(encoding="utf-8")
        return 0, "", ""

    mocker.patch("retrogame_lab.syncthing.run_adb_command", side_effect=mock_adb)
    with pytest.raises(RuntimeError, match="selecionado"):
        apply_android_syncthing_setup(mock_repo_root, device_id="other")
    apply_android_syncthing_setup(mock_repo_root, device_id="phone-001")
    assert len(pushed) == 3
    for path, contents in pushed.items():
        assert "custom/" in contents
        if "/saves/" in path:
            assert contents.index("*.state*") < contents.index("!*.state*")
        else:
            assert contents.index("(?i)/ps3") < contents.index("(?i)!/ps3")


def test_run_syncthing_validation(mock_repo_root: Path, mocker: MockerFixture) -> None:
    """Verifica a função agregadora run_syncthing_validation.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mocker.patch(
        "retrogame_lab.syncthing.audit_windows_syncthing",
        return_value=(
            [
                ValidationItem(
                    target="Windows", category="Binário", status=ValidationStatus.OK, message="OK"
                )
            ],
            {"local_device_id": "WIN-123", "is_running": True},
        ),
    )
    valid_android_id = "AFMVTPS-CB2OY5G-NQ55K45-6LCQIU2-YAMHTS2-C4PGASG-QJB3RIY-DEUAHAM"
    mocker.patch(
        "retrogame_lab.syncthing.audit_android_syncthing",
        return_value=(
            [
                ValidationItem(
                    target="Android", category="Conexão", status=ValidationStatus.OK, message="OK"
                )
            ],
            {
                "adb_serial": "AND-456",
                "identity": AndroidSyncthingIdentity("AND-456", valid_android_id),
                "model": "Pixel",
            },
        ),
    )

    report = run_syncthing_validation(mock_repo_root)
    assert report.windows_running is True
    assert report.windows_device_id == "WIN-123"
    assert report.android_connected is True
    assert report.android_adb_serial == "AND-456"
    assert report.android_device_id == valid_android_id
    assert len(report.items) == 2


def test_render_syncthing_report(mocker: MockerFixture) -> None:
    """Verifica a renderização em console do relatório sem exceções.

    Args:
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mock_console = mocker.MagicMock()
    report = SyncthingValidationReport(
        items=[
            ValidationItem(
                target="Windows", category="Binário", status=ValidationStatus.OK, message="Ok"
            ),
            ValidationItem(
                target="Android", category="App", status=ValidationStatus.WARNING, message="Aviso"
            ),
            ValidationItem(
                target="Windows", category="Pastas", status=ValidationStatus.ERROR, message="Erro"
            ),
        ],
        windows_device_id="WIN-123",
        android_identity=AndroidSyncthingIdentity("AND-456", ANDROID_SYNCTHING_ID),
        android_model="Pixel",
    )
    render_syncthing_report(report, console=mock_console)
    assert mock_console.print.call_count >= 3


def test_cli_syncthing_json(mock_repo_root: Path, mocker: MockerFixture) -> None:
    """Verifica o comando CLI retrogame-lab syncthing com saída em formato JSON.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mocker.patch(
        "retrogame_lab.syncthing.audit_windows_syncthing",
        return_value=(
            [
                ValidationItem(
                    target="Windows", category="Binário", status=ValidationStatus.OK, message="OK"
                )
            ],
            {},
        ),
    )
    mocker.patch(
        "retrogame_lab.syncthing.audit_android_syncthing",
        return_value=([], {}),
    )

    result = runner.invoke(app, ["syncthing", "-p", str(mock_repo_root), "--json"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert "windows" in data
    assert "android" in data
    assert "items" in data


def test_cli_syncthing_apply(mock_repo_root: Path, mocker: MockerFixture) -> None:
    """Verifica o comando CLI retrogame-lab syncthing --apply.

    Args:
        mock_repo_root: Fixture de raiz mockada.
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mock_apply_win = mocker.patch(
        "retrogame_lab.cli.apply_windows_syncthing_config",
        return_value=WindowsSyncthingSetup(None, {}, ["Criado marcador .stfolder"]),
    )
    mocker.patch(
        "retrogame_lab.cli.run_syncthing_validation",
        return_value=SyncthingValidationReport(
            items=[
                ValidationItem(
                    target="Windows", category="Binário", status=ValidationStatus.OK, message="OK"
                )
            ],
            android_connected=False,
        ),
    )

    result = runner.invoke(app, ["syncthing", "-p", str(mock_repo_root), "--apply", "--no-android"])
    assert result.exit_code == 0
    assert "Aplicando auto-configuração" in result.stdout
    mock_apply_win.assert_called_once_with(repo_root=mock_repo_root, android_device_id=None)


@pytest.mark.parametrize(
    ("requested_serial", "has_key", "api_error", "reported_message"),
    [
        ("unknown-phone", True, False, "não está autorizado"),
        ("", True, False, "vários aparelhos"),
        ("phone-001", False, False, "não verificado"),
        ("phone-001", True, True, "recusou a chave"),
    ],
)
def test_cli_apply_blocks_all_writes_without_a_verified_android(
    mock_repo_root: Path,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    requested_serial: str,
    has_key: bool,
    api_error: bool,
    reported_message: str,
) -> None:
    """Bloqueia o apply e o start mesmo com um remoto válido na lista do Windows.

    Args:
        mock_repo_root: Raiz temporária do repositório.
        mocker: Fixture para isolar acesso aos dispositivos e a configuração.
        monkeypatch: Fixture para definir a disponibilidade da chave no ambiente.
        requested_serial: Serial informado pelo operador, se houver.
        has_key: Se a chave da API está disponível.
        api_error: Se a consulta ao daemon é recusada.
        reported_message: Trecho do diagnóstico esperado no JSON.
    """
    if has_key:
        monkeypatch.setenv(ANDROID_SYNCTHING_API_KEY_ENV, "test-key")
    else:
        monkeypatch.delenv(ANDROID_SYNCTHING_API_KEY_ENV, raising=False)
    mocker.patch(
        "retrogame_lab.syncthing.audit_windows_syncthing",
        return_value=([], {"devices": [SyncthingDeviceInfo(OTHER_SYNCTHING_ID, "Outro PC")]}),
    )
    mocker.patch(
        "retrogame_lab.syncthing.get_connected_adb_devices",
        return_value=["phone-001", "emulator-5556"],
    )
    adb = mocker.patch(
        "retrogame_lab.syncthing.run_adb_command",
        return_value=(0, "package:com.github.catfriend1.syncthingandroid", ""),
    )
    api = mocker.patch(
        "retrogame_lab.syncthing.read_android_syncthing_identity",
        side_effect=RuntimeError("O Syncthing do Android recusou a chave da API."),
    )
    apply_windows = mocker.patch("retrogame_lab.cli.apply_windows_syncthing_config")
    apply_android = mocker.patch("retrogame_lab.cli.apply_android_syncthing_setup")
    start = mocker.patch("retrogame_lab.cli.start_windows_syncthing_daemon")

    command = ["syncthing", "-p", str(mock_repo_root), "--apply", "--start", "--json"]
    if requested_serial:
        command.extend(["--device-id", requested_serial])
    result = runner.invoke(app, command)

    assert result.exit_code == 1
    report = json.loads(result.stdout)
    assert report["android"]["device_id"] is None
    assert any(reported_message in item["message"] for item in report["items"])
    assert "test-key" not in result.stdout
    apply_windows.assert_not_called()
    apply_android.assert_not_called()
    start.assert_not_called()
    if api_error:
        api.assert_called_once_with("phone-001", "test-key")
    else:
        api.assert_not_called()
    if requested_serial != "phone-001":
        adb.assert_not_called()


def test_cli_apply_shares_only_with_the_android_verified_over_adb(
    mock_repo_root: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch,
    windows_config: Path,
) -> None:
    """Confere os vínculos gravados no XML quando o primeiro remoto é outro aparelho.

    Args:
        mock_repo_root: Raiz temporária do repositório.
        mocker: Fixture para isolar o ADB e os componentes do host.
        monkeypatch: Fixture para configurar a chave Android.
        windows_config: Configuração Windows isolada com binário simulado.
    """
    cfg = windows_config
    cfg.parent.mkdir()
    (cfg.parent / "cert.pem").touch()
    (cfg.parent / "key.pem").touch()
    cfg.write_text(
        f'<configuration><device id="{OTHER_SYNCTHING_ID}" name="Outro PC"/>'
        '<gui><apikey>local-test-key</apikey></gui></configuration>',
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCALAPPDATA", str(mock_repo_root))
    monkeypatch.setenv(ANDROID_SYNCTHING_API_KEY_ENV, "test-key")
    mocker.patch("retrogame_lab.syncthing.is_windows_syncthing_running", return_value=False)
    mocker.patch(
        "retrogame_lab.syncthing.audit_windows_syncthing",
        return_value=([], {"devices": [SyncthingDeviceInfo(OTHER_SYNCTHING_ID, "Outro PC")]}),
    )
    mocker.patch("retrogame_lab.syncthing.get_connected_adb_devices", return_value=["phone-001"])
    mocker.patch(
        "retrogame_lab.syncthing.run_adb_command",
        return_value=(0, "package:com.github.catfriend1.syncthingandroid", ""),
    )
    get_identity = mocker.patch(
        "retrogame_lab.syncthing.read_android_syncthing_identity",
        return_value=AndroidSyncthingIdentity("phone-001", ANDROID_SYNCTHING_ID),
    )
    apply_android = mocker.patch("retrogame_lab.cli.apply_android_syncthing_setup")

    result = runner.invoke(app, ["syncthing", "-p", str(mock_repo_root), "--apply", "--json"])

    assert result.exit_code == 0, result.stdout
    apply_android.assert_called_once()
    assert apply_android.call_args.kwargs["device_id"] == "phone-001"
    assert apply_android.call_args.kwargs["windows_setup"].device_id == WINDOWS_SYNCTHING_ID
    assert get_identity.call_args_list == [mocker.call("phone-001", "test-key")] * 2
    folders = ET.parse(cfg).getroot().findall("folder")
    assert len(folders) == 3
    for folder in folders:
        assert {device.get("id") for device in folder.findall("device")} == {
            WINDOWS_SYNCTHING_ID, ANDROID_SYNCTHING_ID
        }


def test_cli_first_pairing_uses_the_generated_id_and_reapplies_without_posts(
    mock_repo_root: Path,
    windows_config: Path,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercita o primeiro pareamento da CLI até a configuração móvel e a reaplicação.

    Args:
        mock_repo_root: Raiz de arquivos do RetroGame Lab isolada para o teste.
        windows_config: Configuração Windows criada pelo binário simulado.
        mocker: Fixture para isolar ADB e o servidor REST no Android.
        monkeypatch: Fixture para configurar as credenciais de teste.
    """
    assert not windows_config.exists()
    monkeypatch.setenv(ANDROID_SYNCTHING_API_KEY_ENV, "test-key")
    mocker.patch("retrogame_lab.syncthing.audit_windows_syncthing", return_value=([], {}))
    mocker.patch("retrogame_lab.syncthing.get_connected_adb_devices", return_value=["phone-001"])
    mocker.patch(
        "retrogame_lab.syncthing.run_adb_command",
        return_value=(0, "package:com.github.catfriend1.syncthingfork", ""),
    )
    prepare = mocker.patch(
        "retrogame_lab.syncthing._prepare_android_syncthing_files", return_value=[]
    )
    api = mocker.MagicMock()
    api.device_id.return_value = ANDROID_SYNCTHING_ID
    tunnel = mocker.MagicMock()
    tunnel.__enter__.return_value = api
    mocker.patch("retrogame_lab.syncthing._android_syncthing_api", return_value=tunnel)
    devices: dict[str, dict] = {}
    folders: dict[str, dict] = {}
    states = {"devices": devices, "folders": folders}
    api.config_entries.side_effect = lambda kind, _: dict(states[kind])

    def post(method: str, endpoint: str, payload: dict) -> None:
        """Registra gravações e confirma que os filtros já foram preparados.

        Args:
            method: Método HTTP usado pelo provisionamento.
            endpoint: Caminho da configuração alterada.
            payload: Corpo enviado pelo cliente REST.
        """
        assert method == "POST"
        prepare.assert_called()
        kind = endpoint.rsplit("/", 1)[-1]
        key = "deviceID" if kind == "devices" else "id"
        assert payload[key] not in states[kind]
        states[kind][payload[key]] = payload

    api.request.side_effect = post
    command = ["syncthing", "-p", str(mock_repo_root), "--apply", "--json"]
    first = runner.invoke(app, command)
    second = runner.invoke(app, command)

    assert first.exit_code == second.exit_code == 0, (first.stdout, second.stdout)
    assert windows_config.is_file()
    assert list(devices) == [WINDOWS_SYNCTHING_ID]
    assert {key: folder["type"] for key, folder in folders.items()} == {
        "retrogames-saves": "sendreceive",
        "retrogames-roms": "receiveonly",
        "retrogames-bios": "receiveonly",
    }
    assert all(
        folder["devices"] == [{"deviceID": WINDOWS_SYNCTHING_ID}]
        for folder in folders.values()
    )
    assert api.request.call_count == 4
    assert prepare.call_count == 2


def test_cli_base_generation_failure_does_not_write_to_android(
    mock_repo_root: Path,
    windows_config: Path,
    mocker: MockerFixture,
) -> None:
    """Impede provisionamento Android e start se não houver identidade local.

    Args:
        mock_repo_root: Raiz isolada para o comando CLI.
        windows_config: Configuração local inicialmente ausente.
        mocker: Fixture para simular a falha do binário.
    """
    mocker.patch(
        "retrogame_lab.cli.run_syncthing_validation",
        return_value=SyncthingValidationReport(
            android_connected=True,
            android_adb_serial="phone-001",
            android_identity=AndroidSyncthingIdentity("phone-001", ANDROID_SYNCTHING_ID),
        ),
    )
    mocker.patch(
        "retrogame_lab.syncthing.subprocess.run",
        side_effect=subprocess.CalledProcessError(1, "generate"),
    )
    apply_android = mocker.patch("retrogame_lab.cli.apply_android_syncthing_setup")
    start = mocker.patch("retrogame_lab.cli.start_windows_syncthing_daemon")

    result = runner.invoke(app, ["syncthing", "-p", str(mock_repo_root), "--apply", "--start"])

    assert result.exit_code == 1
    assert not windows_config.exists()
    apply_android.assert_not_called()
    start.assert_not_called()


def test_cli_syncthing_start(mock_repo_root: Path, mocker: MockerFixture) -> None:
    """Verifica o acionamento do daemon via flag --start no CLI.

    Args:
        mock_repo_root: Raiz mockada do repositório.
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mock_start = mocker.patch(
        "retrogame_lab.cli.start_windows_syncthing_daemon",
        return_value=True,
    )
    mocker.patch(
        "retrogame_lab.cli.run_syncthing_validation",
        return_value=SyncthingValidationReport(
            items=[
                ValidationItem(
                    target="Windows", category="Binário", status=ValidationStatus.OK, message="OK"
                )
            ],
            windows_running=False,
            android_connected=False,
        ),
    )

    result = runner.invoke(
        app, ["syncthing", "-p", str(mock_repo_root), "--start", "--no-android"]
    )
    assert result.exit_code == 0
    assert "Daemon iniciado em segundo plano" in result.stdout
    assert mock_start.called


def test_parse_windows_syncthing_config_uses_binary_and_avoids_remote_fallback(
    tmp_path: Path,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Garante uso do binário resolvido e evita assumir device remoto como local.

    Args:
        tmp_path: Diretório temporário.
        mocker: Fixture do pytest-mock.
        monkeypatch: Fixture de variáveis de ambiente.

    Returns:
        None.

    Raises:
        None.
    """
    cfg = tmp_path / "config.xml"
    cfg.write_text(
        '<configuration version="44">'
        "<gui><address>127.0.0.1:9999</address><apikey>abc</apikey></gui>"
        '<device id="AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA"'
        ' name="Phone"/>'
        '<device id="BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB"'
        ' name="MyPC"/>'
        "</configuration>",
        encoding="utf-8",
    )
    fake_bin = tmp_path / "syncthing.exe"
    mocker.patch("retrogame_lab.syncthing.find_windows_syncthing_binary", return_value=fake_bin)
    mocker.patch("subprocess.check_output", side_effect=OSError("fail"))
    monkeypatch.setenv("COMPUTERNAME", "MyPC")
    (tmp_path / "cert.pem").touch()
    (tmp_path / "key.pem").touch()

    from retrogame_lab.syncthing import _extract_gui_port

    _, local_id, _, _ = parse_windows_syncthing_config(cfg)
    assert local_id is None
    assert _extract_gui_port(cfg) == 9999


def test_audit_android_syncthing_empty_stignore_and_push_failure(
    mock_repo_root: Path,
    mocker: MockerFixture,
) -> None:
    """Garante diagnóstico preciso de .stignore vazio e captura de erro de push ADB.

    Args:
        mock_repo_root: Raiz mockada do repositório.
        mocker: Fixture do pytest-mock.

    Returns:
        None.

    Raises:
        None.
    """
    mocker.patch("retrogame_lab.syncthing.get_connected_adb_devices", return_value=["phone-001"])

    def mock_adb(args: list[str], dev: str = "") -> tuple[int, str, str]:
        cmd_str = " ".join(args)
        if "cat" in cmd_str and ".stignore" in cmd_str:
            return 0, "", ""
        if args[0] == "push" and args[-1].endswith("/.stignore"):
            return 1, "", "permission denied"
        return 0, "", ""

    mocker.patch("retrogame_lab.syncthing.run_adb_command", side_effect=mock_adb)

    items, meta = audit_android_syncthing(mock_repo_root)
    assert meta["stignore_ok"] is False
    assert any("regras faltantes" in i.message for i in items)

    with pytest.raises(RuntimeError, match="permission denied"):
        apply_android_syncthing_setup(mock_repo_root)



