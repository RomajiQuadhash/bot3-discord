"""Turn server messages into world and character notes in the docs folder.

Two kinds of source are handled differently:

- "canon": channels where the server's own descriptions live. These are
  authoritative. Facts go under "Canon notes", and when a batch is about a
  single character its text is also kept word for word under
  "Canon description", so the model later reads the owner's own wording.
- "lore": roleplay channels. Only durable facts are kept, under
  "Observed in roleplay", and they never overwrite canon.

This module knows nothing about Discord: it takes plain SourceMessage objects,
so it can be exercised with made-up transcripts.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

from rp import content
from rp.cast import find_characters, fold, mention_position, names_kind, same_character, same_name
from rp.content import RESTRICTED_TEXT
from rp.docs import is_person
from rp.docs import DocsStore, add_alias, alias_key, other_names, read_aliases, slugify
from rp.rules import Rule, normalise
from services.llm import ChatBackend, GenParams

logger = logging.getLogger(__name__)

WORLDS = "Worlds"
OWNER_NOTES = "Owner's notes"
CANON_TEXT = "Canon description"
CANON_NOTES = "Canon notes"
OBSERVED = "Observed in roleplay"
# Order matters twice: it is the order in the file, and when a sheet has to be
# cut to fit a prompt it is cut from the end. The owner's own notes come first.
SECTION_ORDER = [WORLDS, OWNER_NOTES, CANON_TEXT, RESTRICTED_TEXT, CANON_NOTES, OBSERVED]

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "characters": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "facts": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["name", "facts"],
            },
        },
        "world": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["characters", "world"],
}

COMMON_RULES = """\
Rules:
- Each fact is one complete sentence that makes sense on its own and names who or what it is about.
- Keep specifics: appearance, personality, way of speaking, abilities and limits, relationships, \
history, possessions, and which outside story a character is a copy of.
- World facts cover places, rules of the setting, factions, technology and past events, and \
only when the text states them about the world itself. What a character believes, or the story \
a character comes from, is a fact about that character, not about the world.
- Use each character's full name exactly as written. Different versions of a character are \
different characters: a prefix, suffix or extra word that marks a version ("Robo-Ada", \
"Old Ada") is part of the name, so never shorten it or merge it with the plain name.
- A species or kind of creature is not a character. Report an individual under their own \
name, with what kind they are as one of their facts. Use the kind's name for an entry only for \
what the text says of the whole kind.
- Never write "this world", "here" or "this process": name the world, the place or the thing, \
so that the fact still makes sense when read on its own somewhere else.
- One entry is one character. When the text speaks of two characters together, report each \
under their own name, never as a pair such as "Ada and Bram".
- The person who posted a line is not its subject. Report a character only when the text \
itself names or describes them.
- State only what the text says. Do not infer, interpret or guess: no "suggesting", "implying", \
"likely", "presumably". If the text does not say it, leave it out.
- Lines marked [player] were posted by a person; the poster is not a character. Lines marked \
[character] were posted in the voice of the named character.
- If the first line names a world, the text belongs to that world: world facts you report \
are facts about that world.
- Answer with JSON only: {"characters": [{"name": "...", "facts": ["..."]}], "world": ["..."]}"""

INSTRUCTIONS = {
    "canon": (
        "You keep reference notes for a roleplay server. The text below was written by the "
        "server's owner to describe the setting and its characters, and it is authoritative. "
        "Extract every durable detail, thoroughly.\n\n" + COMMON_RULES
    ),
    "lore": (
        "You keep reference notes for a roleplay server. The text below is roleplay between "
        "players. Extract only facts that would still matter in a later scene: lasting traits, "
        "relationships, possessions, places and events with consequences. Ignore moment-to-moment "
        "actions and small talk. If nothing durable was established, return empty lists. A few "
        "solid facts are better than many weak ones.\n\n" + COMMON_RULES
    ),
}

CONSOLIDATE_INSTRUCTIONS = (
    "Below is a list of notes about one subject from a roleplay server. Rewrite it as a shorter "
    "list: merge duplicates and near-duplicates, keep every distinct specific detail, drop nothing "
    "that is unique, and where two notes conflict keep the later one. Each note stays one complete "
    'sentence. Answer with JSON only: {"facts": ["..."]}'
)
SPLIT_INSTRUCTIONS = (
    "Below is one long note about {subject}, from the reference notes of a roleplay server. It holds "
    "several facts. Rewrite it as a list of notes with one fact to a note. Each note is one complete "
    "sentence that makes sense on its own and names who or what it is about: never begin a note with "
    '"He", "She", "They" or "It". Keep every detail, in the words of the note, and add nothing that it '
    'does not say. Answer with JSON only: {{"facts": ["..."]}}'
)
SORT_INSTRUCTIONS = (
    "You are tidying reference notes for a roleplay server. Two characters share a name: "
    "{plain}, and {versioned}, who is a different version of that character with a separate "
    "life. Some notes were filed under {plain} by mistake when they are really about "
    "{versioned}. You are given notes known to be about {versioned}, then the numbered notes "
    "filed under {plain}. List the numbers of the notes filed under {plain} that are really "
    "about {versioned}. Pick a note only when it clearly belongs with the known notes about "
    '{versioned}; when unsure, leave it out. Answer with JSON only: {{"move": [numbers]}}'
)
REVIEW_INSTRUCTIONS = (
    "You are checking reference notes for a roleplay server. Every note below is filed under "
    "the character {name}. A few may have been filed there by mistake. A note belongs to {name} "
    "if it describes them, something they did, said, own or want, or their relationship with "
    "someone else. A note is misplaced only if its subject is clearly a different character, or "
    "it is a general fact about the setting that says nothing about {name}. Different versions "
    "of a character, such as one with a prefix on the name, are different characters. List only "
    "the misplaced notes, each with who it is about: one of the names offered, or \"setting\". "
    "When unsure, leave the note out. Most notes are where they should be. "
    'Answer with JSON only: {{"misplaced": [{{"note": 3, "about": "Name"}}]}}'
)
CONTENT_INSTRUCTIONS = (
    "You are sorting reference notes for a roleplay server by content level, so that some can be "
    "kept out of general channels. An item is restricted if it contains {means}. Judge each item "
    "by what it actually says, not by who it is about or what it might lead to. Items that only "
    "mention romance, relationships, injury, death or conflict, without explicit detail, are not "
    "restricted. Item 0, when there is one, is a longer description: it is restricted if any part "
    "of it is. List the numbers of the restricted items. If none are, give an empty list. "
    'Answer with JSON only: {{"restricted": [2, 5]}}'
)
SPECIES_INSTRUCTIONS = (
    "You are reading reference notes from a roleplay server. List every species or kind of creature or "
    "people that the notes mention: what someone or something is, not who they are. Include kinds from "
    "published games, shows, films and books, such as each Pokemon species named, elves, androids or "
    "dragons, as well as kinds invented for this setting. Give each name once, in the singular, spelled "
    "as in the notes. Do not list the names or nicknames of individuals, places, worlds, organisations, "
    "objects, jobs, ranks or titles. If the notes mention none, give an empty list. "
    'Answer with JSON only: {"species": ["..."]}'
)
SPECIES_SCHEMA = {
    "type": "object",
    "properties": {"species": {"type": "array", "items": {"type": "string"}}},
    "required": ["species"],
}
# The list a person reviews, in the docs folder: one presumed species per line.
SPECIES_FILE = "species-candidates.txt"
CONTENT_SCHEMA = {
    "type": "object",
    "properties": {"restricted": {"type": "array", "items": {"type": "integer"}}},
    "required": ["restricted"],
}
# How much of a long description the model is shown when judging it, and how
# many notes it is given at a time.
CONTENT_DESCRIPTION_CHARS = 4000
CONTENT_BATCH = 30

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "misplaced": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"note": {"type": "integer"}, "about": {"type": "string"}},
                "required": ["note", "about"],
            },
        }
    },
    "required": ["misplaced"],
}
SORT_SCHEMA = {
    "type": "object",
    "properties": {"move": {"type": "array", "items": {"type": "integer"}}},
    "required": ["move"],
}
CONSOLIDATE_SCHEMA = {
    "type": "object",
    "properties": {"facts": {"type": "array", "items": {"type": "string"}}},
    "required": ["facts"],
}


_BRACKETED = re.compile(r"[\(\[\{<\u3014\u3010\u300c\u300e][^\)\]\}>\u3015\u3011\u300d\u300f]*[\)\]\}>\u3015\u3011\u300d\u300f]")
_TAG_SEPARATOR = re.compile(r"\s+[|/~@\u2022\u00b7\u2014\u2013-]\s+")


def base_name(name: str, players: set[str] = frozenset()) -> str:
    """A character's name without the tag that says who is playing them.

    On many servers a name is posted as "Rook (pat)", "Rook | pat" or
    "Rook - pat". The tag is about the player, not the character, so it is
    dropped: anything in brackets, and anything after a spaced separator. A
    hyphen inside a word ("Jean-Luc", "Robo-Ada") is not a separator. If the
    part before a separator is itself a known player's name, the character's
    name is taken to be the part after it.
    """
    stripped = " ".join(_BRACKETED.sub(" ", name).split())
    parts = [p.strip() for p in _TAG_SEPARATOR.split(stripped) if p.strip()]
    if not parts:
        return name.strip()
    known = {fold(p).strip() for p in players}
    if len(parts) > 1 and fold(parts[0]) in known and fold(parts[1]) not in known:
        return parts[1]
    return parts[0]


def match_sheet(name: str, known: list[str], kinds: list[str] | tuple[str, ...] = ()) -> str | None:
    """The existing sheet a name belongs to, if any.

    The same name apart from a title always matches. A short form also
    matches its one longer form ("Rook" and "Rook Blackwood"), but only when
    there is exactly one candidate. A hyphenated name is a single word, so a
    prefixed version ("Robo-Rook") never matches the plain name.

    `kinds` are sheets for a species. A longer name never falls to one of
    those: "Moss the Marsh Hound" is a character, not the Marsh Hound sheet.
    """
    for existing in known:
        if slugify(existing) == slugify(name) or same_name(existing, name):
            return existing
    species = {alias_key(kind) for kind in kinds}
    loose = [existing for existing in known if alias_key(existing) not in species and same_character(existing, name)]
    return loose[0] if len(loose) == 1 else None


_JOINER = re.compile(r"\s+(?:and|&|\+)\s+", re.IGNORECASE)
# What a piece of a joined name starts with when it is not a name: "Ada and her crew".
_NOT_A_NAME = {
    "the", "a", "an", "his", "her", "their", "its", "my", "your", "our", "some", "other", "others",
    "co", "company", "friends", "crew", "family", "everyone", "all", "more", "sons", "daughters",
}


def joint_parts(name: str, single: tuple[str, ...] | list[str] = ()) -> list[str]:
    """The separate characters in a name such as "Ada and Bram", or [] when it is one name.

    A name counts as several only when it is joined by "and", "&" or "+" and
    every piece reads as a name of its own. "Beauty and the Beast" and
    "Captain Ada and her crew" stay whole, and so does any name listed in
    `single`, which is the owner's list of names that are one character.
    """
    name = " ".join(name.split())
    if not _JOINER.search(name) or alias_key(name) in {alias_key(s) for s in single}:
        return []
    pieces = [p.strip(" ,") for joined in _JOINER.split(name) for p in re.split(r",\s+", joined)]
    pieces = [p for p in pieces if p]
    for piece in pieces:
        first = piece.split()[0]
        if not (first[:1].isupper() or first[:1].isdigit()) or fold(first) in _NOT_A_NAME:
            return []
    unique = list(dict.fromkeys(pieces))
    return unique if len(unique) > 1 else []


def in_world(fact: str, world: str) -> str:
    """A fact that says which world it holds in, for filing somewhere that is not that world's own notes."""
    if not world:
        return fact
    fact = re.sub(r"\b(?:this|that|the current) world\b", world, fact, flags=re.IGNORECASE)
    if fold(world) in fold(fact):
        return fact
    mark = content.MARK if content.is_marked(fact) else ""
    return f"{mark}In {world}: {content.plain(fact)}"


def split_facts(parts: list[str], facts: list[str]) -> dict[str, list[str]]:
    """Share out the notes taken for several characters at once.

    A note goes to whichever of them it names. One that names none of them,
    such as "They share a house.", is about all of them.
    """
    shared: dict[str, list[str]] = {part: [] for part in parts}
    for fact in facts:
        named = [part for part in parts if mention_position(part, fact) >= 0]
        for part in named or parts:
            shared[part].append(fact)
    return shared


@dataclass
class Review:
    """What a person left in the list of presumed species.

    `species` pairs each species with any other names for the same kind
    ("Marsh Hound = Mire Dog"). `words` are names that are neither a species
    nor a character ("word: gullwise").
    """

    species: list
    words: list


def parse_review(text: str) -> Review:
    species: dict[str, tuple[str, list[str]]] = {}
    words: dict[str, str] = {}
    for line in text.splitlines():
        line = " ".join(line.split("#")[0].split())
        if not line:
            continue
        label, colon, rest = line.partition(":")
        if colon and label.strip().lower() in ("word", "words", "term", "not a character"):
            for name in rest.split(","):
                if name.strip():
                    words.setdefault(alias_key(name), " ".join(name.split()))
            continue
        names = [" ".join(n.split()) for n in line.split("=") if n.strip()]
        if names:
            kept = species.setdefault(alias_key(names[0]), (names[0], []))
            kept[1].extend(n for n in names[1:] if alias_key(n) != alias_key(names[0]) and n not in kept[1])
    return Review(list(species.values()), list(words.values()))


@dataclass(frozen=True)
class SourceMessage:
    id: int
    source: str  # channel or thread name, for the transcript header
    author: str
    text: str
    is_proxy: bool = False  # posted through a character-proxy webhook
    world: str = ""  # the world (channel group) this was posted in, if any
    channel: int = 0  # the ID of that channel or thread: names repeat across channel groups, IDs do not


# --- sheet files ------------------------------------------------------------
def parse_sheet(text: str) -> tuple[str, dict[str, str]]:
    """Split a sheet into its title and its '## ' sections, in file order."""
    title = ""
    sections: dict[str, str] = {}
    current: str | None = None
    preamble: list[str] = []
    for line in text.splitlines():
        if line.startswith("# ") and not title and current is None:
            title = line[2:].strip()
        elif line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, "")
        elif current is None:
            preamble.append(line)
        else:
            sections[current] += line + "\n"
    # Text a person wrote straight under the title counts as canon description.
    loose = "\n".join(preamble).strip()
    if loose:
        sections[CANON_TEXT] = (loose + "\n\n" + sections.get(CANON_TEXT, "")).strip()
    return title, {name: body.strip() for name, body in sections.items()}


def render_sheet(title: str, sections: dict[str, str]) -> str:
    ordered = [s for s in SECTION_ORDER if sections.get(s)]
    ordered += [s for s in sections if s not in SECTION_ORDER and sections[s]]
    parts = [f"# {title}"] + [f"## {name}\n\n{sections[name]}" for name in ordered]
    return "\n\n".join(parts) + "\n"


def merge_rebuilt(live: dict[str, str], rebuilt: dict[str, str], observed: bool = False) -> dict[str, str]:
    """A live sheet's sections with its canon replaced by a rebuild's.

    With `observed`, for a rebuild that read the roleplay again as well, the
    notes seen in roleplay are replaced too.

    Only what comes from the description channels is replaced: the
    description and the canon notes. Roleplay notes, the owner's notes and
    anything else in the sheet stay as they are.

    The rebuilt notes come back unmarked. A note that was restricted before,
    by the model's judgement or by hand, and comes back word for word is
    restricted still: the model does not look twice at text it has judged,
    so nothing else would mark it again. Likewise a description that had
    been held back entirely stays held back.
    """
    sections = dict(live)
    for section in (CANON_TEXT, RESTRICTED_TEXT, CANON_NOTES, *((OBSERVED,) if observed else ())):
        sections.pop(section, None)
        if rebuilt.get(section):
            sections[section] = rebuilt[section]
    for section in (CANON_NOTES, *((OBSERVED,) if observed else ())):
        was_marked = {content.plain(n) for n in _bullets(live.get(section, "")) if content.is_marked(n)}
        if was_marked and sections.get(section):
            sections[section] = "\n".join(
                f"- {content.mark(n) if content.plain(n) in was_marked else n}" for n in _bullets(sections[section])
            )
    if live.get(RESTRICTED_TEXT) and not live.get(CANON_TEXT) and sections.get(CANON_TEXT):
        sections[RESTRICTED_TEXT] = (sections.get(RESTRICTED_TEXT, "") + "\n\n" + sections.pop(CANON_TEXT)).strip()
    if rebuilt.get(WORLDS) and not sections.get(WORLDS):
        sections[WORLDS] = rebuilt[WORLDS]
    return sections


def _bullets(body: str) -> list[str]:
    return [line[2:].strip() for line in body.splitlines() if line.startswith("- ")]


def _tokens(fact: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", fact.lower()))


_STOPWORDS = {
    "a", "an", "the", "of", "to", "in", "on", "at", "for", "and", "or", "is", "are", "was",
    "were", "has", "have", "had", "be", "been", "by", "with", "as", "that", "this", "it", "its",
    "his", "her", "their", "they", "them", "he", "she", "who", "which", "s", "from", "into",
}
# A model that was told to report only what the text says still tacks guesses
# onto facts. Cut the guess off; drop the fact if nothing solid is left.
_SPECULATION = re.compile(
    r"[,;]?\s*\b(suggesting|implying|indicating|hinting|presumably|possibly|perhaps|likely|"
    r"which (suggests|implies|indicates|may|might|could)|(may|might|could) (be|indicate|suggest))\b.*",
    re.IGNORECASE,
)


def _content_words(fact: str) -> set[str]:
    # The restricted mark is not part of what a note says: two notes that
    # differ only by it are the same note.
    return _tokens(content.plain(fact)) - _STOPWORDS


def clean_fact(fact: str) -> str:
    """Normalise whitespace and strip a trailing guess from a fact."""
    return _SPECULATION.sub("", " ".join(str(fact).split())).strip(" ,;")


def merge_facts(existing: list[str], new: list[str]) -> tuple[list[str], int]:
    """Append facts that are not already present, exactly or nearly.

    Two facts count as the same when most of the content words of the shorter
    one appear in the other, which catches rewordings of one statement.
    """
    merged = list(existing)
    seen = [_content_words(f) for f in merged]
    added = 0
    for fact in new:
        fact = clean_fact(fact)
        words = _content_words(fact)
        # "Null is quiet." is a real fact; only one-word scraps are dropped.
        if len(words) < 2:
            continue
        if any(len(words & s) / min(len(words), len(s)) >= 0.75 for s in seen if s):
            continue
        merged.append(fact)
        seen.append(words)
        added += 1
    return merged, added


def _complete_json(text: str) -> str:
    """The JSON object in `text`, closed off properly if it was cut short.

    An answer that hits the token cap stops mid-string. Everything up to the
    last complete list item or closed bracket is still good, so keep that and
    close whatever was left open.
    """
    start = text.find("{")
    if start < 0:
        return ""
    stack: list[str] = []
    in_string = escaped = False
    good_end, good_stack = -1, []
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
                if stack and stack[-1] == "[":  # a finished item of a list
                    good_end, good_stack = i + 1, list(stack)
        elif ch == '"':
            in_string = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]" and stack:
            stack.pop()
            good_end, good_stack = i + 1, list(stack)
            if not stack:
                return text[start : i + 1]
    if good_end < 0:
        return ""
    return text[start:good_end] + "".join("}" if c == "{" else "]" for c in reversed(good_stack))


def parse_json_reply(text: str) -> dict:
    """Parse a model's JSON answer, tolerating code fences, stray prose or a cut-off end."""
    try:
        data = json.loads(_complete_json(text))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def chunk_messages(messages: list[SourceMessage], max_chars: int) -> list[list[SourceMessage]]:
    chunks: list[list[SourceMessage]] = []
    current: list[SourceMessage] = []
    size = 0
    for msg in messages:
        if current and size + len(msg.text) > max_chars:
            chunks.append(current)
            current, size = [], 0
        current.append(msg)
        size += len(msg.text) + 20
    if current:
        chunks.append(current)
    return chunks


def transcript(
    messages: list[SourceMessage], max_chars: int, rule: Rule = Rule(), kinds: list[str] | tuple[str, ...] = (),
    words: list[str] | tuple[str, ...] = (), people: list[str] | tuple[str, ...] = (),
) -> str:
    first = messages[0]
    world = rule.world or first.world
    lines = [f"(from: {first.source}" + (f", in the world: {world})" if world else ")")]
    if kinds:
        lines.append(
            f"(These are kinds of creature or people in this setting, not characters: {', '.join(kinds)}. "
            "An individual of a kind is reported under their own name. Only what is true of the whole "
            "kind is reported under the kind's name.)"
        )
    if words:
        lines.append(
            f"(These are words used in this setting, not characters: {', '.join(words)}. "
            "Never report one of them as a character.)"
        )
    if people:
        lines.append(
            f"(These are people who write here, not characters: {', '.join(people)}. Never report one of them "
            "as a character. What their characters do is reported under the character's own name.)"
        )
    if rule.character_prefix:
        lines.append(
            f'(Every character named here is the "{rule.character_prefix}" version of that character, '
            "a different character from the plain-named one.)"
        )
    if rule.only == "world":
        lines.append("(This text is lore about the setting. Report world facts only, and no characters.)")
    if rule.names:
        lines.append(
            "(" + " ".join(
                f'Here "{old}" is one individual, a character, to be reported under the name "{new}".'
                for old, new in rule.names.items()
            ) + ")"
        )
    if rule.note:
        lines.append(f"(Note from the server owner: {rule.note})")
    for msg in messages:
        tag = "[character]" if msg.is_proxy else "[player]"
        lines.append(f"{tag} {msg.author}: {msg.text[:max_chars]}")
    return "\n".join(lines)


class Collator:
    def __init__(self, docs: DocsStore, llm: ChatBackend, cfg) -> None:
        self.docs = docs
        self.llm = llm
        self.cfg = cfg  # the [collate] settings section
        self._checkpoint_path = docs.root / "state" / "checkpoint.json"
        # Where the tidy report and the source log are written. The same as the
        # docs folder unless this collator is working on a side copy.
        self.log_root = docs.root
        self.last_world_facts: list[str] = []

    # --- checkpoint ---------------------------------------------------------
    def checkpoint(self) -> dict[str, int]:
        if not self._checkpoint_path.exists():
            return {}
        return json.loads(self._checkpoint_path.read_text(encoding="utf-8"))

    def save_checkpoint(self, source_id: int, last_message_id: int) -> None:
        data = self.checkpoint()
        data[str(source_id)] = last_message_id
        self._checkpoint_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # --- model calls --------------------------------------------------------
    async def _ask(self, instructions: str, content: str, schema: dict) -> tuple[dict, bool]:
        """The model's parsed answer, and whether it was cut off at the token cap."""
        result = await self.llm.chat(
            [{"role": "system", "content": instructions}, {"role": "user", "content": content}],
            GenParams(
                max_tokens=self.cfg.max_tokens,
                temperature=0.2,
                top_p=0.9,
                repeat_penalty=1.0,
                json_schema=schema,
            ),
        )
        data = parse_json_reply(result.text)
        if not data:
            logger.warning("Could not read the model's answer for a batch (%d tokens)", result.completion_tokens)
        return data, result.truncated

    async def extract(
        self, messages: list[SourceMessage], kind: str, rule: Rule = Rule()
    ) -> tuple[dict, bool]:
        # Species the owner has marked, where this text names them: said outright,
        # so that one of a kind is not reported as though the kind were its name.
        text = " ".join([messages[0].source, *(m.text for m in messages)])
        # Not the names this channel's rule says are an individual here.
        here = {alias_key(old) for old in rule.names}
        kinds = [k for k in self.docs.kind_names() if alias_key(k) not in here and names_kind(k, text)][:8]
        words = [w for w in self.docs.words() if mention_position(w, text) >= 0][:8]
        posted = " ".join([text, *(m.author for m in messages)])
        people = [p for p in self.docs.confirmed_people() if mention_position(p, posted) >= 0][:8]
        data, cut_off = await self._ask(
            INSTRUCTIONS[kind], transcript(messages, self.cfg.chunk_chars, rule, kinds, words, people), EXTRACT_SCHEMA
        )
        characters = [
            c
            for c in data.get("characters", [])
            if isinstance(c, dict) and str(c.get("name", "")).strip() and c.get("facts")
        ]
        world = [str(f) for f in data.get("world", []) if isinstance(f, str)]
        return {"characters": characters, "world": world}, cut_off

    # --- writing docs -------------------------------------------------------
    def _resolve_name(self, name: str) -> str:
        """Map a name onto an existing sheet when it clearly means the same character."""
        name = " ".join(name.split())
        # A name the owner merged into another sheet keeps going to that sheet.
        aliases = {alias_key(old): sheet for old, sheet in read_aliases(self.log_root).items()}

        def merged(name: str) -> str | None:
            # Follow A -> B -> C, for a sheet that was itself merged on later.
            seen, target = set(), aliases.get(alias_key(name))
            while target and alias_key(target) in aliases and alias_key(target) not in seen:
                seen.add(alias_key(target))
                target = aliases[alias_key(target)]
            return target

        if merged(name):
            return merged(name)
        if self.cfg.ignore_name_tags:
            # "Rook (pat)" is Rook: the tag names the player, not the character.
            name = base_name(name, self.players())
            if merged(name):
                return merged(name)
        # A species' own name stays the species; a longer name that contains it is someone else.
        for kind in self.docs.species():
            if slugify(kind) == slugify(name) or same_name(kind, name):
                return kind
        return match_sheet(name, self.docs.character_names()) or name

    def _one_character(self) -> list[str]:
        """Names joined by "and" that the owner says are one character."""
        return list(getattr(self.cfg, "joint_names", []) or [])

    def _separate(self, characters: list[dict]) -> list[dict]:
        """Turn an entry for several characters at once into one entry each."""
        apart: dict[str, dict] = {}
        for character in characters:
            parts = joint_parts(character["name"], self._one_character())
            shares = split_facts(parts, character["facts"]) if parts else {character["name"]: character["facts"]}
            for name, facts in shares.items():
                if not facts:
                    continue
                entry = apart.setdefault(alias_key(name), {"name": name, "facts": []})
                entry["facts"] += [f for f in facts if f not in entry["facts"]]
        return list(apart.values())

    def joint_sheets(self) -> list[tuple[Path, str, list[str]]]:
        """Sheets on file that are filed under several characters' names at once."""
        found = []
        for path in sorted((self.docs.root / "characters").glob("*.md")):
            title, _ = parse_sheet(path.read_text(encoding="utf-8"))
            parts = joint_parts(title, self._one_character())
            if parts:
                found.append((path, title, parts))
        return found

    def split_joint_sheets(self) -> list[tuple[str, list[str]]]:
        """Take apart every sheet that is filed under several characters' names. Uses no model.

        Each note goes to the character it names, and to all of them when it
        names none. A description is copied to each. The old sheet is set
        aside, not deleted. Returns (old title, the sheets it went to).
        """
        done = []
        root = self.docs.root
        for path, title, parts in self.joint_sheets():
            _, sections = parse_sheet(path.read_text(encoding="utf-8"))
            others = [n for n in self.docs.character_names() if alias_key(n) != alias_key(title)]
            # Each part goes to its own sheet if there is one, and never back to this one.
            targets = {part: match_sheet(part, others) or part for part in parts}
            moved: dict[str, list[str]] = {}
            for section, body in sections.items():
                if section == WORLDS:
                    continue
                notes = _bullets(body)
                if notes:
                    for part, share in split_facts(parts, notes).items():
                        name = targets[part]
                        target = root / "characters" / f"{slugify(name)}.md"
                        for note in share:
                            self._move_note(note, section, title, target, name, "the sheet was for several characters")
                            moved.setdefault(target.relative_to(root).as_posix(), []).append(note)
                elif body.strip():
                    for name in targets.values():
                        target = root / "characters" / f"{slugify(name)}.md"
                        there_title, there = parse_sheet(target.read_text(encoding="utf-8")) if target.exists() else ("", {})
                        if body.strip() not in there.get(section, ""):
                            there[section] = (there.get(section, "") + "\n\n" + body.strip()).strip()
                            target.write_text(render_sheet(there_title or name, there), encoding="utf-8")
            for name in targets.values():
                for world in _bullets(sections.get(WORLDS, "")):
                    self._note_world(root / "characters" / f"{slugify(name)}.md", world)
            # Where each note came from follows it to its new sheet.
            self._follow_origin(path.relative_to(root).as_posix(), moved)
            aside = root / "_superseded" / f"{time.strftime('%Y-%m-%d-%H%M')}-split"
            aside.mkdir(parents=True, exist_ok=True)
            path.rename(aside / path.name)
            self._report(f"- Split **{title}** into " + " and ".join(f"**{n}**" for n in targets.values()))
            done.append((title, list(targets.values())))
        return done

    def other_names(self) -> dict[str, str]:
        """Merged-away names that still mean a character here: {old name: sheet}."""
        return other_names(self.log_root, self.docs.character_names())

    def _names_them(self, name: str, note: str, also: dict[str, str]) -> bool:
        """Whether a note names this character, by their own name or one merged into it."""
        mine = [name, *(old for old, sheet in also.items() if sheet == name)]
        return any(mention_position(n, note) >= 0 for n in mine)

    def players(self) -> set[str]:
        """Names of the people who post on the server, as collected while reading."""
        path = self.log_root / "state" / "players.json"
        return set(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else set()

    async def _add_facts(
        self, path: Path, title: str, section: str, facts: list[str], origin: dict | None = None
    ) -> int:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        old_title, sections = parse_sheet(text)
        # A note a person removed from this file is not filed there again.
        facts = self._without_rejected(path, facts)
        # Roleplay that merely repeats canon adds nothing: compare against the
        # canon notes too, then keep only this section's own entries.
        canon = _bullets(sections.get(CANON_NOTES, "")) if section == OBSERVED else []
        merged, added = merge_facts(canon + _bullets(sections.get(section, "")), facts)
        merged = merged[len(canon):]
        if not added:
            return 0
        self._record_origin(path, section, merged[-added:], origin)
        if len(merged) > self.cfg.consolidate_above:
            merged = await self._consolidate(merged)
        sections[section] = "\n".join(f"- {fact}" for fact in merged)
        path.write_text(render_sheet(old_title or title, sections), encoding="utf-8")
        return added

    async def _consolidate(self, facts: list[str]) -> list[str]:
        """Have the model merge duplicates in a long list of notes.

        Restricted notes and the rest are condensed apart. Given together,
        the model would be free to fold a restricted note into an open one,
        or to drop the mark, and what it wrote back would be taken as it is.
        """
        open_notes = [f for f in facts if not content.is_marked(f)]
        restricted = [content.plain(f) for f in facts if content.is_marked(f)]
        result: list[str] = []
        for group, marked in ((open_notes, False), (restricted, True)):
            # A handful of notes is not worth a model call.
            shorter = await self._condense(group) if len(group) > 8 else group
            result += [content.mark(f) if marked else content.plain(f) for f in shorter]
        return result

    async def _condense(self, facts: list[str]) -> list[str]:
        data, _ = await self._ask(
            CONSOLIDATE_INSTRUCTIONS, "\n".join(f"- {f}" for f in facts), CONSOLIDATE_SCHEMA
        )
        shorter = [str(f).strip() for f in data.get("facts", []) if str(f).strip()]
        # Keep the original list if the model returned something implausibly small.
        return shorter if len(shorter) >= len(facts) // 4 else facts

    # --- long notes ---------------------------------------------------------
    def too_long(self, fact: str) -> bool:
        """Whether a note is long enough to hold several facts. 0 in the settings turns this off."""
        limit = int(getattr(self.cfg, "split_notes_over", 0) or 0)
        return limit > 0 and len(content.plain(fact)) > limit

    async def split_note(self, subject: str, fact: str) -> list[str]:
        """One long note as several, one fact to each; or the note as it was if the model's answer cannot be trusted.

        The answer is kept only if it is complete, is more than one note, is
        about as long as the note it came from, and is made of that note's
        words: a model asked to rewrite will sometimes cut, and sometimes
        invent.
        """
        plain = content.plain(clean_fact(fact))
        data, cut_off = await self._ask(SPLIT_INSTRUCTIONS.format(subject=subject or "the setting"), plain, CONSOLIDATE_SCHEMA)
        parts = list(dict.fromkeys(clean_fact(f) for f in data.get("facts", []) if isinstance(f, str) and clean_fact(f)))
        said, had = set().union(*map(_content_words, parts)) if parts else set(), _content_words(plain)
        sound = (
            not cut_off and len(parts) >= 2
            and 0.6 * len(plain) <= sum(map(len, parts)) <= 1.6 * len(plain)
            # Every part is made of the note's own words, and between them they keep most of it.
            and all(len(_content_words(part) - had) <= 0.3 * len(_content_words(part)) for part in parts)
            and len(had - said) <= 0.25 * len(had)
        )
        if not sound:
            return [fact]
        return [content.mark(part) if content.is_marked(fact) else part for part in parts]

    async def split_long(self, subject: str, facts: list[str]) -> list[str]:
        """These notes, with any long one among them split into single facts."""
        result: list[str] = []
        for fact in facts:
            result += await self.split_note(subject, fact) if self.too_long(fact) else [fact]
        return result

    def _split_tried(self) -> set[str]:
        path = self.log_root / "state" / "split-tried.json"
        return set(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else set()

    def long_notes(self) -> list[tuple[Path, str, str]]:
        """The long notes on file that the bot took and has not tried to split: (file, section, note)."""
        tried = self._split_tried()
        found = []
        for path in self._note_files():
            sections = parse_sheet(path.read_text(encoding="utf-8"))[1]
            found += [
                (path, section, note)
                for section in (CANON_NOTES, OBSERVED) for note in _bullets(sections.get(section, ""))
                if self.too_long(note) and self._fingerprint(note) not in tried
            ]
        return found

    async def split_on_file(self, path: Path, section: str, note: str) -> int:
        """Split one long note on a sheet into single facts, in its place. Returns how many it became, or 0."""
        title = parse_sheet(path.read_text(encoding="utf-8"))[0]
        parts = await self.split_note(title, note)
        # Neither the note nor what it became is tried again: a part can still be long.
        tried = self._split_tried() | {self._fingerprint(text) for text in [note, *parts]}
        (self.log_root / "state" / "split-tried.json").write_text(json.dumps(sorted(tried)), encoding="utf-8")
        if parts == [note]:
            return 0
        # The sheet is read again: the model took a while, and a person may have changed it meanwhile.
        title, sections = parse_sheet(path.read_text(encoding="utf-8"))
        notes = _bullets(sections.get(section, ""))
        if note not in notes:
            return 0
        at = notes.index(note)
        notes[at:at + 1] = [part for part in parts if part not in notes]
        sections[section] = "\n".join(f"- {n}" for n in notes)
        path.write_text(render_sheet(title, sections), encoding="utf-8")
        # Each part came from where the whole did.
        file, log = path.relative_to(self.docs.root).as_posix(), self.log_root / "state" / "provenance.jsonl"
        if log.exists():
            origins = [entry for entry in map(json.loads, filter(str.strip, log.read_text(encoding="utf-8").splitlines()))
                       if entry.get("file") == file and content.plain(entry.get("fact", "")) == content.plain(note)]
            with open(log, "a", encoding="utf-8") as fh:
                for entry in origins[-1:]:
                    for part in parts:
                        fh.write(json.dumps({**entry, "fact": part}, ensure_ascii=False) + "\n")
        self._report(f"- Split a note on **{title}** into {len(parts)}: " + " | ".join(parts))
        return len(parts)

    def _without_rejected(self, path: Path, facts: list[str]) -> list[str]:
        rejected_file = self.log_root / "state" / "rejected.jsonl"
        if not rejected_file.exists():
            return facts
        file = path.relative_to(self.docs.root).as_posix()
        refused = [
            _content_words(entry["fact"])
            for entry in map(json.loads, filter(str.strip, rejected_file.read_text(encoding="utf-8").splitlines()))
            if entry["file"] == file
        ]
        return [f for f in facts if not self._restates(f, refused)] if refused else facts

    def _record_origin(self, path: Path, section: str, facts: list[str], origin: dict | None) -> None:
        """Keep a private log of which channel each note came from.

        With it, a later correction can find every note a channel produced.
        """
        if not origin:
            return
        log = self.log_root / "state" / "provenance.jsonl"
        with open(log, "a", encoding="utf-8") as fh:
            for fact in facts:
                entry = {"file": path.relative_to(self.docs.root).as_posix(), "section": section, "fact": fact}
                fh.write(json.dumps({**entry, **origin}, ensure_ascii=False) + "\n")

    def scrub_canon_text(self, messages: list[SourceMessage]) -> int:
        """Take these messages' word-for-word text back out of every character sheet.

        Used when a channel is read again under a new rule: text that was
        attached to the wrong character is removed before the batch is refiled.
        """
        wanted = [m.text.strip() for m in messages if len(m.text.strip()) >= 20]
        removed = 0
        for path in (self.docs.root / "characters").glob("*.md"):
            title, sections = parse_sheet(path.read_text(encoding="utf-8"))
            changed = False
            for section in (CANON_TEXT, RESTRICTED_TEXT):
                body = sections.get(section, "")
                cleaned = body
                for text in wanted:
                    cleaned = cleaned.replace(text, "")
                if cleaned != body:
                    changed = True
                    sections[section] = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
            if changed:
                removed += 1
                path.write_text(render_sheet(title, sections), encoding="utf-8")
        return removed

    def _add_canon_text(
        self, name: str, messages: list[SourceMessage], section: str = CANON_TEXT, naming_only: bool = False
    ) -> None:
        # Keep the description, not whatever else shared its batch: start at the
        # first message that names the character, unless the channel or thread
        # itself is named for them. With `naming_only`, for a batch that
        # describes several characters, keep only the messages that name this one.
        if naming_only and mention_position(name, messages[0].source) < 0:
            messages = [
                m for m in messages
                if mention_position(name, m.text) >= 0 or (m.is_proxy and same_character(m.author, name))
            ]
            if not messages:
                return
        elif mention_position(name, messages[0].source) < 0:
            first = next(
                (
                    i
                    for i, m in enumerate(messages)
                    if mention_position(name, m.text) >= 0 or (m.is_proxy and same_character(m.author, name))
                ),
                None,
            )
            if first is None:
                return
            messages = messages[first:]
        path = self.docs.sheet_path(name)
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        title, sections = parse_sheet(text)
        addition = "\n\n".join(m.text.strip() for m in messages)
        current = sections.get(section, "")
        if addition in current:
            return
        sections[section] = (current + "\n\n" + addition).strip()
        path.write_text(render_sheet(title or name, sections), encoding="utf-8")

    @staticmethod
    def _halve(messages: list[SourceMessage]) -> tuple[list[SourceMessage], list[SourceMessage]] | None:
        """Two smaller batches covering the same text, or None if it cannot sensibly be split."""
        if len(messages) > 1:
            middle = len(messages) // 2
            return messages[:middle], messages[middle:]
        only = messages[0]
        text = only.text
        if len(text) < 600:
            return None
        # Break one long message at the paragraph, line or sentence end nearest its middle.
        middle = len(text) // 2
        for separator in ("\n\n", "\n", ". "):
            cuts = [m.end() for m in re.finditer(re.escape(separator), text)]
            cuts = [c for c in cuts if len(text) * 0.2 < c < len(text) * 0.8]
            if cuts:
                cut = min(cuts, key=lambda c: abs(c - middle))
                break
        else:
            cut = middle
        parts = (text[:cut].strip(), text[cut:].strip())
        return tuple(
            [SourceMessage(only.id, only.source, only.author, p, only.is_proxy, only.world, only.channel)] for p in parts
        )

    @staticmethod
    def _apply_rule(
        data: dict, messages: list[SourceMessage], rule: Rule, known: tuple[str, ...] = ()
    ) -> dict:
        """Correct the model's answer with what is known for certain about the batch."""
        characters = [] if rule.only == "world" else data["characters"]

        # A character must be named by the text itself, by the channel or
        # thread it sits in, or by having posted as that character. This is
        # what stops a poster being taken for the subject of their own post.
        evidence = " ".join(
            [messages[0].source, *(m.text for m in messages), *(m.author for m in messages if m.is_proxy)]
        )
        named = []
        for character in characters:
            name = " ".join(str(character["name"]).split())
            if mention_position(name, evidence) < 0:
                # The model may have shortened a hyphenated name: use it as written.
                longer = re.search(
                    rf"(?<![\w-])\w+(?:-\w+)*-{re.escape(name)}(?![\w-])", evidence, re.IGNORECASE
                )
                if not longer:
                    continue
                name = longer.group(0)
            named.append({"name": name, "facts": [str(f) for f in character["facts"]]})

        world_facts = list(data["world"])
        if rule.names:
            # A name that means one individual in this place is filed under that individual's name.
            def renamed(text: str) -> str:
                for n, (old, new) in enumerate(sorted(rule.names.items(), key=lambda pair: -len(pair[0]))):
                    held = f"\x00{n}\x00"  # the new name may contain the old one
                    text = re.sub(re.escape(new), held, text, flags=re.IGNORECASE)
                    text = re.sub(rf"(?<![\w-]){re.escape(old)}(?![\w-])", held, text, flags=re.IGNORECASE)
                    text = text.replace(held, new)
                return text

            named = [{"name": renamed(c["name"]), "facts": [renamed(f) for f in c["facts"]]} for c in named]
            world_facts = [renamed(f) for f in world_facts]
        prefix = rule.character_prefix
        if prefix:
            # Everyone named in this channel is the versioned character: those the
            # model reported, and any plain-named character already on file.
            plain = [*(c["name"] for c in named), *known]
            bare = sorted(
                {n for n in plain if not n.lower().startswith(prefix.lower())},
                key=len,
                reverse=True,
            )

            def versioned(text: str) -> str:
                for name in bare:
                    text = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", prefix + name, text)
                return text

            named = [
                {"name": versioned(c["name"]), "facts": [versioned(f) for f in c["facts"]]} for c in named
            ]
            world_facts = [versioned(f) for f in world_facts]
        return {"characters": named, "world": world_facts}

    async def ingest(
        self, messages: list[SourceMessage], kind: str, rule: Rule = Rule(), reread: bool = False
    ) -> dict[str, int]:
        """Extract notes from one batch of messages and merge them into the docs.

        `rule` is the channel's rule, if it has one. `reread` marks a batch that
        was filed before under different rules, so its old canon text is taken
        back out first.
        """
        data, cut_off = await self.extract(messages, kind, rule)
        if cut_off:
            # The answer ran out of room, so part of the input went unreported.
            # Halve the input and do each part on its own.
            halves = self._halve(messages)
            if halves:
                logger.info("Answer hit the token cap; splitting the batch and redoing both parts")
                first = await self.ingest(halves[0], kind, rule, reread)
                second = await self.ingest(halves[1], kind, rule, reread)
                return {key: first[key] + second[key] for key in first}
            logger.warning("Answer for a short message hit the token cap; kept the complete notes")
        data = self._apply_rule(data, messages, rule, tuple(self.docs.character_names()))
        # "Ada and Bram" is two characters, however the model reported them.
        reported = len(data["characters"])
        data["characters"] = self._separate(data["characters"])
        described_together = reported == 1 and len(data["characters"]) > 1
        # A word of the setting is not a character, whatever the model made of
        # it: what was said under it is a fact about the setting.
        words = {alias_key(word) for word in self.docs.words()}
        if words:
            for character in [c for c in data["characters"] if alias_key(c["name"]) in words]:
                data["world"] += [f for f in character["facts"] if f not in data["world"]]
            data["characters"] = [c for c in data["characters"] if alias_key(c["name"]) not in words]
        # A name a moderator said is a person's gets no sheet, from any source.
        # What was reported under it is dropped: it cannot be told whose it is.
        confirmed = {alias_key(person) for person in self.docs.confirmed_people()}
        if confirmed:
            data["characters"] = [
                c for c in data["characters"]
                if alias_key(c["name"]) not in confirmed and alias_key(self._resolve_name(c["name"])) not in confirmed
            ]
        if rule.restricted:
            # Everything learned from a restricted source carries the mark, so
            # it is only used where the server allows restricted notes.
            for character in data["characters"]:
                character["facts"] = [content.mark(clean_fact(f)) for f in character["facts"]]
            data["world"] = [content.mark(clean_fact(f)) for f in data["world"]]
        if reread:
            self.scrub_canon_text(messages)
        section = CANON_NOTES if kind == "canon" else OBSERVED
        added = {"characters": 0, "world": 0}
        world = rule.world or messages[0].world
        origin = {
            "source": messages[0].source,
            "world": world,
            "kind": kind,
            "first": messages[0].id,
            "last": messages[-1].id,
            "restricted": rule.restricted,
        }
        if messages[0].channel:
            origin["channel"] = messages[0].channel
        self.last_world_facts = list(data["world"])

        names = [self._resolve_name(c["name"]) for c in data["characters"]]
        if kind == "canon" and (len(names) == 1 or described_together):
            # One description of several characters belongs on each of their
            # sheets, as far as it speaks of them.
            for name in names:
                self._add_canon_text(
                    name, messages, RESTRICTED_TEXT if rule.restricted else CANON_TEXT, naming_only=described_together
                )
        people, shared = self.players(), getattr(self, "shared_names", ())
        for name, character in zip(names, data["characters"]):
            if kind != "canon" and is_person(name, people, shared):
                # Roleplay names its writers as well as its characters. A
                # person on the server is not a character to keep notes on.
                continue
            path = self.docs.sheet_path(name)
            facts = character["facts"]
            if path.parent.name == "species":
                # A species is known in many worlds; what is true of it in one must say which.
                facts = [in_world(fact, world) for fact in facts]
            # A whole paragraph given as one "fact" is several notes.
            facts = await self.split_long(name, facts)
            added["characters"] += await self._add_facts(path, name, section, facts, origin)
            self._note_world(path, world)
        if data["world"]:
            # Facts from a world's own channels go in that world's file; the
            # rest are general notes about the setting as a whole.
            if world:
                world_path, title = self.docs.root / "worlds" / f"{slugify(world)}.md", world
            else:
                world_path, title = self.docs.root / "world.md", "World"
            added["world"] += await self._add_facts(
                world_path, title, section, await self.split_long(world or "the setting", data["world"]), origin)
        return added

    @staticmethod
    def _note_world(path: Path, world: str) -> None:
        """Record on a character's sheet that they are described or seen in this world."""
        if not world or not path.exists():
            return
        title, sections = parse_sheet(path.read_text(encoding="utf-8"))
        known = _bullets(sections.get(WORLDS, ""))
        if world in known:
            return
        sections[WORLDS] = "\n".join(f"- {w}" for w in [*known, world])
        path.write_text(render_sheet(title, sections), encoding="utf-8")

    # --- restricted marks on notes already filed -----------------------------
    def restriction_changes(self, rules: dict[str, Rule]) -> tuple[set[str], set[str]]:
        """Rule names that have become restricted, and that have stopped being, since last applied."""
        path = self.log_root / "state" / "restricted-applied.json"
        before = set(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else set()
        now = {name for name, rule in rules.items() if rule.restricted}
        return now - before, before - now

    def apply_restrictions(self, rules: dict[str, Rule]) -> tuple[int, int, int]:
        """Mark or unmark the notes already on file after a rule's `restricted` setting changes.

        Uses the log of where each note came from, and no model. A note is
        marked when every place it was learned from is now restricted. It is
        unmarked when a rule that covered it has been lifted and some place it
        came from is not restricted, but only if a rule was what marked it:
        a mark set by a person, or by the model's own judgement, is not a
        rule's to take away. The owner's own notes are never changed.
        Returns (marked, unmarked, descriptions moved).
        """
        gained, lost = self.restriction_changes(rules)
        now = {name for name, rule in rules.items() if rule.restricted}
        state = self.log_root / "state" / "restricted-applied.json"
        log = self.log_root / "state" / "provenance.jsonl"
        if not (gained or lost) or not log.exists():
            state.write_text(json.dumps(sorted(now)), encoding="utf-8")
            return 0, 0, 0

        # Each note's origins, as the names a rule could be written under: the
        # channel or thread it came from, and its world (its channel group).
        origins: dict[str, list[set[str]]] = {}
        described_from: dict[str, list[set[str]]] = {}
        # Which notes a rule marked: those filed already marked from a
        # restricted source, and those marked here on an earlier occasion.
        by_rule_path = self.log_root / "state" / "restricted-by-rule.json"
        by_rule = set(json.loads(by_rule_path.read_text(encoding="utf-8"))) if by_rule_path.exists() else set()
        for line in filter(str.strip, log.read_text(encoding="utf-8").splitlines()):
            entry = json.loads(line)
            names = {normalise(entry.get("source") or ""), normalise(entry.get("world") or "")} - {""}
            origins.setdefault(content.plain(entry["fact"]), []).append(names)
            if entry.get("restricted"):
                by_rule.add(content.plain(entry["fact"]))
            if entry.get("kind") == "canon":
                described_from.setdefault(entry["file"], []).append(names)

        def to_mark(where: list[set[str]]) -> bool:
            return any(n & gained for n in where) and all(n & now for n in where)

        def to_unmark(where: list[set[str]]) -> bool:
            return any(n & lost for n in where) and not all(n & now for n in where)

        marked = unmarked = moved = 0
        root = self.docs.root
        files = [*(root / "characters").glob("*.md"), *(root / "species").glob("*.md"), *(root / "worlds").glob("*.md"), root / "world.md"]
        for path in (p for p in files if p.exists()):
            title, sections = parse_sheet(path.read_text(encoding="utf-8"))
            changed = False
            for section in (CANON_NOTES, OBSERVED):
                notes = _bullets(sections.get(section, ""))
                updated = []
                for note in notes:
                    where = origins.get(content.plain(note), [])
                    if where and to_mark(where) and not content.is_marked(note):
                        by_rule.add(content.plain(note))
                        note, marked = content.mark(note), marked + 1
                    elif where and to_unmark(where) and content.is_marked(note) and content.plain(note) in by_rule:
                        by_rule.discard(content.plain(note))
                        note, unmarked = content.plain(note), unmarked + 1
                    updated.append(note)
                if updated != notes:
                    sections[section] = "\n".join(f"- {n}" for n in updated)
                    changed = True
            # The word-for-word description goes as a whole, by where the
            # sheet's canon came from.
            where = described_from.get(path.relative_to(root).as_posix(), [])
            for here, there, wanted in ((CANON_TEXT, RESTRICTED_TEXT, to_mark), (RESTRICTED_TEXT, CANON_TEXT, to_unmark)):
                if where and wanted(where) and sections.get(here):
                    sections[there] = (sections.get(there, "") + "\n\n" + sections.pop(here)).strip()
                    moved, changed = moved + 1, True
            if changed:
                path.write_text(render_sheet(title, sections), encoding="utf-8")
        state.write_text(json.dumps(sorted(now)), encoding="utf-8")
        by_rule_path.write_text(json.dumps(sorted(by_rule), ensure_ascii=False), encoding="utf-8")
        self._report(
            f"- Restricted marks brought in line with the channel rules: {marked} notes marked, "
            f"{unmarked} unmarked, {moved} descriptions moved."
        )
        return marked, unmarked, moved

    # --- judging content level with the model ---------------------------------
    # Every note is judged once. What has been judged is remembered by a short
    # fingerprint of its text, so a later pass only looks at what is new, a
    # pass cut short carries on where it stopped, and a mark that a person
    # lifted by hand is not put back.
    @staticmethod
    def _fingerprint(text: str) -> str:
        return hashlib.sha1(content.plain(text).encode("utf-8")).hexdigest()[:12]

    def _judged(self) -> dict[str, list[str]]:
        path = self.log_root / "state" / "content-reviewed.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def _content_items(self, path: Path, seen: set[str]) -> tuple[str, dict[str, str], list[tuple[str, str]]]:
        """A file's title and sections, and what in it has not been judged: (section, text) pairs."""
        title, sections = parse_sheet(path.read_text(encoding="utf-8"))
        items = []
        description = sections.get(CANON_TEXT, "")
        if description and self._fingerprint(description) not in seen:
            items.append((CANON_TEXT, description))
        for section in (CANON_NOTES, OBSERVED):
            for note in _bullets(sections.get(section, "")):
                if not content.is_marked(note) and self._fingerprint(note) not in seen:
                    items.append((section, note))
        return title, sections, items

    def content_unjudged(self) -> list[Path]:
        """Files holding notes or a description that the model has not yet judged."""
        root, judged = self.docs.root, self._judged()
        files = [*sorted((root / "characters").glob("*.md")), *sorted((root / "species").glob("*.md")), *sorted((root / "worlds").glob("*.md")), root / "world.md"]
        return [
            path for path in files
            if path.exists() and self._content_items(path, set(judged.get(path.relative_to(root).as_posix(), [])))[2]
        ]

    async def review_content_of(self, path: Path, means: str) -> tuple[int, int]:
        """Have the model mark what is restricted in one file. Returns (items judged, items marked).

        The owner's own notes are not judged, and notes already marked are
        left as they are. A description judged restricted is moved whole.
        """
        file = path.relative_to(self.docs.root).as_posix()
        judged = self._judged()
        seen = set(judged.get(file, []))
        title, sections, items = self._content_items(path, seen)
        if not items:
            return 0, 0
        instructions = CONTENT_INSTRUCTIONS.format(means=means)
        flagged: list[tuple[str, str]] = []
        looked_at: list[tuple[str, str]] = []
        described = [i for i in items if i[0] == CANON_TEXT]
        notes = [i for i in items if i[0] != CANON_TEXT]
        batches = [notes[k : k + CONTENT_BATCH] for k in range(0, len(notes), CONTENT_BATCH)] or [[]]
        for number, batch in enumerate(batches):
            # The description, if it needs judging, rides along with the first batch as item 0.
            first = described if number == 0 else []
            lines = [f"0. {' '.join(first[0][1].split())[:CONTENT_DESCRIPTION_CHARS]}"] if first else []
            lines += [f"{n}. {note}" for n, (_, note) in enumerate(batch, 1)]
            if not lines:
                continue
            data, _ = await self._ask(instructions, "\n".join(lines), CONTENT_SCHEMA)
            if not isinstance(data.get("restricted"), list):
                continue  # unreadable answer: leave these to be judged next time
            picks = {n for n in data["restricted"] if isinstance(n, int)}
            if first and 0 in picks:
                flagged.append(first[0])
            flagged += [item for n, item in enumerate(batch, 1) if n in picks]
            looked_at += [*first, *batch]
        if not looked_at:
            return 0, 0

        for section, text in flagged:
            if section == CANON_TEXT:
                sections[RESTRICTED_TEXT] = (sections.get(RESTRICTED_TEXT, "") + "\n\n" + sections.pop(CANON_TEXT)).strip()
                self._report(f"- Description of **{title}** moved to the restricted section (model's judgement).")
            else:
                kept = [content.mark(n) if n == text else n for n in _bullets(sections.get(section, ""))]
                sections[section] = "\n".join(f"- {n}" for n in kept)
                self._report(f"- Marked as restricted on **{title}** (model's judgement): {text}")
        if flagged:
            path.write_text(render_sheet(title, sections), encoding="utf-8")
        # Saved file by file, so stopping the bot loses one file's work at most.
        judged = self._judged()
        judged[file] = sorted(seen | {self._fingerprint(text) for _, text in looked_at})
        state = self.log_root / "state" / "content-reviewed.json"
        state.write_text(json.dumps(judged), encoding="utf-8")
        return len(looked_at), len(flagged)

    def hold_back_descriptions(self) -> tuple[int, int]:
        """Hold a description back while any note taken from it is restricted. Uses no model.

        A character's canon notes are drawn from the same text as their
        word-for-word description. If one of those notes is restricted, the
        description contains that material too, whatever was made of the
        description when it was judged as a whole. Which descriptions were
        moved for this reason is remembered, so one goes back when its notes
        are no longer restricted. Returns (held back, put back).
        """
        root = self.docs.root
        state = self.log_root / "state" / "descriptions-held.json"
        held = set(json.loads(state.read_text(encoding="utf-8"))) if state.exists() else set()
        before = set(held)
        moved = back = 0
        for path in sorted((root / "characters").glob("*.md")):
            file = path.relative_to(root).as_posix()
            title, sections = parse_sheet(path.read_text(encoding="utf-8"))
            marked = any(content.is_marked(n) for n in _bullets(sections.get(CANON_NOTES, "")))
            if marked and sections.get(CANON_TEXT):
                sections[RESTRICTED_TEXT] = (sections.get(RESTRICTED_TEXT, "") + "\n\n" + sections.pop(CANON_TEXT)).strip()
                held.add(file)
                moved += 1
                self._report(f"- Description of **{title}** held back: a note taken from it is restricted.")
            elif not marked and file in held:
                held.discard(file)
                if not sections.get(RESTRICTED_TEXT):
                    continue
                sections[CANON_TEXT] = (sections.get(CANON_TEXT, "") + "\n\n" + sections.pop(RESTRICTED_TEXT)).strip()
                back += 1
                self._report(f"- Description of **{title}** put back: none of its notes is restricted now.")
            else:
                continue
            path.write_text(render_sheet(title, sections), encoding="utf-8")
        if held != before:
            state.write_text(json.dumps(sorted(held)), encoding="utf-8")
        return moved, back

    # --- corrections after a channel's rule changes -------------------------
    # Notes already on file carry no record of where they came from, so these
    # work from content: a note that restates something now known to belong
    # elsewhere is taken out of the sheet it was wrongly filed in.

    def _report(self, line: str) -> None:
        with open(self.log_root / "tidy-report.md", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    @staticmethod
    def _restates(fact: str, others: list[set[str]], ignore: str = "", share: float = 0.75) -> bool:
        words = _content_words(fact.replace(ignore, "") if ignore else fact)
        return len(words) >= 2 and any(
            len(words & other) / min(len(words), len(other)) >= share for other in others if other
        )

    def drop_notes_matching(self, facts: list[str], why: str) -> int:
        """Remove from every character sheet the notes that restate one of these facts."""
        others = [_content_words(f) for f in facts]
        dropped = 0
        for path in sorted((self.docs.root / "characters").glob("*.md")):
            title, sections = parse_sheet(path.read_text(encoding="utf-8"))
            changed = False
            for section in (CANON_NOTES, OBSERVED):
                notes = _bullets(sections.get(section, ""))
                # Looser than usual: lore reworded as a fact about a person still shares most of its words.
                keep = [n for n in notes if not self._restates(n, others, share=0.6)]
                for note in notes:
                    if note not in keep:
                        self._report(f"- Removed from **{title}** ({why}): {note}")
                if len(keep) != len(notes):
                    dropped += len(notes) - len(keep)
                    sections[section] = "\n".join(f"- {n}" for n in keep)
                    changed = True
            if changed:
                path.write_text(render_sheet(title, sections), encoding="utf-8")
        return dropped

    def version_pairs(self, prefix: str) -> list[tuple[str, str]]:
        """(plain name, prefixed name) for every character that has a sheet under both."""
        names = self.docs.character_names()
        pairs = []
        for versioned in names:
            if not versioned.lower().startswith(prefix.lower()):
                continue
            others = [n for n in names if not n.lower().startswith(prefix.lower())]
            plain = match_sheet(versioned[len(prefix):], others)
            if plain:
                pairs.append((plain, versioned))
        return pairs

    def unpool_version(self, plain: str, versioned: str, prefix: str) -> int:
        """Take out of the plain character's sheet the notes that restate the versioned one's."""
        plain_path = self.docs.root / "characters" / f"{slugify(plain)}.md"
        _, theirs = parse_sheet(self.docs.character_sheet(versioned))
        others = [
            _content_words(note.replace(prefix, ""))
            for section in (CANON_NOTES, OBSERVED)
            for note in _bullets(theirs.get(section, ""))
        ]
        title, sections = parse_sheet(plain_path.read_text(encoding="utf-8"))
        removed = 0
        for section in (CANON_NOTES, OBSERVED):
            notes = _bullets(sections.get(section, ""))
            keep = [n for n in notes if not self._restates(n, others, prefix)]
            for note in notes:
                if note not in keep:
                    self._report(f"- Removed from **{plain}** (restates a note on {versioned}): {note}")
            removed += len(notes) - len(keep)
            sections[section] = "\n".join(f"- {n}" for n in keep)
        if removed:
            plain_path.write_text(render_sheet(title, sections), encoding="utf-8")
        return removed

    # --- reviewing its own notes ---------------------------------------------
    def _move_note(self, note: str, section: str, source_title: str, target: Path, title: str, why: str) -> None:
        """Add a note to another file (unless it is already there) and log the move."""
        existing_title, sections = parse_sheet(target.read_text(encoding="utf-8")) if target.exists() else ("", {})
        merged, added = merge_facts(_bullets(sections.get(section, "")), [note])
        if added:
            sections[section] = "\n".join(f"- {n}" for n in merged)
            target.write_text(render_sheet(existing_title or title, sections), encoding="utf-8")
        self._report(f"- Moved from **{source_title}** to **{title}** ({why}): {note}")

    def _follow_origin(self, old: str, moved: dict[str, list[str]]) -> None:
        """Copy the record of where notes came from to the files they were moved to."""
        log = self.log_root / "state" / "provenance.jsonl"
        if not log.exists() or not moved:
            return
        entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
        with open(log, "a", encoding="utf-8") as fh:
            for entry in entries:
                for file, notes in moved.items():
                    if entry.get("file") == old and entry.get("fact") in notes:
                        fh.write(json.dumps({**entry, "file": file}, ensure_ascii=False) + "\n")

    def _note_files(self) -> list[Path]:
        root = self.docs.root
        files = [root / "world.md", *sorted((root / "worlds").glob("*.md")), *sorted((root / "characters").glob("*.md")),
                 *sorted((root / "species").glob("*.md"))]
        return [path for path in files if path.exists()]

    def species_reading(self, chunk_chars: int) -> list[str]:
        """Everything on the world and character sheets, in pieces the model can read one at a time."""
        chunks: list[str] = []
        current = ""
        for path in self._note_files():
            title, sections = parse_sheet(path.read_text(encoding="utf-8"))
            lines = [f"# {title}"] + [
                line for name, body in sections.items() if name != WORLDS for line in body.splitlines() if line.strip()
            ]
            for line in lines:
                for start in range(0, len(line), chunk_chars):
                    piece = line[start : start + chunk_chars]
                    if current and len(current) + len(piece) + 1 > chunk_chars:
                        chunks.append(current)
                        current = ""
                    current = f"{current}\n{piece}" if current else piece
        if current:
            chunks.append(current)
        return chunks

    async def species_in(self, text: str) -> list[str]:
        """The species the model finds named in a piece of the notes. Only names the text really contains are kept."""
        data, _ = await self._ask(SPECIES_INSTRUCTIONS, text, SPECIES_SCHEMA)
        names = []
        for raw in data.get("species", []) if isinstance(data.get("species", []), list) else []:
            name = " ".join(str(raw).split()).strip(" .,;:\"'()[]")
            if not name or len(name) > 40 or len(name.split()) > 4:
                continue
            # Asked for the singular, it may still give the plural: take whichever form the text has.
            forms = [name] + [name[:-cut] for cut in (1, 2) if name.lower().endswith("s") and len(name) > cut + 2]
            known = next((form for form in forms if names_kind(form, text)), None)
            if known:
                names.append(known)
        return list(dict.fromkeys(names))

    def write_species_candidates(self, names: list[str]) -> tuple[Path, int]:
        """Write the presumed species for a person to review: one per line, most mentioned first."""
        people = {alias_key(p) for p in self.players()}
        worlds = {alias_key(w) for w in self.docs.world_names()}
        sheets = {alias_key(s) for s in self.docs.character_names()}
        marked = {alias_key(k) for k in self.docs.species()}
        # One entry for a name and its plural, under the shorter of the two.
        by_key: dict[str, str] = {}
        for name in sorted(names, key=len):
            key = fold(name)
            singular = next((k for k in (key[:-2], key[:-1]) if key.endswith("s") and k in by_key), None)
            by_key.setdefault(singular or key, name)
        texts = [path.read_text(encoding="utf-8") for path in self._note_files()]
        rows = []
        for name in by_key.values():
            if alias_key(name) in people or alias_key(name) in worlds:
                continue
            files = sum(1 for text in texts if names_kind(name, text))
            if not files:
                continue
            remarks = [f"in {files} file{'s' if files != 1 else ''}"]
            if alias_key(name) in marked:
                remarks.append("already marked as a species")
            elif alias_key(name) in sheets:
                remarks.append("HAS A SHEET, which would stop being played as a character")
            rows.append((-files, name.lower(), f"{name}    # {'; '.join(remarks)}"))
        header = [
            f"# Presumed species, found in the bot's notes on {time.strftime('%Y-%m-%d %H:%M')}.",
            "# One per line. Delete the lines that are not a species: a kind of creature or people,",
            "# as opposed to one individual. You can add lines of your own.",
            "# Two names for one species go on one line, the name to keep first:   Marsh Hound = Mire Dog",
            "# A name that is neither a species nor a character, but has a sheet:   word: gullwise",
            "# Then run /notes species apply. Anything after a # is ignored.",
            "",
        ]
        path = self.docs.root / SPECIES_FILE
        path.write_text("\n".join(header + [row for _, _, row in sorted(rows)]) + "\n", encoding="utf-8")
        return path, len(rows)

    def read_review(self) -> Review | None:
        """The reviewed list, or None when there is no file."""
        path = self.docs.root / SPECIES_FILE
        return parse_review(path.read_text(encoding="utf-8-sig")) if path.exists() else None

    def read_species_candidates(self) -> list[str] | None:
        """The species left in the reviewed list, or None when there is no file."""
        review = self.read_review()
        return None if review is None else [name for name, _ in review.species]

    def apply_species(self, names: list[str]) -> dict[str, int]:
        return self.apply_review(Review([(name, []) for name in names], []))

    def apply_review(self, review: Review) -> dict[str, int]:
        """Carry out the reviewed list, and sort the notes accordingly. Uses no model.

        Each species is marked. Another name given for the same kind is
        folded into it: its sheet, if it has one, and the name itself, so
        that either name means the one species from now on. A word that is
        neither species nor character loses its sheet (see retire_word).
        Then notes on a species' own sheet that are about a named character
        go to that character. Notes elsewhere are left where they are: what
        a note in a world's notes is about cannot be told from its wording,
        and out of its world it loses what "this world" meant. A species'
        sheet fills up from the sources, when they are read with the species
        known.
        """
        from rp.notes import merge_sheets  # here, because that module is built on this one

        counts = {"marked": 0, "merged": 0, "words": 0, "to_characters": 0}
        for word in review.words:
            self.retire_word(word)
            counts["words"] += 1
        before = {alias_key(k) for k in self.docs.species()}
        for name, others in review.species:
            sheets = {alias_key(sheet): sheet for sheet in [*self.docs.character_names(), *self.docs.species()]}
            title = sheets.get(alias_key(name), " ".join(name.split()))
            self.docs.set_word(title, False)
            self.docs.set_species(title, True)
            for other in others:
                if DocsStore._has_notes(self.docs.sheet_path(other)):
                    # Whatever is on file under the other name, as a character or a species.
                    merge_sheets(self.docs, sheets.get(alias_key(other), other), title)
                else:
                    self.docs.set_species(other, False)
                    add_alias(self.docs.root, other, title)
                self._report(f"- **{other}** is another name for the species **{title}**")
                counts["merged"] += 1
        kinds = self.docs.species()
        counts["marked"] = sum(1 for k in kinds if alias_key(k) not in before)
        for kind in kinds:
            counts["to_characters"] += self.move_individuals_off(kind)
        return counts

    def retire_person(self, name: str) -> int:
        """A name that belongs to a person here, not to a character: take its sheet away. Returns the notes on it.

        The notes are not moved anywhere, because it cannot be told which
        character each was really about. The sheet is set aside, not
        deleted, so a person can look through it. The name is remembered, and
        nothing is filed under it again.
        """
        root = self.docs.root
        self.docs.set_species(name, False)
        sheets = {alias_key(sheet): sheet for sheet in self.docs.character_names()}
        title = sheets.get(alias_key(name), " ".join(name.split()))
        self.docs.set_word(title, False)
        self.docs.set_person(title, True)
        path = root / "characters" / f"{slugify(title)}.md"
        if alias_key(name) not in sheets or not path.exists():
            return 0
        _, sections = parse_sheet(path.read_text(encoding="utf-8"))
        count = sum(len(_bullets(body)) for section, body in sections.items() if section != WORLDS)
        aside = root / "_superseded" / f"{time.strftime('%Y-%m-%d-%H%M')}-a-person"
        aside.mkdir(parents=True, exist_ok=True)
        path.rename(aside / path.name)
        self._report(
            f"\n## Not a character {time.strftime('%Y-%m-%d %H:%M')}\n\n- Set aside the sheet **{title}**: the name is a "
            f"person's here. Its {count} notes were not moved anywhere."
        )
        return count

    def retire_word(self, name: str) -> int:
        """A name that is neither a character nor a species: take its sheet away. Returns the notes moved.

        The notes on the sheet say what the word means, which is a fact
        about the setting: they go to the notes of the one world the sheet
        names, or to the notes on the setting as a whole. The sheet is set
        aside, not deleted. The name is remembered, so that nothing is filed
        as a character under it again.
        """
        root = self.docs.root
        self.docs.set_species(name, False)
        sheets = {alias_key(sheet): sheet for sheet in self.docs.character_names()}
        title = sheets.get(alias_key(name), " ".join(name.split()))
        self.docs.set_word(title, True)
        path = root / "characters" / f"{slugify(title)}.md"
        if alias_key(name) not in sheets or not path.exists():
            return 0
        _, sections = parse_sheet(path.read_text(encoding="utf-8"))
        worlds = _bullets(sections.get(WORLDS, ""))
        if len(worlds) == 1:
            target, heading = root / "worlds" / f"{slugify(worlds[0])}.md", worlds[0]
        else:
            target, heading = root / "world.md", "World"
        self._report(f"\n## Not a character {time.strftime('%Y-%m-%d %H:%M')}: {title}\n")
        moved: list[str] = []
        for section in (OWNER_NOTES, CANON_NOTES, OBSERVED):
            for note in _bullets(sections.get(section, "")):
                self._move_note(note, section, title, target, heading, "it is a word of the setting, not a character")
                moved.append(note)
        self._follow_origin(path.relative_to(root).as_posix(), {target.relative_to(root).as_posix(): moved})
        aside = root / "_superseded" / f"{time.strftime('%Y-%m-%d-%H%M')}-not-a-character"
        aside.mkdir(parents=True, exist_ok=True)
        path.rename(aside / path.name)
        self._report(f"- Set aside the sheet **{title}**")
        return len(moved)

    def move_individuals_off(self, kind: str) -> int:
        """Move notes on a species' sheet that are about one named character to that character. Uses no model.

        While a species was taken for a character, notes about anyone of that
        kind could land on its sheet. A note is moved when it opens with the
        name of a character who has a sheet of their own. The sheet is copied
        aside first, and each move is listed in the tidy report.
        """
        path = self.docs.root / "species" / f"{slugify(kind)}.md"
        if not path.exists():
            return 0
        title, sections = parse_sheet(path.read_text(encoding="utf-8"))
        kinds = {alias_key(k) for k in self.docs.species()}
        others = self.docs.character_names()
        also = self.other_names()
        own = re.compile(
            r"(?<![\w-])(?:" + "|".join(
                r"\s+".join(re.escape(w) for w in name.split()) + r"(?:e?s)?"
                for name, kind in self.docs.kind_names().items() if alias_key(kind) == alias_key(title)
            ) + r")(?![\w-])", re.IGNORECASE) if alias_key(title) in kinds else re.compile(r"(?!x)x")
        moves = []
        for section in (CANON_NOTES, OBSERVED):
            keep = []
            for note in _bullets(sections.get(section, "")):
                # With the species' own name set aside: "Marsh Hounds hunt in threes." is
                # not about a character called "Marsh Hound Moss", though it opens with half his name.
                start = re.sub(own, lambda m: " " * len(m.group(0)), note[:60])
                opener = find_characters(others, start, also)
                if opener and opener[0][0] <= 4:
                    moves.append((note, section, opener[0][1]))
                else:
                    keep.append(note)
            if section in sections:
                sections[section] = "\n".join(f"- {n}" for n in keep)
        if not moves:
            return 0
        aside = self.docs.root / "_superseded" / f"{time.strftime('%Y-%m-%d-%H%M')}-species"
        aside.mkdir(parents=True, exist_ok=True)
        (aside / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        self._report(f"\n## Species marked {time.strftime('%Y-%m-%d %H:%M')}: {title}\n")
        for note, section, subject in moves:
            target = self.docs.root / "characters" / f"{slugify(subject)}.md"
            self._move_note(note, section, title, target, subject, "it is about them, not about the whole kind")
        path.write_text(render_sheet(title, sections), encoding="utf-8")
        return len(moves)

    def move_notes_by_subject(self) -> int:
        """Move notes whose subject is plainly another character. Uses no model.

        A note is moved only when it never names the sheet's own character and
        opens with the name of a different character who has a sheet.
        """
        names = self.docs.character_names()
        also = self.other_names()
        moved = 0
        for name in names:
            path = self.docs.root / "characters" / f"{slugify(name)}.md"
            if not path.exists():
                continue
            title, sections = parse_sheet(path.read_text(encoding="utf-8"))
            others = [n for n in names if n != name]
            changed = False
            for section in (CANON_NOTES, OBSERVED):
                keep = []
                for note in _bullets(sections.get(section, "")):
                    opener = find_characters(others, note[:60], also)
                    about_self = self._names_them(name, note, also)
                    if opener and opener[0][0] <= 4 and not about_self:
                        subject = opener[0][1]
                        target = self.docs.root / "characters" / f"{slugify(subject)}.md"
                        self._move_note(note, section, title, target, subject, "it is about them, by name")
                        moved += 1
                        changed = True
                    else:
                        keep.append(note)
                sections[section] = "\n".join(f"- {n}" for n in keep)
            if changed:
                path.write_text(render_sheet(title, sections), encoding="utf-8")
        return moved

    async def review_sheet_with_model(self, name: str) -> int:
        """Ask the model which notes on one sheet are not about that character.

        Only notes that never name the character are put to it: those are the
        ones that can have strayed. Each one it flags goes to the named
        character's sheet, or to the notes on the character's world.
        """
        path = self.docs.root / "characters" / f"{slugify(name)}.md"
        if not path.exists():
            return 0
        title, sections = parse_sheet(path.read_text(encoding="utf-8"))
        also = self.other_names()
        doubtful = [
            (section, note)
            for section in (CANON_NOTES, OBSERVED)
            for note in _bullets(sections.get(section, ""))
            if not self._names_them(name, note, also)
        ]
        if not doubtful:
            return 0
        others = [n for n in self.docs.character_names() if n != name]
        offered = [n for _, n in find_characters(others, " ".join(note for _, note in doubtful), also)][:12]
        about = " ".join(sections.get(CANON_TEXT, "").split())[:400]
        content = (
            f"Filed under: {name}\n"
            + (f"What is known about {name}: {about}\n" if about else "")
            + f"Names you may use: {', '.join([*offered, 'setting'])}\nNotes:\n"
            + "\n".join(f"{i}. {note}" for i, (_, note) in enumerate(doubtful, 1))
        )
        data, _ = await self._ask(REVIEW_INSTRUCTIONS.format(name=name), content, REVIEW_SCHEMA)
        picks = {}
        for item in data.get("misplaced", []):
            if isinstance(item, dict) and isinstance(item.get("note"), int) and 1 <= item["note"] <= len(doubtful):
                picks[item["note"]] = str(item.get("about", "")).strip()
        # A model that wants most of a sheet gone has misunderstood the job.
        if not picks or (len(doubtful) >= 4 and len(picks) > len(doubtful) * 0.6):
            if picks:
                logger.warning("Model flagged most notes of one sheet; left it alone")
            return 0

        worlds = _bullets(sections.get(WORLDS, ""))
        moved = []
        for number, target_name in picks.items():
            section, note = doubtful[number - 1]
            if target_name.lower() == "setting":
                if len(worlds) == 1:
                    target, heading = self.docs.root / "worlds" / f"{slugify(worlds[0])}.md", worlds[0]
                else:
                    target, heading = self.docs.root / "world.md", "World"
            else:
                known = next((n for n in offered if same_name(n, target_name)), None)
                if not known:
                    continue
                target, heading = self.docs.root / "characters" / f"{slugify(known)}.md", known
            self._move_note(note, section, title, target, heading, "model's judgement")
            moved.append((section, note))
        if moved:
            for section in (CANON_NOTES, OBSERVED):
                keep = [n for n in _bullets(sections.get(section, "")) if (section, n) not in moved]
                sections[section] = "\n".join(f"- {n}" for n in keep)
            path.write_text(render_sheet(title, sections), encoding="utf-8")
        return len(moved)

    async def sort_version_with_model(self, plain: str, versioned: str, prefix: str, note: str = "") -> int:
        """Ask the model which remaining notes under the plain name belong to the versioned one."""
        plain_path = self.docs.root / "characters" / f"{slugify(plain)}.md"
        versioned_path = self.docs.root / "characters" / f"{slugify(versioned)}.md"
        title, sections = parse_sheet(plain_path.read_text(encoding="utf-8"))
        _, theirs = parse_sheet(versioned_path.read_text(encoding="utf-8"))
        known = [n for s in (CANON_NOTES, OBSERVED) for n in _bullets(theirs.get(s, ""))]
        filed = [(s, n) for s in (CANON_NOTES, OBSERVED) for n in _bullets(sections.get(s, ""))]
        if not known or not filed:
            return 0
        content = (
            f"Known to be about {versioned}:\n" + "\n".join(f"- {n}" for n in known[:40])
            + f"\n\nFiled under {plain}:\n" + "\n".join(f"{i}. {n}" for i, (_, n) in enumerate(filed, 1))
        )
        instructions = SORT_INSTRUCTIONS.format(plain=plain, versioned=versioned) + (
            f" The server owner adds: {note}" if note else ""
        )
        data, _ = await self._ask(instructions, content, SORT_SCHEMA)
        picks = sorted({n for n in data.get("move", []) if isinstance(n, int) and 1 <= n <= len(filed)})
        # A model that wants to move most of the sheet has misunderstood the job.
        if not picks or len(picks) > len(filed) * 0.6:
            if picks:
                logger.warning("Model wanted to move most notes of one sheet; left it alone")
            return 0
        moving = [filed[n - 1] for n in picks]
        for section in (CANON_NOTES, OBSERVED):
            keep = [n for s, n in filed if s == section and (s, n) not in moving]
            sections[section] = "\n".join(f"- {n}" for n in keep)
        plain_path.write_text(render_sheet(title, sections), encoding="utf-8")
        for section, text in moving:
            renamed = re.sub(rf"(?<![\w-]){re.escape(plain)}(?![\w-])", versioned, text)
            await self._add_facts(versioned_path, versioned, section, [renamed])
            self._report(f"- Moved from **{plain}** to **{versioned}** (model's judgement): {text}")
        return len(moving)
