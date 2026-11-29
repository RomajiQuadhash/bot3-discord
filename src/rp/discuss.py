"""Answer a plain question about the world from the notes, out of character.

No roleplay happens here. The notes that bear on the question are looked up
without the model (by the names the question uses, then by shared words), and
the model is asked to explain what those notes say and to admit what they do
not cover.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from rp import content
from rp.cast import _words, find_characters
from rp.content import RESTRICTED_TEXT
from rp.collate import _STOPWORDS, CANON_TEXT, WORLDS, _bullets, parse_sheet
from rp.docs import DocsStore, slugify

INSTRUCTIONS = (
    "You keep the reference notes for a roleplay server. Someone has asked a question about the "
    "setting or its characters. Answer it out of character, in plain prose, as an explanation of "
    "what the notes say. Use only the notes given below. Where they do not answer the question, or "
    "only partly, say so plainly instead of guessing or inventing. Say which character or world a "
    "fact belongs to when that is not obvious. Different versions of a character, such as one with "
    "a prefix on the name, are different characters: do not mix their facts. Do not roleplay, do "
    "not write dialogue or actions, and do not address the characters. Answer in at most {words} words."
)

# Words that shape a question without saying what it is about.
_ASKING = {
    "what", "who", "whom", "whose", "where", "when", "why", "how", "does", "do", "did", "can", "could",
    "would", "should", "will", "tell", "me", "us", "about", "know", "explain", "describe", "you", "your",
    "i", "we", "there", "any", "anything", "something", "much", "many", "more", "please", "like", "get",
    "got", "think", "say", "says", "said", "one", "ones", "thing", "things", "not", "no", "but", "so",
    "if", "than", "then", "also", "some", "all", "each", "other", "between",
}


@dataclass(frozen=True)
class Note:
    """One note, and where it is kept, so it can be found again to correct it."""

    source: str  # as shown to people: a character's name, "world X" or "the setting"
    file: str  # path inside the docs folder
    section: str  # "" for a paragraph of a description, which is not a note that can be edited
    text: str


@dataclass
class Found:
    text: str  # the notes, laid out for the prompt
    sources: list[str] = field(default_factory=list)  # what was drawn on, for the answer's footer
    notes: list[Note] = field(default_factory=list)  # every single note the model was shown


def _stem(word: str) -> str:
    # Enough to match "keys" with "key" and "storms" with "storm".
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _terms(text: str) -> set[str]:
    """The words of a text that say what it is about.

    A hyphenated name stays one word, as it does everywhere else, so a
    question about "Rook" does not pull in notes on "Robo-Rook".
    """
    return {
        _stem(w)
        for w in _words(text)
        if w not in _STOPWORDS and w not in _ASKING and (len(w) >= 3 or w.isdigit())
    }


def _body(sheet: str, limit: int) -> str:
    """A sheet without its title, with section headings turned into labels."""
    text = re.sub(r"\A\s*# .*\n", "", sheet)
    return re.sub(r"^## (.+)$", r"\1:", text, flags=re.MULTILINE).strip()[:limit].rstrip()


def _world_named(name: str, question: str) -> bool:
    # World names can be symbols and digits ("+2"), which word matching would blur.
    return bool(re.search(rf"(?<![\w+-]){re.escape(name)}(?!\w)", question, re.IGNORECASE))


def _file_units(docs: DocsStore, source: str, path, open_here: bool) -> list[Note]:
    """Every note in one file that may be used here, and each paragraph of its description."""
    if not path.exists():
        return []
    file = path.relative_to(docs.root).as_posix()
    units = []
    _, sections = parse_sheet(path.read_text(encoding="utf-8", errors="replace"))
    for section, body in sections.items():
        if section == WORLDS or (section == RESTRICTED_TEXT and not open_here):
            continue
        units += [Note(source, file, section, n) for n in _bullets(body) if open_here or not content.is_marked(n)]
        if section in (CANON_TEXT, RESTRICTED_TEXT):
            # A description is prose: search it a paragraph at a time.
            prose = "\n".join(line for line in body.splitlines() if not line.startswith("- "))
            units += [Note(source, file, "", " ".join(p.split())[:500]) for p in re.split(r"\n\s*\n", prose) if p.strip()]
    return units


def _units(docs: DocsStore, open_here: bool) -> list[Note]:
    """Every note on file that may be used here."""
    files = [("the setting", docs.root / "world.md")]
    files += [(f"world {name}", docs.root / "worlds" / f"{slugify(name)}.md") for name in docs.world_names()]
    files += [(name, docs.sheet_path(name)) for name in [*docs.character_names(), *docs.species_names()]]
    return [unit for source, path in files for unit in _file_units(docs, source, path, open_here)]


def gather(
    docs: DocsStore, question: str, limit_chars: int = 6000, scene_world: str = "", open_here: bool = False
) -> Found:
    """The notes that bear on a question, within a size the model can read quickly.

    In order: the premise, the full sheet of each character the question
    names, the notes on each world it names (or the world of the channel it
    was asked in), then single notes from anywhere that share its words.
    Notes marked restricted are left out unless `open_here` says the place
    the question was asked allows them.
    """
    parts: list[str] = []
    sources: list[str] = []
    shown: list[Note] = []
    room = limit_chars

    def shown_from(source: str, path, body: str) -> None:
        # Only the notes that survived the cut to size were seen by the model.
        shown.extend(
            n for n in _file_units(docs, source, path, open_here) if n.section and content.plain(n.text) in body
        )

    def add(heading: str, body: str) -> None:
        nonlocal room
        block = f"## {heading}\n{body}"
        parts.append(block)
        room -= len(block) + 2

    premise = docs.premise()
    if premise:
        add("The setting", premise[: min(1200, limit_chars // 5)])

    names = [*docs.character_names(), *docs.species_names()]
    named = [name for _, name in find_characters(names, question, docs.other_names())][:3]
    for name in named:
        share = max(int(limit_chars * 0.55) // len(named), 400)
        also = [old for old, sheet in docs.other_names().items() if sheet == name]
        known_as = f"Also goes by: {', '.join(also)}.\n" if also else ""
        sheet = docs.sheet_path(name).read_text(encoding="utf-8", errors="replace") if docs.sheet_path(name).exists() else ""
        body = _body(content.visible(sheet, open_here), min(share, max(room, 0)))
        add(f"Character: {name}", known_as + body)
        sources.append(name)
        shown_from(name, docs.sheet_path(name), body)

    worlds = [w for w in docs.world_names() if _world_named(w, question)]
    if not worlds and scene_world and docs.world_notes(scene_world):
        worlds = [scene_world]
    for world in worlds[:2]:
        if room > 300:
            body = _body(content.visible(docs.world_notes(world), open_here), min(int(limit_chars * 0.2), room))
            add(f"World: {world}", body)
            sources.append(f"world {world}")
            shown_from(f"world {world}", docs.root / "worlds" / f"{slugify(world)}.md", body)

    # Single notes from anywhere, ranked by the words they share with the
    # question. A word found in few notes says more than one found in many.
    wanted = _terms(question)
    units = [(unit, _terms(unit.text)) for unit in _units(docs, open_here)]
    seen_in: dict[str, int] = {}
    for _, words in units:
        for word in words & wanted:
            seen_in[word] = seen_in.get(word, 0) + 1
    covered = set(sources)
    ranked = sorted(
        (
            (sum(1 / math.sqrt(seen_in[w]) for w in words & wanted), unit)
            for unit, words in units
            if unit.source not in covered and words & wanted
        ),
        key=lambda item: -item[0],
    )
    lines: list[str] = []
    for _, unit in ranked[:40]:
        line = f"- [{unit.source}] {content.plain(unit.text)}"
        if len(line) + 1 > room - 40:
            break
        if line not in lines:
            lines.append(line)
            room -= len(line) + 1
            if unit.section:
                shown.append(unit)
            if unit.source not in sources:
                sources.append(unit.source)
    if lines:
        parts.append("## Other notes that may bear on the question\n" + "\n".join(lines))
    return Found("\n\n".join(parts), sources, shown)


GENERAL_AUDIENCE = (
    " This answer may be read by anyone on the server: keep it suitable for a general audience. "
    "Where the notes are explicit, say in a few neutral words that such material exists and move on."
)


def build_messages(
    question: str, found: Found, max_words: int = 150, general_audience: bool = False
) -> list[dict[str, str]]:
    notes = found.text or "(There are no notes on file yet.)"
    return [
        {"role": "system", "content": INSTRUCTIONS.format(words=max_words) + (GENERAL_AUDIENCE if general_audience else "")},
        {"role": "user", "content": f"Notes:\n\n{notes}\n\nQuestion: {question.strip()}"},
    ]


def footer(found: Found, limit: int = 8) -> str:
    """One small line saying what the answer was drawn from."""
    if not found.sources:
        return "Nothing on file matched the question; this is from the setting's premise alone."
    shown = ", ".join(found.sources[:limit])
    more = f" and {len(found.sources) - limit} more" if len(found.sources) > limit else ""
    return f"From the bot's notes on: {shown}{more}. If it is wrong, a moderator can fix the notes behind it with `/correct`."
