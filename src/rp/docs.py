"""Read the world/character docs and per-channel state kept in the docs folder.

Layout under the docs folder (none of it is ever committed):
    premise.md            the setting in a few paragraphs
    world.md              notes about the setting as a whole
    species/<name>.md     a kind of creature or people that some characters are; never played
    worlds/<slug>.md      notes about one world (one channel group on the server)
    characters/<slug>.md  one sheet per character
    state/channels.json   per-channel reply mode, length and optional pinned character
    state/voices.json     which character each recent bot message was spoken as
    state/words.json      names that are a word of the setting, not a character or a species
    state/people.json     names a moderator said are a person here, never to be given a sheet
    output/rp_output.md   every reply the bot has written, for review
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from rp.cast import same_character


def slugify(name: str) -> str:
    # A sign is part of a name: "+2" and "-2" must not land in the same file.
    text = name.lower().replace("+", " plus ")
    text = re.sub(r"(?<![a-z0-9])-(?=\d)", " minus ", text)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-") or "unnamed"


def alias_key(name: str) -> str:
    return " ".join(name.split()).lower()


def read_aliases(root: Path) -> dict[str, str]:
    """Names the owner merged into another sheet: {old name: the sheet it now means}."""
    path = root / "state" / "aliases.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def add_alias(root: Path, old: str, kept: str) -> None:
    """Record that one name now means another's sheet. Names that meant the old one follow it."""
    old, kept = " ".join(old.split()), " ".join(kept.split())
    aliases = {
        name: (kept if alias_key(sheet) == alias_key(old) else sheet)
        for name, sheet in read_aliases(root).items()
        if alias_key(name) not in (alias_key(old), alias_key(kept))
    }
    if alias_key(old) != alias_key(kept):
        aliases[old] = kept
    path = root / "state" / "aliases.json"
    path.write_text(json.dumps(aliases, indent=2, ensure_ascii=False), encoding="utf-8")


def other_names(root: Path, sheets: list[str]) -> dict[str, str]:
    """Old names that now mean one of these sheets: {old name: sheet}.

    These are names the owner merged away, such as what a character is called
    in one particular place. A name that only adds a player's tag or a surname
    to the sheet's own ("Rook (pat)" for Rook) is left out, because the sheet's
    own name already answers to it.
    """
    by_key = {alias_key(sheet): sheet for sheet in sheets}
    found = {}
    for old, target in read_aliases(root).items():
        sheet = by_key.get(alias_key(target))
        if sheet and alias_key(old) not in by_key and not same_character(old, sheet):
            found[old] = sheet
    return found


@dataclass
class ChannelSettings:
    # Optional: pin the bot to one character here. Empty means it works out
    # who should speak from the scene.
    character: str = ""
    length: str = "auto"
    respond: str = "conversational"  # see rp.cast.decide for the modes
    # Restricted notes here: "" follows the server's setting, "open" always
    # uses them, "filtered" never does. See rp.content.
    content: str = ""
    # The world a scene is set in, where the channel does not say: only a
    # direct message, which belongs to no channel group. Set with "!world".
    world: str = ""
    # "rp", or "ooc" while the channel has been switched to out-of-character
    # talk with the toggle marker. See rp.ooc.
    mode: str = "rp"
    # A scene begun with the start command: the message it began after, the
    # opening it was given and by whom, and whether it is still waiting for
    # its first line (when no opening was given).
    scene_after: int = 0
    scene_opening: str = ""
    scene_by: str = ""
    scene_open: bool = False
    # A scene the bot was asked to open itself: the setup it was given, which
    # stays in force as a direction for the whole scene.
    scene_setup: str = ""
    # A scene the bot is writing both sides of, in a direct message: its own
    # part, and the part a player would write.
    scene_auto: bool = False
    # Characters the bot must not play in the current scene, because a person
    # has claimed them. Emptied when a new scene starts. See rp.cast.decide.
    reserved: list = field(default_factory=list)
    # How closely the bot keeps to its notes here: "" follows rp.style,
    # otherwise "strict", "loose" or "freeform". See rp.prompt.
    style: str = ""


def is_person(name: str, people, shared=()) -> bool:
    """Whether a name is exactly that of a person on the server, and not listed as also a character."""
    key = " ".join(name.lower().split())
    if any(key == " ".join(s.lower().split()) for s in shared):
        return False
    return any(key == " ".join(p.lower().split()) for p in people)


class DocsStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        for sub in ("characters", "species", "worlds", "state", "output"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        self._state_path = root / "state" / "channels.json"
        self._move_marked_species()

    def _move_marked_species(self) -> None:
        """Once: species used to be a list of names, with their sheets among the characters'."""
        old = self.root / "state" / "species.json"
        if not old.exists():
            return
        for name in json.loads(old.read_text(encoding="utf-8")):
            self.set_species(name, True)
        old.rename(old.with_name("species.json.moved-to-folder"))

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

    def people(self) -> set[str]:
        """Names of the people who post on the server: collected while reading it, or named by a moderator."""
        path = self.root / "state" / "players.json"
        seen = set(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else set()
        return seen | set(self.confirmed_people())

    def confirmed_people(self) -> list[str]:
        """Names a moderator said belong to a person here, not to a character.

        Stronger than the names collected while reading: nothing at all is
        filed under one of these, from descriptions or from roleplay.
        """
        path = self.root / "state" / "people.json"
        return list(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else []

    def set_person(self, name: str, on: bool) -> None:
        marked = [n for n in self.confirmed_people() if alias_key(n) != alias_key(name)]
        if on:
            marked.append(" ".join(name.split()))
        path = self.root / "state" / "people.json"
        path.write_text(json.dumps(sorted(marked), indent=2, ensure_ascii=False), encoding="utf-8")

    def species(self) -> list[str]:
        """Names a moderator marked as a species: a kind of creature or people, not one character.

        A name can be marked before there is a sheet for it, so that no
        character is ever made of it.
        """
        return self._titles("species")

    def species_names(self) -> list[str]:
        """The species there is something on file about: not the ones known by name alone."""
        return [name for name in self.species() if self._has_notes(self.root / "species" / f"{slugify(name)}.md")]

    @staticmethod
    def _has_notes(path: Path) -> bool:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []
        return any(line.strip() and not line.startswith("#") for line in lines)

    def species_sheet(self, name: str, limit: int | None = None) -> str:
        """The notes on a species, or '' when it is known by name alone."""
        return self._read(self.root / "species" / f"{slugify(name)}.md", limit)

    def sheet_path(self, name: str) -> Path:
        """Where a name's sheet is, or would be: with the species if it is one, else with the characters."""
        species = self.root / "species" / f"{slugify(name)}.md"
        return species if species.exists() else self.root / "characters" / f"{slugify(name)}.md"

    def _refile(self, old: str, new: str) -> None:
        """Keep the logs that name a sheet's file pointing at it after it moves."""
        for log in ("provenance.jsonl", "rejected.jsonl"):
            path = self.root / "state" / log
            if path.exists():
                text = path.read_text(encoding="utf-8")
                if f'"{old}"' in text:
                    path.write_text(text.replace(f'"file": "{old}"', f'"file": "{new}"'), encoding="utf-8")

    def kind_names(self) -> dict[str, str]:
        """Every name that means a species: {name: the species}. Its own name, and any merged into it."""
        by_key = {alias_key(kind): kind for kind in self.species()}
        names = {kind: kind for kind in by_key.values()}
        for old, target in read_aliases(self.root).items():
            if alias_key(target) in by_key and alias_key(old) not in by_key:
                names[old] = by_key[alias_key(target)]
        return names

    def words(self) -> list[str]:
        """Names a moderator said are neither a character nor a species: a word of the setting."""
        path = self.root / "state" / "words.json"
        return list(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else []

    def set_word(self, name: str, on: bool) -> None:
        marked = [n for n in self.words() if alias_key(n) != alias_key(name)]
        if on:
            marked.append(" ".join(name.split()))
        path = self.root / "state" / "words.json"
        path.write_text(json.dumps(sorted(marked), indent=2, ensure_ascii=False), encoding="utf-8")

    def set_species(self, name: str, on: bool) -> None:
        """Make a name a species, or a character again, by where its sheet is kept.

        A species' sheet lives in the species folder. A name with nothing on
        file yet gets a sheet there with only its title, which is enough to
        keep a character from being made of it.
        """
        name = " ".join(name.split())
        file = f"{slugify(name)}.md"
        species, character = self.root / "species" / file, self.root / "characters" / file
        if on and not species.exists():
            if character.exists():
                character.rename(species)
                self._refile(f"characters/{file}", f"species/{file}")
            else:
                species.write_text(f"# {name}\n", encoding="utf-8")
        elif not on and species.exists():
            if not self._has_notes(species):
                species.unlink()  # only ever a name
            elif not character.exists():
                species.rename(character)
                self._refile(f"species/{file}", f"characters/{file}")

    def other_names(self) -> dict[str, str]:
        """Merged-away names that still mean one of the characters: {old name: sheet}."""
        return other_names(self.root, self.character_names())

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

    # --- character notes placed in a scene (rp.stream) ----------------------
    def scene_stream(self, channel_id: int) -> dict:
        path = self.root / "state" / "scene-streams.json"
        kept = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return kept.get(str(channel_id), {})

    def save_scene_stream(self, channel_id: int, stream: dict, keep: int = 200) -> None:
        path = self.root / "state" / "scene-streams.json"
        kept = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        kept.pop(str(channel_id), None)
        kept[str(channel_id)] = stream  # the newest last, so the oldest are the ones let go
        path.write_text(json.dumps(dict(list(kept.items())[-keep:]), ensure_ascii=False), encoding="utf-8")

    # --- posts the bot wrote as the player, in a scene it writes both sides of ----
    def _played(self) -> list[int]:
        path = self.root / "state" / "played.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def was_played(self, message_id: int) -> bool:
        """Whether one of the bot's own messages was written as the player's side of a scene."""
        return message_id in self._played()

    def record_played(self, message_id: int, keep: int = 500) -> None:
        played = [*self._played(), message_id][-keep:]
        (self.root / "state" / "played.json").write_text(json.dumps(played), encoding="utf-8")

    # --- output file ------------------------------------------------------
    def append_regenerated(self, entry: str) -> None:
        """Record a reply that was written again: what it replaced, what came before, and what changed."""
        (self.root / "output").mkdir(exist_ok=True)
        with open(self.root / "output" / "rp_regenerated.md", "a", encoding="utf-8") as fh:
            fh.write(entry.rstrip() + "\n\n")

    def append_feedback(self, details: str, text: str) -> None:
        """Record what a person said about the writing when a scene was concluded."""
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        (self.root / "output").mkdir(exist_ok=True)
        with open(self.root / "output" / "rp_feedback.md", "a", encoding="utf-8") as fh:
            fh.write(f"## {stamp} | {details}\n\n{text}\n\n")

    def append_output(self, character: str, text: str, details: str) -> None:
        """Record one reply. Only the bot's own writing goes in this file."""
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(self.root / "output" / "rp_output.md", "a", encoding="utf-8") as fh:
            fh.write(f"## {stamp} | {character} | {details}\n\n{text}\n\n")
