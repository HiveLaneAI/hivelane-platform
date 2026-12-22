"""Validate a private Skill upload in memory and preserve the files for Fleet."""

import re
import stat
import unicodedata
import zlib
from base64 import b64encode
from copy import copy
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from hivelane.errors import DomainError

MAX_BYTES = 256 * 1024
MAX_ENTRIES = 64
MAX_FILES = 32
SECRET = re.compile(
    r"(?i)-----BEGIN [\w ]*PRIVATE KEY-----|"
    r"(?:api[_-]?key|password|access_token|secret)\s*[:=]\s*\S+|\b(?:sk-|ghp_)[\w-]{16,}"
)
SIZE_ERROR = "The upload and expanded files must each fit in 256 KiB."
ROOT_ERROR = "Include one SKILL.md at the ZIP root or inside a single top-level folder."


def _text(raw: bytes) -> str:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DomainError(422, "Save all Skill documents as UTF-8 text.") from None
    if (
        not text.strip()
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text)
        or SECRET.search(text)
    ):
        raise DomainError(422, "Use nonempty plain text documents without credentials.")
    return text.strip()


def _path(entry: ZipInfo) -> str:
    name = entry.orig_filename.removesuffix("/")
    mode = stat.S_IFMT(entry.external_attr >> 16)
    if (
        entry.orig_filename != entry.filename
        or len(name) > 256
        or not name.isprintable()
        or "\\" in name
        or ":" in name
        or any(
            not part or part.endswith((".", " ")) or len(part.encode()) > 255
            for part in name.split("/")
        )
        or mode not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
        or (entry.is_dir() and entry.file_size)
        or SECRET.search(name)
    ):
        raise DomainError(422, "Use regular files with simple relative paths in the ZIP.")
    if entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
        raise DomainError(422, "Use a ZIP without a password, with stored or deflated files.")
    return name


def _members(package: ZipFile) -> dict[str, bytes]:
    entries = package.infolist()
    if len(entries) > MAX_ENTRIES:
        raise DomainError(413, "Use up to 64 ZIP entries including folders and metadata.")
    if sum(entry.file_size for entry in entries) > MAX_BYTES:
        raise DomainError(413, SIZE_ERROR)
    seen = set()
    files = set()
    members = {}
    for entry in entries:
        name = _path(entry)
        key = unicodedata.normalize("NFC", name).casefold()
        if key in seen:
            raise DomainError(422, "Remove duplicate paths from the ZIP.")
        seen.add(key)
        if not entry.is_dir():
            files.add(key)
        # ZipExtFile normally truncates at the declared size before checking the CRC.
        # Allow one extra byte to detect underreported sizes without unbounded inflation.
        probe = copy(entry)
        probe.file_size += 1
        with package.open(probe) as source:
            raw = source.read(probe.file_size)
        if len(raw) != entry.file_size:
            raise BadZipFile("Invalid member length")
        leaf = name.rsplit("/", 1)[-1]
        if (
            entry.is_dir()
            or leaf == ".DS_Store"
            or (name.startswith("__MACOSX/") and leaf.startswith("._"))
        ):
            continue
        if len(members) >= MAX_FILES:
            raise DomainError(413, "Use up to 32 files including SKILL.md.")
        members[name] = raw
    if any(path.startswith(file + "/") for path in seen for file in files):
        raise DomainError(422, "A file and folder cannot share a ZIP path.")
    return members


def is_script(path: str) -> bool:
    return path.startswith("scripts/") and path.endswith(".py")


def _validate_file(path: str, data: bytes) -> None:
    if path.startswith("assets/"):
        # Passive bytes can be binary. Still screen for recognizable credentials.
        if SECRET.search(data.decode("utf-8", errors="replace")):
            raise DomainError(422, "Remove credentials from the Skill.")
    elif (
        path.lower().endswith((".md", ".txt"))
        or is_script(path)
        or (
            path.startswith("references/")
            and path.lower().endswith((".json", ".csv", ".tsv", ".yaml", ".yml"))
        )
    ):
        _text(data)
    else:
        raise DomainError(
            422, "Include text references, Python under scripts/ and passive files under assets/."
        )


def _tree(members: dict[str, bytes]) -> tuple[str, dict[str, str]]:
    roots = [name for name in members if name.rsplit("/", 1)[-1].lower() == "skill.md"]
    if len(roots) != 1 or roots[0].count("/") > 1:
        raise DomainError(422, ROOT_ERROR)
    main = roots[0]
    if main.rsplit("/", 1)[-1] != "SKILL.md":
        raise DomainError(422, ROOT_ERROR)
    prefix = main.removesuffix("SKILL.md")
    primary = members.pop(main)
    _text(primary)
    files = {}
    for name, data in members.items():
        if not name.startswith(prefix):
            raise DomainError(422, ROOT_ERROR)
        path = name.removeprefix(prefix)
        _validate_file(path, data)
        files[path] = b64encode(data).decode("ascii")
    return primary.decode("utf-8"), files


def read_skill(filename: str, raw: bytes) -> tuple[str, dict[str, str]]:
    if len(raw) > MAX_BYTES:
        raise DomainError(413, SIZE_ERROR)
    if not filename or not re.fullmatch(r"[^/\\\x00-\x1f\x7f]{1,116}\.(zip|md)", filename, re.I):
        raise DomainError(422, "Choose a Skill ZIP or a Markdown file.")
    if filename.lower().endswith(".md"):
        return _text(raw), {}
    try:
        with ZipFile(BytesIO(raw), metadata_encoding="utf-8") as package:
            return _tree(_members(package))
    except (BadZipFile, EOFError, OSError, OverflowError, RuntimeError, ValueError, zlib.error):
        # ZIP exceptions can contain private file names.
        raise DomainError(
            422, "The Skill ZIP is invalid. Create a new archive and try again."
        ) from None
