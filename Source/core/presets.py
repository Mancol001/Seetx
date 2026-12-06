"""Load and save transmission presets (JSON). Built-ins are read-only."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .transmitter import TxSettings

BUILTIN_DIR = Path(__file__).resolve().parent.parent / "assets" / "presets"
USER_DIR = Path.home() / ".seetx" / "presets"
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)$", re.IGNORECASE)


def list_presets(user_dir: Path = USER_DIR) -> list[tuple[str, Path, bool]]:
    """(name, path, is_builtin) for every readable preset file."""
    found = []
    for folder, builtin in ((BUILTIN_DIR, True), (user_dir, False)):
        for path in sorted(folder.glob("*.json")):
            found.append((path.stem.replace("_", " "), path, builtin))
    return found


def load_preset(path: Path) -> TxSettings:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Preset must be a JSON object")
    return TxSettings.from_dict(data)


def save_preset(name: str, settings: TxSettings, user_dir: Path = USER_DIR) -> Path:
    stem = re.sub(r"[^\w\- ]", "", name).strip().replace(" ", "_")[:60]
    if not stem or _RESERVED.match(stem):
        raise ValueError("Please choose another profile name")
    user_dir.mkdir(parents=True, exist_ok=True)
    path = user_dir / f"{stem}.json"
    path.write_text(json.dumps(settings.to_dict(), indent=2), encoding="utf-8")
    return path
