"""Protected loader for official creator credits metadata."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from app.core.paths import get_app_executable_dir


@dataclass(frozen=True)
class CreatorCredit:
    """Immutable official creator attribution record."""

    name: str
    email: str


@dataclass(frozen=True)
class CreatorCreditsMetadata:
    """Immutable metadata loaded from app_metadata/creator_credits.json."""

    application_name: str
    subtitle: str
    section_heading: str
    creators: tuple[CreatorCredit, ...]


def resolve_creator_credits_path() -> Path:
    """Locate the packaged or source app_metadata/creator_credits.json cleanly."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = get_app_executable_dir()
        candidates.append(exe_dir / "app_metadata" / "creator_credits.json")
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "app_metadata" / "creator_credits.json")
    repo_root = Path(__file__).resolve().parent.parent.parent
    candidates.append(repo_root / "app_metadata" / "creator_credits.json")

    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand
    raise FileNotFoundError(
        "Protected creator metadata file missing (expected app_metadata/creator_credits.json)."
    )


def load_creator_credits() -> CreatorCreditsMetadata:
    """Load and validate immutable official creator metadata from app_metadata/creator_credits.json."""
    path = resolve_creator_credits_path()
    raw = json.loads(path.read_text(encoding="utf-8"))
    creators_raw = raw.get("creators") or []
    creators = tuple(
        CreatorCredit(
            name=str(c["name"]).strip(),
            email=str(c["email"]).strip(),
        )
        for c in creators_raw
    )
    if not creators:
        raise ValueError("Protected creator_credits.json contains no creators.")
    return CreatorCreditsMetadata(
        application_name=str(raw["application_name"]).strip(),
        subtitle=str(raw["subtitle"]).strip(),
        section_heading=str(raw["section_heading"]).strip(),
        creators=creators,
    )
