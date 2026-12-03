"""Módulo de validação e provisionamento do Syncthing para Windows e Android.

Fornece auditoria das regras de sincronização, detecção de colisões de salvamento,
validação de diretórios, permissões Scoped Storage / Doze mode via ADB, e geração
automática de configurações para o cliente desktop e Syncthing-Fork no Android.
"""

import contextlib
import http.client
import json
import logging
import os
import posixpath
import re
import shutil
import ssl
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, cast

from rich.console import Console
from rich.table import Table

from retrogame_lab.config import find_repo_root, get_bios_dir, get_roms_dir, get_saves_dir

logger = logging.getLogger(__name__)
ANDROID_SYNCTHING_API_KEY_ENV = "RETROGAME_SYNCTHING_ANDROID_API_KEY"
_CANONICAL_DEVICE_ID = re.compile(r"(?:[A-Z2-7]{7}-){7}[A-Z2-7]{7}")

# Pacotes do Syncthing para Android (prioridade para Syncthing-Fork mantido)
SYNCTHING_ANDROID_PACKAGES: list[str] = [
    "com.github.catfriend1.syncthingfork",
    "com.github.catfriend1.syncthingandroid",
    "com.nutomic.syncthingandroid",
    "com.nutomic.syncthingcb",
]

# Regras canônicas para o .stignore de salvamentos
STIGNORE_SAVE_RULES: list[str] = [
    "// .stignore para retrogames-saves",
    "",
    "// 1. Proibir Savestates (Incompatibilidade binaria x86_64 vs ARM64)",
    "*.state*",
    "*.s[0-9][0-9]",
    "*.nvram.bak",
    "*.ppst*",
    "*.p2s*",
    "PPSSPP_STATE/",
    "",
    "// 2. Proibir Arquivos de Lock e Temporarios Ativos",
    "*.tmp*",
    "*.lock*",
    "*.lck",
    "*.wal",
    "*.shm",
    "",
    "// 3. Metadados do Sistema Operacional e do Syncthing",
    "(?d).DS_Store",
    "(?d)thumbs.db",
    "(?d)desktop.ini",
    "(?d).syncthing.*",
    "",
    "// 4. Plataformas Exclusivas de Desktop (Windows-only - isolamento mobile)",
    "ps3/",
    "xbox360/",
    "switch/",
]

# Padrões obrigatórios que devem estar presentes no .stignore
MANDATORY_IGNORE_PATTERNS: list[str] = [
    "*.state*",
    "*.s[0-9][0-9]",
    "*.nvram.bak",
    "*.ppst*",
    "*.p2s*",
    "PPSSPP_STATE/",
    "*.tmp*",
    "*.lock*",
    "*.lck",
    "*.wal",
    "*.shm",
    "(?d).syncthing.*",
    "ps3/",
    "xbox360/",
    "switch/",
]

DESKTOP_MEDIA_IGNORE_PATTERNS = [
    "(?i)/ps3",
    "(?i)/xbox360",
    "(?i)/switch",
    "*.retrogame.json",
]
STIGNORE_MEDIA_RULES = [
    "// Plataformas exclusivas do desktop e recibos locais de conversao",
    *DESKTOP_MEDIA_IGNORE_PATTERNS,
]

# Definição canônica das pastas gerenciadas pelo ecossistema
SYNCTHING_MANAGED_FOLDERS: dict[str, dict[str, Any]] = {
    "saves": {
        "default_id": "retrogames-saves",
        "label": "retrogames-saves",
        "rel_path": "data/saves",
        "android_path": "/storage/emulated/0/RetroGames/saves",
        "windows_type": "sendreceive",
        "android_type": "sendreceive",
        "fs_watcher": True,
        "watcher_delay_s": 10,
        "rescan_interval_s": 3600,
        "ignore_rules": STIGNORE_SAVE_RULES,
        "ignore_patterns": MANDATORY_IGNORE_PATTERNS,
        "versioning": {
            "type": "simple",
            "params": {"cleanoutDays": "0", "keep": "5"},
        },
    },
    "roms": {
        "default_id": "retrogames-roms",
        "label": "retrogames-roms",
        "rel_path": "data/roms",
        "android_path": "/storage/emulated/0/RetroGames/roms",
        "windows_type": "sendonly",
        "android_type": "receiveonly",
        "fs_watcher": True,
        "watcher_delay_s": 10,
        "rescan_interval_s": 3600,
        "ignore_rules": STIGNORE_MEDIA_RULES,
        "ignore_patterns": DESKTOP_MEDIA_IGNORE_PATTERNS,
        "versioning": None,
    },
    "bios": {
        "default_id": "retrogames-bios",
        "label": "retrogames-bios",
        "rel_path": "data/bios",
        "android_path": "/storage/emulated/0/RetroGames/bios",
        "windows_type": "sendonly",
        "android_type": "receiveonly",
        "fs_watcher": True,
        "watcher_delay_s": 10,
        "rescan_interval_s": 3600,
        "ignore_rules": STIGNORE_MEDIA_RULES,
        "ignore_patterns": DESKTOP_MEDIA_IGNORE_PATTERNS,
        "versioning": None,
    },
}


class ValidationStatus(str, Enum):
    """Níveis de severidade para checagens de validação."""

    OK = "OK"
    WARNING = "AVISO"
    ERROR = "ERRO"


@dataclass
class ValidationItem:
    """Item individual de validação do subsistema Syncthing.

    Attributes:
        target: Plataforma do item ('Windows', 'Android', 'Rede').
        category: Categoria técnica (ex.: 'Binário', 'Processo', 'Configuração').
        status: Status de conformidade do item.
        message: Descrição sumária do diagnóstico.
        details: Detalhes complementares ou orientações de remediação.
    """

    target: str
    category: str
    status: ValidationStatus
    message: str
    details: str = ""


@dataclass
class SyncthingFolderConfig:
    """Configuração de uma pasta compartilhada no Syncthing.

    Attributes:
        id: Identificador único da pasta no cluster de sincronização.
        label: Rótulo amigável da pasta.
        path: Caminho no sistema de arquivos local.
        folder_type: Tipo de sincronização ('sendreceive', 'sendonly', 'receiveonly').
        watcher_enabled: Se o monitorador inotify/file-watcher está ativo.
        watcher_delay_s: Tempo de espera em segundos para o gatilho inotify.
        versioning_type: Tipo de versionamento ('simple', 'staggered', ou None).
        devices: Lista de identificadores de dispositivos compartilhados.
    """

    id: str
    label: str
    path: str
    folder_type: str = "sendreceive"
    watcher_enabled: bool = True
    watcher_delay_s: int = 10
    versioning_type: str | None = None
    devices: list[str] = field(default_factory=list)


@dataclass
class SyncthingDeviceInfo:
    """Informações sobre um dispositivo registrado no Syncthing.

    Attributes:
        id: Identificador público do dispositivo (hash de 50-64 caracteres).
        name: Nome legível do dispositivo.
        introducer: Se o dispositivo atua como introdutor de outros nós.
        auto_accept_folders: Se pastas oferecidas são aceitas automaticamente.
    """

    id: str
    name: str
    introducer: bool = False
    auto_accept_folders: bool = False


@dataclass(frozen=True)
class AndroidSyncthingIdentity:
    """Par verificado pelo status do Syncthing no transporte ADB selecionado.

    Attributes:
        adb_serial: Serial usado para encaminhar a porta do aparelho.
        syncthing_id: Identificador local retornado pelo daemon Android.
    """

    adb_serial: str
    syncthing_id: str


@dataclass(frozen=True)
class WindowsSyncthingSetup:
    """Resultado da aplicação local usado para provisionar o Android.

    Attributes:
        device_id: ID confirmado do Windows, quando disponível.
        folder_ids: IDs gravados nas pastas gerenciadas, indexados por tipo de pasta.
        actions: Alterações feitas no Windows.
    """

    device_id: str | None
    folder_ids: dict[str, str]
    actions: list[str]


@dataclass
class SyncthingValidationReport:
    """Relatório consolidado de auditoria do Syncthing.

    Attributes:
        items: Lista de itens verificados.
        windows_config_path: Caminho do arquivo config.xml no host Windows.
        windows_running: Se o processo syncthing.exe está ativo.
        windows_device_id: ID do dispositivo do computador Windows.
        windows_folders: Lista de pastas configuradas no Windows.
        windows_devices: Lista de dispositivos pareados no Windows.
        android_connected: Se há dispositivo Android acessível via ADB.
        android_adb_serial: Identificador serial do dispositivo Android no ADB.
        android_identity: Identidade do Syncthing verificada no aparelho selecionado.
        android_package: Pacote do Syncthing instalado no Android.
        android_model: Modelo do smartphone Android.
        has_errors: Se foram identificados erros bloqueantes.
    """

    items: list[ValidationItem] = field(default_factory=list)
    windows_config_path: Path | None = None
    windows_running: bool = False
    windows_device_id: str | None = None
    windows_folders: list[SyncthingFolderConfig] = field(default_factory=list)
    windows_devices: list[SyncthingDeviceInfo] = field(default_factory=list)
    android_connected: bool = False
    android_adb_serial: str | None = None
    android_identity: AndroidSyncthingIdentity | None = None
    android_package: str | None = None
    android_model: str | None = None

    @property
    def android_device_id(self) -> str | None:
        """Retorna o ID Syncthing verificado no Android, quando disponível.

        Returns:
            ID do Syncthing do aparelho ou None se a identidade não foi verificada.
        """
        return self.android_identity.syncthing_id if self.android_identity else None

    @property
    def has_errors(self) -> bool:
        """Indica se há algum item com severidade de ERRO."""
        return any(item.status == ValidationStatus.ERROR for item in self.items)

    @property
    def has_warnings(self) -> bool:
        """Indica se há algum item com severidade de AVISO."""
        return any(item.status == ValidationStatus.WARNING for item in self.items)


# ==============================================================================
# Métodos de Validação no Windows
# ==============================================================================


def is_valid_syncthing_device_id(device_id: str | None) -> bool:
    """Valida se uma string possui a estrutura canônica de um Device ID do Syncthing.

    Um Device ID do Syncthing é composto por 52 a 56 caracteres alfanuméricos base32
    (ou 63 caracteres formatados em 8 blocos de 7 caracteres separados por hífens).
    Identificadores ADB (seriais USB como '0091208971') são estritamente rejeitados.

    Args:
        device_id: String com o identificador a ser validado.

    Returns:
        True se o identificador for um Device ID válido do Syncthing, False caso contrário.
    """
    if not device_id or not isinstance(device_id, str):
        return False

    cleaned = device_id.strip()
    raw = cleaned.replace("-", "").replace(" ", "").upper()
    if len(raw) < 50 or len(raw) > 56:
        return False

    valid_chars = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
    return set(raw).issubset(valid_chars)


def start_windows_syncthing_daemon() -> bool:
    """Inicia o daemon do Syncthing em segundo plano sem abrir o navegador.

    Returns:
        True se o processo foi iniciado ou já estava ativo, False caso contrário.
    """
    if is_windows_syncthing_running():
        return True

    bin_path = find_windows_syncthing_binary()
    if not bin_path:
        return False

    try:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "DETACHED_PROCESS", 0
        )
        config_path = find_windows_syncthing_config()
        location = _windows_syncthing_location(config_path) if config_path else []
        subprocess.Popen(
            [str(bin_path), "serve", "--no-browser", *location],
            creationflags=flags,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        return True
    except OSError:
        logger.warning("Não foi possível iniciar o Syncthing no Windows.", exc_info=True)
        return False


def find_windows_syncthing_binary() -> Path | None:
    """Localiza o binário syncthing.exe no PATH ou nos diretórios padrão do Windows.

    Returns:
        Path absoluto para o executável syncthing.exe ou None se não encontrado.
    """
    which_path = shutil.which("syncthing")
    if which_path:
        return Path(which_path).resolve()

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        winget_link = Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / "syncthing.exe"
        if winget_link.is_file():
            return winget_link

    return None


def is_windows_syncthing_running() -> bool:
    """Verifica se o processo do Syncthing está ativo no Windows.

    Returns:
        True se o processo syncthing.exe estiver rodando, False caso contrário.
    """
    try:
        output = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq syncthing.exe", "/FO", "CSV"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        return "syncthing.exe" in output.lower()
    except (OSError, subprocess.SubprocessError) as err:
        logger.warning("Não foi possível verificar o processo syncthing.exe: %s", err)
        return False


def find_windows_syncthing_config() -> Path | None:
    """Localiza o arquivo de configuração config.xml do Syncthing no Windows.

    Returns:
        Path para config.xml se existir, ou None se não encontrado.
    """
    configured_dir = os.environ.get("STCONFDIR") or os.environ.get("STHOMEDIR")
    if configured_dir:
        return Path(configured_dir).expanduser().resolve() / "config.xml"

    candidates = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Syncthing" / "config.xml")

    app_data = os.environ.get("APPDATA")
    if app_data:
        candidates.append(Path(app_data) / "Syncthing" / "config.xml")

    for cand in candidates:
        if cand.is_file():
            return cand

    return candidates[0] if candidates else None


def _windows_syncthing_location(config_path: Path) -> list[str]:
    """Seleciona o diretório de chaves e, quando configurado, o do banco local.

    Args:
        config_path: Caminho do arquivo de configuração selecionado.

    Returns:
        Argumentos de localização para o binário do Syncthing.
    """
    config_dir = str(config_path.parent.resolve())
    data_dir = os.environ.get("STDATADIR")
    if (data_dir or os.environ.get("STCONFDIR")) and not os.environ.get("STHOMEDIR"):
        data_path = str(Path(data_dir).expanduser().resolve()) if data_dir else config_dir
        return ["--config", config_dir, "--data", data_path]
    return ["--home", config_dir]


def _read_windows_syncthing_id(config_path: Path, binary: Path | None) -> str | None:
    """Consulta no binário o ID das chaves que pertencem à configuração escolhida.

    Args:
        config_path: Caminho do config.xml.
        binary: Caminho do Syncthing quando instalado.

    Returns:
        ID canônico do Windows ou None se o binário ou as chaves estiverem ausentes.
    """
    if not binary or not all(
        (config_path.parent / name).is_file() for name in ("cert.pem", "key.pem")
    ):
        return None
    try:
        value = subprocess.check_output(
            [str(binary), "device-id", *_windows_syncthing_location(config_path)],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        ).strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        logger.warning("Falha ao consultar o ID do Syncthing no Windows.", exc_info=True)
        return None
    return value if _CANONICAL_DEVICE_ID.fullmatch(value) else None


def parse_windows_syncthing_config(
    config_path: Path,
) -> tuple[str | None, str | None, list[SyncthingFolderConfig], list[SyncthingDeviceInfo]]:
    """Analisa o config.xml e extrai api_key, dispositivo local, pastas e dispositivos.

    Args:
        config_path: Caminho para o arquivo config.xml.

    Returns:
        Tupla com (api_key, local_device_id, lista_de_pastas, lista_de_dispositivos).

    Raises:
        ET.ParseError: Se o arquivo XML for inválido.
        FileNotFoundError: Se o arquivo não existir.
    """
    if not config_path.is_file():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {config_path}")

    tree = ET.parse(config_path)
    root = tree.getroot()

    # Chave de API da GUI
    api_key_elem = root.find(".//gui/apikey")
    api_key = api_key_elem.text.strip() if api_key_elem is not None and api_key_elem.text else None

    # Dispositivos globais (filhos diretos de <configuration>)
    devices: list[SyncthingDeviceInfo] = []
    for dev_elem in root.findall("./device"):
        dev_id = dev_elem.get("id", "").strip()
        dev_name = dev_elem.get("name", "").strip()
        dev_intro = dev_elem.get("introducer", "false").lower() == "true"
        auto_accept = dev_elem.get("autoAcceptFolders", "false").lower() == "true"
        if dev_id:
            devices.append(
                SyncthingDeviceInfo(
                    id=dev_id,
                    name=dev_name,
                    introducer=dev_intro,
                    auto_accept_folders=auto_accept,
                )
            )

    local_device_id = _read_windows_syncthing_id(config_path, find_windows_syncthing_binary())

    # Pastas globais (filhas diretas de <configuration>)
    folders: list[SyncthingFolderConfig] = []
    for f_elem in root.findall("./folder"):
        f_id = f_elem.get("id", "").strip()
        f_label = f_elem.get("label", "").strip()
        f_path = f_elem.get("path", "").strip()
        f_type = f_elem.get("type", "sendreceive").strip()
        watcher_enabled = f_elem.get("fsWatcherEnabled", "false").lower() == "true"
        try:
            watcher_delay = int(f_elem.get("fsWatcherDelayS", "10"))
        except ValueError:
            watcher_delay = 10

        versioning_elem = f_elem.find("versioning")
        v_type = versioning_elem.get("type") if versioning_elem is not None else None

        f_devices: list[str] = [
            d_elem.get("id", "").strip() for d_elem in f_elem.findall("device") if d_elem.get("id")
        ]

        folders.append(
            SyncthingFolderConfig(
                id=f_id,
                label=f_label,
                path=f_path,
                folder_type=f_type,
                watcher_enabled=watcher_enabled,
                watcher_delay_s=watcher_delay,
                versioning_type=v_type,
                devices=f_devices,
            )
        )

    return api_key, local_device_id, folders, devices


def _extract_gui_endpoint(config_path: Path, default: int = 8384) -> tuple[int, bool]:
    """Extrai porta e flag TLS da GUI/REST configurada no config.xml do Syncthing.

    Args:
        config_path: Caminho para o arquivo config.xml.
        default: Porta padrão caso não seja possível extrair.

    Returns:
        Tupla contendo (porta_tcp, tls_ativo).
    """
    port = default
    use_tls = False
    try:
        root = ET.parse(config_path).getroot()
        gui_elem = root.find(".//gui")
        if gui_elem is not None:
            use_tls = gui_elem.get("tls", "false").strip().lower() == "true"
        addr_elem = root.find(".//gui/address")
        if addr_elem is not None and addr_elem.text and ":" in addr_elem.text:
            port_str = addr_elem.text.strip().rsplit(":", 1)[1]
            if port_str.isdigit():
                port = int(port_str)
    except (ET.ParseError, OSError, ValueError) as err:
        logger.warning("Não foi possível ler porta/TLS da GUI em '%s': %s", config_path, err)
    return port, use_tls


def _extract_gui_port(config_path: Path, default: int = 8384) -> int:
    """Extrai a porta da GUI/REST configurada no config.xml do Syncthing.

    Args:
        config_path: Caminho para o arquivo config.xml.
        default: Porta padrão caso não seja possível extrair.

    Returns:
        Número da porta TCP configurada.
    """
    port, _ = _extract_gui_endpoint(config_path, default=default)
    return port


def check_syncthing_rest_api(
    api_key: str | None,
    port: int = 8384,
    use_tls: bool = False,
) -> dict[str, Any] | None:
    """Testa a conectividade com a API REST do Syncthing.

    Args:
        api_key: Chave de API da GUI do Syncthing.
        port: Porta de escuta da GUI/API (padrão 8384).
        use_tls: Se True, consulta via HTTPS (aceitando certificado local autoassinado).

    Returns:
        Dicionário com o estado do sistema se acessível, ou None em caso de falha.
    """
    if not api_key:
        return None

    scheme = "https" if use_tls else "http"
    url = f"{scheme}://127.0.0.1:{port}/rest/system/status"
    req = urllib.request.Request(url, headers={"X-API-Key": api_key})
    ssl_ctx = None
    if use_tls:
        ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, timeout=2.0, context=ssl_ctx) as resp:
            if resp.status == 200:
                return cast(dict[str, Any], json.loads(resp.read().decode("utf-8")))
    except (
        urllib.error.URLError,
        OSError,
        http.client.HTTPException,
        json.JSONDecodeError,
        UnicodeError,
        ssl.SSLError,
    ) as err:
        logger.debug("Falha ao consultar API REST local do Syncthing (%s): %s", url, err)
        return None
    return None


def _validate_ignore_text(content: str, patterns: list[str]) -> tuple[bool, list[str]]:
    """Valida a presença e a precedência das regras obrigatórias de um `.stignore`.

    Args:
        content: Conteúdo do arquivo de exclusões.
        patterns: Padrões obrigatórios do compartilhamento.

    Returns:
        Indicador de conformidade e lista de regras ausentes ou sem precedência.
    """
    rules = [line.strip() for line in content.removeprefix("\ufeff").splitlines()]
    missing = [pattern for pattern in patterns if pattern not in rules]
    for index, rule in enumerate(rules):
        is_exception = rule.replace("(?i)", "").replace("(?d)", "").startswith("!")
        if is_exception or rule.startswith("#include "):
            if any(pattern not in rules[:index] for pattern in patterns):
                missing.append("exceção ou inclusão anterior às regras obrigatórias")
            break
    return not missing, missing


def _merge_ignore_content(content: str, rules: list[str], patterns: list[str]) -> str:
    """Insere proteções antes das regras existentes e preserva a diretiva de escape.

    Args:
        content: Conteúdo atual do `.stignore`.
        rules: Linhas do bloco canônico de proteção.
        patterns: Padrões obrigatórios usados para verificar o conteúdo atual.

    Returns:
        Conteúdo que mantém as regras existentes com as proteções ativas.
    """
    if _validate_ignore_text(content, patterns)[0]:
        return content
    content = content.removeprefix("\ufeff")
    prefix = "\n".join(rules) + "\n"
    header = ""
    for line in content.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("#escape="):
            header += line
            content = content[len(header) :]
            break
        if stripped and not stripped.startswith("//"):
            header = ""
            break
        header += line
    else:
        header = ""
    if header and not header.endswith("\n"):
        header += "\n"
    return header + prefix + ("\n" + content if content else "")


def validate_stignore_content(
    stignore_path: Path, patterns: list[str] | None = None
) -> tuple[bool, list[str]]:
    """Verifica as regras mandatórias de um arquivo `.stignore`.

    Args:
        stignore_path: Caminho do arquivo .stignore.
        patterns: Padrões do compartilhamento. Por padrão, verifica as regras de saves.

    Returns:
        Tupla (is_valid, missing_rules) indicando conformidade e regras faltantes.
    """
    required = MANDATORY_IGNORE_PATTERNS if patterns is None else patterns
    if not stignore_path.is_file():
        return False, list(required)

    try:
        content = stignore_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as err:
        return False, [f"Falha ao ler {stignore_path.name}: {err}"]

    return _validate_ignore_text(content, required)


def audit_windows_syncthing(repo_root: Path) -> tuple[list[ValidationItem], dict[str, Any]]:
    """Audita o subsistema Syncthing no host Windows 11.

    Args:
        repo_root: Raiz do repositório RetroGame Lab.

    Returns:
        Tupla com lista de itens de validação e dicionário de metadados coletados.
    """
    items: list[ValidationItem] = []
    meta: dict[str, Any] = {
        "binary_path": None,
        "is_running": False,
        "config_path": None,
        "api_key": None,
        "local_device_id": None,
        "folders": [],
        "devices": [],
        "api_status": None,
    }

    # 1. Binário
    bin_path = find_windows_syncthing_binary()
    meta["binary_path"] = bin_path
    if bin_path:
        items.append(
            ValidationItem(
                target="Windows",
                category="Binário",
                status=ValidationStatus.OK,
                message=f"Executável do Syncthing detectado ({bin_path.name}).",
                details=str(bin_path),
            )
        )
    else:
        items.append(
            ValidationItem(
                target="Windows",
                category="Binário",
                status=ValidationStatus.WARNING,
                message="syncthing.exe não detectado no PATH.",
                details="Instale com 'winget install Syncthing.Syncthing' ou via bootstrap.ps1.",
            )
        )

    # 2. Processo
    running = is_windows_syncthing_running()
    meta["is_running"] = running
    if running:
        items.append(
            ValidationItem(
                target="Windows",
                category="Processo",
                status=ValidationStatus.OK,
                message="Serviço do Syncthing está em execução em segundo plano.",
            )
        )
    else:
        items.append(
            ValidationItem(
                target="Windows",
                category="Processo",
                status=ValidationStatus.WARNING,
                message="Syncthing não está em execução no Windows.",
                details=(
                    'Inicie com \'Start-Process syncthing -ArgumentList "serve", "--no-browser"\'.'
                ),
            )
        )

    # 3. Config.xml
    cfg_path = find_windows_syncthing_config()
    meta["config_path"] = cfg_path
    folders_by_label: dict[str, SyncthingFolderConfig] = {}
    folders_by_id: dict[str, SyncthingFolderConfig] = {}

    if cfg_path and cfg_path.is_file():
        items.append(
            ValidationItem(
                target="Windows",
                category="Configuração",
                status=ValidationStatus.OK,
                message=f"Arquivo de configuração detectado ({cfg_path.name}).",
                details=str(cfg_path),
            )
        )
        try:
            api_key, local_dev_id, folders, devices = parse_windows_syncthing_config(cfg_path)
            meta["api_key"] = api_key
            meta["local_device_id"] = local_dev_id
            meta["folders"] = folders
            meta["devices"] = devices
            folders_by_label = {f.label: f for f in folders}
            folders_by_id = {f.id: f for f in folders}

            # 4. API REST
            gui_port, gui_tls = _extract_gui_endpoint(cfg_path)
            if api_key:
                if running:
                    api_resp = (
                        check_syncthing_rest_api(api_key, port=gui_port, use_tls=True)
                        if gui_tls
                        else check_syncthing_rest_api(api_key, port=gui_port)
                    )
                    meta["api_status"] = api_resp
                    if api_resp:
                        uptime_s = api_resp.get("uptime", 0)
                        items.append(
                            ValidationItem(
                                target="Windows",
                                category="API REST",
                                status=ValidationStatus.OK,
                                message=f"API REST respondendo na porta {gui_port}.",
                                details=f"Uptime: {uptime_s}s | ID: {local_dev_id}",
                            )
                        )
                    else:
                        items.append(
                            ValidationItem(
                                target="Windows",
                                category="API REST",
                                status=ValidationStatus.WARNING,
                                message=f"Porta {gui_port} não respondeu à chave de API.",
                            )
                        )
                else:
                    items.append(
                        ValidationItem(
                            target="Windows",
                            category="API REST",
                            status=ValidationStatus.OK,
                            message="Chave de API configurada para o daemon.",
                        )
                    )
            else:
                items.append(
                    ValidationItem(
                        target="Windows",
                        category="API REST",
                        status=ValidationStatus.WARNING,
                        message="Nenhuma chave de API configurada na seção <gui>.",
                    )
                )

        except (ET.ParseError, OSError, ValueError) as err:
            items.append(
                ValidationItem(
                    target="Windows",
                    category="Configuração",
                    status=ValidationStatus.ERROR,
                    message="Falha ao analisar o arquivo config.xml do Syncthing.",
                    details=str(err),
                )
            )
    else:
        items.append(
            ValidationItem(
                target="Windows",
                category="Configuração",
                status=ValidationStatus.WARNING,
                message="Arquivo config.xml não encontrado nas pastas padrão.",
                details=str(cfg_path) if cfg_path else "Caminho indefinido",
            )
        )

    # 5. Validação das Pastas Canônicas no Host
    saves_dir = get_saves_dir(repo_root)
    roms_dir = get_roms_dir(repo_root)
    bios_dir = get_bios_dir(repo_root)

    folder_targets = [
        ("saves", saves_dir),
        ("roms", roms_dir),
        ("bios", bios_dir),
    ]

    for key, f_path in folder_targets:
        spec = SYNCTHING_MANAGED_FOLDERS[key]
        label = spec["label"]

        # 5.1 Diretório físico e marcador .stfolder
        if not f_path.is_dir():
            items.append(
                ValidationItem(
                    target="Windows",
                    category="Pastas",
                    status=ValidationStatus.ERROR,
                    message=f"Diretório físico '{spec['rel_path']}' não existe.",
                    details=str(f_path),
                )
            )
        else:
            stfolder = f_path / ".stfolder"
            if stfolder.exists():
                items.append(
                    ValidationItem(
                        target="Windows",
                        category="Pastas",
                        status=ValidationStatus.OK,
                        message=f"Pasta '{label}' com marcador .stfolder presente.",
                        details=str(f_path),
                    )
                )
            else:
                items.append(
                    ValidationItem(
                        target="Windows",
                        category="Pastas",
                        status=ValidationStatus.WARNING,
                        message=f"Marcador .stfolder ausente em '{spec['rel_path']}'.",
                        details="Necessário para o Syncthing iniciar o pareamento sem falhas.",
                    )
                )

        # 5.2 Mapeamento no config.xml
        cfg_folder = folders_by_id.get(spec["default_id"]) or folders_by_label.get(label)
        if not cfg_folder:
            items.append(
                ValidationItem(
                    target="Windows",
                    category="Configuração",
                    status=ValidationStatus.WARNING,
                    message=f"Pasta '{label}' não cadastrada no config.xml do Syncthing.",
                    details=f"Esperado caminho: {f_path.resolve()}",
                )
            )
        else:
            expected_type = spec["windows_type"]
            if cfg_folder.folder_type != expected_type:
                actual_type = cfg_folder.folder_type
                items.append(
                    ValidationItem(
                        target="Windows",
                        category="Direção da sincronização",
                        status=ValidationStatus.ERROR,
                        message=f"Tipo de sincronização incorreto em '{label}'.",
                        details=f"Configurado: {actual_type} | Esperado: {expected_type}",
                    )
                )
            cfg_p = Path(cfg_folder.path).expanduser().resolve()
            if cfg_p != f_path.resolve():
                items.append(
                    ValidationItem(
                        target="Windows",
                        category="Configuração",
                        status=ValidationStatus.WARNING,
                        message=f"Caminho da pasta '{label}' no config.xml diverge da raiz.",
                        details=f"No config.xml: {cfg_p} | No repositório: {f_path.resolve()}",
                    )
                )

            if not cfg_folder.watcher_enabled:
                items.append(
                    ValidationItem(
                        target="Windows",
                        category="Configuração",
                        status=ValidationStatus.WARNING,
                        message=f"Monitorador de arquivos (fsWatcher) inativo para '{label}'.",
                        details="Ative fsWatcherEnabled para sincronização em tempo real.",
                    )
                )

            if key == "saves":
                if cfg_folder.versioning_type != "simple":
                    items.append(
                        ValidationItem(
                            target="Windows",
                            category="Saves",
                            status=ValidationStatus.WARNING,
                            message="Versionamento simples não configurado em 'retrogames-saves'.",
                            details="Recomenda-se tipo 'simple' com 5 cópias para prevenção.",
                        )
                    )
                else:
                    items.append(
                        ValidationItem(
                            target="Windows",
                            category="Saves",
                            status=ValidationStatus.OK,
                            message="Versionamento preventivo ativo para salvamentos (simple).",
                        )
                    )

        ignore_path = f_path / ".stignore"
        valid, missing = validate_stignore_content(ignore_path, spec["ignore_patterns"])
        items.append(
            ValidationItem(
                target="Windows",
                category="Saves" if key == "saves" else "Exclusões",
                status=ValidationStatus.OK if valid else ValidationStatus.WARNING,
                message=(
                    f"Regras .stignore de '{label}' em conformidade."
                    if valid
                    else f"Arquivo .stignore de '{label}' incompleto ou ausente."
                ),
                details=" | ".join(missing),
            )
        )

    return items, meta


# ==============================================================================
# Métodos de Validação no Android (via ADB)
# ==============================================================================


def run_adb_command(args: list[str], device_id: str = "") -> tuple[int, str, str]:
    """Executa um comando ADB de forma segura e resiliente.

    Args:
        args: Argumentos a serem passados para o comando adb.
        device_id: Identificador opcional do dispositivo alvo (-s).

    Returns:
        Tupla com (exit_code, stdout, stderr).
    """
    cmd = ["adb"]
    if device_id:
        cmd.extend(["-s", device_id])
    cmd.extend(args)

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return -1, "", "adb não encontrado no PATH"
    except subprocess.TimeoutExpired:
        return -2, "", "Tempo limite excedido na execução do adb"
    except (OSError, UnicodeError) as err:
        return -3, "", str(err)


def get_connected_adb_devices() -> list[str]:
    """Retorna lista de identificadores de dispositivos Android autorizados via ADB.

    Returns:
        Lista de strings com os IDs dos dispositivos conectados.
    """
    code, stdout, _ = run_adb_command(["devices"])
    if code != 0:
        return []

    devices: list[str] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    return devices


def resolve_android_adb_serial(requested_serial: str) -> str:
    """Seleciona um serial ADB autorizado sem recorrer a outro aparelho.

    Args:
        requested_serial: Serial explícito ou string vazia para seleção automática.

    Returns:
        Serial autorizado do aparelho selecionado.

    Raises:
        RuntimeError: Se o serial for inválido ou não houver uma escolha inequívoca.
    """
    devices = get_connected_adb_devices()
    if requested_serial:
        if requested_serial not in devices:
            raise RuntimeError(
                f"Dispositivo ADB selecionado não está autorizado: {requested_serial}"
            )
        return requested_serial
    if not devices:
        raise RuntimeError("Nenhum dispositivo Android autorizado detectado via ADB.")
    if len(devices) > 1:
        raise RuntimeError("Há vários aparelhos autorizados. Informe --device-id <serial>.")
    return devices[0]


class _AndroidSyncthingApi:
    """Cliente REST do Syncthing conectado ao aparelho pelo túnel ADB."""

    def __init__(self, connection: http.client.HTTPConnection, api_key: str) -> None:
        """Guarda a conexão e as credenciais da sessão.

        Args:
            connection: Conexão local já estabelecida pelo túnel.
            api_key: Chave da API do aparelho.
        """
        self._connection = connection
        self._api_key = api_key

    def request(self, method: str, endpoint: str, data: dict[str, Any] | None = None) -> Any:
        """Consulta ou atualiza a configuração do daemon Android.

        Args:
            method: Método HTTP.
            endpoint: Caminho REST do Syncthing.
            data: Corpo JSON para as operações de gravação.

        Returns:
            Resposta JSON, ou None em caso de resposta vazia.

        Raises:
            RuntimeError: Se a consulta falhar ou receber resposta inesperada.
        """
        headers = {"X-API-Key": self._api_key}
        try:
            if data is None:
                self._connection.request(method, endpoint, headers=headers)
            else:
                headers["Content-Type"] = "application/json"
                self._connection.request(method, endpoint, json.dumps(data), headers)
            response = self._connection.getresponse()
            if response.status in (401, 403):
                raise RuntimeError("O Syncthing do Android recusou a chave da API.")
            if not 200 <= response.status < 300:
                raise RuntimeError(
                    f"A API do Android respondeu HTTP {response.status} em {endpoint}."
                )
            body = response.read()
            return json.loads(body) if body else None
        except (OSError, http.client.HTTPException, ValueError):
            raise RuntimeError(f"Falha ao consultar a API do Android em {endpoint}.") from None

    def device_id(self) -> str:
        """Lê o ID local do daemon no Android.

        Returns:
            ID canônico retornado pelo campo myID.

        Raises:
            RuntimeError: Se a resposta não identificar o daemon Android.
        """
        status = self.request("GET", "/rest/system/status")
        device_id = status.get("myID") if isinstance(status, dict) else None
        if not isinstance(device_id, str) or not _CANONICAL_DEVICE_ID.fullmatch(device_id):
            raise RuntimeError("A API do Android não retornou um ID Syncthing válido em myID.")
        return device_id

    def config_entries(self, kind: str, id_key: str) -> dict[str, dict[str, Any]]:
        """Lê e indexa as pastas ou os dispositivos cadastrados no Android.

        Args:
            kind: Recurso de configuração do Syncthing.
            id_key: Campo que identifica cada elemento do recurso.

        Returns:
            Objetos de configuração indexados pelo identificador recebido.

        Raises:
            RuntimeError: Se os objetos lidos não formarem uma lista de IDs únicos.
        """
        entries = self.request("GET", f"/rest/config/{kind}")
        if not isinstance(entries, list):
            raise RuntimeError(f"A API do Android não retornou a lista de {kind}.")
        indexed = {}
        for entry in entries:
            key = entry.get(id_key) if isinstance(entry, dict) else None
            if not isinstance(key, str) or not key or key in indexed:
                raise RuntimeError(f"A API Android retornou um ID ausente ou repetido em {kind}.")
            indexed[key] = entry
        return indexed


@contextlib.contextmanager
def _android_syncthing_api(adb_serial: str, api_key: str) -> Iterator[_AndroidSyncthingApi]:
    """Abre a API local do aparelho selecionado e fecha o túnel ao sair.

    Args:
        adb_serial: Serial ADB autorizado do aparelho.
        api_key: Chave da API do Syncthing-Fork nesse aparelho.

    Yields:
        Cliente REST vinculado ao serial selecionado.

    Raises:
        RuntimeError: Se o túnel ADB ou a conexão local não estiverem disponíveis.
    """
    if not adb_serial or not api_key:
        raise RuntimeError("A verificação requer um serial ADB e a chave da API do Android.")
    code, output, _ = run_adb_command(["forward", "tcp:0", "tcp:8384"], adb_serial)
    port_text = output.strip()
    if code != 0 or not re.fullmatch(r"[0-9]{1,5}", port_text):
        raise RuntimeError("Não foi possível encaminhar a porta da API do Android via ADB.")
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise RuntimeError("O ADB retornou uma porta de encaminhamento inválida.")

    # O transporte ADB autorizado fixa o aparelho. O app pode usar TLS autoassinado.
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.check_hostname = False
    tls.verify_mode = ssl.CERT_NONE
    connection: http.client.HTTPConnection = http.client.HTTPSConnection(
        "127.0.0.1", port, context=tls, timeout=3
    )
    try:
        try:
            connection.connect()
        except ssl.SSLError as err:
            if err.reason != "WRONG_VERSION_NUMBER":
                raise RuntimeError("Falha na conexão TLS com o Syncthing do Android.") from None
            connection.close()
            # O daemon pode estar configurado para HTTP no mesmo túnel local.
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        except OSError:
            raise RuntimeError("A API do Syncthing no Android está indisponível.") from None
        yield _AndroidSyncthingApi(connection, api_key)
    finally:
        connection.close()
        code, _, _ = run_adb_command(["forward", "--remove", f"tcp:{port}"], adb_serial)
        if code != 0:
            logger.warning("Falha ao fechar o encaminhamento ADB na porta %s.", port)


def read_android_syncthing_identity(adb_serial: str, api_key: str) -> AndroidSyncthingIdentity:
    """Vincula o serial ADB ao ID lido do próprio daemon do aparelho.

    Args:
        adb_serial: Serial autorizado escolhido para todas as chamadas ADB.
        api_key: Chave da API do Syncthing no Android.

    Returns:
        Identidade do aparelho verificada pela API no túnel ADB.

    Raises:
        RuntimeError: Se a identidade não puder ser confirmada no aparelho.
    """
    with _android_syncthing_api(adb_serial, api_key) as api:
        return AndroidSyncthingIdentity(adb_serial, api.device_id())


def audit_android_syncthing(
    repo_root: Path,
    device_id: str = "",
) -> tuple[list[ValidationItem], dict[str, Any]]:
    """Audita o ecossistema Syncthing no dispositivo Android conectado via ADB.

    Args:
        repo_root: Raiz do repositório RetroGame Lab.
        device_id: ID do dispositivo Android opcional.

    Returns:
        Tupla com lista de itens de validação e dicionário de metadados do Android.
    """
    items: list[ValidationItem] = []
    meta: dict[str, Any] = {
        "adb_serial": None,
        "identity": None,
        "model": None,
        "abi": None,
        "installed_package": None,
        "has_storage_perm": False,
        "is_doze_whitelisted": False,
        "folders_status": {},
        "stignore_ok": False,
    }

    # 1. Checagem de conectividade ADB
    try:
        target_device = resolve_android_adb_serial(device_id)
    except RuntimeError as err:
        items.append(
            ValidationItem(
                target="Android",
                category="Conexão",
                status=ValidationStatus.WARNING,
                message=str(err),
            )
        )
        return items, meta

    meta["adb_serial"] = target_device

    # Obter modelo e ABI
    _, model_out, _ = run_adb_command(["shell", "getprop", "ro.product.model"], target_device)
    _, abi_out, _ = run_adb_command(["shell", "getprop", "ro.product.cpu.abi"], target_device)
    model = model_out.strip()
    abi = abi_out.strip()
    meta["model"] = model
    meta["abi"] = abi

    items.append(
        ValidationItem(
            target="Android",
            category="Conexão",
            status=ValidationStatus.OK,
            message=f"Dispositivo Android conectado: {model} ({target_device}).",
            details=f"Arquitetura ABI: {abi}",
        )
    )

    # 2. Pacote Syncthing
    _, pm_out, _ = run_adb_command(["shell", "pm", "list", "packages"], target_device)
    installed_pkg = None
    for cand in SYNCTHING_ANDROID_PACKAGES:
        if f"package:{cand}" in pm_out.splitlines():
            installed_pkg = cand
            break

    meta["installed_package"] = installed_pkg
    if installed_pkg:
        items.append(
            ValidationItem(
                target="Android",
                category="App",
                status=ValidationStatus.OK,
                message=f"Cliente Syncthing detectado no Android ({installed_pkg}).",
            )
        )
    else:
        items.append(
            ValidationItem(
                target="Android",
                category="App",
                status=ValidationStatus.WARNING,
                message="Nenhum cliente Syncthing instalado no dispositivo móvel.",
                details="Instale o Syncthing-Fork via 'retrogame android' ou tools/android_apks/.",
            )
        )

    # 3. Permissões de Scoped Storage (MANAGE_EXTERNAL_STORAGE)
    if installed_pkg:
        _, appops_out, _ = run_adb_command(
            ["shell", "appops", "get", installed_pkg, "MANAGE_EXTERNAL_STORAGE"],
            target_device,
        )
        has_storage = "allow" in appops_out.lower()
        meta["has_storage_perm"] = has_storage
        if has_storage:
            items.append(
                ValidationItem(
                    target="Android",
                    category="Permissões",
                    status=ValidationStatus.OK,
                    message=f"Permissão MANAGE_EXTERNAL_STORAGE concedida para {installed_pkg}.",
                )
            )
        else:
            items.append(
                ValidationItem(
                    target="Android",
                    category="Permissões",
                    status=ValidationStatus.WARNING,
                    message=f"Permissão de acesso total a arquivos ausente em {installed_pkg}.",
                    details=f"Conceda com: adb shell appops set {installed_pkg} "
                    "MANAGE_EXTERNAL_STORAGE allow",
                )
            )

        # 4. Whitelist de Economia de Energia (Doze Mode)
        _, dump_out, _ = run_adb_command(
            ["shell", "dumpsys", "deviceidle", "whitelist"],
            target_device,
        )
        is_whitelisted = installed_pkg in dump_out
        meta["is_doze_whitelisted"] = is_whitelisted
        if is_whitelisted:
            items.append(
                ValidationItem(
                    target="Android",
                    category="Bateria",
                    status=ValidationStatus.OK,
                    message=f"Syncthing ({installed_pkg}) isento de suspensão (Doze Mode).",
                )
            )
        else:
            items.append(
                ValidationItem(
                    target="Android",
                    category="Bateria",
                    status=ValidationStatus.WARNING,
                    message=f"Syncthing ({installed_pkg}) fora da whitelist de bateria.",
                    details=f"Execute: adb shell dumpsys deviceidle whitelist +{installed_pkg}",
                )
            )

    # 5. Estrutura de Diretórios no Armazenamento Interno
    for key, spec in SYNCTHING_MANAGED_FOLDERS.items():
        android_dir = spec["android_path"]
        label = spec["label"]

        # Checar se diretório existe
        code_dir, out_dir, _ = run_adb_command(
            ["shell", f"[ -d '{android_dir}' ] && echo 'exists' || echo 'missing'"],
            target_device,
        )
        dir_exists = code_dir == 0 and "exists" in out_dir

        # Checar se .stfolder existe
        code_stf, out_stf, _ = run_adb_command(
            ["shell", f"[ -d '{android_dir}/.stfolder' ] && echo 'exists' || echo 'missing'"],
            target_device,
        )
        stfolder_exists = code_stf == 0 and "exists" in out_stf
        meta["folders_status"][key] = {"dir": dir_exists, "stfolder": stfolder_exists}

        if dir_exists and stfolder_exists:
            items.append(
                ValidationItem(
                    target="Android",
                    category="Pastas",
                    status=ValidationStatus.OK,
                    message=f"Pasta '{label}' e marcador .stfolder presentes no Android.",
                    details=android_dir,
                )
            )
        elif dir_exists:
            items.append(
                ValidationItem(
                    target="Android",
                    category="Pastas",
                    status=ValidationStatus.WARNING,
                    message=f"Marcador .stfolder ausente na pasta '{label}' no Android.",
                    details=f"Execute: adb shell mkdir -p '{android_dir}/.stfolder'",
                )
            )
        else:
            items.append(
                ValidationItem(
                    target="Android",
                    category="Pastas",
                    status=ValidationStatus.WARNING,
                    message=f"Diretório móvel '{android_dir}' não criado no Android.",
                    details=f"Execute: adb shell mkdir -p '{android_dir}'",
                )
            )

        ignore_path = f"{android_dir}/.stignore"
        result, content, error = run_adb_command(["shell", "cat", ignore_path], target_device)
        valid, missing = _validate_ignore_text(content, spec["ignore_patterns"])
        valid = result == 0 and valid
        if key == "saves":
            meta["stignore_ok"] = valid
        items.append(
            ValidationItem(
                target="Android",
                category="Saves" if key == "saves" else "Exclusões",
                status=ValidationStatus.OK if valid else ValidationStatus.WARNING,
                message=(
                    f"Regras .stignore de '{label}' em conformidade."
                    if valid
                    else f"Arquivo .stignore de '{label}' com regras faltantes ou ilegível."
                ),
                details=error.strip() or " | ".join(missing) or ignore_path,
            )
        )

    if installed_pkg:
        api_key = os.environ.get(ANDROID_SYNCTHING_API_KEY_ENV, "").strip()
        if api_key:
            try:
                meta["identity"] = read_android_syncthing_identity(target_device, api_key)
            except RuntimeError as err:
                items.append(
                    ValidationItem(
                        target="Android",
                        category="Identidade",
                        status=ValidationStatus.WARNING,
                        message=str(err),
                    )
                )
        else:
            items.append(
                ValidationItem(
                    target="Android",
                    category="Identidade",
                    status=ValidationStatus.WARNING,
                    message="ID Syncthing do Android não verificado.",
                    details=f"Forneça a chave da API em {ANDROID_SYNCTHING_API_KEY_ENV}.",
                )
            )
        items.append(
            ValidationItem(
                target="Android",
                category="Direção da sincronização",
                status=ValidationStatus.WARNING,
                message="Tipos de pasta ativos não verificados via ADB.",
                details="Confira 'Somente receber' em ROMs e BIOS e 'Enviar e receber' em saves.",
            )
        )

    return items, meta


# ==============================================================================
# Execução da Auditoria Completa
# ==============================================================================


def run_syncthing_validation(
    repo_root: Path | None = None,
    check_android: bool = True,
    check_windows: bool = True,
    device_id: str = "",
) -> SyncthingValidationReport:
    """Executa a auditoria combinada do Syncthing nos ambientes Windows e Android.

    Args:
        repo_root: Caminho raiz do repositório RetroGame Lab.
        check_android: Se deve realizar as verificações no Android via ADB.
        check_windows: Se deve realizar as verificações no host Windows.
        device_id: ID do dispositivo Android opcional para direcionamento do ADB.

    Returns:
        Instância de SyncthingValidationReport com diagnósticos consolidados.

    Raises:
        FileNotFoundError: Se a raiz do repositório não for encontrada.
    """
    root = repo_root or find_repo_root()
    report = SyncthingValidationReport()

    if check_windows:
        win_items, win_meta = audit_windows_syncthing(root)
        report.items.extend(win_items)
        report.windows_config_path = win_meta.get("config_path")
        report.windows_running = win_meta.get("is_running", False)
        report.windows_device_id = win_meta.get("local_device_id")
        report.windows_folders = win_meta.get("folders", [])
        report.windows_devices = win_meta.get("devices", [])

    if check_android:
        and_items, and_meta = audit_android_syncthing(root, device_id=device_id)
        report.items.extend(and_items)
        report.android_adb_serial = and_meta.get("adb_serial")
        report.android_connected = report.android_adb_serial is not None
        report.android_package = and_meta.get("installed_package")
        report.android_model = and_meta.get("model")
        report.android_identity = and_meta.get("identity")

    return report


# ==============================================================================
# Automação e Auto-Configuração (Apply)
# ==============================================================================


def apply_windows_syncthing_config(
    repo_root: Path,
    android_device_id: str | None = None,
) -> WindowsSyncthingSetup:
    """Cria e corrige automaticamente as configurações do Syncthing no Windows.

    Garante a existência de .stfolder em cada pasta, grava o .stignore de saves,
    e atualiza o config.xml com as pastas canônicas, versionamento e dispositivos.

    Args:
        repo_root: Raiz do repositório RetroGame Lab.
        android_device_id: ID opcional do dispositivo Android para vinculação automática.

    Returns:
        Identidade local, IDs das pastas gravadas e alterações feitas.

    Raises:
        RuntimeError: Se a configuração ou a identidade de pareamento não puder ser preparada.
    """
    actions: list[str] = []

    # O daemon mantém a configuração em memória e pode sobrescrever edições em disco.
    if is_windows_syncthing_running():
        raise RuntimeError("Pare o Syncthing antes de alterar config.xml e reinicie-o depois.")

    cfg_path = find_windows_syncthing_config()
    if cfg_path is None:
        raise RuntimeError("Não foi possível localizar o diretório do Syncthing no Windows.")

    binary = find_windows_syncthing_binary()
    first_setup = not cfg_path.is_file()
    if first_setup:
        if binary is None:
            raise RuntimeError("Instale o Syncthing no Windows antes de gerar a configuração.")
        try:
            subprocess.run(
                [str(binary), "generate", *_windows_syncthing_location(cfg_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as err:
            raise RuntimeError("Falha ao gerar a configuração e as chaves do Windows.") from err
        if not cfg_path.is_file():
            raise RuntimeError("O Syncthing não gerou o config.xml no diretório selecionado.")
        actions.append("Inicializada configuração e identidade pelo binário do Syncthing")

    local_device_id = _read_windows_syncthing_id(cfg_path, binary)
    pairing = is_valid_syncthing_device_id(android_device_id)
    if (first_setup or pairing) and not local_device_id:
        raise RuntimeError("Não foi possível confirmar o ID local do Syncthing no Windows.")
    if pairing and android_device_id == local_device_id:
        raise RuntimeError("O Android e o Windows apresentam o mesmo ID Syncthing.")

    tree = ET.parse(cfg_path)
    root = tree.getroot()
    existing_devices = {element.get("id") for element in root.findall("./device")}
    if local_device_id and local_device_id not in existing_devices:
        ET.SubElement(root, "device", {"id": local_device_id})
        existing_devices.add(local_device_id)

    # Provisiona os filtros antes de cadastrar as pastas no Syncthing.
    folder_paths = {
        "saves": get_saves_dir(repo_root),
        "roms": get_roms_dir(repo_root),
        "bios": get_bios_dir(repo_root),
    }
    for key, spec in SYNCTHING_MANAGED_FOLDERS.items():
        folder_path = folder_paths[key]
        marker = folder_path / ".stfolder"
        if not marker.exists():
            marker.mkdir(parents=True, exist_ok=True)
            actions.append(f"Criado marcador .stfolder em data/{key}/")

        ignore_path = folder_path / ".stignore"
        current = ignore_path.read_text(encoding="utf-8-sig") if ignore_path.is_file() else ""
        merged = _merge_ignore_content(current, spec["ignore_rules"], spec["ignore_patterns"])
        if merged != current:
            ignore_path.write_text(merged, encoding="utf-8")
            actions.append(f"Atualizado data/{key}/.stignore com regras obrigatórias")

    # Se informado um ID de Android e for um Syncthing Device ID válido
    if android_device_id and pairing and android_device_id not in existing_devices:
        new_dev = ET.SubElement(
            root,
            "device",
            {
                "id": android_device_id,
                "name": "Dispositivo-Android",
                "compression": "metadata",
                "introducer": "false",
                "skipIntroductionRemovals": "false",
            },
        )
        addr = ET.SubElement(new_dev, "address")
        addr.text = "dynamic"
        existing_devices.add(android_device_id)
        actions.append(f"Adicionado dispositivo Android ({android_device_id}) à lista global")

    folder_ids: dict[str, str] = {}
    # Identifica pastas existentes pelo ID canônico ou pelo rótulo de implantação.
    for key, spec in SYNCTHING_MANAGED_FOLDERS.items():
        label = spec["label"]
        target_path_str = str(folder_paths[key].resolve())
        folder_type = spec["windows_type"]
        found_folder = root.find(f"./folder[@id='{spec['default_id']}']")
        if found_folder is None:
            found_folder = root.find(f"./folder[@label='{label}']")

        if found_folder is None:
            found_folder = ET.SubElement(
                root,
                "folder",
                {
                    "id": spec["default_id"],
                    "label": label,
                    "path": target_path_str,
                    "type": folder_type,
                    "rescanIntervalS": str(spec["rescan_interval_s"]),
                    "fsWatcherEnabled": "true" if spec["fs_watcher"] else "false",
                    "fsWatcherDelayS": str(spec["watcher_delay_s"]),
                    "fsWatcherTimeoutS": "0",
                    "ignorePerms": "false",
                    "autoNormalize": "true",
                },
            )
            fs_type = ET.SubElement(found_folder, "filesystemType")
            fs_type.text = "basic"
            actions.append(f"Criada pasta '{label}' no config.xml apontando para {target_path_str}")
        else:
            found_folder.set("path", target_path_str)
            found_folder.set("type", folder_type)
            found_folder.set("fsWatcherEnabled", "true")
            found_folder.set("fsWatcherDelayS", str(spec["watcher_delay_s"]))
            actions.append(f"Atualizada pasta '{label}' no config.xml ({folder_type})")

        folder_id = found_folder.get("id")
        if not folder_id:
            raise RuntimeError(f"A pasta Windows '{label}' está sem ID no config.xml.")
        folder_ids[key] = folder_id

        if spec.get("versioning"):
            v_spec = spec["versioning"]
            v_elem = found_folder.find("versioning")
            if v_elem is None:
                v_elem = ET.SubElement(found_folder, "versioning", {"type": v_spec["type"]})
            else:
                v_elem.set("type", v_spec["type"])

            for k, val in v_spec["params"].items():
                param_elem = v_elem.find(f"./param[@key='{k}']")
                if param_elem is None:
                    ET.SubElement(v_elem, "param", {"key": k, "val": str(val)})
                else:
                    param_elem.set("val", str(val))
            v_type = v_spec["type"]
            actions.append(f"Configurado versionamento '{v_type}' (5 cópias) para '{label}'")

        current_folder_devs = [d.get("id") for d in found_folder.findall("device") if d.get("id")]
        # Nunca associar todos os dispositivos preexistentes à biblioteca.
        selected_devices = [
            device
            for device in (local_device_id, android_device_id)
            if device and device in existing_devices
        ]
        for dev_id in selected_devices:
            if dev_id and dev_id not in current_folder_devs:
                d_elem = ET.SubElement(found_folder, "device", {"id": dev_id, "introducedBy": ""})
                ET.SubElement(d_elem, "encryptionPassword")
                actions.append(f"Vinculado dispositivo {dev_id[:7]}... à pasta '{label}'")

    ET.indent(tree, space="    ")
    tmp_cfg = cfg_path.with_suffix(".xml.retrogame.tmp")
    if not first_setup:
        shutil.copyfile(cfg_path, cfg_path.with_suffix(".xml.bak"))
    tree.write(tmp_cfg, encoding="utf-8", xml_declaration=True)
    tmp_cfg.replace(cfg_path)
    actions.append(f"Salvo arquivo de configuração atualizado: {cfg_path}")
    return WindowsSyncthingSetup(local_device_id, folder_ids, actions)


def _android_folder_updates(
    folders: dict[str, dict[str, Any]],
    folder_ids: dict[str, str],
    windows_id: str,
) -> list[tuple[str, str, dict[str, Any]]]:
    """Planeja gravações das pastas Android preservando configurações não gerenciadas.

    Args:
        folders: Pastas atuais do Android, indexadas pelo ID.
        folder_ids: IDs retornados pela aplicação no Windows.
        windows_id: ID local confirmado no Windows.

    Returns:
        Operações REST necessárias para chegar à configuração esperada.

    Raises:
        RuntimeError: Se os IDs forem incompletos ou houver conflito de identidade ou caminho.
    """
    if (
        folder_ids.keys() != SYNCTHING_MANAGED_FOLDERS.keys()
        or len(set(folder_ids.values())) != len(folder_ids)
        or not all(folder_ids.values())
    ):
        raise RuntimeError("O Windows não retornou os IDs das três pastas gerenciadas.")

    updates = []
    for key, spec in SYNCTHING_MANAGED_FOLDERS.items():
        folder_id = folder_ids[key]
        target_path = spec["android_path"]
        for current_id, existing_folder in folders.items():
            current_path = existing_folder.get("path")
            if not isinstance(current_path, str):
                raise RuntimeError(f"A pasta Android '{current_id}' não tem caminho válido.")
            same_path = posixpath.normpath(current_path) == target_path
            if (current_id == folder_id) != same_path:
                raise RuntimeError(
                    f"Conflito de ID ou caminho para '{folder_id}' no Android ({target_path})."
                )

        current = folders.get(folder_id)
        if current is None:
            payload = {
                "id": folder_id,
                "label": spec["label"],
                "path": target_path,
                "type": spec["android_type"],
                "devices": [{"deviceID": windows_id}],
            }
            if spec["versioning"]:
                payload["versioning"] = spec["versioning"]
            updates.append(("POST", "/rest/config/folders", payload))
            continue

        changes: dict[str, Any] = {}
        if current.get("type") != spec["android_type"]:
            changes["type"] = spec["android_type"]
        devices = current.get("devices") or []
        if not isinstance(devices, list) or any(not isinstance(device, dict) for device in devices):
            raise RuntimeError(f"Lista de dispositivos inválida na pasta Android '{folder_id}'.")
        if all(device.get("deviceID") != windows_id for device in devices):
            changes["devices"] = [*devices, {"deviceID": windows_id}]
        if required := spec["versioning"]:
            versioning = current.get("versioning") or {}
            params = versioning.get("params") or {}
            expected = {
                **versioning,
                "type": required["type"],
                "params": {**params, **required["params"]},
            }
            if versioning != expected:
                changes["versioning"] = expected
        if changes:
            endpoint = f"/rest/config/folders/{urllib.parse.quote(folder_id, safe='')}"
            updates.append(("PATCH", endpoint, changes))
    return updates


def _prepare_android_syncthing_files(repo_root: Path, target_device: str) -> list[str]:
    """Prepara as pastas, filtros e permissões do Android selecionado.

    Args:
        repo_root: Raiz do repositório usada para os arquivos temporários.
        target_device: Serial ADB autorizado do aparelho.

    Returns:
        Alterações realizadas antes de cadastrar as pastas na API.

    Raises:
        RuntimeError: Se um diretório, filtro ou permissão não puder ser aplicado.
    """
    actions = []
    # Instala os filtros antes de cadastrar as pastas na API.
    for spec in SYNCTHING_MANAGED_FOLDERS.values():
        android_path = spec["android_path"]
        marker = f"{android_path}/.stfolder"
        code, _, err = run_adb_command(["shell", "mkdir", "-p", marker], target_device)
        if code != 0:
            raise RuntimeError(f"Não foi possível criar {marker} no Android: {err.strip()}")
        actions.append(f"Criada pasta e marcador .stfolder em {android_path}/")

        ignore_path = f"{android_path}/.stignore"
        exists, _, err = run_adb_command(["shell", "test", "-e", ignore_path], target_device)
        if exists not in (0, 1) or err.strip():
            raise RuntimeError(
                f"Não foi possível verificar {ignore_path} no Android: {err.strip()}"
            )
        content = ""
        if exists == 0:
            code, content, err = run_adb_command(["shell", "cat", ignore_path], target_device)
            if code != 0:
                raise RuntimeError(f"Não foi possível ler {ignore_path} no Android: {err.strip()}")

        merged = _merge_ignore_content(content, spec["ignore_rules"], spec["ignore_patterns"])
        if merged == content:
            continue

        scratch = repo_root / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as temporary:
            local_ignore = Path(temporary) / ".stignore"
            local_ignore.write_text(merged, encoding="utf-8", newline="\n")
            code, _, err = run_adb_command(["push", str(local_ignore), ignore_path], target_device)
        if code != 0:
            raise RuntimeError(f"Não foi possível enviar {ignore_path} ao Android: {err.strip()}")
        actions.append(f"Enviado .stignore com regras obrigatórias para {ignore_path}")

    # Detecta o pacote instalado e concede permissões.
    code, pm_out, err = run_adb_command(["shell", "pm", "list", "packages"], target_device)
    if code != 0:
        raise RuntimeError(f"Não foi possível listar os pacotes Android: {err.strip()}")
    for package in SYNCTHING_ANDROID_PACKAGES:
        if f"package:{package}" not in pm_out.splitlines():
            continue
        commands = (
            (
                ["shell", "appops", "set", package, "MANAGE_EXTERNAL_STORAGE", "allow"],
                f"Concedida permissão MANAGE_EXTERNAL_STORAGE para {package}",
            ),
            (
                ["shell", "dumpsys", "deviceidle", "whitelist", f"+{package}"],
                "Syncthing inserido na whitelist de economia de bateria (Doze Mode)",
            ),
        )
        for command, message in commands:
            code, _, err = run_adb_command(command, target_device)
            if code != 0:
                raise RuntimeError(f"Falha ao aplicar permissões de {package}: {err.strip()}")
            actions.append(message)
        break

    return actions


def apply_android_syncthing_setup(
    repo_root: Path,
    device_id: str = "",
    windows_setup: WindowsSyncthingSetup | None = None,
    identity: AndroidSyncthingIdentity | None = None,
) -> list[str]:
    """Prepara o Android e aplica o pareamento quando o Windows foi configurado.

    Args:
        repo_root: Raiz do repositório RetroGame Lab.
        device_id: Serial ADB do Android, quando informado.
        windows_setup: Resultado da configuração gravada no Windows.
        identity: Identidade do Android verificada antes das gravações no Windows.

    Returns:
        Alterações verificadas no Android.

    Raises:
        RuntimeError: Se a preparação ou a verificação do pareamento falhar.
    """
    target_device = resolve_android_adb_serial(device_id)
    if windows_setup is None:
        return _prepare_android_syncthing_files(repo_root, target_device)

    windows_id = windows_setup.device_id
    if not windows_id or not identity or identity.adb_serial != target_device:
        raise RuntimeError("Confirme as identidades do Windows e do Android antes do pareamento.")
    api_key = os.environ.get(ANDROID_SYNCTHING_API_KEY_ENV, "").strip()
    with _android_syncthing_api(target_device, api_key) as api:
        if api.device_id() != identity.syncthing_id:
            raise RuntimeError("A identidade do Android mudou durante o provisionamento.")
        devices = api.config_entries("devices", "deviceID")
        folders = api.config_entries("folders", "id")
        updates = _android_folder_updates(folders, windows_setup.folder_ids, windows_id)
        actions = _prepare_android_syncthing_files(repo_root, target_device)
        if windows_id not in devices:
            api.request(
                "POST",
                "/rest/config/devices",
                {
                    "deviceID": windows_id,
                    "name": "PC-Windows",
                    "addresses": ["dynamic"],
                    "autoAcceptFolders": False,
                },
            )
        for method, endpoint, changes in updates:
            api.request(method, endpoint, changes)

        devices = api.config_entries("devices", "deviceID")
        folders = api.config_entries("folders", "id")
        if windows_id not in devices or _android_folder_updates(
            folders, windows_setup.folder_ids, windows_id
        ):
            raise RuntimeError("A API do Android não confirmou o dispositivo e as três pastas.")
        actions.append("Pareamento e modos das três pastas confirmados na API do Android.")

    return actions


# ==============================================================================
# Apresentação Visual no Terminal (Rich)
# ==============================================================================


def render_syncthing_report(
    report: SyncthingValidationReport,
    console: Console | None = None,
) -> None:
    """Renderiza o relatório de auditoria do Syncthing em tabela colorida no terminal.

    Args:
        report: Instância de SyncthingValidationReport a ser exibida.
        console: Instância do Console do Rich (se None, utiliza padrão).

    """
    c = console or Console()

    c.print("\n[bold green]=== Auditoria de Sincronização Syncthing ===[/bold green]\n")

    table = Table(show_header=True, header_style="bold magenta")
    table.add_column("Alvo", width=10, style="cyan")
    table.add_column("Categoria", width=14, style="yellow")
    table.add_column("Status", width=10)
    table.add_column("Diagnóstico / Recomendação")

    status_color_map = {
        ValidationStatus.OK: "[bold green][OK][/bold green]",
        ValidationStatus.WARNING: "[bold yellow][AVISO][/bold yellow]",
        ValidationStatus.ERROR: "[bold red][ERRO][/bold red]",
    }

    for item in report.items:
        stat_formatted = status_color_map.get(item.status, item.status.value)
        msg_full = item.message
        if item.details:
            msg_full += f"\n[dim]{item.details}[/dim]"
        table.add_row(item.target, item.category, stat_formatted, msg_full)

    c.print(table)

    c.print("\n[bold cyan]Parâmetros do Cluster de Sincronização:[/bold cyan]")
    if report.windows_device_id:
        c.print(f"  • [green]ID Dispositivo Windows:[/green] {report.windows_device_id}")
    if report.android_adb_serial:
        desc = f"{report.android_model or 'Aparelho'} (Serial ADB: {report.android_adb_serial})"
        c.print(f"  • [green]Dispositivo Android Conectado:[/green] {desc}")
    if report.android_device_id:
        c.print(f"  • [green]ID Syncthing verificado (Android):[/green] {report.android_device_id}")

    if report.has_errors:
        c.print("\n[bold red][!] Falhas impeditivas na configuração do Syncthing.[/bold red]")
        c.print("Execute [yellow].\\retrogame syncthing --apply[/yellow] para auto-corrigir.\n")
    elif report.has_warnings:
        c.print("\n[bold yellow][*] O sistema possui avisos ou pendências.[/bold yellow]")
        c.print("Execute [yellow].\\retrogame syncthing --apply[/yellow] para aplicar correções.\n")
    else:
        c.print("\n[bold green][V] Configurações do Syncthing 100% íntegras![/bold green]\n")
