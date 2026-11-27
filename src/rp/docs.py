"""Read the world/character docs and per-channel state kept in the docs folder.

Layout under the docs folder (none of it is ever committed):
    premise.md            the setting in a few paragraphs
    world.md              notes about the setting as a whole
    worlds/<slug>.md      notes about one world (one channel group on the server)
    characters/<slug>.md  one sheet per character
    state/channels.json   per-channel reply mode, length and optional pinned character
    state/voices.json     which character each recent bot message was spoken as
    output/rp_output.md   every reply the bot has written, for review
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path


def slugify(name: str) -> str:
    # A sign is part of a name: "+2" and "-2" must not land in the same file.
    text = name.lower().replace("+", " plus ")
    text = re.sub(r"(?<![a-z0-9])-(?=\d)", " minus ", text)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-") or "unnamed"


@dataclass
class ChannelSettings:
    # Optional: pin the bot to one character here. Empty means it works out
    # who should speak from the scene.
    character: str = ""
    length: str = "auto"
    respond: str = "conversational"  # see rp.cast.decide for the modes


class DocsStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        for sub in ("characters", "worlds", "state", "output"):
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

    def _titles(self, folder: str) -> list[str]:
        names = []
        for path in sorted((self.root / folder).glob("*.md")):
            first = path.read_text(encoding="utf-8", errors="replace").lstrip().splitlines()[:1]
            heading = first[0].lstrip("# ").strip() if first and first[0].startswith("#") else ""
            names.append(heading or path.stem.replace("-", " ").title())
        return names

    def character_names(self) -> list[str]:
        return self._titles("characters")

    def world_names(self) -> list[str]:
        return self._titles("worlds")

    def world_notes(self, name: str, limit: int | None = None) -> str:
        """Notes about one world, or '' when there are none."""
        return self._read(self.root / "worlds" / f"{slugify(name)}.md", limit) if name else ""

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

    # --- which character each of the bot's messages was ---------------------
    def _voices(self) -> dict[str, str]:
        path = self.root / "state" / "voices.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def voice_of(self, message_id: int) -> str:
        return self._voices().get(str(message_id), "")

    def record_voice(self, message_id: int, character: str, keep: int = 500) -> None:
        voices = self._voices()
        voices[str(message_id)] = character
        trimmed = dict(list(voices.items())[-keep:])
        (self.root / "state" / "voices.json").write_text(json.dumps(trimmed), encoding="utf-8")

    # --- output file ------------------------------------------------------
    def append_output(self, character: str, text: str, details: str) -> None:
        """Record one reply. Only the bot's own writing goes in this file."""
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(self.root / "output" / "rp_output.md", "a", encoding="utf-8") as fh:
            fh.write(f"## {stamp} | {character} | {details}\n\n{text}\n\n")
