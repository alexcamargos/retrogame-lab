"""Valida, higieniza e publica ROMs na biblioteca canônica."""

import errno
import logging
import os
import shutil
import stat
from pathlib import Path
from tempfile import TemporaryDirectory

from retrogame_lab.config import (
    SUPPORTED_PLATFORMS,
    PlatformInfo,
    get_roms_dir,
)
from retrogame_lab.sanitizer import sanitize_filename

logger = logging.getLogger(__name__)

_LINK_UNAVAILABLE = {
    errno.EACCES,
    errno.EINVAL,
    errno.EMLINK,
    errno.ENOSYS,
    errno.ENOTSUP,
    errno.EPERM,
    errno.EXDEV,
}


def import_rom(
    source_path: Path,
    platform_code: str,
    move: bool = False,
    repo_root: Path | None = None,
) -> Path:
    """Importa uma ROM para a biblioteca e higieniza seu nome.

    Args:
        source_path: Arquivo de origem a ser importado.
        platform_code: Código da plataforma de destino.
        move: Remove a origem depois de publicar a ROM.
        repo_root: Raiz opcional do repositório.

    Returns:
        Caminho da ROM publicada.

    Raises:
        FileNotFoundError: Se a origem não existir.
        IsADirectoryError: Se a origem for um diretório.
        ValueError: Se a plataforma, a extensão ou a origem for inválida.
        FileExistsError: Se o destino estiver ocupado por outro arquivo.
        OSError: Se o sistema de arquivos impedir a importação.
    """
    if not source_path.exists():
        raise FileNotFoundError(f"Arquivo de origem não encontrado: {source_path}")
    if source_path.is_dir():
        raise IsADirectoryError(f"O caminho de origem é um diretório: {source_path}")
    if not source_path.is_file():
        raise ValueError(f"A origem deve ser um arquivo: {source_path}")

    platform = _resolve_platform(platform_code)
    ext = source_path.suffix.lower()
    if ext in platform.prohibited_extensions:
        raise ValueError(
            f"Extensão '{ext}' é proibida para a plataforma "
            f"'{platform.name}'. "
            f"Formato canônico homologado: {platform.canonical_format}."
        )
    if ext not in platform.accepted_extensions:
        accepted = ", ".join(platform.accepted_extensions)
        raise ValueError(
            f"Extensão '{ext}' não suportada para '{platform.name}'. Extensões aceitas: {accepted}."
        )

    target = get_roms_dir(repo_root) / platform.code
    return _import_files([source_path], target, move)[0]


def import_roms_batch(
    source_dir: Path,
    platform_code: str,
    move: bool = False,
    repo_root: Path | None = None,
) -> list[Path]:
    """Importa os arquivos compatíveis após verificar todos os destinos.

    Args:
        source_dir: Diretório com os arquivos a importar.
        platform_code: Código da plataforma de destino.
        move: Remove as origens após publicar o lote.
        repo_root: Raiz opcional do repositório.

    Returns:
        Caminhos publicados na ordem dos nomes de origem.

    Raises:
        FileNotFoundError: Se o diretório de origem não existir.
        NotADirectoryError: Se a origem não for um diretório.
        ValueError: Se a plataforma for inválida.
        FileExistsError: Se dois arquivos disputarem o mesmo destino.
        OSError: Se o sistema de arquivos impedir a importação.
    """
    if not source_dir.exists():
        raise FileNotFoundError(f"Diretório de origem não encontrado: {source_dir}")
    if not source_dir.is_dir():
        raise NotADirectoryError(f"O caminho de origem não é um diretório: {source_dir}")

    platform = _resolve_platform(platform_code)
    sources = [
        path
        for path in sorted(source_dir.iterdir())
        if path.is_file()
        and path.suffix.lower() in platform.accepted_extensions
        and path.suffix.lower() not in platform.prohibited_extensions
    ]
    if not sources:
        return []
    return _import_files(sources, get_roms_dir(repo_root) / platform.code, move)


def _resolve_platform(code: str) -> PlatformInfo:
    """Resolve a plataforma identificada pelo usuário.

    Args:
        code: Código da plataforma informado.

    Returns:
        Regras de importação da plataforma.

    Raises:
        ValueError: Se o código não corresponder a uma plataforma conhecida.
    """
    platform = SUPPORTED_PLATFORMS.get(code.lower().strip())
    if platform is None:
        valid_keys = ", ".join(SUPPORTED_PLATFORMS)
        raise ValueError(f"Plataforma '{code}' não suportada. Opções válidas: {valid_keys}.")
    return platform


def _import_files(sources: list[Path], target: Path, move: bool) -> list[Path]:
    """Planeja e publica o lote antes de remover as origens.

    Args:
        sources: Arquivos compatíveis na ordem de importação.
        target: Diretório de destino.
        move: Remove as origens após a publicação do lote.

    Returns:
        Caminhos canônicos dos arquivos importados.

    Raises:
        FileExistsError: Se um destino estiver ocupado ou se repetir.
        OSError: Se a preparação, publicação ou limpeza falhar.
    """
    destinations: dict[str, tuple[Path, Path]] = {}
    transfers: list[tuple[Path, Path]] = []
    case_renames: list[tuple[Path, Path]] = []
    for source in sources:
        destination = target / sanitize_filename(source.name)
        key = destination.name.casefold()
        if key in destinations:
            other, _ = destinations[key]
            raise FileExistsError(f"Colisão após higienizar '{other}' e '{source}': {destination}")
        destinations[key] = (source, destination)

        if destination.is_symlink():
            raise FileExistsError(f"O destino já existe: {destination}")
        if not destination.exists():
            transfers.append((source, destination))
        elif destination.resolve() != source.resolve():
            raise FileExistsError(f"O destino já existe: {destination}")
        elif source.name != destination.name:
            case_renames.append((source, destination))

    origins = {source: source.lstat() for source, _ in transfers} if move else {}
    target.mkdir(parents=True, exist_ok=True)
    if transfers or case_renames:
        with TemporaryDirectory(prefix=".import-", dir=target) as staging:
            _publish_imports(transfers, case_renames, Path(staging), move)

    if move:
        for source, _ in transfers:
            try:
                original = origins[source]
                current = source.lstat()
                if (
                    not os.path.samestat(original, current)
                    or original.st_size != current.st_size
                    or original.st_mtime_ns != current.st_mtime_ns
                ):
                    raise OSError("A origem mudou durante a ingestão.")
                if os.name == "nt" and not current.st_mode & stat.S_IWRITE:
                    source.chmod(stat.S_IWRITE)
                source.unlink()
            except OSError as error:
                raise OSError(
                    f"O lote foi publicado, mas não foi possível remover "
                    f"a origem '{source}': {error}"
                ) from error

    return [destination for _, destination in destinations.values()]


def _publish_imports(
    transfers: list[tuple[Path, Path]],
    case_renames: list[tuple[Path, Path]],
    staging: Path,
    move: bool,
) -> None:
    """Prepara todos os arquivos e desfaz a publicação se houver falha.

    Args:
        transfers: Arquivos que precisam ser publicados.
        case_renames: Arquivos no destino que só diferem na capitalização.
        staging: Diretório privado no mesmo sistema de arquivos do destino.
        move: Permite preparar a movimentação com links físicos.

    Raises:
        OSError: Se o sistema de arquivos impedir a preparação ou publicação.
    """
    prepared: list[tuple[Path, Path, os.stat_result]] = []
    for index, (source, destination) in enumerate(transfers):
        temporary = staging / f"{index}.partial"
        _stage_file(source, temporary, move)
        prepared.append((temporary, destination, temporary.stat()))

    published: list[tuple[Path, os.stat_result]] = []
    renamed: list[tuple[Path, Path]] = []
    try:
        for temporary, destination, identity in prepared:
            if os.name == "nt":
                temporary.rename(destination)
            else:
                destination.hardlink_to(temporary)
            published.append((destination, identity))

        for source, destination in case_renames:
            try:
                source.rename(destination)
            except OSError:
                temp_path = staging / f"case_{len(renamed)}.tmp"
                source.rename(temp_path)
                try:
                    temp_path.rename(destination)
                except OSError:
                    temp_path.rename(source)
                    raise
            renamed.append((source, destination))
    except OSError:
        for source, destination in reversed(renamed):
            try:
                destination.rename(source)
            except OSError:
                logger.exception("Falha ao restaurar o nome de %s", source)
        for destination, identity in reversed(published):
            try:
                if os.path.samestat(destination.lstat(), identity):
                    if os.name == "nt" and not identity.st_mode & stat.S_IWRITE:
                        destination.chmod(stat.S_IWRITE)
                    destination.unlink()
            except OSError:
                logger.exception("Falha ao desfazer a publicação de %s", destination)
        raise


def _stage_file(source: Path, staged: Path, move: bool) -> None:
    """Prepara uma ROM no volume do destino sem remover a origem.

    Args:
        source: Arquivo a preparar.
        staged: Caminho temporário para a publicação.
        move: Permite usar link físico quando os volumes são compatíveis.

    Raises:
        OSError: Se o arquivo não puder ser preparado.
    """
    if (
        move
        and not source.is_symlink()
        and (os.name != "nt" or source.stat().st_mode & stat.S_IWRITE)
    ):
        try:
            staged.hardlink_to(source)
        except OSError as error:
            if error.errno not in _LINK_UNAVAILABLE:
                raise
            logger.debug("Preparando %s por cópia: %s", source, error)
        else:
            return
    shutil.copy2(source, staged)
