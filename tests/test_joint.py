"""A name such as "Ada and Bram" is two characters: notes are filed under each, and a joint sheet is split."""
import json

import pytest

from conftest import run
from rp.collate import CANON_NOTES, CANON_TEXT, OBSERVED, WORLDS, Collator, SourceMessage, joint_parts, parse_sheet, split_facts
from rp.rules import Rule


class Extracting(Collator):
    """A note-taker whose model answer is supplied by the test."""

    async def extract(self, messages, kind, rule=Rule()):
        return self.answer, False


def sections(docs, name):
    path = docs.root / "characters" / f"{name.lower().replace(' ', '-')}.md"
    return parse_sheet(path.read_text(encoding="utf-8"))[1] if path.exists() else None


@pytest.mark.parametrize("name, parts", [
    ("Ada and Bram", ["Ada", "Bram"]),
    ("Ada & Bram", ["Ada", "Bram"]),
    ("Ada, Bram and Old Tom Barley", ["Ada", "Bram", "Old Tom Barley"]),
    ("Ada + Bram", ["Ada", "Bram"]),
])
def test_names_joined_together_are_several_characters(name, parts):
    assert joint_parts(name) == parts


@pytest.mark.parametrize("name", [
    "Ada", "Rook, the Gate Keeper", "Beauty and the Beast", "Captain Ada and her crew",
    "Sandra", "Anderson", "Ada and Ada",
])
def test_one_name_stays_one(name):
    assert joint_parts(name) == []


def test_the_owner_can_say_a_joined_name_is_one_character():
    assert joint_parts("Salt and Pepper", ["salt and pepper"]) == []


def test_each_note_goes_to_whoever_it_names():
    shared = split_facts(["Ada", "Bram"], ["Ada mends clocks.", "Bram is afraid of water.", "They share a house.",
                                           "Ada and Bram are cousins."])
    assert shared == {
        "Ada": ["Ada mends clocks.", "They share a house.", "Ada and Bram are cousins."],
        "Bram": ["Bram is afraid of water.", "They share a house.", "Ada and Bram are cousins."],
    }


def test_a_pair_reported_together_is_filed_apart(docs, collator_cfg):
    collator = Extracting(docs, None, collator_cfg)
    collator.answer = {"characters": [{"name": "Ada and Bram", "facts": ["Ada mends clocks.", "Bram is afraid of water."]}],
                       "world": []}
    text = "Ada mends clocks. Bram is afraid of water."
    run(collator.ingest([SourceMessage(1, "the-cousins", "Dana", text, False, "Saltmere")], "canon"))
    assert sections(docs, "Ada and Bram") is None
    ada, bram = sections(docs, "Ada"), sections(docs, "Bram")
    assert ada[CANON_NOTES] == "- Ada mends clocks." and bram[CANON_NOTES] == "- Bram is afraid of water."
    # The owner's own words describe both, so both keep them.
    assert ada[CANON_TEXT] == text and bram[CANON_TEXT] == text


def test_two_who_only_shared_a_batch_do_not_get_each_others_description(docs, collator_cfg):
    collator = Extracting(docs, None, collator_cfg)
    collator.answer = {"characters": [{"name": "Ada and Bram", "facts": ["Ada mends clocks.", "Bram is afraid of water."]}],
                       "world": []}
    run(collator.ingest([
        SourceMessage(1, "characters", "Dana", "Ada mends clocks in the square.", False, ""),
        SourceMessage(2, "characters", "Dana", "Bram is afraid of water and lives inland.", False, ""),
    ], "canon"))
    assert sections(docs, "Ada")[CANON_TEXT] == "Ada mends clocks in the square."
    assert sections(docs, "Bram")[CANON_TEXT] == "Bram is afraid of water and lives inland."


def test_a_joint_sheet_on_file_is_taken_apart_and_kept_aside(docs, sheet, collator_cfg):
    sheet("Ada", **{CANON_NOTES: "- Ada mends clocks."})
    joint = sheet("Ada and Bram", **{
        WORLDS: "- Saltmere",
        CANON_NOTES: "- Ada mends clocks.\n- Bram is afraid of water.",
        OBSERVED: "- They were seen at the harbour together.",
    })
    log = docs.root / "state" / "provenance.jsonl"
    log.write_text(json.dumps({"file": "characters/ada-and-bram.md", "section": CANON_NOTES,
                               "fact": "Bram is afraid of water.", "source": "the-cousins"}) + "\n", encoding="utf-8")
    collator = Collator(docs, None, collator_cfg)
    assert collator.split_joint_sheets() == [("Ada and Bram", ["Ada", "Bram"])]
    assert not joint.exists() and list((docs.root / "_superseded").glob("*-split/ada-and-bram.md"))
    ada, bram = sections(docs, "Ada"), sections(docs, "Bram")
    assert ada[CANON_NOTES] == "- Ada mends clocks." and bram[CANON_NOTES] == "- Bram is afraid of water."
    assert ada[OBSERVED] == bram[OBSERVED] == "- They were seen at the harbour together."
    assert ada[WORLDS] == bram[WORLDS] == "- Saltmere"
    # Where a note came from is still known at its new place.
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert {"file": "characters/bram.md", "section": CANON_NOTES, "fact": "Bram is afraid of water.",
            "source": "the-cousins"} in entries
    assert collator.split_joint_sheets() == []
    assert set(docs.character_names()) == {"Ada", "Bram"}


def test_a_name_the_owner_listed_is_left_whole(docs, sheet, collator_cfg):
    sheet("Salt and Pepper", **{CANON_NOTES: "- Salt and Pepper is a two-headed cat."})
    collator_cfg.joint_names = ["Salt and Pepper"]
    assert Collator(docs, None, collator_cfg).split_joint_sheets() == []
    assert docs.character_names() == ["Salt and Pepper"]
