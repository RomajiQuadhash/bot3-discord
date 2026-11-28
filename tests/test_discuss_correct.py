"""/discuss looks the notes up; /correct turns a plain correction into changes to them."""
import pytest

from rp import correct, notes
from rp.collate import CANON_NOTES, CANON_TEXT, OBSERVED, OWNER_NOTES, WORLDS
from rp.discuss import Note, build_messages, footer, gather


@pytest.fixture
def world(sheet, docs):
    (docs.root / "premise.md").write_text("Saltmere is a chain of fog-bound islands. The Upper Shelf is reached through the tide door.", encoding="utf-8")
    sheet("Wren", **{WORLDS: "- Saltmere", OWNER_NOTES: "- Wren is left-handed.",
                     CANON_TEXT: "Wren is the keeper of the Gull Rock lighthouse.",
                     CANON_NOTES: "- Wren holds the only key to the lamp room.\n- Wren distrusts the ferrymen's guild.",
                     OBSERVED: "- Wren is afraid of deep water."})
    sheet("Alternate-Wren", **{CANON_NOTES: "- Alternate-Wren abandoned the lighthouse and sells salvage."})
    sheet("Rook", **{CANON_NOTES: "- Rook is a locksmith on Gull Rock.\n- Rook once copied a key for the ferrymen's guild."})
    for n in range(30):
        sheet(f"Islander {n}", **{CANON_NOTES: f"- Islander {n} keeps goats."})
    (docs.root / "worlds" / "saltmere.md").write_text("# Saltmere\n\n## Canon notes\n\n- The ferrymen's guild controls all rowing boats.\n", encoding="utf-8")
    (docs.root / "worlds" / "upper-shelf.md").write_text("# Upper Shelf\n\n## Canon notes\n\n- The tide door opens at the lowest spring tide.\n", encoding="utf-8")
    return docs


def headings(found):
    return [line[3:] for line in found.text.splitlines() if line.startswith("## ")]


def test_a_named_character_brings_their_whole_sheet(world):
    found = gather(world, "What is Wren like?", 6000)
    assert "Character: Wren" in headings(found) and "Character: Alternate-Wren" not in headings(found)
    assert found.sources == ["Wren"]


def test_a_named_world_brings_its_notes(world):
    found = gather(world, "How do you get to the Upper Shelf?", 6000)
    assert "World: Upper Shelf" in headings(found) and "tide door" in found.text


def test_other_notes_are_found_by_shared_words(world):
    found = gather(world, "What does the ferrymen's guild do?", 6000)
    assert "[world Saltmere] The ferrymen's guild controls all rowing boats." in found.text
    assert "[Rook] Rook once copied a key for the ferrymen's guild." in found.text
    assert "goats" not in found.text


def test_the_channels_world_is_used_when_none_is_named(world):
    assert "World: Saltmere" in headings(gather(world, "What is the weather like?", 6000, "Saltmere"))


def test_nothing_relevant_is_said_plainly(world):
    found = gather(world, "Who invented the telephone?", 6000)
    assert found.sources == [] and "premise alone" in footer(found)


def test_the_lookup_stays_within_its_size(world):
    assert len(gather(world, "What does the ferrymen's guild do with goats and keys?", 1500).text) <= 1600


def test_the_notes_shown_are_remembered_with_where_they_live(world):
    found = gather(world, "Who holds the key to the lighthouse lamp, and is Wren afraid of anything?", 6000)
    key = next(n for n in found.notes if "only key" in n.text)
    assert (key.source, key.file, key.section) == ("Wren", "characters/wren.md", CANON_NOTES)


def test_the_answer_is_asked_to_stay_general_only_where_filtered(world):
    found = gather(world, "What is Wren like?", 6000)
    assert "general audience" in build_messages("q", found, 150, True)[0]["content"]
    assert "general audience" not in build_messages("q", found, 150, False)[0]["content"]


# --- /correct ----------------------------------------------------------------------
@pytest.fixture
def discussion(world):
    found = gather(world, "Who holds the key to the lighthouse lamp, and is Wren afraid of anything?", 6000)
    return correct.Discussion("q", "Wren holds the only key. Wren is afraid of deep water.", found.notes, found.sources)


def number_of(discussion, words):
    return next(n for n, note in enumerate(discussion.notes, 1) if words in note.text)


def test_a_proposal_is_checked_before_it_is_shown(discussion):
    offered = correct.offered_names(discussion, ["Rook"])
    key, water = number_of(discussion, "only key"), number_of(discussion, "deep water")
    proposal = {"changes": [{"note": key, "action": "reword", "text": "Wren and Rook each hold a key to the lamp room."},
                            {"note": water, "action": "remove", "text": ""},
                            {"note": 99, "action": "remove", "text": ""},       # no such note
                            {"note": key, "action": "remove", "text": ""}],     # the same note twice
                "add": [{"about": "Rook", "text": "Rook is afraid of deep water."},
                        {"about": "Somebody Else", "text": "Filed under a name that was not offered."},
                        {"about": "world: general", "text": "Short."}]}
    changes, why = correct.read_changes(proposal, discussion, offered)
    assert [(c["kind"], c["source"]) for c in changes] == [("reword", "Wren"), ("remove", "Wren"), ("add", "Rook")] and why == ""


def test_a_proposal_that_touches_most_notes_is_refused(discussion):
    wild = {"changes": [{"note": n, "action": "remove", "text": ""} for n in range(1, len(discussion.notes) + 1)], "add": []}
    changes, why = correct.read_changes(wild, discussion, correct.offered_names(discussion))
    assert changes == [] and "most of the notes" in why


def test_a_sentence_that_has_become_about_someone_else_moves_to_their_sheet():
    notes_used = [Note("Wren", "characters/wren.md", OBSERVED, "Wren is afraid of deep water."),
                  Note("Wren", "characters/wren.md", CANON_NOTES, "Wren holds the only key."),
                  Note("world Saltmere", "worlds/saltmere.md", CANON_NOTES, "Storms close the channels for days."),
                  *(Note("Wren", "characters/wren.md", CANON_NOTES, f"Wren filler note {n}.") for n in range(4))]
    d = correct.Discussion("q", "a", notes_used, ["Wren", "world Saltmere"])
    proposal = {"changes": [{"note": 1, "action": "reword", "text": "[Wren] Rook is afraid of deep water."},
                            {"note": 3, "action": "reword", "text": "Storms close the channels for weeks."}], "add": []}
    changes, _ = correct.read_changes(proposal, d, correct.offered_names(d, ["Rook"]))
    assert [(c["kind"], c["source"], c["new"]) for c in changes] == [
        ("remove", "Wren", ""), ("reword", "world Saltmere", "Storms close the channels for weeks."),
        ("add", "Rook", "Rook is afraid of deep water.")]


def test_applying_and_undoing_a_correction_as_one_step(world, discussion):
    before = {name: notes.numbered(world.root / "characters" / f"{name}.md") for name in ("wren", "rook")}
    changes = [{"kind": "reword", "file": "characters/wren.md", "section": CANON_NOTES,
                "old": "Wren holds the only key to the lamp room.", "new": "Wren and Rook each hold a key to the lamp room."},
               {"kind": "remove", "file": "characters/wren.md", "section": OBSERVED, "old": "Wren is afraid of deep water.", "new": ""},
               {"kind": "add", "about": "Rook", "new": "Rook is afraid of deep water."},
               {"kind": "remove", "file": "characters/wren.md", "section": CANON_NOTES, "old": "A note that is no longer there.", "new": ""}]
    assert len(notes.apply_changes(world, changes, "test")) == 3, "a note that has changed since is skipped"
    wren = [text for _, text in notes.numbered(world.root / "characters" / "wren.md")]
    assert "Wren and Rook each hold a key to the lamp room." in wren and "Wren is afraid of deep water." not in wren
    assert (OWNER_NOTES, "Rook is afraid of deep water.") in notes.numbered(world.root / "characters" / "rook.md")
    assert notes.undo(world) == "Reversed a correction of 3 note(s)."
    assert {name: notes.numbered(world.root / "characters" / f"{name}.md") for name in ("wren", "rook")} == before
    assert notes._rejected_entries(world) == []
