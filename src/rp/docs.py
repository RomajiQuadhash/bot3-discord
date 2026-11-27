"""Read the world/character docs and per-channel state kept in the docs folder.

Layout under the docs folder (none of it is ever committed):
    premise.md            the setting in a few paragraphs
    world.md              collected world notes
    characters/<slug>.md  one sheet per character
    state/channels.json   which character the bot plays where, and how
    output/rp_output.md   every reply the bot has written, for review
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unnamed"


@dataclass
class ChannelSettings:
    character: str = ""
    length: str = "auto"
    respond: str = "addressed"  # "addressed" or "always"


class DocsStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        for sub in ("characters", "state", "output"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        self._state_path = root / "state" / "channels.json"

    def _read(self, path: Path, limit: int | None = None) -> str:
        if not path.exists():
            return ""
        text = path.read_text(encoding="utf-8", errors="replace").strip()
        return text[:limit] if limit else text

    # --- docs -------------------------------------------------------------
    def premise(self) -> str:
        return self._read(self.root / "premise.md")

    def world(self, limit: int | None = None) -> str:
        return self._read(self.root / "world.md", limit)

    def character_names(self) -> list[str]:
        names = []
        for path in sorted((self.root / "characters").glob("*.md")):
            first = path.read_text(encoding="utf-8", errors="replace").lstrip().splitlines()[:1]
            heading = first[0].lstrip("# ").strip() if first and first[0].startswith("#") else ""
            names.append(heading or path.stem.replace("-", " ").title())
        return names

    def character_sheet(self, name: str, limit: int | None = None) -> str:
        """The sheet for a character, or '' when nothing is recorded yet."""
        return self._read(self.root / "characters" / f"{slugify(name)}.md", limit)

    # --- per-channel state ------------------------------------------------
    def _load_state(self) -> dict[str, dict]:
        if not self._state_path.exists():
            return {}
        return json.loads(self._state_path.read_text(encoding="utf-8"))

    def channel(self, channel_id: int) -> ChannelSettings:
        return ChannelSettings(**self._load_state().get(str(channel_id), {}))

    def save_channel(self, channel_id: int, settings: ChannelSettings) -> None:
        state = self._load_state()
        state[str(channel_id)] = asdict(settings)
        self._state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    # --- output file ------------------------------------------------------
    def append_output(self, character: str, text: str, details: str) -> None:
        """Record one reply. Only the bot's own writing goes in this file."""
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(self.root / "output" / "rp_output.md", "a", encoding="utf-8") as fh:
            fh.write(f"## {stamp} | {character} | {details}\n\n{text}\n\n")
