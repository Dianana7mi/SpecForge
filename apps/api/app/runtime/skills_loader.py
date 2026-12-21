from pathlib import Path

import yaml  # type: ignore[import-untyped]

from app.config import settings
from app.runtime.schema_validator import ToolError


def skills() -> dict[str, tuple[str, Path]]:
    directory = settings().skills_dir.resolve()
    result = {}
    for path in sorted(directory.glob("*/SKILL.md")):
        if path.is_symlink() or path.parent.is_symlink() or path.stat().st_size > 64 * 1024:
            continue
        content = path.read_text(encoding="utf-8")
        pieces = content.split("\n---\n", 1)
        if len(pieces) != 2 or not pieces[0].startswith("---\n"):
            continue
        front = yaml.safe_load(pieces[0][4:])
        if (
            isinstance(front, dict)
            and front.get("name") == path.parent.name
            and isinstance(front.get("description"), str)
        ):
            result[path.parent.name] = (front["description"][:300], path)
    return result


def load_skill(name: str) -> str:
    item = skills().get(name)
    if not item:
        raise ToolError("SKILL_NOT_FOUND", "Skill name must match the local catalog")
    return item[1].read_text(encoding="utf-8").split("\n---\n", 1)[1].strip()
