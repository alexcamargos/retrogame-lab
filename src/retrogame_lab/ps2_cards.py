"""Prepara o cartão de PS2 por título no PCSX2 portátil."""

import re
import shutil
import struct
import tempfile
import unicodedata
from pathlib import Path
from typing import BinaryIO

_CACHE_HEADER = (0x45434C47, 34)  # PCSX2 v2.8.2, GameList.cpp.
_CACHE_RECORD = struct.Struct("<BBQQIB")
_CARD_SIZES = {size * page for size in (8, 16, 32, 64) for page in (1048576, 1081344)}
_CARD_ROOT = "../../data/saves/ps2"


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    """Lê um campo completo do cache do PCSX2.

    Args:
        stream: Cache aberto para leitura binária.
        size: Quantidade de bytes do campo.

    Returns:
        Bytes do campo lido.

    Raises:
        ValueError: Se o campo estiver truncado.
    """
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Cache de jogos do PCSX2 truncado. Atualize a lista no emulador.")
    return data


def _game_identity(cache: Path, rom: Path, emulator: Path) -> tuple[str, int, str]:
    """Obtém serial, CRC e título da entrada atual verificada pelo PCSX2.

    Args:
        cache: Cache de jogos gerado pela versão homologada.
        rom: Caminho absoluto da ROM selecionada.
        emulator: Raiz portátil usada para resolver entradas relativas.

    Returns:
        Serial, CRC do executável do jogo e título cadastrado.

    Raises:
        ValueError: Se a entrada estiver ausente, desatualizada ou inválida.
    """
    refresh = "Abra o PCSX2 portátil, atualize a lista de jogos e feche o emulador."
    if not cache.is_file():
        raise ValueError(f"Lista de jogos do PCSX2 indisponível. {refresh}")
    stat = rom.stat()
    expected_path = str(rom).casefold()
    found = None
    with cache.open("rb") as stream:
        if struct.unpack("<II", _read_exact(stream, 8)) != _CACHE_HEADER:
            raise ValueError("Formato da lista de jogos incompatível com o PCSX2 v2.8.2.")
        end = cache.stat().st_size
        while stream.tell() < end:
            fields = []
            for _ in range(5):
                (length,) = struct.unpack("<I", _read_exact(stream, 4))
                if length > 1024 * 1024:
                    raise ValueError(f"Campo inválido no cache de jogos. {refresh}")
                fields.append(_read_exact(stream, length).decode("utf-8"))
            kind, _, size, modified, crc, _ = _CACHE_RECORD.unpack(
                _read_exact(stream, _CACHE_RECORD.size)
            )
            path, serial, title, _, _ = fields
            if str((emulator / path).resolve()).casefold() != expected_path:
                continue
            if kind == 0 and size == stat.st_size and modified == int(stat.st_mtime):
                found = (serial, crc, title)
    if found and re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{2,31}", found[0]) and found[1]:
        return found
    raise ValueError(f"Serial e CRC do PS2 indisponíveis para {rom.name}. {refresh}")


def _section(text: str, name: str) -> tuple[int, int] | None:
    """Localiza o corpo de uma seção INI sem reserializar o arquivo inteiro.

    Args:
        text: Conteúdo do arquivo INI.
        name: Nome exato da seção.

    Returns:
        Início e fim do corpo da seção, quando presente.

    Raises:
        ValueError: Se o nome da seção aparecer mais de uma vez.
    """
    headers = list(re.finditer(r"(?m)^[ \t]*\[([^\]\r\n]+)\][^\r\n]*(?:\r?\n|$)", text))
    matches = [index for index, header in enumerate(headers) if header[1] == name]
    if len(matches) > 1:
        raise ValueError(f"Seção [{name}] duplicada no INI do PCSX2.")
    if not matches:
        return None
    index = matches[0]
    end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
    return headers[index].end(), end


def _value(text: str, section: str, key: str) -> str:
    """Lê a configuração indicada, com o comportamento da última atribuição.

    Args:
        text: Conteúdo do arquivo INI.
        section: Seção que contém a configuração.
        key: Nome da configuração.

    Returns:
        Valor atual ou string vazia.
    """
    match = _section(text, section)
    body = text[slice(*match)] if match else ""
    values = re.findall(rf"(?m)^[ \t]*{re.escape(key)}[ \t]*=([^\r\n]*)", body)
    return values[-1].strip() if values else ""


def _update(text: str, section: str, values: dict[str, str | None]) -> str:
    """Atualiza chaves selecionadas e preserva comentários e configurações alheias.

    Args:
        text: Conteúdo do arquivo INI.
        section: Nome da seção gerenciada.
        values: Valores a atribuir, ou None para remover uma chave.

    Returns:
        Conteúdo do INI atualizado.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    match = _section(text, section)
    pending = dict(values)
    lines = []
    current = text[slice(*match)] if match else ""
    for line in current.splitlines(keepends=True):
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key not in values:
            lines.append(line)
        elif key in pending:
            value = pending.pop(key)
            if value is not None:
                lines.append(f"{key} = {value}{newline}")
    extra = [f"{key} = {value}{newline}" for key, value in pending.items() if value is not None]
    body = "".join(lines)
    if extra and body and not body.endswith("\n"):
        body += newline
    body += "".join(extra)
    if match:
        start, end = match
        if start and text[start - 1] != "\n" and body:
            body = newline + body
        return text[:start] + body + text[end:]
    if not body:
        return text
    prefix = text + (newline if text and not text.endswith("\n") else "")
    return prefix + (newline if prefix else "") + f"[{section}]{newline}" + body


def _read_ini(path: Path) -> str:
    """Lê o INI com as quebras de linha originais, se houver.

    Args:
        path: Caminho do arquivo INI.

    Returns:
        Texto original ou string vazia para um perfil ainda inexistente.
    """
    return path.read_bytes().decode("utf-8-sig") if path.is_file() else ""


def _write_ini(path: Path, text: str) -> None:
    """Substitui um INI atomicamente após gravar seu conteúdo completo.

    Args:
        path: Caminho do INI a salvar.
        text: Novo conteúdo do arquivo.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    encoding = "utf-8"
    if path.is_file():
        with path.open("rb") as existing:
            if existing.read(3) == b"\xef\xbb\xbf":
                encoding = "utf-8-sig"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        pending = Path(output.name)
        try:
            output.write(text.encode(encoding))
            output.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def _select_card(cards: Path, serial: str, title: str, assigned: str, new_card: bool) -> Path:
    """Resolve um cartão individual e protege a etapa de criação inicial.

    Args:
        cards: Diretório canônico de cartões.
        serial: Serial confirmado do título de PS2.
        title: Nome registrado na lista de jogos do PCSX2.
        assigned: Nome já associado ao perfil do título.
        new_card: Autorização explícita para o primeiro cartão do jogo.

    Returns:
        Cartão existente ou caminho reservado para criação nativa.

    Raises:
        ValueError: Se o cartão for compartilhado, ambíguo, inválido ou estiver ausente.
    """
    if assigned:
        if not re.fullmatch(r"[\w.-]+\.ps2", assigned, re.IGNORECASE) or re.fullmatch(
            r"(?:mcd\d+|memcard\d+|shared.*)\.ps2", assigned, re.IGNORECASE
        ):
            raise ValueError(f"Revise o cartão '{assigned}' já atribuído ao título {serial}.")
        card = cards / assigned
    else:
        suffix = f"_{serial.lower()}.ps2"
        matches = sorted(path for path in cards.glob("*.ps2") if path.name.lower().endswith(suffix))
        if len(matches) > 1:
            raise ValueError(f"Mais de um cartão encontrado para {serial}. Revise antes de lançar.")
        ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
        slug = re.sub(r"[^a-z0-9]+", "_", ascii_title.lower()).strip("_")[:90] or "ps2"
        card = matches[0] if matches else cards / f"{slug}{suffix}"

    if card.is_symlink():
        raise ValueError(f"O cartão PS2 é um link. Revise o caminho: {card.name}")
    if card.exists():
        if (
            not card.is_file()
            or not card.resolve().is_relative_to(cards.resolve())
            or card.stat().st_size not in _CARD_SIZES
        ):
            raise ValueError(f"Cartão PS2 inválido ou fora da pasta esperada: {card.name}")
    elif assigned or not new_card:
        raise ValueError(
            f"Cartão ausente: {card.name}. Recupere o save antes de lançar. "
            "Para um título sem cartão atribuído, use -NewPs2Card."
        )
    return card


def prepare_ps2_card(
    root: Path, rom: Path | None = None, *, apply: bool = False, new_card: bool = False
) -> list[str]:
    """Planeja ou aplica a migração e o vínculo de cartão individual.

    Args:
        root: Raiz do RetroGame Lab.
        rom: ROM a provisionar, ou None para revisar apenas o template instalado.
        apply: Se a alteração dos arquivos INI foi autorizada.
        new_card: Se o PCSX2 pode criar o primeiro cartão desse título.

    Returns:
        Diagnósticos do plano e das alterações feitas.

    Raises:
        ValueError: Se o PCSX2 ou os dados do cartão precisarem de revisão.
    """
    emulator = root / "bin" / "pcsx2"
    config = emulator / "inis" / "PCSX2.ini"
    portable = emulator / "portable.txt"
    if not config.is_file() or not portable.is_file() or portable.read_bytes().strip():
        raise ValueError("Prepare o PCSX2 portátil do projeto com retrogame bootstrap.")
    original = _read_ini(config)
    cards = (root / "data" / "saves" / "ps2").resolve()
    card_setting = _value(original, "Folders", "MemoryCards")
    if card_setting and (emulator / card_setting).resolve() != cards:
        raise ValueError("O PCSX2 usa outro diretório de cartões. Faça backup e revise o caminho.")
    if not card_setting and any((emulator / "memcards").glob("*.ps2")):
        raise ValueError("Há cartões na pasta padrão do PCSX2. Faça backup e revise os vínculos.")
    updated = _update(original, "Folders", {"MemoryCards": _CARD_ROOT})
    options: dict[str, str | None] = {"Slot1_Type": None, "Slot2_Type": None}
    for slot in (1, 2):
        if not _value(original, "MemoryCards", f"Slot{slot}_Filename"):
            options[f"Slot{slot}_Enable"] = "false"
            options[f"Slot{slot}_Filename"] = ""
    updated = _update(updated, "MemoryCards", options)
    if not any(_value(updated, "GameList", key) for key in ("Paths", "RecursivePaths")):
        updated = _update(updated, "GameList", {"RecursivePaths": "../../data/roms/ps2"})
    edits = {config: (original, updated)}
    messages = [f"Cartões PS2 em {cards}"]

    if rom:
        game_settings = emulator / (_value(original, "Folders", "GameSettings") or "gamesettings")
        cache = emulator / (_value(original, "Folders", "Cache") or "cache") / "gamelist.cache"
        serial, crc, title = _game_identity(cache, rom.resolve(strict=True), emulator)
        profile = game_settings / f"{serial}_{crc:08X}.ini"
        legacy = game_settings / f"{crc:08X}.ini"
        if not profile.exists() and legacy.is_file():
            profile = legacy
        current = _read_ini(profile)
        assigned = _value(current, "MemoryCards", "Slot1_Filename")
        card = _select_card(cards, serial, title or rom.stem, assigned, new_card)
        for other in game_settings.glob("*.ini"):
            if other == profile or other.stem.rsplit("_", 1)[0].casefold() == serial.casefold():
                continue
            if any(
                _value(_read_ini(other), "MemoryCards", f"Slot{slot}_Filename").casefold()
                == card.name.casefold()
                for slot in (1, 2)
            ):
                raise ValueError(
                    f"O cartão {card.name} já está associado a outro jogo em {other.name}."
                )
        values = {"Slot1_Enable": "true", "Slot1_Filename": card.name, "Slot1_Type": None}
        if not _value(current, "MemoryCards", "Slot2_Filename"):
            values["Slot2_Enable"] = "false"
        edits[profile] = (current, _update(current, "MemoryCards", values))
        messages.append(f"{serial} {crc:08X} → {card.name}")

    changed = {path: new for path, (old, new) in edits.items() if new != old}
    messages.extend(f"{'Atualizado' if apply else 'Atualizaria'} {path}" for path in changed)
    if apply:
        cards.mkdir(parents=True, exist_ok=True)
        if any(path.is_file() for path in changed):
            scratch = root / "scratch"
            scratch.mkdir(exist_ok=True)
            backup = Path(tempfile.mkdtemp(prefix="ps2-ini-backup-", dir=scratch))
            for path in changed:
                if path.is_file():
                    shutil.copy2(path, backup / path.name)
            messages.append(f"Backup dos INIs em {backup}")
        for path, content in changed.items():
            _write_ini(path, content)
    return messages
