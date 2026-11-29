"""Build the reference guide the bot can post, and decide when to post it."""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from rp.collate import CANON_NOTES, OBSERVED, WORLDS, parse_sheet
from rp.content import visible
from rp.docs import DocsStore


@dataclass
class GuideState:
    last_post: float = 0.0  # Unix time of the last post
    pending_notes: int = 0  # notes added to the docs since then


def load_state(path: Path) -> GuideState:
    if not path.exists():
        return GuideState()
    return GuideState(**json.loads(path.read_text(encoding="utf-8")))


def save_state(path: Path, state: GuideState) -> None:
    path.write_text(json.dumps(asdict(state), indent=2), encoding="utf-8")


def should_post(state: GuideState, cfg, now: float | None = None) -> bool:
    """The bot's own judgement, inside the limits set in [guide].

    Never more often than min_hours_between_posts. Within that limit it posts
    once enough has changed to be worth reading (min_new_notes), or once
    max_days_between_posts has passed with any change at all.
    """
    now = now or time.time()
    if state.pending_notes <= 0:
        return False
    hours = (now - state.last_post) / 3600
    if hours < cfg.min_hours_between_posts:
        return False
    if state.pending_notes >= cfg.min_new_notes:
        return True
    return cfg.max_days_between_posts > 0 and hours >= cfg.max_days_between_posts * 24


def _bullets(body: str, limit: int) -> list[str]:
    lines = [line for line in body.splitlines() if line.startswith("- ")]
    extra = len(lines) - limit
    return lines[:limit] + ([f"- ...and {extra} more"] if extra > 0 else [])


def build_guide(docs: DocsStore, cfg) -> str:
    """A Markdown digest of what the bot currently knows."""
    parts = ["# World and character guide", "*What I currently have on file. Canon comes from the server's own descriptions.*"]

    # The guide is posted for everyone, so restricted notes never go in it.
    _, world = parse_sheet(visible(docs.world(), False))
    for section, heading in ((CANON_NOTES, "## The setting"), (OBSERVED, "## Seen in roleplay")):
        if world.get(section):
            parts.append(heading + "\n" + "\n".join(_bullets(world[section], cfg.world_notes_limit)))

    for world_name in docs.world_names():
        _, sections = parse_sheet(visible(docs.world_notes(world_name), False))
        notes = _bullets(sections.get(CANON_NOTES, ""), cfg.world_notes_limit)
        seen = _bullets(sections.get(OBSERVED, ""), cfg.character_observed_limit)
        if notes or seen:
            block = [f"## World: {world_name}", *notes]
            if seen:
                block += ["*Seen in roleplay:*", *seen]
            parts.append("\n".join(block))

    kinds = docs.species_names()
    names = [name for name in docs.character_names() if name not in kinds]
    # Characters first, then the kinds of creature and people some of them are.
    for name in [*names, *kinds]:
        if name == (names or kinds)[0]:
            parts.append("## Characters" if names else "## Species")
        elif kinds and name == kinds[0]:
            parts.append("## Species")
        sheet = docs.species_sheet(name) if name in kinds else docs.character_sheet(name)
        _, sections = parse_sheet(visible(sheet, False))
        notes = _bullets(sections.get(CANON_NOTES, ""), cfg.character_notes_limit)
        seen = _bullets(sections.get(OBSERVED, ""), cfg.character_observed_limit)
        homes = [line[2:] for line in sections.get(WORLDS, "").splitlines() if line.startswith("- ")]
        title = f"### {name}" + (f" ({', '.join(homes)})" if homes else "")
        if not notes and not seen:
            parts.append(f"{title}\n- (description on file, no notes extracted yet)")
            continue
        block = [title, *notes]
        if seen:
            block += ["*Seen in roleplay:*", *seen]
        parts.append("\n".join(block))
    return "\n\n".join(parts) + "\n"


def split_for_discord(text: str, limit: int = 1900) -> list[str]:
    """Split on paragraph, then line, boundaries so each piece fits one message."""
    pieces: list[str] = []
    current = ""
    for block in text.split("\n\n"):
        for line in ([block] if len(block) <= limit else block.splitlines()):
            line = line[:limit]
            joiner = "\n\n" if line is block else "\n"
            if current and len(current) + len(joiner) + len(line) > limit:
                pieces.append(current)
                current = line
            else:
                current = current + joiner + line if current else line
    if current:
        pieces.append(current)
    return pieces
