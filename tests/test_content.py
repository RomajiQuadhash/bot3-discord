"""Restricted notes: how they get marked, and where they may be used."""
import json

import pytest

from conftest import run
from rp import content, notes
from rp.collate import CANON_NOTES, CANON_TEXT, OBSERVED, OWNER_NOTES, Collator, SourceMessage, merge_rebuilt, parse_sheet
from rp.content import MARK, RESTRICTED_TEXT
from rp.discuss import gather
from rp.guide import build_guide
from rp.prompt import build_system_prompt
from rp.rules import ChannelRules, Rule
from types import SimpleNamespace


def sections(docs, name, folder="characters"):
    from rp.docs import slugify
    return parse_sheet((docs.root / folder / f"{slugify(name)}.md").read_text(encoding="utf-8"))[1]


# --- where they may be used ------------------------------------------------------
@pytest.mark.parametrize("kinds, default, threads_and_dms", [
    (set(), False, False),
    ({"threads"}, False, True),
    ({"age_restricted"}, True, False),
    ({"threads", "age_restricted"}, True, True),
    ({"dms"}, False, True),
])
def test_the_servers_setting_decides_by_kind_of_place(kinds, default, threads_and_dms):
    assert content.allowed_here(kinds, ["age_restricted"]) is default
    assert content.allowed_here(kinds, ["threads", "dms"]) is threads_and_dms


def test_a_channels_own_setting_wins():
    assert content.allowed_here(set(), ["threads"], content.OPEN)
    assert not content.allowed_here({"threads"}, ["threads"], content.FILTERED)


def test_what_a_filtered_place_is_given(sheet, docs):
    sheet("Wren", **{CANON_TEXT: "Wren keeps the lighthouse.", RESTRICTED_TEXT: "A held-back passage.",
                     CANON_NOTES: f"- Wren is left-handed.\n- {MARK}Wren drinks at the cellar."})
    doc = docs.character_sheet("Wren")
    closed, opened = content.visible(doc, False), content.visible(doc, True)
    assert "cellar" not in closed and "held-back" not in closed and "left-handed" in closed
    assert "cellar" in opened and "held-back" in opened
    assert "restricted" not in opened.lower(), "the mark and the section name are not shown to the model"


def test_the_prompt_asks_for_a_general_audience_only_where_filtered():
    assert "general audience" in build_system_prompt({}, [], general_audience=True)
    assert "general audience" not in build_system_prompt({}, [], general_audience=False)


def test_discuss_and_the_guide_leave_restricted_notes_out(sheet, docs):
    sheet("Wren", **{CANON_NOTES: f"- Wren keeps the lighthouse.\n- {MARK}Wren drinks at the cellar."})
    assert "cellar" not in gather(docs, "Where does Wren drink?", 6000, "", False).text
    assert "cellar" in gather(docs, "Where does Wren drink?", 6000, "", True).text
    limits = SimpleNamespace(world_notes_limit=25, character_notes_limit=8, character_observed_limit=4)
    assert "cellar" not in build_guide(docs, limits)


# --- by channel rule ---------------------------------------------------------------
def test_restricted_does_not_force_a_re_read_but_other_settings_do():
    assert Rule(restricted=True).fingerprint() == Rule().fingerprint()
    assert Rule(character_prefix="x").fingerprint() != Rule().fingerprint()


def test_restricted_is_inherited_from_the_channel_group(docs):
    (docs.root / "channel-rules.toml").write_text(
        '["Night Shelf"]\nrestricted = true\n\n["side-stories"]\ncharacter_prefix = "Alternate-"\n', encoding="utf-8")
    rules = ChannelRules(docs.root).load()
    assert ChannelRules.restricted(rules, "side-stories", "", "Night Shelf")
    assert not ChannelRules.restricted(rules, "side-stories", "", "Saltmere")


class Extracting(Collator):
    """A note-taker whose model answer is supplied by the test."""

    async def extract(self, messages, kind, rule=Rule()):
        return self.answer, False


def message(n, source, text, world):
    return SourceMessage(n, source, "Dana", text, False, world)


def test_what_is_learned_from_a_restricted_source_is_marked(docs, collator_cfg):
    collator = Extracting(docs, None, collator_cfg)
    collator.answer = {"characters": [{"name": "Wren", "facts": ["Wren keeps the Gull Rock lighthouse."]}], "world": []}
    run(collator.ingest([message(1, "wren", "Wren keeps the Gull Rock lighthouse.", "Saltmere")], "canon", Rule()))
    collator.answer = {"characters": [{"name": "Wren", "facts": ["Wren drinks at the cellar.", "Wren keeps the Gull Rock lighthouse."]}],
                       "world": ["The cellar never closes."]}
    run(collator.ingest([message(2, "wren-after-dark", "Wren drinks at the cellar, which never closes. Wren keeps the Gull Rock lighthouse.",
                                 "Night Shelf")], "canon", Rule(restricted=True)))
    wren = sections(docs, "Wren")
    assert wren[CANON_NOTES].splitlines() == ["- Wren keeps the Gull Rock lighthouse.", f"- {MARK}Wren drinks at the cellar."]
    assert CANON_TEXT in wren and wren[RESTRICTED_TEXT].startswith("Wren drinks at the cellar")
    assert sections(docs, "Night Shelf", "worlds")[CANON_NOTES] == f"- {MARK}The cellar never closes."


@pytest.fixture
def rook_with_sources(sheet, docs):
    sheet("Rook", **{CANON_TEXT: "Rook is a locksmith.", OWNER_NOTES: "- Rook owes the owner a favour.",
                     CANON_NOTES: "- Rook picks locks at the market.\n- Rook is afraid of deep water.",
                     OBSERVED: "- Rook gambles on the Row."})
    with open(docs.root / "state" / "provenance.jsonl", "a", encoding="utf-8") as fh:
        for fact, source, world, kind in (("Rook picks locks at the market.", "rook", "Lantern Row", "canon"),
                                          ("Rook is afraid of deep water.", "rook", "Lantern Row", "canon"),
                                          ("Rook is afraid of deep water.", "harbour-chat", "Saltmere", "lore"),
                                          ("Rook gambles on the Row.", "back-room", "Lantern Row", "lore")):
            fh.write(json.dumps({"file": "characters/rook.md", "section": "x", "fact": fact, "source": source,
                                 "world": world, "kind": kind}) + "\n")


def set_rules(docs, text):
    (docs.root / "channel-rules.toml").write_text(text, encoding="utf-8")
    return ChannelRules(docs.root).load()


def test_a_rule_made_restricted_marks_notes_already_on_file(docs, rook_with_sources, collator_cfg):
    collator = Collator(docs, None, collator_cfg)
    assert collator.apply_restrictions(set_rules(docs, '["Lantern Row"]\nrestricted = true\n')) == (2, 0, 1)
    rook = sections(docs, "Rook")
    assert rook[CANON_NOTES].splitlines() == [f"- {MARK}Rook picks locks at the market.", "- Rook is afraid of deep water."], \
        "a note also learned somewhere unrestricted stays open"
    assert rook[OBSERVED] == f"- {MARK}Rook gambles on the Row." and rook[OWNER_NOTES] == "- Rook owes the owner a favour."
    assert RESTRICTED_TEXT in rook and CANON_TEXT not in rook
    assert collator.restriction_changes(ChannelRules(docs.root).load()) == (set(), set())


def test_lifting_the_rule_unmarks_them_but_leaves_marks_set_by_hand(docs, rook_with_sources, collator_cfg):
    collator = Collator(docs, None, collator_cfg)
    collator.apply_restrictions(set_rules(docs, '["Lantern Row"]\nrestricted = true\n'))
    notes.freeze(docs, 5, "Rook")
    number = next(n for n, (_, t) in enumerate(notes.numbered(docs.root / "characters" / "rook.md"), 1) if "deep water" in t)
    notes.restrict_notes(docs, 5, "Rook", [number])
    assert collator.apply_restrictions(set_rules(docs, "")) == (0, 2, 1), "the rule takes back only its own two marks"
    rook = sections(docs, "Rook")
    assert rook[CANON_NOTES].splitlines() == ["- Rook picks locks at the market.", f"- {MARK}Rook is afraid of deep water."]
    assert CANON_TEXT in rook and RESTRICTED_TEXT not in rook


# --- by the model ------------------------------------------------------------------
class Judging(Collator):
    """Stands in for the model: flags any item containing the word 'explicit'."""

    calls, broken = 0, False

    async def _ask(self, instructions, text, schema):
        Judging.calls += 1
        self.shown = text
        if Judging.broken:
            return {}, False
        return {"restricted": [int(line.split(".", 1)[0]) for line in text.splitlines() if "explicit" in line]}, False


@pytest.fixture
def judged(sheet, docs, collator_cfg):
    sheet("Wren", **{OWNER_NOTES: "- An owner's note, never judged, however explicit.",
                     CANON_TEXT: "Wren is the keeper of the lighthouse.",
                     CANON_NOTES: "- Wren keeps the lighthouse.\n- A scene described in explicit detail.",
                     OBSERVED: "- Wren is left-handed."})
    sheet("Rook", **{CANON_TEXT: "Rook is a locksmith. A long passage in explicit detail.", OBSERVED: "- Rook fears deep water."})
    Judging.calls, Judging.broken = 0, False
    return Judging(docs, None, collator_cfg)


def test_the_model_marks_notes_and_moves_a_description_whole(docs, judged):
    assert run(judged.review_content_of(docs.root / "characters" / "wren.md", "anything explicit")) == (4, 1)
    assert run(judged.review_content_of(docs.root / "characters" / "rook.md", "anything explicit")) == (2, 1)
    wren, rook = sections(docs, "Wren"), sections(docs, "Rook")
    assert wren[CANON_NOTES].splitlines()[1] == f"- {MARK}A scene described in explicit detail."
    assert MARK not in wren[OWNER_NOTES] and CANON_TEXT in wren
    assert RESTRICTED_TEXT in rook and CANON_TEXT not in rook and MARK not in rook[OBSERVED]


def test_each_note_is_judged_once(docs, judged):
    path = docs.root / "characters" / "wren.md"
    run(judged.review_content_of(path, "x"))
    calls = Judging.calls
    assert run(judged.review_content_of(path, "x")) == (0, 0) and Judging.calls == calls
    assert path not in judged.content_unjudged()


def test_a_mark_lifted_by_hand_is_not_put_back(docs, judged):
    path = docs.root / "characters" / "wren.md"
    run(judged.review_content_of(path, "x"))
    notes.freeze(docs, 5, "Wren")
    number = next(n for n, (_, t) in enumerate(notes.numbered(path), 1) if content.is_marked(t))
    notes.restrict_notes(docs, 5, "Wren", [number], False)
    assert run(judged.review_content_of(path, "x")) == (0, 0)
    assert MARK not in sections(docs, "Wren")[CANON_NOTES]


def test_an_unreadable_answer_leaves_the_notes_to_be_judged_again(docs, judged):
    Judging.broken = True
    path = docs.root / "characters" / "wren.md"
    assert run(judged.review_content_of(path, "x")) == (0, 0)
    assert path in judged.content_unjudged()


# --- keeping the marks -------------------------------------------------------------
def test_a_description_is_held_back_while_a_note_from_it_is_restricted(sheet, docs, collator_cfg):
    sheet("Wren", **{CANON_TEXT: "Wren keeps the lighthouse. More.", CANON_NOTES: f"- {MARK}A restricted note from the description."})
    sheet("Rook", **{CANON_TEXT: "Rook is a locksmith.", OBSERVED: f"- {MARK}Restricted, but seen in roleplay."})
    collator = Collator(docs, None, collator_cfg)
    assert collator.hold_back_descriptions() == (1, 0)
    assert RESTRICTED_TEXT in sections(docs, "Wren") and CANON_TEXT in sections(docs, "Rook")
    notes.freeze(docs, 5, "Wren")
    notes.restrict_notes(docs, 5, "Wren", [1], False)
    assert collator.hold_back_descriptions() == (0, 1)
    assert CANON_TEXT in sections(docs, "Wren")


def test_a_rebuild_keeps_marks_on_notes_that_come_back_word_for_word():
    live = {OWNER_NOTES: "- Mine.", OBSERVED: "- Seen in roleplay.", RESTRICTED_TEXT: "The old description.",
            CANON_NOTES: f"- Open note.\n- {MARK}Restricted note.\n- {MARK}Note the rebuild rewords."}
    rebuilt = {CANON_TEXT: "The new description.", CANON_NOTES: "- Open note.\n- Restricted note.\n- A note reworded by the rebuild."}
    merged = merge_rebuilt(live, rebuilt)
    assert merged[CANON_NOTES].splitlines() == ["- Open note.", f"- {MARK}Restricted note.", "- A note reworded by the rebuild."]
    assert merged[RESTRICTED_TEXT] == "The new description." and CANON_TEXT not in merged, "a held-back description stays held back"
    assert merged[OWNER_NOTES] == "- Mine." and merged[OBSERVED] == "- Seen in roleplay."


def test_a_rebuild_replaces_only_what_comes_from_the_descriptions():
    merged = merge_rebuilt({CANON_NOTES: "- Old.", "My own section": "kept"}, {})
    assert CANON_NOTES not in merged and merged["My own section"] == "kept"


class Careless(Collator):
    """A model that drops every other note and strips anything that looks like a mark."""

    shown: list = []

    async def _ask(self, instructions, text, schema):
        Careless.shown.append(text)
        return {"facts": [line[2:].replace(MARK, "") for line in text.splitlines()][::2]}, False


def test_condensing_cannot_drop_or_spread_a_mark(docs, collator_cfg):
    Careless.shown = []
    facts = [f"Open fact number {n} about the harbour." for n in range(40)] + [content.mark(f"Restricted fact number {n}.") for n in range(20)]
    out = run(Careless(docs, None, collator_cfg)._consolidate(facts))
    assert not any(MARK in text for text in Careless.shown), "the model never sees the mark"
    assert not any("Open fact" in text and "Restricted fact" in text for text in Careless.shown)
    assert all(content.is_marked(f) for f in out if "Restricted fact" in f)
    assert not any(content.is_marked(f) for f in out if "Open fact" in f)
