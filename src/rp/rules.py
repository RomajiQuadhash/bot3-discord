"""Rules for particular channels, kept in the docs folder as channel-rules.toml.

Some channels have conventions the bot cannot guess: a channel where every
name means a different version of the character, or one that holds setting
lore rather than character descriptions. The server's owner writes those down
here, by channel name, and the bot applies them when it reads that channel.
"""
from __future__ import annotations

import hashlib
import logging
import re
import tomllib
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

TEMPLATE = '''\
# Rules for particular channels. The bot re-reads a channel when its rule changes.
#
# Each section is the name of a channel, a thread or a channel group, as
# Discord shows it. Capitals, spaces, punctuation and emoji do not matter. A
# rule on a channel covers the threads inside it, and a rule on a channel
# group covers every channel in the group.
#
#   character_prefix = "Alternate-"
#       Every character named in this channel is an alternate version of that
#       character. They are filed under the prefixed name ("Alternate-Ada",
#       not "Ada"), so the two versions never share a sheet.
#
#   only = "world"
#       This channel holds lore about the setting, not character descriptions.
#       Only world notes are taken from it and no character sheet is touched.
#
#   world = "Name of a world"
#       File this channel's notes under this world instead of the channel
#       group it sits in.
#
#   note = "One or two sentences."
#       Anything else the bot should know when reading this channel. It is
#       shown to the model with every batch from the channel.
#
#   skip = true
#       Do not learn from this channel at all.
#
# Example:
#
# ["some-channel"]
# character_prefix = "Alternate-"
# note = "Talk here is about the alternate versions of the characters."
'''


def normalise(name: str) -> str:
    """A channel name reduced to its letters and digits, so small differences do not matter.

    "#Side Stories", "side_stories" and an emoji-prefixed "side-stories" all
    come out as "side-stories".
    """
    plain = unicodedata.normalize("NFKD", name or "")
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch)).lower()
    return "-".join(re.findall(r"[a-z0-9]+", plain))


@dataclass(frozen=True)
class Rule:
    character_prefix: str = ""
    only: str = ""
    world: str = ""
    note: str = ""
    skip: bool = False

    def __bool__(self) -> bool:
        return self != Rule()

    def fingerprint(self) -> str:
        return hashlib.sha1(repr(sorted(asdict(self).items())).encode()).hexdigest()[:12]


class ChannelRules:
    def __init__(self, folder: Path) -> None:
        self.path = folder / "channel-rules.toml"

    def ensure_file(self) -> None:
        if not self.path.exists():
            self.path.write_text(TEMPLATE, encoding="utf-8")

    def load(self) -> dict[str, Rule]:
        """Rules by lower-cased channel name. A broken file yields no rules, loudly."""
        if not self.path.exists():
            return {}
        try:
            data = tomllib.loads(self.path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            logger.error("channel-rules.toml could not be read, so no channel rules apply: %s", exc)
            return {}
        rules = {}
        allowed = set(Rule.__dataclass_fields__)
        for name, body in data.items():
            if not isinstance(body, dict):
                continue
            unknown = set(body) - allowed
            if unknown:
                logger.warning("channel-rules.toml: ignoring unknown setting(s) %s", ", ".join(sorted(unknown)))
            rules[normalise(name)] = Rule(**{k: v for k, v in body.items() if k in allowed})
        return rules

    @staticmethod
    def lookup(rules: dict[str, Rule], *names: str) -> Rule:
        """The rule for a source: its own name first, then its parent channel's, then its group's."""
        for name in names:
            rule = rules.get(normalise(name))
            if rule:
                return rule
        return Rule()

    @staticmethod
    def matched(rules: dict[str, Rule], *names: str) -> str:
        """Which rule name applies to a source, or '' if none does."""
        return next((normalise(n) for n in names if normalise(n) in rules), "")
