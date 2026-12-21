"""Convert a private Skill upload to the text-only runtime contract, entirely in memory."""

import re
import stat
import unicodedata
import zlib
from copy import copy
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from hivelane.errors import DomainError

MAX_BYTES = 256 * 1024
MAX_ENTRIES = 64
MAX_DOCUMENTS = 32
SECRET = re.compile(
    r"(?i)-----BEGIN [\w ]*PRIVATE KEY-----|"
    r"(?:api[_-]?key|password|access_token|secret)\s*[:=]\s*\S+|\b(?:sk-|ghp_)[\w-]{16,}"
)
SIZE_ERROR = "The upload, uncompressed files and assembled instructions must each fit in 256 KiB."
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
        or any(not part or part.endswith((".", " ")) for part in name.split("/"))
        or mode not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
        or (entry.is_dir() and entry.file_size)
        or SECRET.search(name)
    ):
        raise DomainError(422, "Use regular files with simple relative paths in the ZIP.")
    if entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
        raise DomainError(422, "Use a ZIP without a password, with stored or deflated files.")
    return name


def _documents(package: ZipFile) -> dict[str, str]:
    entries = package.infolist()
    if len(entries) > MAX_ENTRIES:
        raise DomainError(413, "Use up to 64 ZIP entries including folders and metadata.")
    if sum(entry.file_size for entry in entries) > MAX_BYTES:
        raise DomainError(413, SIZE_ERROR)
    seen = set()
    files = set()
    documents = {}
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
        if len(documents) >= MAX_DOCUMENTS:
            raise DomainError(413, "Use up to 32 text documents including SKILL.md.")
        if not key.endswith((".md", ".txt")):
            raise DomainError(422, "Include only SKILL.md and UTF-8 .md or .txt references.")
        documents[name] = _text(raw)
    if any(path.startswith(file + "/") for path in seen for file in files):
        raise DomainError(422, "A file and folder cannot share a ZIP path.")
    return documents


def _assemble(documents: dict[str, str]) -> str:
    roots = [name for name in documents if name.rsplit("/", 1)[-1].lower() == "skill.md"]
    if len(roots) != 1 or roots[0].count("/") > 1:
        raise DomainError(422, ROOT_ERROR)
    main = roots[0]
    if main.rsplit("/", 1)[-1] != "SKILL.md":
        raise DomainError(422, ROOT_ERROR)
    prefix = main.removesuffix("SKILL.md")
    parts = [documents.pop(main)]
    for name, text in sorted(documents.items()):
        if not name.startswith(prefix):
            raise DomainError(422, ROOT_ERROR)
        parts.append(f"## Reference file: {name.removeprefix(prefix)}\n\n{text}")
    instructions = "\n\n".join(parts)
    if len(instructions.encode()) > MAX_BYTES:
        raise DomainError(413, SIZE_ERROR)
    return instructions


def instructions(filename: str, raw: bytes) -> str:
    if len(raw) > MAX_BYTES:
        raise DomainError(413, SIZE_ERROR)
    if not filename or not re.fullmatch(r"[^/\\\x00-\x1f\x7f]{1,116}\.(zip|md)", filename, re.I):
        raise DomainError(422, "Choose a Skill ZIP or a Markdown file.")
    if filename.lower().endswith(".md"):
        return _text(raw)
    try:
        with ZipFile(BytesIO(raw), metadata_encoding="utf-8") as package:
            return _assemble(_documents(package))
    except (BadZipFile, EOFError, OSError, OverflowError, RuntimeError, ValueError, zlib.error):
        # ZIP exceptions can contain private file names.
        raise DomainError(
            422, "The Skill ZIP is invalid. Create a new archive and try again."
        ) from None
