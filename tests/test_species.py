"""A species is a kind of creature or people. It has notes, but it is not a character to be played."""
import cogs.notes as notes_cog
from conftest import run
from rp import notes
from rp.cast import decide, names_kind
from rp.collate import CANON_NOTES, OBSERVED, Collator, SourceMessage, match_sheet, parse_sheet, transcript
from rp.guide import build_guide
from rp.prompt import SceneMessage, build_system_prompt
from rp.rules import Rule
from standins import DM, Channel, Interaction, make_bot, make_roleplay, say
from types import SimpleNamespace

HOUND = "Marsh Hound"


def scene(*lines):
    return [SceneMessage(author, text, False) for author, text in lines]


def hounds(sheet, docs, mark=True):
    sheet(HOUND, **{CANON_NOTES: "- Marsh Hounds hunt in threes.\n- A Marsh Hound cannot cross salt water."})
    sheet("Moss", **{CANON_NOTES: "- Moss is a Marsh Hound who guards the ferry."})
    sheet("Wren", **{CANON_NOTES: "- Wren keeps the lighthouse."})
    if mark:
        docs.set_species(HOUND, True)


# --- naming a kind -----------------------------------------------------------------
def test_a_kind_is_named_by_its_whole_name_one_or_many():
    assert names_kind(HOUND, "A marsh hound watches from the reeds.")
    assert names_kind(HOUND, "Three Marsh Hounds circle the boat.")
    assert names_kind("Fox", "Two foxes slip past.")
    assert not names_kind(HOUND, "The hound sleeps in the marsh.")
    assert not names_kind("Fox", "Foxglove grows here.")


def test_marking_is_remembered_and_can_be_taken_back(docs, sheet):
    hounds(sheet, docs, mark=False)
    assert docs.species_names() == []
    docs.set_species("marsh hound", True)
    assert docs.species_names() == [HOUND]
    docs.set_species(HOUND, False)
    assert docs.species_names() == []


# --- casting -------------------------------------------------------------------------
def test_naming_a_species_calls_for_a_reply_but_for_no_one_speaker():
    c = decide(scene(("Dana", "A Marsh Hound steps onto the path.")), ["Moss", "Wren"], respond="addressed", kinds=[HOUND])
    assert (c.reply, c.lead, c.cast, c.reason) == (True, "", [], "a kind of creature was named")


def test_a_person_writing_the_creature_themselves_is_not_calling_on_one():
    c = decide(scene(("Dana", "Marsh Hound leaps at the gate and snarls.")), ["Wren"], respond="addressed", kinds=[HOUND])
    assert not c.reply


def test_a_named_character_still_answers_when_their_kind_is_named_too():
    c = decide(scene(("Dana", "Moss, you are the only Marsh Hound I trust.")), ["Moss", "Wren"], respond="addressed", kinds=[HOUND])
    assert (c.lead, c.reason) == ("Moss", "named in the message")


def test_a_species_is_never_the_speaker_and_its_notes_reach_the_model(docs, sheet):
    async def go():
        hounds(sheet, docs)
        cog, model = make_roleplay(docs)
        assert cog._playable() == ["Moss", "Wren"]
        channel = DM(5)
        await say(cog, channel, "A Marsh Hound steps onto the path ahead of me.")
        system = model.system
        assert "## Kinds of creature and people" in system and "### Marsh Hound" in system
        assert "Marsh Hounds hunt in threes." in system
        # Not offered as a character with a sheet of its own.
        assert "## Characters you can voice\n### Marsh Hound" not in system
    run(go())


def test_the_kind_of_a_cast_member_comes_with_them(docs, sheet):
    async def go():
        hounds(sheet, docs)
        cog, model = make_roleplay(docs)
        channel = DM(5)
        await say(cog, channel, "Moss, come here.")
        system = model.system
        assert "### Moss" in system and "### Marsh Hound" in system
    run(go())


def test_an_unmarked_sheet_is_a_character_as_before(docs, sheet):
    async def go():
        hounds(sheet, docs, mark=False)
        cog, model = make_roleplay(docs)
        assert HOUND in cog._playable()
        channel = DM(5)
        await say(cog, channel, "Wren, good morning.")
        assert "## Kinds of creature and people" not in model.system
    run(go())


def test_the_prompt_says_a_kind_is_not_an_individual():
    system = build_system_prompt({"Moss": "- Moss guards the ferry."}, ["Dana"], kinds={HOUND: "- Marsh Hounds hunt in threes."})
    assert system.index("### Moss") < system.index("## Kinds of creature and people") < system.index("## How to play")
    assert "These are kinds, not individuals." in system


# --- note-taking ---------------------------------------------------------------------
def test_a_longer_name_does_not_fall_to_the_species_sheet():
    assert match_sheet("Moss the Marsh Hound", [HOUND, "Wren"]) == HOUND  # the old behaviour, unmarked
    assert match_sheet("Moss the Marsh Hound", [HOUND, "Wren"], [HOUND]) is None
    assert match_sheet("marsh hound", [HOUND, "Wren"], [HOUND]) == HOUND


def test_the_model_is_told_which_names_are_kinds(docs, sheet, collator_cfg):
    hounds(sheet, docs)
    seen = {}

    class Listening(Collator):
        async def _ask(self, instructions, content, schema):
            seen["text"] = content
            return {"characters": [], "world": []}, False

    collator_cfg.chunk_chars = 4000
    batch = [SourceMessage(1, "ferry", "Dana", "A Marsh Hound called Moss guards the ferry.", False, "")]
    run(Listening(docs, None, collator_cfg).extract(batch, "lore"))
    assert "not characters: Marsh Hound." in seen["text"]
    assert "not characters" not in transcript([SourceMessage(1, "ferry", "Dana", "Wren waves.", False, "")], 4000, Rule())


def test_marking_moves_notes_about_named_individuals_to_their_own_sheets(docs, sheet, collator_cfg):
    sheet(HOUND, **{
        CANON_NOTES: "- Marsh Hounds hunt in threes.\n- Moss guards the ferry at night.",
        OBSERVED: "- Moss bit a tax collector.\n- A Marsh Hound was seen near the mill.",
    })
    sheet("Moss", **{CANON_NOTES: "- Moss is a Marsh Hound."})
    docs.set_species(HOUND, True)
    assert Collator(docs, None, collator_cfg).move_individuals_off(HOUND) == 2
    kind = parse_sheet((docs.root / "characters" / "marsh-hound.md").read_text(encoding="utf-8"))[1]
    moss = parse_sheet((docs.root / "characters" / "moss.md").read_text(encoding="utf-8"))[1]
    assert kind[CANON_NOTES] == "- Marsh Hounds hunt in threes." and kind[OBSERVED] == "- A Marsh Hound was seen near the mill."
    assert moss[CANON_NOTES].splitlines() == ["- Moss is a Marsh Hound.", "- Moss guards the ferry at night."]
    assert moss[OBSERVED] == "- Moss bit a tax collector."
    assert list((docs.root / "_superseded").glob("*-species/marsh-hound.md"))
    assert "Moved from **Marsh Hound** to **Moss**" in (docs.root / "tidy-report.md").read_text(encoding="utf-8")


# --- finding them, and the commands -----------------------------------------------------
def test_sheets_used_as_a_kind_are_suggested_and_people_are_not(docs, sheet):
    hounds(sheet, docs, mark=False)
    sheet("Ada", **{CANON_NOTES: "- Ada mends clocks.\n- Ada's shop is by the quay.\n- Wren owes Ada a favour."})
    assert notes.likely_species(docs) == [(HOUND, 3)]
    docs.set_species(HOUND, True)
    assert notes.likely_species(docs) == []


def notes_cog_for(docs):
    bot = make_bot(docs)
    bot.settings.collate = SimpleNamespace(ignore_name_tags=True, consolidate_above=60, max_tokens=500)
    cog = notes_cog.Notes.__new__(notes_cog.Notes)
    cog.bot, cog.docs = bot, docs
    return cog


def test_the_commands_mark_list_and_unmark(docs, sheet):
    async def go():
        hounds(sheet, docs, mark=False)
        cog = notes_cog_for(docs)
        refused = Interaction(Channel(1))
        await notes_cog.Notes.kind.callback(cog, refused, name=HOUND, kind=SimpleNamespace(value="species"))
        assert "permission" in refused.text and docs.species_names() == []

        listed = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.species.callback(cog, listed)
        assert listed.private and "**Species (0)**" in listed.text and "- **Marsh Hound** (3 notes)" in listed.text

        i = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.kind.callback(cog, i, name="marsh hound", kind=SimpleNamespace(value="species"))
        assert i.private and "**Marsh Hound** is now a species" in i.text and docs.species_names() == [HOUND]

        missing = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.kind.callback(cog, missing, name="Nobody", kind=SimpleNamespace(value="character"))
        assert "no sheet or species" in missing.text

        back = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.kind.callback(cog, back, name=HOUND, kind=SimpleNamespace(value="character"))
        assert "character again" in back.text and docs.species_names() == []
    run(go())


def test_the_guide_lists_species_apart_from_characters(docs, sheet, settings):
    hounds(sheet, docs)
    guide = build_guide(docs, settings.guide)
    assert guide.index("## Characters") < guide.index("### Moss") < guide.index("## Species") < guide.index("### Marsh Hound")


def test_a_name_can_be_marked_before_there_is_a_sheet_for_it(docs, sheet, collator_cfg):
    async def go():
        sheet("Wren", **{CANON_NOTES: "- Wren keeps the lighthouse."})
        cog = notes_cog_for(docs)
        i = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.kind.callback(cog, i, name="Marsh  Hound", kind=SimpleNamespace(value="species"))
        assert "I have no sheet under that name" in i.text
        assert docs.species() == [HOUND] and docs.species_names() == []

        # Naming it calls for a reply with no set speaker, and no character is offered under that name.
        rp, model = make_roleplay(docs)
        channel = Channel(9)
        await say(rp, channel, "A Marsh Hound blocks the road.")
        assert model.prompts and "### Marsh Hound" not in model.system

        # Read later, the model is told it is a kind; what it reports of the kind lands on a sheet that is a species.
        class Told(Collator):
            async def _ask(self, instructions, content, schema):
                assert "not characters: Marsh Hound." in content
                return {"characters": [{"name": HOUND, "facts": ["Marsh Hounds hunt in threes."]}], "world": []}, False

        collator_cfg.chunk_chars = 4000
        batch = [SourceMessage(1, "bestiary", "Dana", "Marsh Hounds hunt in threes.", False, "")]
        await Told(docs, None, collator_cfg).ingest(batch, "canon")
        assert docs.species_names() == [HOUND] and HOUND not in rp._playable()

        gone = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.kind.callback(cog, gone, name=HOUND, kind=SimpleNamespace(value="character"))
        assert docs.species() == []
    run(go())
