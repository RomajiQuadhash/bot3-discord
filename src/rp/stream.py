"""Character notes given in the scene itself, where each character comes in.

The usual layout puts the sheets of everyone in the scene in the system
prompt, the speaker's at full length. Who is in the scene and who speaks
change from reply to reply, so that block changes, and a model server that
keeps what it has already read (llama-server's prompt cache, a hosted
model's cached prefix) has to read everything after it again.

In this layout the system prompt says nothing about any one character. A
character's notes are a bracketed note in the scene, put in once, just
before the message at which they joined, and left there. A reply then adds
to the end of what the server has read and changes nothing before it. Three
things keep it that way:

- what was put in, and where, is remembered for the scene (SceneStream), so
  the scene comes out the same each time it is read back from Discord;
- the notes are kept as they were when the character came in, so a note
  taken in the middle of a scene does not rewrite the scene's past;
- old messages are forgotten a block at a time, not one per reply.

The notes put in are short: a summary of the sheet, made by the model once
and kept until the sheet changes (Summaries). Until one has been made, the
sheet is cut to size as before.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from rp.prompt import FREEFORM, NO_SHEET, SceneMessage, _embed, _estimate_tokens

IN_STREAM = "stream"
IN_PREFIX = "prefix"

CAST_IN_STREAM = (
    "## Characters you can voice\n"
    "Notes on a character you can voice are given in the scene itself, in square brackets, at the point "
    "that character comes into it. They are for you alone: they are not part of the story, and nobody in "
    "the scene has heard them. The last line of each turn says who is yours to voice now. When it names "
    "nobody, voice whoever the scene calls for: an inhabitant who fits the setting, or \"Narrator\" for "
    "description."
)


@dataclass
class Entry:
    name: str
    before: int  # the message these notes stand in front of; 0 or a forgotten message: the top of the scene
    text: str


@dataclass
class SceneStream:
    """What has been put into one channel's scene, and where the scene now starts."""

    scene: int = 0  # the scene these belong to: the message it began after
    start: int = 0  # the first message still given to the model; 0: from the beginning
    entries: list[Entry] = field(default_factory=list)

    @classmethod
    def load(cls, raw: dict | None) -> "SceneStream":
        raw = raw or {}
        return cls(int(raw.get("scene", 0)), int(raw.get("start", 0)), [Entry(**e) for e in raw.get("entries", [])])

    def dump(self) -> dict:
        return asdict(self)

    def has(self, name: str) -> bool:
        return any(entry.name == name for entry in self.entries)


def window(history: list[SceneMessage], start: int, keep: int, block: int) -> tuple[list[SceneMessage], int]:
    """The messages to give the model, and the message they now start at.

    The scene starts at the same message from one reply to the next, until
    it has grown `block` messages past `keep`; then it is cut back to `keep`
    in one go. Dropping the oldest message on every reply would change the
    start of the scene every time, and nothing after it could be kept.
    """
    first = 0
    found = not start
    if start:
        for index, message in enumerate(history):
            if message.id and message.id >= start:
                first, found = index, True
                break
    kept = history[first:] if found else history
    if len(kept) > keep + block:
        kept = kept[-keep:]
    elif not found:
        # The start is older than anything read back. Cut back now, leaving
        # room to grow before that happens again.
        kept = history[-keep:] if len(history) > keep else history[min(block, len(history) // 2):]
    return kept, next((m.id for m in kept if m.id), 0)


def note_for(name: str, text: str, also: list[str] | None = None) -> str:
    known_as = f" Also goes by: {', '.join(also)}; this is the same person." if also else ""
    body = _embed(text) if text.strip() else NO_SHEET.format(name=name)
    return f"[Notes on {name}, yours to voice from here on.{known_as}\n{body}]"


def place(history: list[SceneMessage], entries: list[Entry]) -> list[SceneMessage]:
    """The scene with each character's notes in front of the message they joined at.

    Notes whose message is no longer in the scene stand at its top, in the
    order they were put in.
    """
    here = {message.id for message in history if message.id}
    top = [SceneMessage("", entry.text, False, note=True) for entry in entries if entry.before not in here]
    out = list(top)
    for message in history:
        if message.id:
            out += [SceneMessage("", e.text, False, note=True) for e in entries if e.before == message.id]
        out.append(message)
    return out


def fits(system: str, scene: list[SceneMessage], reply_tokens: int, ctx_size: int) -> bool:
    used = _estimate_tokens(system) + sum(_estimate_tokens(m.text) + 8 for m in scene) + reply_tokens + 200
    return used <= ctx_size


# --- short notes ----------------------------------------------------------------------------------
SUMMARY_INSTRUCTIONS = """\
You are given the notes a roleplay group keeps on one of its characters. Write the short version \
that a writer needs in front of them to play that character in a scene.

- Keep: who and what they are, how they look, how they speak and carry themselves, what they want, \
what they can do, and the people and places that matter to them.
- Use only what the notes say. Add nothing, guess nothing, and do not explain or soften anything.
- The notes come in sections. "Owner's notes" are corrections by the person in charge: keep every one of them, and where another section disagrees with them, they are right. A description comes next. What was only "Observed in roleplay" is the least sure: keep what it adds, and drop it where it disagrees with the rest.
- Keep every name exactly as the notes spell it.
- Leave out the history of how something came about unless the character would bring it up.
- Plain short lines, each beginning with "- ". No heading, no introduction, no closing remark.
- At most {words} words."""


# A sheet the model could not be trusted to summarise: the cut sheet is used, and it is not asked again.
UNUSABLE = "-"


def summary_source(visible: str, style: str, sheet_chars: int) -> str:
    """What a summary is made from: the whole sheet, up to `sheet_chars`, whatever the play style.

    The loose style gives a sheet without its full description and without
    what was only seen in roleplay, to keep the prompt small. A summary is
    small anyway, so it can draw on all of it.
    """
    return visible[:sheet_chars]


def summaries_owed(sheets: dict[str, list[str]], style: str, rp, kept: "Summaries") -> list[tuple[str, str, str]]:
    """The long sheets with no summary yet, as (name, what to summarise, key).

    `sheets` maps each character to their sheet as it is given in each kind
    of place (with and without the notes marked restricted). A sheet short
    enough to be given whole needs none.
    """
    words = getattr(rp, "stream_summary_words", 0)
    if not words or style == FREEFORM:
        return []
    owed, seen = [], set()
    for name, versions in sheets.items():
        for visible in versions:
            source = summary_source(visible, style, rp.sheet_chars)
            key = summary_key(name, source, words)
            if len(source) > rp.stream_sheet_chars and key not in seen and not kept.get(key):
                seen.add(key)
                owed.append((name, source, key))
    return owed


def summary_key(name: str, text: str, words: int) -> str:
    return hashlib.sha256(f"{name}\n{words}\n{text}".encode("utf-8")).hexdigest()[:32]


def why_not(summary: str, source: str, name: str) -> str:
    """Why a summary cannot stand in for the notes, in a word or two, or '' if it can.

    It has to be shorter than they are, and name nothing they do not. A
    name the notes never use is the surest sign of something made up. A
    capitalised word in the middle of a sentence is taken to be a name; one
    that opens a sentence, a line or a quotation is only a capital.
    """
    summary = summary.strip()
    if not summary:
        return "empty"
    if len(summary) >= len(source):
        return "not shorter"
    known = set(re.findall(r"[^\W\d_]+", (source + " " + name).lower()))
    for found in re.finditer(r"[^\W\d_]+(?:['\u2019][^\W\d_]+)?", summary):
        word = found.group()
        before = summary[: found.start()].rstrip(" \t")
        if not word[0].isupper() or len(word) <= 2 or not before or not (before[-1].isalnum() or before[-1] in ",)"):
            continue
        stem = re.split(r"['\u2019]", word.lower())[0]
        # "Marsh Hounds" where the notes say "Marsh Hound", and the other way about, is the same name.
        forms = {stem, stem + "s", stem + "es", stem[:-1] if stem.endswith("s") else stem, stem[:-2] if stem.endswith("es") else stem}
        if not forms & known:
            return "a name the notes do not use"
    return ""


def acceptable(summary: str, source: str, name: str) -> bool:
    return not why_not(summary, source, name)


class Summaries:
    """Short versions of sheets, kept by what the sheet said when each was made."""

    def __init__(self, root: Path, keep: int = 3000) -> None:
        self.path, self.keep = root / "state" / "sheet-summaries.json", keep

    def _all(self) -> dict[str, str]:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def get(self, key: str) -> str:
        return self._all().get(key, "")

    def put(self, key: str, summary: str) -> None:
        kept = self._all()
        kept[key] = summary
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(dict(list(kept.items())[-self.keep:]), ensure_ascii=False), encoding="utf-8")


async def summarise(llm, name: str, text: str, words: int) -> str:
    """The model's short version of these notes, or '' if what it wrote cannot be trusted."""
    from services.llm import GenParams

    result = await llm.chat(
        [{"role": "system", "content": SUMMARY_INSTRUCTIONS.format(words=words)},
         {"role": "user", "content": f"Notes on {name}:\n\n{_embed(text)}"}],
        GenParams(max_tokens=int(words * 2.2), temperature=0.2, top_p=0.9),
    )
    summary = result.text.strip()
    if getattr(result, "truncated", False):
        summary = summary.rsplit("\n", 1)[0] if "\n" in summary else ""
    refused = why_not(summary, text, name)
    if refused:
        # The reason, never the words: this log is read by more than the notes are.
        logging.getLogger(__name__).info(f"A summary of a sheet was not kept: {refused}")
    return "" if refused else summary
