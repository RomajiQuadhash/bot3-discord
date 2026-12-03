"""Decide how long a reply should be, and tidy replies that ran over."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from statistics import median

# Preset name -> (target words, instruction given to the model).
PRESETS: dict[str, tuple[int, str]] = {
    "brief": (25, "Keep it to one or two sentences: a quick beat of speech or action."),
    "short": (60, "Write one short paragraph, three or four sentences."),
    "medium": (130, "Write one or two paragraphs."),
    "long": (260, "Write three or four paragraphs, with room for description and inner detail."),
}
ORDER = ["brief", "short", "medium", "long"]
# Modes that read the length off the scene. "auto" matches the other person;
# "auto-shorter" aims a little under them, without fixing a length.
AUTO, SHORTER = "auto", "auto-shorter"
MODES = [AUTO, SHORTER, *ORDER]
# How much of the other person's length "auto-shorter" aims for, and the least it asks for.
SHORTER_SHARE = 0.7
SHORTER_FLOOR = 15

# Rough conversion for English prose, and headroom so replies can end naturally.
TOKENS_PER_WORD = 1.35
HEADROOM = 1.5

# A partner asking for scenery wants more than their own message length back.
EXPANSIVE_CUES = re.compile(
    r"\b(describe|look(s|ing)? around|what do (i|we) see|set the scene|in detail|explore[sd]?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LengthPlan:
    mode: str
    target_words: int
    max_tokens: int
    instruction: str


def _nearest_preset(words: float) -> str:
    # Compare by ratio, not difference: 40 words is nearer to 60 than to 25.
    words = max(words, 1.0)
    return min(ORDER, key=lambda name: abs(math.log(PRESETS[name][0] / words)))


def _scene_words(partner_texts: list[str]) -> float:
    """The length the scene is being written at: the latest partner message, lifted by longer ones before it."""
    counts = [len(text.split()) for text in partner_texts[-4:]]
    latest = counts[-1]
    earlier = counts[:-1]
    return max(latest, 0.7 * latest + 0.3 * median(earlier)) if earlier else float(latest)


def _auto_mode(partner_texts: list[str]) -> str:
    """Mirror the scene: match the latest partner message, lifted by longer ones before it."""
    if not partner_texts:
        return "medium"
    mode = _nearest_preset(_scene_words(partner_texts))
    if EXPANSIVE_CUES.search(partner_texts[-1]) and mode != "long":
        mode = ORDER[ORDER.index(mode) + 1]
    return mode


def plan_length(
    mode: str, partner_texts: list[str], budget_tokens: int | None = None
) -> LengthPlan:
    """Resolve a length mode into a word target, a token cap and an instruction.

    `mode` is a preset name, "auto" or "auto-shorter". `budget_tokens` is how
    many tokens the model can write in the time allowed (see
    services.llm.Pace); when given, the plan steps down a preset rather than
    letting the reply be cut off.

    "auto" picks the preset nearest the other person's length, which as often
    as not is the one above it. "auto-shorter" asks for a number of words, a
    share of theirs, so it follows the scene up and down without the jumps
    between presets and comes out a little under them every time.
    """
    if mode == SHORTER:
        return _shorter(partner_texts, budget_tokens)
    resolved = _auto_mode(partner_texts) if mode == "auto" else mode
    if resolved not in PRESETS:
        raise ValueError(f"Unknown length mode: {mode!r}")

    if budget_tokens is not None:
        while resolved != "brief" and PRESETS[resolved][0] * TOKENS_PER_WORD > budget_tokens:
            resolved = ORDER[ORDER.index(resolved) - 1]

    target_words, instruction = PRESETS[resolved]
    max_tokens = int(target_words * TOKENS_PER_WORD * HEADROOM) + 24
    if budget_tokens is not None:
        max_tokens = max(min(max_tokens, budget_tokens), 32)
    return LengthPlan(resolved, target_words, max_tokens, instruction)


def _shorter(partner_texts: list[str], budget_tokens: int | None) -> LengthPlan:
    words = SHORTER_SHARE * _scene_words(partner_texts) if partner_texts else float(PRESETS["short"][0])
    if partner_texts and EXPANSIVE_CUES.search(partner_texts[-1]):
        words *= 1.6  # asked to describe: more than their own length back, as "auto" gives
    words = min(max(words, SHORTER_FLOOR), PRESETS["long"][0])
    if budget_tokens is not None:
        words = max(min(words, budget_tokens / TOKENS_PER_WORD), SHORTER_FLOOR)
    target = int(round(words / 5) * 5)
    shape = _nearest_preset(target)
    instruction = (
        f"{PRESETS[shape][1]} About {target} words. Stop when the beat is done: "
        "do not pad it out, and do not outlast the message you are answering."
    )
    max_tokens = int(target * TOKENS_PER_WORD * HEADROOM) + 24
    if budget_tokens is not None:
        max_tokens = max(min(max_tokens, budget_tokens), 32)
    return LengthPlan(f"{SHORTER}: {shape}", target, max_tokens, instruction)


_SENTENCE_END = re.compile(r'[.!?…]["”\')\]*_]*(?=\s|$)|\*(?=\s|$)')


def trim_to_sentence(text: str) -> str:
    """Cut a reply that hit the token cap back to its last complete sentence."""
    ends = [m.end() for m in _SENTENCE_END.finditer(text)]
    if not ends or ends[-1] < len(text) * 0.2:
        return text.rstrip()
    trimmed = text[: ends[-1]].rstrip()
    # An odd number of asterisks means an action was left open; close it.
    if trimmed.count("*") % 2 == 1:
        trimmed += "*"
    return trimmed
