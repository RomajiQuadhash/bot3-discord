"""Decide from the scene alone whether the bot should speak, and as whom.

Nobody tells the bot which character to play. It reads the recent messages
and works it out: a character who is named gets to answer, a conversation the
bot is already in continues, and characters that people are playing are never
taken over. This step uses no model call, so it costs nothing on slow hardware;
when it cannot name a speaker, the model picks one from the cast it is given.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

NARRATOR = "Narrator"

# Words too generic to identify a character on their own.
_TITLES = {
    "the", "of", "captain", "doctor", "dr", "mr", "mrs", "ms", "miss", "sir", "lady",
    "lord", "professor", "prof", "king", "queen", "prince", "princess", "agent", "master",
}

# Everyday words that turn up inside names: "Ada and Bram", "The Man from Saltmere",
# "Old Mother Hale". A sheet under such a name is not being named every time
# someone writes "and", "man" or "from", so these never stand for the name on
# their own. The rest of the name still does: "Ada", "Bram", "Saltmere", "Hale".
_COMMON = frozenset(
    """
    a an the and or nor but of from with without for in on at to by as into onto over under upon off out
    up down near via per than then not no yes
    i me my you your he him his she her it its we us our they them their who whom whose
    this that these those all any each both some none one two three four five six seven first second third last
    is are was were be been has have had do does did can will
    man men woman women boy girl girls boys child children kid baby people person someone
    mother father brother sister son daughter aunt uncle twin twins brothers sisters family friend
    old young big little small great new elder younger other same
    van von der den del des dos das bin ibn
    """.split()
)


def _part_counts(word: str) -> bool:
    """Whether one word of a longer name is enough, on its own, to mean that name."""
    word = fold(word)
    return len(word) >= 3 and word not in _TITLES and word not in _COMMON


# Common ways roleplayers mark a message as out of character.
_OOC = re.compile(r"\s*(\(\(|\[\[|//|ooc\b)", re.IGNORECASE)


def fold(text: str) -> str:
    """Lower-case and strip accents, so "Zoë" and "Zoe" compare as the same name."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _words(name: str) -> list[str]:
    # A hyphenated name is one word: "Robo-Ada" is not "Ada".
    return re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", fold(name))


def same_name(a: str, b: str) -> bool:
    """True only when two names are the same apart from titles ('Vex' / 'Captain Vex').

    This is the test for "is this the same sheet". It is deliberately strict:
    a server may have several versions of one character under longer or
    prefixed names, and those are different characters.
    """
    wa, wb = set(_words(a)) - _TITLES, set(_words(b)) - _TITLES
    return bool(wa) and wa == wb


def same_character(a: str, b: str) -> bool:
    """True when two names might refer to one character ('Rook' / 'Rook Blackwood').

    Looser than same_name, and used only to stay out of a player's way: if a
    person might be playing this character, the bot does not voice it.
    """
    wa, wb = set(_words(a)), set(_words(b))
    if not wa or not wb:
        return False
    shared = (wa & wb) - _TITLES
    return bool(shared) and (wa <= wb or wb <= wa)


def _spans(name: str, lowered: str) -> list[tuple[int, int, bool]]:
    """Where a name occurs in normalised text: (start, end, matched the full name)."""
    words = _words(name)
    found = []
    keys = [(" ".join(words), True)]
    if len(words) > 1:
        keys += [(w, False) for w in words if _part_counts(w)]
    for key, full in keys:
        for match in re.finditer(rf"(?<![a-z0-9-]){re.escape(key)}(?![a-z0-9-])", lowered):
            found.append((match.start(), match.end(), full))
    return found


def mention_position(name: str, text: str) -> int:
    """Where a character is first named in a message, or -1 if they are not."""
    spans = _spans(name, " ".join(_words(text)))
    return min((start for start, _, _ in spans), default=-1)


def find_mentions(names: list[str], text: str) -> list[tuple[int, str]]:
    """Which of these characters a text names, earliest first.

    When names overlap, the most specific one wins: "Robo-Ada" or "Old Ada"
    in the text means that character and not plain "Ada", and plain "Ada"
    means Ada and not the longer-named versions.
    """
    lowered = " ".join(_words(text))
    found = {name: _spans(name, lowered) for name in names}
    fulls = [(s, e) for spans in found.values() for s, e, full in spans if full]
    mentions = []
    for name, spans in found.items():
        starts = []
        for s, e, full in spans:
            if full:
                # Inside a longer full name, this is part of that other name.
                if any(fs <= s and e <= fe and fe - fs > e - s for fs, fe in fulls):
                    continue
            elif any(fs < e and s < fe for fs, fe in fulls):
                # A part of this name, where someone else's whole name stands.
                continue
            starts.append(s)
        if starts:
            mentions.append((min(starts), name))
    return sorted(mentions)


def names_kind(kind: str, text: str) -> bool:
    """Whether a text names a kind of creature or people: its whole name, one of them or several.

    "Marsh Hound" is named by "a marsh hound" and by "three Marsh Hounds",
    and not by "the hound" or "the marsh".
    """
    key = " ".join(_words(kind))
    if not key:
        return False
    return bool(re.search(rf"(?<![a-z0-9-]){re.escape(key)}(?:e?s)?(?![a-z0-9-])", " ".join(_words(text))))


def find_characters(names: list[str], text: str, also: dict[str, str] | None = None) -> list[tuple[int, str]]:
    """find_mentions, counting a character's other names as that character.

    `also` maps other names (ones the owner merged into a sheet) onto the
    character they mean.
    """
    also = {old: name for old, name in (also or {}).items() if name in names}
    first: dict[str, int] = {}
    for position, name in find_mentions([*names, *also], text):
        first.setdefault(also.get(name, name), position)
    return sorted((position, name) for name, position in first.items())


# Verbs too short or irregular for the "ends in -s or -ed" test below.
_VERBS = {
    "is", "was", "has", "had", "does", "did", "can", "could", "will", "would", "may", "might", "must",
    "went", "came", "took", "ran", "sat", "stood", "saw", "felt", "knew", "said", "told", "gave", "got",
    "made", "left", "kept", "held", "led", "met", "put", "set", "let", "cut", "hit", "rose", "fell",
    "drew", "threw", "spoke", "woke", "wore", "swore", "began", "found", "heard", "thought", "brought",
}


def narrates(name: str, text: str) -> bool:
    """Whether a message tells what this character does, as a person writing their own character would.

    "Rook walks to the door.", "*Rook sighs*", "Rook: Not today." and
    '"Not today," Rook says.' all narrate Rook. "Rook, are you there?",
    "I ask Rook about the key." and "She waves at Rook." speak to or about
    him, and do not.

    The test is the name opening a sentence, an action or a dialogue tag and
    being followed by a verb, and not being called out to (a comma, question
    mark or the end of the message straight after it).
    """
    words = [w for w in re.findall(r"[^\W_]+(?:[-'][^\W_]+)*", name) if w]
    if not words:
        return False
    forms = [re.escape(name.strip())]
    if len(words) > 1:
        forms += [re.escape(w) for w in words if _part_counts(w)]
    for match in re.finditer(rf"(?<![\w-])(?:{'|'.join(forms)})(?![\w-])", text, re.IGNORECASE):
        before, after = text[: match.start()].rstrip(), text[match.end():]
        if after.startswith(":"):
            return True  # "Rook: ..." is the person speaking as Rook
        if not after.strip() or after.lstrip()[:1] in ",?!":
            continue  # called out to, not narrated
        # Does the name open something? The start, a new sentence, an action
        # in asterisks, or the tag after a line of speech.
        opener = before.rstrip("*_ \t")
        if opener and opener[-1] not in ".!?\n\"\u201d\u201c\u2019',;:\u2014-(":
            continue
        following = re.findall(r"[^\W\d_]+", after[:40])[:2]
        if following and following[0].lower().endswith("ly") and len(following) > 1:
            following = following[1:]  # "Rook slowly opens ..."
        verb = following[0].lower() if following else ""
        if verb in _VERBS or (len(verb) > 3 and verb.endswith(("s", "ed"))):
            return True
    return False


@dataclass(frozen=True)
class Casting:
    reply: bool
    lead: str  # who should speak; "" leaves the choice to the model
    cast: list[str]  # characters the bot may voice in this scene, lead first
    players: list[str]  # names that people are playing here, and characters they are writing
    reason: str
    # Characters on file that a person in the scene is writing: {character: that person}.
    written: dict = None  # type: ignore[assignment]


def decide(
    history: list,
    known_characters: list[str],
    *,
    respond: str = "conversational",
    pinned: str = "",
    mentioned: bool = False,
    replied_to: str = "",
    sticky_messages: int = 2,
    max_cast: int = 4,
    also: dict[str, str] | None = None,
    reserved: list[str] | None = None,
    kinds: list[str] | None = None,
) -> Casting:
    """`history` is a list of rp.prompt.SceneMessage, oldest first.

    `reserved` names characters the bot must not play in this scene, whatever
    the scene itself suggests: not as the speaker, not in the cast, and not
    even when pinned or when the bot voiced them earlier. Naming one of them
    does not call for a reply either.

    `also` maps a character's other names onto the name of their sheet, so
    that being addressed by an old or local name still reaches them.

    `kinds` names species: kinds of creature or people, which are not
    characters. Naming one calls for a reply, since one of them may be meant,
    but for no particular speaker: the model picks who answers.

    respond modes: "off" never replies; "addressed" replies when the bot is
    mentioned, replied to, or one of its characters is named; "conversational"
    also keeps an exchange going when the bot spoke within the last
    `sticky_messages` messages; "always" replies to everything.
    """
    # An opening told by the narrator is nobody's line: it is not a person in
    # the scene, and what it says characters do is not someone playing them.
    people = list(dict.fromkeys(m.author for m in history if not m.is_bot and m.author != NARRATOR))

    also = also or {}

    def sheet_name(name: str) -> str:
        """The sheet a name means, when it is one of a character's other names."""
        return next((sheet for old, sheet in also.items() if same_name(old, name)), name)

    reserved = list(reserved or [])

    def held(name: str) -> bool:
        """Kept for the players in this scene, under this name or another of the character's names."""
        mine = [name, *(old for old, sheet in also.items() if sheet == name)]
        return any(same_name(n, r) for n in mine for r in reserved)

    if pinned and held(pinned):
        pinned = ""  # a claim by a player outranks the pin
    names = list(dict.fromkeys([*( [pinned] if pinned else [] ), *known_characters]))

    # A person who writes what a character does is playing that character,
    # whatever name they post under. Naming a character is not the same as
    # speaking to them. Characters the bot has already voiced in this scene
    # stay the bot's: a line such as "Wren looks tired." about one of those
    # is a remark, not a takeover.
    # A species' name may be part of a character's: "Marsh Hound Moss". Talk
    # of a marsh hound is not talk of Moss, so the species' names are looked
    # for alongside the characters', and where one stands whole, the word is
    # taken to mean the species.
    species = [k for k in kinds or [] if not any(same_name(k, n) for n in names)]

    def named(pool: list[str], text: str) -> list[tuple[int, str]]:
        found = find_characters([*pool, *species], text, also) if species else find_characters(pool, text, also)
        return [(position, name) for position, name in found if name not in species]

    voiced = {sheet_name(m.author) for m in history if m.is_bot}
    written: dict[str, str] = {}
    for message in history:
        if message.is_bot or message.author == NARRATOR:
            continue
        for _, name in named(names, message.text):
            if name in voiced or name == pinned or name in written:
                continue
            mine = [name, *(old for old, sheet in also.items() if sheet == name)]
            if any(narrates(n, message.text) for n in mine):
                written[name] = message.author
    players = list(dict.fromkeys([*people, *written, *reserved]))

    def free(name: str) -> bool:
        if name in written or held(name):
            return False
        # A person posting under one of a character's other names is playing them too.
        mine = [name, *(old for old, sheet in also.items() if sheet == name)]
        return not any(same_character(n, p) for n in mine for p in people)

    def silent(reason: str) -> Casting:
        return Casting(False, "", [], players, reason, written)

    trigger = next((m for m in reversed(history) if not m.is_bot), None)
    if respond == "off" or trigger is None:
        return silent("replies are off" if respond == "off" else "nothing to answer")

    available = [n for n in names if free(n)]
    addressed = named(available, trigger.text)
    replied_to = sheet_name(replied_to) if replied_to else ""

    # Out-of-character asides are left alone unless the bot itself is mentioned.
    if _OOC.match(trigger.text) and not mentioned and respond != "always":
        return silent("out-of-character message")

    bot_turns = [i for i, m in enumerate(history) if m.is_bot]
    last_voice = sheet_name(history[bot_turns[-1]].author) if bot_turns else ""
    since_bot = len(history) - 1 - bot_turns[-1] if bot_turns else None
    # An exchange continues only with the person the bot was answering, so a
    # bystander's remark right after the bot speaks does not draw a reply.
    partner = next(
        (m.author for m in reversed(history[: bot_turns[-1]]) if not m.is_bot), ""
    ) if bot_turns else ""
    conversing = (
        since_bot is not None
        and 1 <= since_bot <= sticky_messages
        and (not partner or trigger.author == partner)
    )

    if pinned:
        lead, reason = pinned, "pinned character"
    elif replied_to:
        lead, reason = replied_to, "reply to that character"
    elif addressed:
        lead, reason = addressed[0][1], "named in the message"
    elif last_voice and (conversing or mentioned):
        lead, reason = last_voice, "continuing the exchange"
    else:
        lead, reason = "", "model chooses the speaker"
    if lead and held(lead):
        # The character who would have answered is a player's now.
        lead, reason = "", "model chooses the speaker"
    # A person who writes what the creature does is playing it themselves.
    kind_named = any(names_kind(k, trigger.text) and not narrates(k, trigger.text) for k in kinds or [])
    if kind_named and not lead:
        reason = "a kind of creature was named"

    if respond == "always" or mentioned or replied_to or addressed or kind_named:
        reply = True
    else:
        reply = respond == "conversational" and conversing
    if not reply:
        return silent("not addressed")

    # The cast: the lead, anyone else named just now, then characters already
    # part of the scene (voiced by the bot earlier, or named in recent messages).
    scene_text = " ".join(m.text for m in history if not m.is_bot)
    earlier_voices = [sheet_name(history[i].author) for i in reversed(bot_turns)]
    in_scene = [n for _, n in named(available, scene_text)]
    # A character the bot's own posts brought in is in the scene as well,
    # though no player has named them yet. They come last: the players' words
    # say more about who matters here than the bot's do.
    brought_in = [n for _, n in named(available, " ".join(m.text for m in history if m.is_bot))]
    cast: list[str] = []
    for name in [lead, *(n for _, n in addressed), *earlier_voices, *in_scene, *brought_in]:
        if name and name != NARRATOR and free(name) and not any(same_name(name, c) for c in cast):
            cast.append(name)
    return Casting(True, lead, cast[:max_cast], players, reason, written)
