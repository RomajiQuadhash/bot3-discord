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
    kind = parse_sheet((docs.root / "species" / "marsh-hound.md").read_text(encoding="utf-8"))[1]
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


# --- the model's pass over the notes, and the reviewed list ------------------------------
import asyncio  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402

import cogs.collation as collation_cog  # noqa: E402
from rp.collate import SPECIES_FILE, WORLDS  # noqa: E402


class Finding(Collator):
    """A note-taker whose model names whatever the test says, for any piece of the notes."""

    said = ["Marsh Hound", "Salt Wyrms", "Wren", "Pikachu", "Kraken"]

    async def _ask(self, instructions, content, schema):
        self.asked = getattr(self, "asked", 0) + 1
        return {"species": list(self.said)}, False


def bestiary(sheet, docs):
    sheet("Saltmere", folder="worlds", **{
        CANON_NOTES: "- Marsh Hounds hunt in threes.\n- Saltmere has one ferry.\n- A Salt Wyrm sleeps for a decade at a time.\n"
                     "- Marsh Hounds fear Wren's lamp.",
    })
    sheet("Wren", **{CANON_NOTES: "- Wren keeps the Gull Rock lighthouse.\n- Most Marsh Hounds cannot cross salt water."})
    sheet("Moss", **{CANON_NOTES: "- Moss is a Marsh Hound who guards the ferry."})


def job_cog(docs, collator):
    cog = collation_cog.Collation.__new__(collation_cog.Collation)
    cog.docs, cog.collator, cog.cfg = docs, collator, collator.cfg
    cog._running, cog.logger = asyncio.Lock(), logging.getLogger("test")
    cog._job, cog._job_detail, cog._job_since = "", "", 0.0

    async def politely(make_work):
        return await make_work()

    cog._politely = politely
    return cog


def listed(docs):
    lines = (docs.root / SPECIES_FILE).read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line and not line.startswith("#")]


def test_the_notes_are_read_in_pieces_that_cover_everything(docs, sheet, collator_cfg):
    bestiary(sheet, docs)
    pieces = Collator(docs, None, collator_cfg).species_reading(120)
    assert len(pieces) > 2 and all(len(piece) <= 120 for piece in pieces)
    text = "\n".join(pieces)
    assert "# Saltmere" in text and "A Salt Wyrm sleeps" in text and "Moss is a Marsh Hound" in text


def test_only_names_the_text_really_contains_are_kept(docs, collator_cfg):
    collator = Finding(docs, None, collator_cfg)
    assert run(collator.species_in("Three marsh hounds and a pikachu wait by the gate.")) == ["Marsh Hound", "Pikachu"]


def test_the_pass_writes_a_list_to_review_and_changes_nothing(docs, sheet, collator_cfg):
    async def go():
        bestiary(sheet, docs)
        sheet("Pikachu", **{CANON_NOTES: "- Pikachu is a courier who works the Saltmere ferry."})
        (docs.root / "state" / "players.json").write_text(json.dumps(["Wren"]), encoding="utf-8")
        collator_cfg.chunk_chars = 4000
        collator = Finding(docs, None, collator_cfg)
        before = {p: p.read_text(encoding="utf-8") for p in docs.root.rglob("*.md")}
        summary = await job_cog(docs, collator).find_species()
        assert "3 presumed species" in summary and "Nothing has been changed" in summary
        lines = listed(docs)
        # Most mentioned first; a plural is given as the notes have it; a person, and a name the notes never use, are left out.
        assert [line.split("#")[0].strip() for line in lines] == ["Marsh Hound", "Pikachu", "Salt Wyrm"]
        assert "in 3 files" in lines[0] and "HAS A SHEET" in lines[1]
        assert docs.species() == [] and before == {p: p.read_text(encoding="utf-8") for p in docs.root.rglob("*.md")}
        assert not (docs.root / "state" / "species-scan.json").exists()
    run(go())


def test_a_pass_that_was_cut_short_carries_on_from_where_it_stopped(docs, sheet, collator_cfg):
    async def go():
        bestiary(sheet, docs)
        collator_cfg.chunk_chars = 120
        collator = Finding(docs, None, collator_cfg)
        pieces = collator.species_reading(120)
        state = docs.root / "state" / "species-scan.json"
        state.write_text(json.dumps({collator._fingerprint(piece): ["Marsh Hound"] for piece in pieces[:-1]}), encoding="utf-8")
        await job_cog(docs, collator).find_species()
        assert collator.asked == 1
    run(go())


def test_the_reviewed_list_is_read_without_its_remarks(docs, collator_cfg):
    collator = Collator(docs, None, collator_cfg)
    assert collator.read_species_candidates() is None
    (docs.root / SPECIES_FILE).write_text(
        "# heading\n\nMarsh Hound    # in 3 files\n  Salt  Wyrm\nMarsh Hound\n# Pikachu\n", encoding="utf-8")
    assert collator.read_species_candidates() == ["Marsh Hound", "Salt Wyrm"]


def test_applying_the_list_marks_the_species_and_leaves_the_notes_where_they_are(docs, sheet, collator_cfg):
    async def go():
        bestiary(sheet, docs)
        (docs.root / SPECIES_FILE).write_text("Marsh Hound  # in 3 files\nSalt Wyrm\n", encoding="utf-8")
        before = {p: p.read_text(encoding="utf-8") for p in [*(docs.root / "worlds").glob("*.md"), *(docs.root / "characters").glob("*.md")]}
        collator = Collator(docs, None, collator_cfg)
        summary = await job_cog(docs, collator).apply_species()
        assert "2 newly marked" in summary and "No other note was moved" in summary
        assert docs.species() == ["Marsh Hound", "Salt Wyrm"] and docs.species_names() == []
        # A note that opens with a species' name may be about a god or a person of that name: it stays put.
        assert before == {p: p.read_text(encoding="utf-8") for p in before}
        assert list((docs.root / "_superseded").glob("*-before-rules/worlds/saltmere.md"))
        again = await job_cog(docs, collator).apply_species()
        assert "0 newly marked" in again
    run(go())


def test_a_fact_filed_under_a_species_says_which_world_it_holds_in(docs, sheet, collator_cfg):
    from rp.collate import in_world
    assert in_world("Robots on this world need exact instructions.", "World +2") == "Robots on World +2 need exact instructions."
    assert in_world("Marsh Hounds hunt in threes.", "Saltmere") == "In Saltmere: Marsh Hounds hunt in threes."
    assert in_world("Marsh Hounds of Saltmere hunt in threes.", "Saltmere") == "Marsh Hounds of Saltmere hunt in threes."
    assert in_world("Marsh Hounds hunt in threes.", "") == "Marsh Hounds hunt in threes."
    hounds(sheet, docs)

    class Reporting(Collator):
        async def extract(self, messages, kind, rule=Rule()):
            return {"characters": [{"name": HOUND, "facts": ["Marsh Hounds on this world are tame."]},
                                   {"name": "Moss", "facts": ["Moss sleeps by the ferry."]}], "world": []}, False

    batch = [SourceMessage(1, "bestiary", "Dana", "Marsh Hounds on this world are tame. Moss sleeps by the ferry.", False, "Northmere")]
    run(Reporting(docs, None, collator_cfg).ingest(batch, "canon"))
    assert "- Marsh Hounds on Northmere are tame." in docs.species_sheet(HOUND)
    assert "- Moss sleeps by the ferry." in docs.character_sheet("Moss"), "a character's own notes are left as they are"


def test_the_command_starts_the_pass_or_applies_the_list(docs, sheet, collator_cfg):
    async def go():
        bestiary(sheet, docs)
        cog = notes_cog_for(docs)
        calls = []

        async def apply():
            calls.append("apply")
            return "Applied the list."

        job = SimpleNamespace(
            busy_with=lambda: "", start_finding_species=lambda: calls.append("find") or True, apply_species=apply,
        )
        cog.bot.get_cog = lambda name: job
        refused = Interaction(Channel(1))
        await notes_cog.Notes.species.callback(cog, refused, action=SimpleNamespace(value="find"))
        assert "permission" in refused.text and calls == []
        find = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.species.callback(cog, find, action=SimpleNamespace(value="find"))
        assert find.private and SPECIES_FILE in find.text and calls == ["find"]
        done = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.species.callback(cog, done, action=SimpleNamespace(value="apply"))
        assert "Applied the list." in done.text and calls == ["find", "apply"]
        job.busy_with = lambda: "Checking for new messages"
        busy = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.species.callback(cog, busy, action=SimpleNamespace(value="apply"))
        assert "another job" in busy.text and calls == ["find", "apply"]
    run(go())


# --- what else a person can say in the list: two names for one species, and words ----------------
from rp.collate import parse_review  # noqa: E402


def test_the_list_can_join_two_names_and_set_a_word_apart():
    review = parse_review(
        "# heading\nMarsh Hound = Mire Dog = Fen Hound   # in 5 files\nSalt Wyrm\nmarsh hound = Bog Dog\n"
        "word: gullwise, saltspeak\nnot a character: Tidefall\n")
    assert review.species == [("Marsh Hound", ["Mire Dog", "Fen Hound", "Bog Dog"]), ("Salt Wyrm", [])]
    assert review.words == ["gullwise", "saltspeak", "Tidefall"]


def test_another_name_for_a_species_is_folded_into_it(docs, sheet, collator_cfg):
    async def go():
        bestiary(sheet, docs)
        sheet("Mire Dog", **{CANON_NOTES: "- Mire Dogs are grey and long-legged."})
        sheet("Northmere", folder="worlds", **{CANON_NOTES: "- Mire Dogs fear fire.\n- Brine Serpents sink boats."})
        (docs.root / SPECIES_FILE).write_text("Marsh Hound = Mire Dog\nSalt Wyrm = Brine Serpent\n", encoding="utf-8")
        collator = Collator(docs, None, collator_cfg)
        summary = await job_cog(docs, collator).apply_species()
        assert "2 newly marked" in summary and "2 other names were folded into their species" in summary
        assert docs.species() == ["Marsh Hound", "Salt Wyrm"] and "Mire Dog" not in docs.character_names()
        assert docs.kind_names() == {"Marsh Hound": "Marsh Hound", "Salt Wyrm": "Salt Wyrm",
                                     "Mire Dog": "Marsh Hound", "Brine Serpent": "Salt Wyrm"}
        hound = parse_sheet(docs.species_sheet("Marsh Hound"))[1][CANON_NOTES]
        # What was on the other name's own sheet is on the one sheet now.
        assert "- Mire Dogs are grey and long-legged." in hound
        # From now on either name is filed, and recognised, as the one species.
        assert collator._resolve_name("Mire Dog") == "Marsh Hound" and collator._resolve_name("brine serpent") == "Salt Wyrm"
        rp, model = make_roleplay(docs)
        await say(rp, DM(5), "A mire dog watches me from the reeds.")
        assert "### Marsh Hound" in model.system and "### Mire Dog" not in model.system
    run(go())


def test_a_word_that_is_no_character_loses_its_sheet_and_keeps_its_meaning(docs, sheet, collator_cfg):
    sheet("Saltmere", folder="worlds", **{CANON_NOTES: "- Saltmere has one ferry."})
    sheet("Wren", **{CANON_NOTES: "- Wren keeps the lighthouse."})
    path = sheet("Gullwise", **{WORLDS: "- Saltmere", CANON_NOTES: "- Gullwise is harbour slang for someone who cannot be fooled."})
    collator = Collator(docs, None, collator_cfg)
    assert collator.retire_word("gullwise") == 1
    assert not path.exists() and list((docs.root / "_superseded").glob("*-not-a-character/gullwise.md"))
    assert docs.words() == ["Gullwise"] and "Gullwise" not in docs.character_names()
    world = parse_sheet((docs.root / "worlds" / "saltmere.md").read_text(encoding="utf-8"))[1][CANON_NOTES]
    assert world.splitlines() == ["- Saltmere has one ferry.", "- Gullwise is harbour slang for someone who cannot be fooled."]

    # Read again later, the model is told, and whatever it still reports under the word is a fact about the setting.
    class Stubborn(Collator):
        async def _ask(self, instructions, content, schema):
            assert "not characters: Gullwise." in content
            return {"characters": [{"name": "Gullwise", "facts": ["Gullwise is said with a wink."]},
                                   {"name": "Wren", "facts": ["Wren is gullwise about ferrymen."]}], "world": []}, False

    collator_cfg.chunk_chars = 4000
    batch = [SourceMessage(1, "harbour", "Dana", "Wren is gullwise about ferrymen; gullwise is said with a wink.", False, "Saltmere")]
    run(Stubborn(docs, None, collator_cfg).ingest(batch, "canon"))
    assert "Gullwise" not in docs.character_names()
    assert "Gullwise is said with a wink." in (docs.root / "worlds" / "saltmere.md").read_text(encoding="utf-8")
    assert "Wren is gullwise about ferrymen." in docs.character_sheet("Wren")


def test_the_list_and_the_command_can_both_mark_a_word(docs, sheet, collator_cfg):
    async def go():
        bestiary(sheet, docs)
        sheet("Gullwise", **{CANON_NOTES: "- Gullwise is harbour slang for someone who cannot be fooled."})
        sheet("Saltspeak", **{CANON_NOTES: "- Saltspeak is the harbour dialect."})
        (docs.root / SPECIES_FILE).write_text("Marsh Hound\nword: gullwise\n", encoding="utf-8")
        summary = await job_cog(docs, Collator(docs, None, collator_cfg)).apply_species()
        assert "1 words were marked as neither species nor character" in summary
        assert docs.words() == ["Gullwise"] and docs.species() == ["Marsh Hound"]
        # No world named on the sheet: the note goes to the notes on the setting as a whole.
        assert "harbour slang" in (docs.root / "world.md").read_text(encoding="utf-8")

        cog = notes_cog_for(docs)
        i = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.kind.callback(cog, i, name="Saltspeak", kind=SimpleNamespace(value="word"))
        assert "is now a word of the setting" in i.text and docs.words() == ["Gullwise", "Saltspeak"]
        assert "Saltspeak" not in docs.character_names()
        listing = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.species.callback(cog, listing)
        assert "Words of the setting, never filed as characters**: Gullwise, Saltspeak" in listing.text
        back = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.kind.callback(cog, back, name="Saltspeak", kind=SimpleNamespace(value="character"))
        assert docs.words() == ["Gullwise"]
    run(go())


# --- a species' name inside a character's name ---------------------------------------------------
MOSS = "Marsh Hound Moss"


def test_talk_of_the_species_is_not_talk_of_a_character_whose_name_contains_it():
    names = [MOSS, "Wren"]
    c = decide(scene(("Dana", "A marsh hound steps onto the path.")), names, respond="addressed", kinds=[HOUND])
    assert (c.reply, c.lead, c.cast, c.reason) == (True, "", [], "a kind of creature was named")
    # His own name, whole or in part, still reaches him.
    assert decide(scene(("Dana", "Moss, come here.")), names, respond="addressed", kinds=[HOUND]).lead == MOSS
    assert decide(scene(("Dana", "Marsh Hound Moss, come here.")), names, respond="addressed", kinds=[HOUND]).lead == MOSS
    # Without the species marked, the old behaviour: half his name is enough.
    assert decide(scene(("Dana", "A marsh hound steps onto the path.")), names, respond="addressed").lead == MOSS


def test_notes_on_the_kind_do_not_go_to_a_character_whose_name_contains_the_kind(docs, sheet, collator_cfg):
    sheet(HOUND, **{CANON_NOTES: "- Marsh Hounds hunt in threes.\n- Marsh Hound Moss guards the ferry at night.\n"
                                 "- Moss bit a tax collector.\n- A Marsh Hound cannot cross salt water."})
    sheet(MOSS, **{CANON_NOTES: "- Marsh Hound Moss is missing an ear."})
    docs.set_species(HOUND, True)
    assert Collator(docs, None, collator_cfg).move_individuals_off(HOUND) == 2
    kind = parse_sheet(docs.species_sheet(HOUND))[1][CANON_NOTES].splitlines()
    assert kind == ["- Marsh Hounds hunt in threes.", "- A Marsh Hound cannot cross salt water."]
    assert "guards the ferry" in docs.character_sheet(MOSS) and "tax collector" in docs.character_sheet(MOSS)


# --- a name that is a person's, not a character's ---------------------------------------------------
def test_a_persons_handle_loses_its_sheet_and_never_gets_one_again(docs, sheet, collator_cfg):
    sheet("Wren", **{CANON_NOTES: "- Wren keeps the lighthouse."})
    path = sheet("danaplays", **{WORLDS: "- Saltmere", OBSERVED: "- danaplays keeps a lighthouse.\n- danaplays fears deep water."})
    collator = Collator(docs, None, collator_cfg)
    assert collator.retire_person("DanaPlays") == 2
    assert not path.exists() and list((docs.root / "_superseded").glob("*-a-person/danaplays.md"))
    assert docs.confirmed_people() == ["danaplays"] and "danaplays" in docs.people()
    assert docs.character_names() == ["Wren"]
    # Nothing was moved anywhere: it cannot be told whose each note really was.
    assert "deep water" not in docs.character_sheet("Wren")

    class Insisting(Collator):
        async def _ask(self, instructions, content, schema):
            assert "people who write here, not characters: danaplays." in content
            return {"characters": [{"name": "danaplays", "facts": ["danaplays owns a brass key."]},
                                   {"name": "Wren", "facts": ["Wren owns a brass key."]}], "world": []}, False

    collator_cfg.chunk_chars = 4000
    for kind in ("canon", "lore"):
        batch = [SourceMessage(1, "characters", "danaplays", "Wren owns a brass key.", False, "Saltmere")]
        run(Insisting(docs, None, collator_cfg).ingest(batch, kind))
    assert docs.character_names() == ["Wren"] and "brass key" in docs.character_sheet("Wren")


def test_the_command_marks_a_person_and_can_take_it_back(docs, sheet):
    async def go():
        sheet("danaplays", **{OBSERVED: "- danaplays keeps a lighthouse."})
        cog = notes_cog_for(docs)
        i = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.kind.callback(cog, i, name="danaplays", kind=SimpleNamespace(value="person"))
        assert i.private and "a person here, not a character" in i.text and "set aside, not deleted" in i.text
        assert docs.confirmed_people() == ["danaplays"] and docs.character_names() == []
        rp, _ = make_roleplay(docs)
        sheet("danaplays", **{OBSERVED: "- Put back by hand."})
        assert rp._playable() == [], "a sheet that turns up again under the name is still not played"
        listing = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.species.callback(cog, listing)
        assert "People here, never filed as characters**: danaplays" in listing.text
        back = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.kind.callback(cog, back, name="danaplays", kind=SimpleNamespace(value="character"))
        assert docs.confirmed_people() == []
    run(go())


# --- species are kept in a folder of their own ------------------------------------------------------
def test_a_species_sheet_lives_in_the_species_folder(docs, sheet):
    hounds(sheet, docs, mark=False)
    log = docs.root / "state" / "provenance.jsonl"
    log.write_text(json.dumps({"file": "characters/marsh-hound.md", "section": CANON_NOTES, "fact": "x"}) + "\n", encoding="utf-8")
    docs.set_species("marsh hound", True)
    assert (docs.root / "species" / "marsh-hound.md").exists() and not (docs.root / "characters" / "marsh-hound.md").exists()
    assert docs.species() == [HOUND] and HOUND not in docs.character_names()
    assert json.loads(log.read_text(encoding="utf-8"))["file"] == "species/marsh-hound.md"
    # The notes commands find it by its plain name, or said outright.
    assert notes.target_path(docs, "Marsh Hound")[0] == docs.root / "species" / "marsh-hound.md"
    assert notes.target_path(docs, "species: Marsh Hound")[0] == docs.root / "species" / "marsh-hound.md"
    assert len(notes.numbered(notes.target_path(docs, HOUND)[0])) == 2
    docs.set_species(HOUND, False)
    assert HOUND in docs.character_names() and docs.species() == []
    assert json.loads(log.read_text(encoding="utf-8"))["file"] == "characters/marsh-hound.md"


def test_a_species_known_by_name_alone_is_a_sheet_with_only_its_title(docs):
    docs.set_species("Salt Wyrm", True)
    assert (docs.root / "species" / "salt-wyrm.md").read_text(encoding="utf-8") == "# Salt Wyrm\n"
    assert docs.species() == ["Salt Wyrm"] and docs.species_names() == []
    docs.set_species("Salt Wyrm", False)
    assert not (docs.root / "species" / "salt-wyrm.md").exists() and docs.character_names() == []


def test_the_old_list_of_marked_names_is_moved_into_the_folder_once(tmp_path, sheet, docs):
    hounds(sheet, docs, mark=False)
    (docs.root / "state" / "species.json").write_text(json.dumps(["Marsh Hound", "Salt Wyrm"]), encoding="utf-8")
    from rp.docs import DocsStore
    again = DocsStore(docs.root)
    assert again.species() == ["Marsh Hound", "Salt Wyrm"] and again.species_names() == ["Marsh Hound"]
    assert "Marsh Hound" not in again.character_names()
    assert not (docs.root / "state" / "species.json").exists()
    assert DocsStore(docs.root).species() == ["Marsh Hound", "Salt Wyrm"]


def test_what_the_model_reports_of_a_species_is_filed_in_its_folder(docs, sheet, collator_cfg):
    hounds(sheet, docs)

    class Reporting(Collator):
        async def extract(self, messages, kind, rule=Rule()):
            return {"characters": [{"name": "marsh hound", "facts": ["Marsh Hounds sleep in the day."]},
                                   {"name": "Tam the Marsh Hound", "facts": ["Tam the Marsh Hound is lame."]}], "world": []}, False

    batch = [SourceMessage(1, "bestiary", "Dana", "Marsh Hounds sleep in the day. Tam the Marsh Hound is lame.", False, "")]
    run(Reporting(docs, None, collator_cfg).ingest(batch, "canon"))
    assert "sleep in the day" in docs.species_sheet(HOUND) and "lame" not in docs.species_sheet(HOUND)
    assert "Tam the Marsh Hound" in docs.character_names() and HOUND not in docs.character_names()


def test_a_character_named_for_their_species_brings_its_notes(docs, sheet):
    async def go():
        hounds(sheet, docs)
        sheet(MOSS, **{CANON_NOTES: "- He guards the ferry."})
        cog, model = make_roleplay(docs)
        await say(cog, DM(5), "Marsh Hound Moss, come here.")
        system = model.system
        assert "### Marsh Hound Moss" in system and "### Marsh Hound\n" in system and "hunt in threes" in system
    run(go())
