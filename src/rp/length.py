"""Decide how long a reply should be, and tidy replies that ran over."""
from __future__ import annotations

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

# Rough conversion for English prose, and headroom so replies can end naturally.
TOKENS_PER_WORD = 1.35
HEADROOM = 1.5
# Seconds of the time budget held back for reading the prompt.
PROMPT_RESERVE_SECONDS = 6.0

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
    return min(ORDER, key=lambda name: abs(PRESETS[name][0] - words))


def _auto_mode(partner_texts: list[str]) -> str:
    """Mirror the scene: weight the latest partner message, steadied by the few before it."""
    if not partner_texts:
        return "medium"
    counts = [len(text.split()) for text in partner_texts[-4:]]
    latest = counts[-1]
    earlier = counts[:-1]
    blended = 0.6 * latest + 0.4 * median(earlier) if earlier else float(latest)
    mode = _nearest_preset(blended)
    if EXPANSIVE_CUES.search(partner_texts[-1]) and mode != "long":
        mode = ORDER[ORDER.index(mode) + 1]
    return mode


def plan_length(
    mode: str,
    partner_texts: list[str],
    tokens_per_second: float | None = None,
    max_seconds: float | None = None,
) -> LengthPlan:
    """Resolve a length mode into a word target, a token cap and an instruction.

    `mode` is a preset name or "auto". When the measured generation speed and a
    time budget are given, the target shrinks so the reply can finish in time
    instead of being cut off.
    """
    resolved = _auto_mode(partner_texts) if mode == "auto" else mode
    if resolved not in PRESETS:
        raise ValueError(f"Unknown length mode: {mode!r}")

    if tokens_per_second and max_seconds:
        budget = int(tokens_per_second * max(max_seconds - PROMPT_RESERVE_SECONDS, 1.0))
        while resolved != "brief" and PRESETS[resolved][0] * TOKENS_PER_WORD > budget:
            resolved = ORDER[ORDER.index(resolved) - 1]
    else:
        budget = None

    target_words, instruction = PRESETS[resolved]
    max_tokens = int(target_words * TOKENS_PER_WORD * HEADROOM) + 24
    if budget is not None:
        max_tokens = max(min(max_tokens, budget), 32)
    return LengthPlan(resolved, target_words, max_tokens, instruction)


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
