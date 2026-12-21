import hashlib
import os
import re
from pathlib import Path, PurePosixPath

from app.runtime.schema_validator import ToolError

MAX_FILE = 1024 * 1024
MAX_TREE = 64 * 1024 * 1024
MAX_FILES = 10_000
IGNORED = {".git", ".env", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".next", "dist"}


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ignored(name: str) -> bool:
    return name in IGNORED or name.startswith((".env.", ".specforge.tmp."))


def target(root: Path, rel: str) -> Path:
    parts = PurePosixPath(rel).parts
    if (
        not parts
        or PurePosixPath(rel).as_posix() != rel
        or "\\" in rel
        or ":" in rel
        or rel.startswith("/")
        or any(part in {".", ".."} or ignored(part) for part in parts)
    ):
        raise ToolError("PATH_OUTSIDE_WORKSPACE", "Use a relative path to a managed workspace file")
    candidate = root.joinpath(*parts)
    if root.resolve(strict=True) != root or str(candidate.resolve()) != str(candidate):
        raise ToolError("PATH_OUTSIDE_WORKSPACE", "Symbolic links are outside the managed file set")
    if not candidate.is_relative_to(root):
        raise ToolError("PATH_OUTSIDE_WORKSPACE", "File must stay inside the workspace")
    return candidate


def controlled_files(root: Path):
    if root.resolve(strict=True) != root:
        raise ToolError("PATH_OUTSIDE_WORKSPACE", "Workspace path is no longer canonical")
    for directory, directories, files in os.walk(root, followlinks=False):
        base = Path(directory)
        directories[:] = sorted(
            name for name in directories if not ignored(name) and not (base / name).is_symlink()
        )
        for name in sorted(files):
            path = base / name
            if not ignored(name) and path.is_file() and not path.is_symlink():
                yield path.relative_to(root).as_posix(), path


def file_hashes(root: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    total = 0
    for rel, path in controlled_files(root):
        total += path.stat().st_size
        if total > MAX_TREE or len(entries) >= MAX_FILES:
            raise ToolError("WORKSPACE_LIMIT", "Managed workspace exceeds 64 MiB or 10,000 files")
        entries[rel] = hash_bytes(path.read_bytes())
    return entries


def tree_digest(entries: dict[str, str]) -> str:
    tree = hashlib.sha256()
    for path, sha in sorted(entries.items()):
        tree.update(path.encode("utf-8") + b"\0" + sha.encode("ascii") + b"\n")
    return tree.hexdigest()


def current_tree(root: Path) -> str:
    return tree_digest(file_hashes(root))


def read_text(path: Path) -> tuple[bytes, str]:
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ToolError("FILE_TOO_LARGE", "Managed text files are limited to 1 MiB")
    return data, data.decode("utf-8")


def read_page(root: Path, rel: str, offset: int, length: int, ledger: dict) -> dict:
    path = target(root, rel)
    data, text = read_text(path)
    if offset > len(text):
        raise ToolError("INVALID_OFFSET", "Offset exceeds file length")
    current_hash = hash_bytes(data)
    end = min(len(text), offset + length)
    old = ledger.get(rel, {})
    coverage = old.get("coverage", 0) if old.get("observed_hash") == current_hash else 0
    if offset <= coverage:
        coverage = max(coverage, end)
    complete = coverage == len(text)
    ledger[rel] = {
        "observed_hash": current_hash,
        "coverage": coverage,
        "full_sha256": current_hash if complete else None,
        "is_truncated": not complete,
        "line_count": len(text.splitlines()),
    }
    return {
        "content": text[offset:end],
        "offset": offset,
        "end": end,
        "total_chars": len(text),
        "is_complete": complete,
        "full_sha256": current_hash if complete else None,
    }


def search_text(root: Path, query: str, limit: int) -> list[dict]:
    result = []
    for rel, path in controlled_files(root):
        try:
            _, text = read_text(path)
        except (ToolError, UnicodeError, OSError):
            continue
        for line_number, value in enumerate(text.splitlines(), 1):
            match = re.search(re.escape(query), value, flags=re.IGNORECASE)
            if match:
                start = max(0, match.start() - 100)
                result.append({"path": rel, "line": line_number, "text": value[start : start + 380]})
                if len(result) >= limit:
                    return result
    return result


def proposed_content(root: Path, name: str, params: dict, ledger: dict) -> tuple[Path, bytes, bytes | None]:
    rel = params["path"]
    path = target(root, rel)
    expected = params["expected_file_sha256"]
    if name == "write_file" and expected == "" and not path.exists():
        if not path.parent.is_dir():
            raise ToolError("PARENT_MISSING", "Parent directory must already exist")
        return path, params["content"].encode(), None
    if not expected or ledger.get(rel, {}).get("full_sha256") != expected:
        raise ToolError("FULL_READ_REQUIRED", "Read the entire current file before proposing a write")
    original, text = read_text(path)
    if hash_bytes(original) != expected:
        raise ToolError("WORKSPACE_DIVERGED", "File changed since the complete read")
    if name == "write_file":
        return path, params["content"].encode(), original
    anchor = params["old_anchor"]
    first = text.find(anchor)
    if first < 0:
        raise ToolError("ANCHOR_NOT_FOUND", "Anchor does not occur in the file")
    if text.find(anchor, first + 1) >= 0:
        raise ToolError("ANCHOR_NOT_UNIQUE", "Anchor must occur exactly once")
    return path, (text[:first] + params["new_content"] + text[first + len(anchor) :]).encode(), original


def sync_directory(directory: Path) -> None:
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
