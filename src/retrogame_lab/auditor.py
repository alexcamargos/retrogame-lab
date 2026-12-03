"""Módulo de auditoria de integridade para BIOS, ROMs e Saves.

Executa validação estática de formatos, cálculo de somas de verificação
SHA-256 e detecção de violações das regras de salvamento multiplataforma.
"""

import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from retrogame_lab.config import (
    INVALID_FILENAME_CHARS_PATTERN,
    SUPPORTED_PLATFORMS,
    get_bios_dir,
    get_roms_dir,
    get_saves_dir,
)


class Severity(str, Enum):
    """Níveis de severidade para problemas identificados na auditoria."""

    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


@dataclass
class AuditIssue:
    """Representação de um problema ou aviso identificado durante a auditoria.

    Attributes:
        category: Categoria da auditoria (ex.: 'BIOS', 'ROMs', 'Saves').
        severity: Gravidade do apontamento (INFO, WARNING, ERROR).
        message: Descrição explicativa do problema e recomendação de mitigação.
        file_path: Caminho opcional do arquivo envolvido.
    """

    category: str
    severity: Severity
    message: str
    file_path: Path | None = None


@dataclass
class AuditSummary:
    """Resumo estatístico e coleção de problemas de uma categoria auditada.

    Attributes:
        category: Nome da categoria examinada.
        total_scanned: Quantidade total de arquivos ou diretórios inspecionados.
        issues: Lista de problemas detectados.
    """

    category: str
    total_scanned: int = 0
    issues: list[AuditIssue] = field(default_factory=list)

    @property
    def is_healthy(self) -> bool:
        """Indica se a categoria auditada está livre de erros impeditivos.

        Returns:
            True se a categoria não possuir erros com severidade ERROR.
        """
        return not any(issue.severity == Severity.ERROR for issue in self.issues)


@dataclass
class AuditReport:
    """Relatório consolidado de auditoria de todo o pipeline.

    Attributes:
        bios: Resumo da auditoria de BIOS/firmwares.
        roms: Resumo da auditoria da biblioteca de ROMs.
        saves: Resumo da auditoria de regras de salvamento.
    """

    bios: AuditSummary
    roms: AuditSummary
    saves: AuditSummary

    @property
    def total_issues(self) -> int:
        """Retorna o total consolidado de problemas detectados.

        Returns:
            Soma inteira da quantidade de apontamentos em bios, roms e saves.
        """
        return len(self.bios.issues) + len(self.roms.issues) + len(self.saves.issues)

    @property
    def has_errors(self) -> bool:
        """Indica se existe ao menos um erro crítico em qualquer categoria.

        Returns:
            True se houver ao menos um problema com severidade ERROR.
        """
        all_issues = self.bios.issues + self.roms.issues + self.saves.issues
        return any(issue.severity == Severity.ERROR for issue in all_issues)

    @property
    def has_warnings(self) -> bool:
        """Indica se existe algum aviso operacional.

        Returns:
            True se algum apontamento tiver severidade WARNING.
        """
        return any(
            issue.severity == Severity.WARNING
            for summary in (self.bios, self.roms, self.saves)
            for issue in summary.issues
        )


_SYNC_CONFLICT = re.compile(r"\.sync-conflict(?=[.-]|$)", re.IGNORECASE)
_ROM_EXTENSIONS = {
    extension
    for platform in SUPPORTED_PLATFORMS.values()
    for extension in platform.accepted_extensions
} | {".bin", ".cdi", ".cue", ".gcm", ".gdi", ".img", ".wbfs"}
_CHD_RECEIPT_SUFFIX = ".retrogame.json"


def _skip_control_or_conflict(summary: AuditSummary, file_path: Path, root: Path) -> bool:
    """Ignora metadados e registra cópias de conflito na árvore ativa.

    Args:
        summary: Resumo da categoria auditada.
        file_path: Arquivo a examinar.
        root: Diretório raiz da categoria.

    Returns:
        True se o arquivo não precisar das demais verificações.
    """
    if any(part.startswith(".") for part in file_path.relative_to(root).parts[:-1]):
        return True
    if _SYNC_CONFLICT.search(file_path.name):
        summary.issues.append(
            AuditIssue(
                category=summary.category,
                severity=Severity.ERROR,
                message=(
                    f"Cópia de conflito do Syncthing: '{file_path.name}'. "
                    "Compare as versões antes de reconciliar o arquivo."
                ),
                file_path=file_path,
            )
        )
        return True
    return file_path.name.startswith(".")


def _audit_file_size(summary: AuditSummary, file_path: Path) -> bool:
    """Registra arquivos vazios ou falhas ao consultar o tamanho.

    Args:
        summary: Resumo da categoria auditada.
        file_path: Arquivo cujo tamanho será verificado.

    Returns:
        True se o tamanho puder ser lido e for maior que zero.
    """
    try:
        if file_path.stat().st_size > 0:
            return True
    except OSError as error:
        message = f"Não foi possível inspecionar '{file_path.name}': {error}"
    else:
        message = f"Arquivo vazio (0 bytes): '{file_path.name}'."

    summary.issues.append(AuditIssue(summary.category, Severity.ERROR, message, file_path))
    return False


def _audit_uppercase_name(summary: AuditSummary, file_path: Path) -> None:
    """Registra nomes de ROM ou BIOS que contêm letras maiúsculas.

    Args:
        summary: Resumo da categoria auditada.
        file_path: Arquivo cujo nome será verificado.
    """
    if file_path.name != file_path.name.lower():
        summary.issues.append(
            AuditIssue(
                category=summary.category,
                severity=Severity.ERROR,
                message=(
                    f"Nome contém maiúsculas: '{file_path.name}'. "
                    "Use minúsculas no nome e na extensão."
                ),
                file_path=file_path,
            )
        )


# Banco de dados referencial de somas SHA-256 de firmwares canônicos
KNOWN_BIOS_HASHES: dict[str, str] = {
    # Sony PlayStation 1 (NTSC-U / PAL v4.1 / v4.5)
    "scph1001.bin": "42e4124be7623e2e28b1db0d8d426539646faee49d74b71166d8ba5bd7c472ed",
    "scph5501.bin": "8dd7d5296a650fac7319bce665a6a53c8b45ff033a20d4f13fb1457a3e74be88",
    "scph7001.bin": "1e260a1f764f66a3079109279a615e0203216c69f2e322b7dcf57960309995be",
    "scph7502.bin": "5e84a94818cf5282f4217591fefd88be36b9b174b3cc7cb0bcd75199beb450f1",
    # Sony PlayStation 2 (NTSC-U SCPH-39001 v1.60)
    "scph39001.bin": "8b9ff6923b3793e79e6e89f81f185c7cc68e1abfef1972b95b8bc6b5539fa73f",
    # Sega Dreamcast
    "boot.bin": "4064d4b1f630de88426027a0505c26b86e08287c71dcc390ea12b6b55be7ddf0",
    "dc_boot.bin": "4064d4b1f630de88426027a0505c26b86e08287c71dcc390ea12b6b55be7ddf0",
}


def compute_sha256(file_path: Path, chunk_size: int = 65536) -> str:
    """Calcula a soma de verificação SHA-256 de um arquivo de forma eficiente.

    Args:
        file_path: Caminho absoluto ou relativo para o arquivo no sistema de arquivos.
        chunk_size: Tamanho do bloco de leitura em bytes (padrão: 64KB).

    Returns:
        String hexadecimal contendo o hash SHA-256 em minúsculas.

    Raises:
        FileNotFoundError: Se o arquivo especificado não existir.
        IsADirectoryError: Se o caminho apontar para um diretório.
    """
    if not file_path.exists():
        raise FileNotFoundError(f"Arquivo não localizado para cálculo de hash: {file_path}")
    if file_path.is_dir():
        raise IsADirectoryError(f"Caminho é um diretório, não um arquivo: {file_path}")

    hasher = hashlib.sha256()
    with file_path.open("rb") as stream:
        while chunk := stream.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def audit_bios(bios_dir: Path) -> AuditSummary:
    """Audita a integridade de firmwares e BIOS centralizados no diretório 'data/bios/'.

    Args:
        bios_dir: Caminho para o diretório de BIOS.

    Returns:
        AuditSummary com a quantidade de firmwares inspecionados e problemas encontrados.
    """
    summary = AuditSummary(category="BIOS")
    if not bios_dir.exists():
        summary.issues.append(
            AuditIssue(
                category="BIOS",
                severity=Severity.WARNING,
                message=(
                    f"Diretório de BIOS '{bios_dir}' não foi encontrado. "
                    "Execute scripts/bootstrap.ps1."
                ),
                file_path=bios_dir,
            )
        )
        return summary

    files = [f for f in bios_dir.rglob("*") if f.is_file()]
    summary.total_scanned = len(files)

    if not files:
        summary.issues.append(
            AuditIssue(
                category="BIOS",
                severity=Severity.INFO,
                message=(
                    "Nenhuma BIOS instalada em 'data/bios/'. "
                    "Plataformas como PS1 e PS2 exigem firmware para iniciar."
                ),
                file_path=bios_dir,
            )
        )
        return summary

    for bios_file in files:
        if _skip_control_or_conflict(summary, bios_file, bios_dir):
            continue
        _audit_uppercase_name(summary, bios_file)
        if not _audit_file_size(summary, bios_file):
            continue
        expected_hash = KNOWN_BIOS_HASHES.get(bios_file.name.lower())
        if expected_hash is None:
            continue
        try:
            actual_hash = compute_sha256(bios_file)
        except OSError as error:
            message = f"Não foi possível verificar o hash de '{bios_file.name}': {error}"
        else:
            if actual_hash == expected_hash:
                continue
            message = (
                f"Hash incorreto para '{bios_file.name}'. "
                f"Esperado: {expected_hash[:8]}..., Obtido: "
                f"{actual_hash[:8]}... Possível dump corrompido ou modificado."
            )
        summary.issues.append(AuditIssue("BIOS", Severity.ERROR, message, bios_file))

    return summary


def audit_roms(roms_dir: Path) -> AuditSummary:
    """Audita os formatos e estruturas da biblioteca de jogos em 'data/roms/'.

    Verifica se mídias baseadas em CD foram compactadas para .chd, se imagens de
    GameCube/Wii estão em formato .rvz e sinaliza arquivos inadequados.

    Args:
        roms_dir: Caminho para o diretório de ROMs.

    Returns:
        AuditSummary com total de títulos escaneados e irregularidades reportadas.
    """
    summary = AuditSummary(category="ROMs")
    if not roms_dir.exists():
        summary.issues.append(
            AuditIssue(
                category="ROMs",
                severity=Severity.WARNING,
                message=f"Diretório de ROMs '{roms_dir}' não foi encontrado.",
                file_path=roms_dir,
            )
        )
        return summary

    files = [f for f in roms_dir.rglob("*") if f.is_file()]
    summary.total_scanned = len(files)

    for rom_file in files:
        if _skip_control_or_conflict(summary, rom_file, roms_dir):
            continue

        ext = rom_file.suffix.lower()
        if rom_file.name.lower().endswith(".chd" + _CHD_RECEIPT_SUFFIX):
            companion = rom_file.with_name(rom_file.name[: -len(_CHD_RECEIPT_SUFFIX)])
            if companion.is_file():
                continue

        if ext in _ROM_EXTENSIONS:
            _audit_uppercase_name(summary, rom_file)
        if not _audit_file_size(summary, rom_file):
            continue

        # Detecção de arquivos soltos diretamente na raiz de data/roms/
        rel_parts = rom_file.relative_to(roms_dir).parts
        if len(rel_parts) <= 1:
            summary.issues.append(
                AuditIssue(
                    category="ROMs",
                    severity=Severity.WARNING,
                    message=(
                        f"Arquivo solto na raiz de roms/: '{rom_file.name}'. "
                        "Mova para a subpasta da plataforma correspondente (ex: data/roms/snes/)."
                    ),
                    file_path=rom_file,
                )
            )
            continue

        platform_code = rel_parts[0].lower()
        platform = SUPPORTED_PLATFORMS.get(platform_code)
        if not platform:
            summary.issues.append(
                AuditIssue(
                    category="ROMs",
                    severity=Severity.WARNING,
                    message=(
                        f"Subpasta de plataforma desconhecida '{rel_parts[0]}' "
                        f"para '{rom_file.name}'. Utilize um código homologado em data/roms/."
                    ),
                    file_path=rom_file,
                )
            )
            continue

        before_format_checks = len(summary.issues)
        # Regra 1: GameCube / Wii PROÍBE CHD e exige RVZ
        if platform_code in ("gc", "wii"):
            if ext == ".chd":
                summary.issues.append(
                    AuditIssue(
                        category="ROMs",
                        severity=Severity.ERROR,
                        message=(
                            f"Mídia de {platform.name} convertida incorretamente para .chd: "
                            f"'{rom_file.name}'. O formato obrigatório para Dolphin é .rvz."
                        ),
                        file_path=rom_file,
                    )
                )
            elif ext in (".iso", ".gcm", ".wbfs"):
                summary.issues.append(
                    AuditIssue(
                        category="ROMs",
                        severity=Severity.WARNING,
                        message=(
                            f"Imagem de {platform.name} não otimizada: '{rom_file.name}'. "
                            "Converta para .rvz nativo do Dolphin para economizar espaço."
                        ),
                        file_path=rom_file,
                    )
                )

        # Regra 2: PS1 e Dreamcast exigem CHD em vez de CUE/BIN/GDI/CDI desmembrado
        if platform_code in ("ps1", "dc") and ext in (".cue", ".bin", ".iso", ".gdi", ".cdi"):
            summary.issues.append(
                AuditIssue(
                    category="ROMs",
                    severity=Severity.WARNING,
                    message=(
                        f"Mídia de disco não compactada em {platform.name}: '{rom_file.name}'. "
                        "Execute scripts/convert_chd.ps1 para gerar uma imagem unificada .chd."
                    ),
                    file_path=rom_file,
                )
            )

        # Regra 3: PS2 pode ser compactado para CHD (createdvd)
        if platform_code == "ps2" and ext == ".iso":
            summary.issues.append(
                AuditIssue(
                    category="ROMs",
                    severity=Severity.INFO,
                    message=(
                        f"Imagem ISO de PS2 elegível para compressão: '{rom_file.name}'. "
                        "Recomenda-se conversão via scripts/convert_chd.ps1 para formato .chd."
                    ),
                    file_path=rom_file,
                )
            )

        # Regra 4: Nomenclatura sem espaços e sem caracteres especiais ('"` etc.)
        has_format_issue = len(summary.issues) != before_format_checks
        invalid_name = re.search(INVALID_FILENAME_CHARS_PATTERN, rom_file.name)
        if invalid_name:
            summary.issues.append(
                AuditIssue(
                    category="ROMs",
                    severity=Severity.WARNING,
                    message=(
                        f"Nomenclatura fora do padrão (espaços/especiais): '{rom_file.name}'. "
                        "Revise o nome antes de sincronizar."
                    ),
                    file_path=rom_file,
                )
            )

        # Uma infração de nome não deve ocultar uma extensão proibida ou não suportada.
        if not has_format_issue and ext not in platform.accepted_extensions:
            if ext in platform.prohibited_extensions:
                summary.issues.append(
                    AuditIssue(
                        category="ROMs",
                        severity=Severity.ERROR,
                        message=(
                            f"Extensão proibida '{ext}' para '{platform.name}': '{rom_file.name}'. "
                            f"Formato canônico homologado: {platform.canonical_format}."
                        ),
                        file_path=rom_file,
                    )
                )
            else:
                accepted_str = ", ".join(platform.accepted_extensions)
                summary.issues.append(
                    AuditIssue(
                        category="ROMs",
                        severity=Severity.WARNING,
                        message=(
                            f"Extensão não suportada '{ext}' para "
                            f"'{platform.name}': '{rom_file.name}'. "
                            f"Extensões homologadas: {accepted_str}."
                        ),
                        file_path=rom_file,
                    )
                )

    return summary


def audit_saves(saves_dir: Path) -> AuditSummary:
    """Audita a higiene da pasta de salvamento 'data/saves/' e previne conflitos.

    Detecta savestates proibidos na sincronização, travas de arquivo temporárias
    e memory cards globais compartilhados proibidos.

    Args:
        saves_dir: Caminho para o diretório de saves.

    Returns:
        AuditSummary com a contagem de saves examinados e potenciais riscos reportados.
    """
    summary = AuditSummary(category="Saves")
    if not saves_dir.exists():
        summary.issues.append(
            AuditIssue(
                category="Saves",
                severity=Severity.WARNING,
                message=f"Diretório de saves '{saves_dir}' não foi encontrado.",
                file_path=saves_dir,
            )
        )
        return summary

    # Escanear todos os arquivos recursivamente
    all_files = [f for f in saves_dir.rglob("*") if f.is_file()]
    summary.total_scanned = len(all_files)

    lock_pattern = re.compile(r"(?:\.tmp|\.lock)(?:[^/\\]*)$|(?:\.lck|\.wal|\.shm)$")
    prohibited_card_patterns = [
        re.compile(r"^mcd\d+\.ps2$"),
        re.compile(r"^shared_card_\d+\.mcd$"),
        re.compile(r"^memcard\d+\.mcd$"),
    ]

    for save_file in all_files:
        if _skip_control_or_conflict(summary, save_file, saves_dir):
            continue

        name_lower = save_file.name.lower()
        rel_parts_lower = [part.lower() for part in save_file.relative_to(saves_dir).parts]

        # 1. Detecção de Savestates proibidos na sincronização via regex precisa
        is_state = bool(
            re.search(r"\.state.*$", name_lower)
            or re.search(r"\.s\d{2}$", name_lower)
            or re.search(r"\.(?:ppst|p2s).*$", name_lower)
            or name_lower.endswith(".nvram.bak")
            or "ppsspp_state" in rel_parts_lower[:-1]
        )
        if is_state:
            summary.issues.append(
                AuditIssue(
                    category="Saves",
                    severity=Severity.ERROR,
                    message=(
                        f"Savestate detectado indevidamente na pasta de saves: '{save_file.name}'. "
                        "Savestates dependem de arquitetura (x86 vs ARM) e corrompem a sincronia."
                    ),
                    file_path=save_file,
                )
            )

        # 2. Detecção de arquivos de trava e temporários
        if lock_pattern.search(name_lower):
            summary.issues.append(
                AuditIssue(
                    category="Saves",
                    severity=Severity.WARNING,
                    message=(
                        f"Arquivo temporário ou trava ativa detectada: '{save_file.name}'. "
                        "Feche os emuladores antes de realizar a sincronização via Syncthing."
                    ),
                    file_path=save_file,
                )
            )

        # 3. Detecção de Memory Cards compartilhados globais em PS1/PS2
        is_shared_card = name_lower in (
            "shared_card_1.mcd",
            "mcd001.ps2",
            "mcd002.ps2",
            "memcard1.mcd",
        ) or any(pat.match(name_lower) for pat in prohibited_card_patterns)
        if is_shared_card:
            summary.issues.append(
                AuditIssue(
                    category="Saves",
                    severity=Severity.ERROR,
                    message=(
                        f"Memory Card global compartilhado detectado: '{save_file.name}'. "
                        "Configure o modo 'Title-specific Card' (cartão individual por jogo)."
                    ),
                    file_path=save_file,
                )
            )

        # 4. Nomenclatura sem espaços e sem caracteres especiais ('"` etc.)
        if re.search(INVALID_FILENAME_CHARS_PATTERN, save_file.name):
            summary.issues.append(
                AuditIssue(
                    category="Saves",
                    severity=Severity.WARNING,
                    message=(
                        f"Nome de save fora do padrão (espaços/especiais): '{save_file.name}'. "
                        "Renomeie o save manualmente junto à ROM correspondente após fazer backup "
                        "(o comando sanitize preserva saves nativos)."
                    ),
                    file_path=save_file,
                )
            )

    return summary


def run_full_audit(repo_root: Path | None = None) -> AuditReport:
    """Executa a auditoria completa de BIOS, ROMs e Saves no repositório.

    Args:
        repo_root: Caminho raiz do projeto. Se None, é detectado automaticamente.

    Returns:
        AuditReport consolidado contendo os sumários de cada subsistema.

    Raises:
        FileNotFoundError: Se a raiz do repositório não for encontrada.
    """
    bios_path = get_bios_dir(repo_root)
    roms_path = get_roms_dir(repo_root)
    saves_path = get_saves_dir(repo_root)

    return AuditReport(
        bios=audit_bios(bios_path),
        roms=audit_roms(roms_path),
        saves=audit_saves(saves_path),
    )
