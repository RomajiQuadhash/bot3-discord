"""Corrections to the notes: numbering, removing, rewording, moving, undoing, restoring, merging."""
import json

import pytest

from rp import content, notes
from rp.cast import decide
from rp.collate import CANON_NOTES, OBSERVED, OWNER_NOTES, Collator
from rp.prompt import SceneMessage

ME = 42


@pytest.fixture
def rook(sheet, docs):
    path = sheet("Rook", **{
        CANON_NOTES: "\n".join(f"- Rook canon fact {c}." for c in "ABCDE"),
        OBSERVED: "- Rook roleplay fact F.\n- Rook roleplay fact G.",
    })
    notes.freeze(docs, ME, "Rook")  # what /notes show does
    return path


def facts(path):
    return [text.replace("Rook ", "").rstrip(".") for _, text in notes.numbered(path)]


def test_numbers_can_be_given_several_ways():
    assert notes.parse_numbers("3") == [3]
    assert notes.parse_numbers("3, 5 8-10") == [3, 5, 8, 9, 10]
    assert notes.parse_numbers("7-5;2") == [2, 5, 6, 7]
    with pytest.raises(ValueError):
        notes.parse_numbers("3, x")


def test_numbers_stay_put_after_a_removal(docs, rook):
    assert notes.remove_notes(docs, ME, "Rook", [2])[0] == [(2, "Rook canon fact B.")]
    # 3 is still the note that was shown as 3, not the one that slid into its place.
    assert notes.remove_notes(docs, ME, "Rook", [3])[0] == [(3, "Rook canon fact C.")]
    assert facts(rook) == ["canon fact A", "canon fact D", "canon fact E", "roleplay fact F", "roleplay fact G"]


def test_a_number_whose_note_is_gone_is_reported_not_guessed(docs, rook):
    notes.remove_notes(docs, ME, "Rook", [2])
    removed, missing = notes.remove_notes(docs, ME, "Rook", [2, 5, 99])
    assert [n for n, _ in removed] == [5] and missing == [2, 99]


def test_undo_puts_everything_back_exactly(docs, rook):
    original = rook.read_text(encoding="utf-8")
    notes.remove_notes(docs, ME, "Rook", [2, 5, 6])
    notes.edit_note(docs, "Rook", 1, "Rook canon fact A, corrected.", viewer=ME)
    notes.move_note(docs, "Rook", 7, "Thistle", viewer=ME)
    notes.add_note(docs, "Rook", "Rook owner fact H.")
    for _ in range(4):
        assert notes.undo(docs)
    assert rook.read_text(encoding="utf-8") == original
    assert notes.numbered(docs.root / "characters" / "thistle.md") == []
    assert notes._rejected_entries(docs) == [], "an undone removal may be filed again"
    assert notes.undo(docs) is None


def test_a_removed_note_is_not_filed_again(docs, rook, collator_cfg):
    notes.remove_notes(docs, ME, "Rook", [1])
    collator = Collator(docs, None, collator_cfg)
    assert collator._without_rejected(rook, ["Rook canon fact A.", "Rook likes tea very much."]) == ["Rook likes tea very much."]


def test_a_reworded_note_goes_with_the_owners_notes(docs, rook):
    notes.edit_note(docs, "Rook", 1, "Rook canon fact A, corrected.", viewer=ME)
    assert notes.numbered(rook)[0] == (OWNER_NOTES, "Rook canon fact A, corrected.")


def test_a_moved_note_lands_in_the_other_sheets_owners_notes(docs, rook):
    notes.move_note(docs, "Rook", 7, "Thistle", viewer=ME)
    assert notes.numbered(docs.root / "characters" / "thistle.md") == [(OWNER_NOTES, "Rook roleplay fact G.")]


def test_an_earlier_removal_can_be_restored(docs, rook):
    notes.remove_notes(docs, ME, "Rook", [6])
    assert [e["fact"] for e in notes.removed_from(docs, "Rook")] == ["Rook roleplay fact F."]
    assert notes.restore(docs, "Rook", 1) == "Rook roleplay fact F."
    assert (OBSERVED, "Rook roleplay fact F.") in notes.numbered(rook)


def test_a_worlds_notes_are_reached_by_name(docs):
    assert notes.target_path(docs, "world: Saltmere")[0] == docs.root / "worlds" / "saltmere.md"
    assert notes.target_path(docs, "world: general")[0] == docs.root / "world.md"


# --- restricted marks --------------------------------------------------------------
def test_marking_by_hand_and_undoing_it(docs, rook):
    changed, missing = notes.restrict_notes(docs, ME, "Rook", [2, 99])
    assert changed == [(2, "Rook canon fact B.")] and missing == [99]
    assert notes.numbered(rook)[1][1] == content.MARK + "Rook canon fact B."
    notes.undo(docs)
    assert notes.numbered(rook)[1][1] == "Rook canon fact B."


def test_the_same_number_still_works_after_marking(docs, rook):
    notes.restrict_notes(docs, ME, "Rook", [2])
    assert notes.remove_notes(docs, ME, "Rook", [2])[0] == [(2, content.MARK + "Rook canon fact B.")]


def test_a_reworded_restricted_note_stays_restricted(docs, rook):
    notes.restrict_notes(docs, ME, "Rook", [2])
    notes.edit_note(docs, "Rook", 2, "Rook canon fact B, reworded.", viewer=ME)
    assert notes.numbered(rook)[0] == (OWNER_NOTES, content.MARK + "Rook canon fact B, reworded.")


# --- merging -----------------------------------------------------------------------
def test_a_merged_name_keeps_meaning_the_kept_character(docs, sheet, collator_cfg):
    sheet("Wren", **{CANON_NOTES: "- Wren keeps the lighthouse."})
    sheet("Alternate-Keeper", **{CANON_NOTES: "- Alternate-Keeper runs the island office."})
    assert notes.merge_sheets(docs, "Alternate-Keeper", "Wren") == 1
    assert docs.other_names() == {"Alternate-Keeper": "Wren"}
    collator = Collator(docs, None, collator_cfg)
    assert collator._resolve_name("alternate-keeper") == "Wren"
    history = [SceneMessage("Dana", "Alternate-Keeper, are you in the office?", False)]
    assert decide(history, docs.character_names(), respond="addressed", also=docs.other_names()).lead == "Wren"


def test_a_tag_only_merge_adds_no_other_name(docs, sheet):
    sheet("Rook", **{CANON_NOTES: "- Rook is a locksmith."})
    sheet("Rook (pat)", **{CANON_NOTES: "- Rook carries a brass key."})
    notes.merge_sheets(docs, "Rook (pat)", "Rook")
    assert docs.other_names() == {}


def test_names_follow_a_sheet_that_is_merged_on(docs, sheet, collator_cfg):
    for name in ("Wren", "Alternate-Keeper", "Marrow"):
        sheet(name, **{CANON_NOTES: f"- {name} has a note."})
    notes.merge_sheets(docs, "Alternate-Keeper", "Wren")
    notes.merge_sheets(docs, "Wren", "Marrow")
    aliases = json.loads((docs.root / "state" / "aliases.json").read_text(encoding="utf-8"))
    assert aliases == {"Alternate-Keeper": "Marrow", "Wren": "Marrow"}
    assert Collator(docs, None, collator_cfg)._resolve_name("Alternate-Keeper") == "Marrow"


def test_the_review_keeps_notes_that_use_a_merged_name(docs, sheet, collator_cfg):
    sheet("Wren", **{CANON_NOTES: "- Wren keeps the lighthouse."})
    sheet("Alternate-Keeper", **{CANON_NOTES: "- Alternate-Keeper dislikes rain."})
    sheet("Thistle", **{CANON_NOTES: "- Thistle sells maps.\n- Alternate-Keeper once fined a ferryman."})
    notes.merge_sheets(docs, "Alternate-Keeper", "Wren")
    assert Collator(docs, None, collator_cfg).move_notes_by_subject() == 1
    wren = [text for _, text in notes.numbered(docs.root / "characters" / "wren.md")]
    assert "Alternate-Keeper dislikes rain." in wren and "Alternate-Keeper once fined a ferryman." in wren
