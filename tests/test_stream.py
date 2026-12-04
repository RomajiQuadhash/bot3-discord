"""Character notes placed in the scene, where each character comes in, and the short versions put there."""
import asyncio

import cogs.roleplay as rpc
from conftest import run
from rp.collate import CANON_NOTES
from rp.prompt import SceneMessage
from rp.stream import Entry, acceptable, note_for, place, window
from services.llm import GenResult
from standins import Channel, Model, make_roleplay, say

LONG = "\n".join(f"- Wren fact number {n:03d}: she keeps the Gull Rock lighthouse in every weather." for n in range(60))
SHORT = "- Wren keeps the Gull Rock lighthouse.\n- She speaks little, and plainly.\n- She distrusts the harbour office."


def messages(*ids):
    return [SceneMessage("Dana", f"line {n}", False, n) for n in ids]


# --- the pieces ------------------------------------------------------------------------------------
def test_old_messages_are_let_go_a_block_at_a_time():
    scene = messages(*range(1, 13))
    kept, start = window(scene, 0, keep=10, block=4)
    assert len(kept) == 12 and start == 1, "within a block of the usual length, nothing is dropped"
    kept, start = window(messages(*range(1, 15)), start, keep=10, block=4)
    assert [m.id for m in kept] == list(range(1, 15)) and start == 1
    kept, start = window(messages(*range(1, 16)), start, keep=10, block=4)
    assert [m.id for m in kept] == list(range(6, 16)) and start == 6, "past the block: cut back to the usual length at once"
    kept, again = window(messages(*range(3, 18)), start, keep=10, block=4)
    assert [m.id for m in kept][0] == 6 and again == 6, "and it starts there until the next cut"
    # The start is older than anything read back: cut now, with room to grow.
    kept, start = window(messages(*range(40, 48)), 6, keep=10, block=4)
    assert [m.id for m in kept][0] == 40 or len(kept) < 8


def test_notes_stand_in_front_of_the_message_the_character_joined_at():
    scene = messages(5, 6, 7)
    entries = [Entry("Wren", 5, "[Notes on Wren]"), Entry("Moss", 7, "[Notes on Moss]"), Entry("Tarn", 2, "[Notes on Tarn]")]
    placed = [(m.note, m.text) for m in place(scene, entries)]
    assert placed == [(True, "[Notes on Tarn]"), (True, "[Notes on Wren]"), (False, "line 5"), (False, "line 6"),
                      (True, "[Notes on Moss]"), (False, "line 7")], "a forgotten message's notes go to the top"
    assert "Also goes by: Keeper; this is the same person." in note_for("Wren", "# Wren\n\n## Canon notes\n- A fact.", ["Keeper"])
    assert "Nothing is recorded" in note_for("Wren", "") or "Wren" in note_for("Wren", "")


def test_a_summary_that_names_something_the_notes_do_not_is_refused():
    assert acceptable("- Keeps the Gull Rock lighthouse.\n- Speaks little.", LONG, "Wren")
    assert not acceptable("- Keeps the lighthouse at Squid Village.", LONG, "Wren"), "a place the notes never name"
    assert not acceptable("", LONG, "Wren") and not acceptable(LONG + " and more", LONG, "Wren")
    assert acceptable("- Wren's lamp is never out.", LONG + "\n- Her lamp is never out.", "Wren")


# --- in a scene ------------------------------------------------------------------------------------
class Summing(Model):
    """Answers a request for a summary with one, and anything else as usual."""

    def __init__(self, summary=SHORT):
        super().__init__()
        self.summary, self.summaries = summary, 0

    async def chat(self, messages, params):
        if messages[0]["content"].startswith("You are given the notes"):
            self.summaries += 1
            return GenResult(self.summary, 1.0, 400, 60, "stop", "fake", "fake-model")
        return await super().chat(messages, params)


def in_scene(docs, model=None):
    cog, usual = make_roleplay(docs)
    cog.cfg.rp.sheets = "stream"
    cog.cfg.rp.history_messages, cog.cfg.rp.stream_block = 6, 2
    if model is not None:
        cog.bot.llm = model
    return cog, model or usual


def flat(prompt):
    return "\n".join(m["content"] for m in prompt).split("\n\n[Next turn")[0]


def test_notes_are_placed_once_and_a_reply_only_adds_to_what_was_read(docs, sheet):
    async def go():
        sheet("Wren", **{CANON_NOTES: SHORT})
        sheet("Moss", **{CANON_NOTES: "- Moss mends nets on the quay."})
        cog, model = in_scene(docs)
        channel = Channel(1)
        await say(cog, channel, "Wren, is the lamp lit?")
        first = model.prompts[-1]
        assert "Gull Rock" not in model.system and "given in the scene itself" in model.system
        assert first[1]["content"].startswith("[Notes on Wren, yours to voice from here on.") and "Gull Rock" in first[1]["content"]
        assert "Yours to voice now: Wren." in first[-1]["content"]

        await say(cog, channel, "Good. I will sit a while.")
        second = model.prompts[-1]
        assert second[0] == first[0], "the system prompt is the same from reply to reply"
        assert flat(second).startswith(flat(first)), "and so is everything read before"
        assert flat(second).count("[Notes on Wren") == 1

        # Someone new: their notes go in where they come in, and nothing before that moves.
        await say(cog, channel, "Moss, come up out of the rain.")
        third = model.prompts[-1]
        assert third[0] == first[0] and flat(third).startswith(flat(second))
        tail = flat(third)[len(flat(second)):]
        assert "[Notes on Moss" in tail and tail.index("[Notes on Moss") < tail.index("Moss, come up")
        assert "Yours to voice now: Moss, Wren." in third[-1]["content"]

        # A note taken in the middle of the scene does not rewrite what the model has read.
        sheet("Wren", **{CANON_NOTES: SHORT + "\n- She has a brother."})
        await say(cog, channel, "Wren, any word from the mainland?")
        assert flat(model.prompts[-1]).startswith(flat(third)) and "brother" not in flat(model.prompts[-1])
    run(go())


def test_a_long_scene_starts_at_the_same_message_until_a_block_is_let_go(docs, sheet):
    async def go():
        sheet("Wren", **{CANON_NOTES: SHORT})
        cog, model = in_scene(docs)
        channel = Channel(1)
        starts = []
        for n in range(9):
            await say(cog, channel, f"Wren, question {n}?")
            scene = [m["content"] for m in model.prompts[-1][1:]]
            starts.append(next(line for text in scene for line in text.split("\n\n") if "question" in line or line.startswith("Wren:")))
            assert flat(model.prompts[-1]).count("[Notes on Wren") == 1, "her notes are still there after a cut"
        changes = sum(1 for a, b in zip(starts, starts[1:]) if a != b)
        assert 1 <= changes <= 3, f"the scene's first message moved {changes} times in 9 replies, not every time"
    run(go())


def test_a_fast_model_summarises_a_long_sheet_once_and_a_slow_one_does_it_after(docs, sheet):
    async def go():
        sheet("Wren", **{CANON_NOTES: LONG})
        model = Summing()
        cog, _ = in_scene(docs, model)
        model.pace.write_tps = 90.0
        await say(cog, Channel(1), "Wren, is the lamp lit?")
        placed = model.prompts[-1][1]["content"]
        assert "She speaks little, and plainly." in placed and "fact number" not in placed and model.summaries == 1
        await say(cog, Channel(2), "Wren, a word?")
        assert model.summaries == 1, "kept until the sheet changes"
        sheet("Wren", **{CANON_NOTES: LONG + "\n- She has a brother."})
        await say(cog, Channel(3), "Wren?")
        assert model.summaries == 2

        # One that makes things up is not used, and is not asked again for that sheet.
        liar = Summing("- Keeps the lighthouse at Squid Village.")
        cog, _ = in_scene(docs, liar)
        liar.pace.write_tps = 90.0
        sheet("Wren", **{CANON_NOTES: LONG + "\n- She keeps bees."})
        await say(cog, Channel(4), "Wren?")
        assert "Squid" not in flat(liar.prompts[-1]) and "fact number 000" in flat(liar.prompts[-1])
        await say(cog, Channel(5), "Wren?")
        assert liar.summaries == 1

        # A slow model gives the cut sheet now and makes the summary once the reply is out.
        slow = Summing()
        cog, _ = in_scene(docs, slow)
        slow.pace.write_tps, rpc.SUMMARY_WAIT = 6.0, 0
        sheet("Wren", **{CANON_NOTES: LONG + "\n- She keeps goats."})
        await say(cog, Channel(6), "Wren?")
        assert slow.summaries == 0 and "fact number 000" in flat(slow.prompts[-1])
        await asyncio.gather(*cog._summaries_due.values())
        assert slow.summaries == 1
        await say(cog, Channel(7), "Wren?")
        assert "She speaks little, and plainly." in flat(slow.prompts[-1])
    run(go())


def test_the_usual_layout_is_untouched(docs, sheet):
    async def go():
        sheet("Wren", **{CANON_NOTES: SHORT})
        cog, model = make_roleplay(docs)
        await say(cog, Channel(1), "Wren, is the lamp lit?")
        assert "Gull Rock" in model.system and "[Notes on" not in flat(model.prompts[-1]) and "Yours to voice" not in model.prompts[-1][-1]["content"]
    run(go())


# --- what the model server still has in hand -----------------------------------------------------
def test_the_time_budget_knows_the_server_goes_back_to_an_earlier_prompt():
    from services.llm import Pace

    def prompt(side, turns):
        return [{"role": "system", "content": f"The {side} side. " + "Setting. " * 400},
                {"role": "user", "content": " ".join(f"Turn {n}." for n in range(turns))}]

    pace = Pace()
    pace.write_tps, pace.read_tps = 5.0, 100.0
    done = GenResult("ok", 5.0, 0, 0, "stop", "fake", "fake-model")
    fresh = pace.budget_tokens(prompt("bot's", 1), 45)
    pace.record(prompt("bot's", 1), done)
    pace.record(prompt("player's", 2), done)
    # Back to the first side: only what is new since its last turn has to be read.
    assert pace.budget_tokens(prompt("bot's", 3), 45) > fresh + 40
    pace.record(prompt("bot's", 3), done)
    assert len(pace._cached_prompts) == 2, "a prompt that was carried on is not kept twice"


# --- the short versions made ahead of need ----------------------------------------------------------
def test_long_sheets_get_their_short_versions_in_the_idle_time(docs, sheet):
    import logging
    from types import SimpleNamespace

    import cogs.collation as collation_cog

    async def go():
        sheet("Wren", **{CANON_NOTES: LONG})
        sheet("Moss", **{CANON_NOTES: "- Moss mends nets on the quay."})
        model = Summing()
        cog, _ = in_scene(docs, model)
        notes = collation_cog.Collation.__new__(collation_cog.Collation)
        notes.docs, notes.logger, notes._running, notes.bot = docs, logging.getLogger("test"), asyncio.Lock(), cog.bot
        notes.cfg = SimpleNamespace(enabled=True)

        async def at_once(make_work):
            return await make_work()

        notes._politely = at_once
        assert "Wrote short versions of 1 of 1 long sheets." in await notes.summarise_sheets(), "the short sheet needs none"
        assert model.summaries == 1 and await notes.summarise_sheets() == "", "and it is made once"

        # The scene then has it from the first reply, slow model or not.
        model.pace.write_tps = 6.0
        await say(cog, Channel(1), "Wren, is the lamp lit?")
        assert "She speaks little, and plainly." in flat(model.prompts[-1]) and model.summaries == 1

        # Nothing is made for the usual layout.
        cog.cfg.rp.sheets = "prefix"
        sheet("Wren", **{CANON_NOTES: LONG + "\n- She keeps goats."})
        assert await notes.summarise_sheets() == "" and model.summaries == 1
    run(go())


def test_a_summary_draws_on_the_whole_sheet_and_the_cut_sheet_on_what_the_style_reads(docs, sheet):
    from types import SimpleNamespace

    from rp.collate import OBSERVED, OWNER_NOTES
    from rp.stream import SUMMARY_INSTRUCTIONS, Summaries, summaries_owed

    seen = "\n".join(f"- Wren was seen on patrol {n:03d} checking the lamp oil at dusk." for n in range(40))
    sheet("Wren", **{OWNER_NOTES: "- Wren is left-handed.", CANON_NOTES: SHORT, OBSERVED: seen})
    rp = SimpleNamespace(stream_summary_words=130, stream_sheet_chars=1200, sheet_chars=6000)
    owed = summaries_owed({"Wren": [docs.character_sheet("Wren")]}, "loose", rp, Summaries(docs.root))
    assert len(owed) == 1, "long as a whole, though its short form is not"
    assert "patrol 039" in owed[0][1] and "left-handed" in owed[0][1] and "Gull Rock" in owed[0][1]
    assert "Owner's notes" in SUMMARY_INSTRUCTIONS and "Observed in roleplay" in SUMMARY_INSTRUCTIONS

    async def go():
        # With no summary yet, a slow model's scene gets what the loose style reads: not what was only seen.
        cog, model = in_scene(docs, Summing())
        model.pace.write_tps, rpc.SUMMARY_WAIT = 6.0, 3600
        await say(cog, Channel(1), "Wren, is the lamp lit?")
        placed = flat(model.prompts[-1])
        assert "left-handed" in placed and "Gull Rock" in placed and "patrol" not in placed
        for task in cog._summaries_due.values():
            task.cancel()
    run(go())


def test_a_capital_that_opens_a_sentence_or_a_label_is_not_taken_for_a_name():
    from rp.stream import why_not

    assert why_not("- Keeps the Gull Rock lighthouse. Often quiet.\n- **Manner:** Plain. *Rarely* smiles.", LONG, "Wren") == ""
    assert why_not("- Keeps the lighthouse at Squid Village.", LONG, "Wren") == "a name the notes do not use"
    assert why_not("", LONG, "Wren") == "empty" and why_not(LONG * 2, LONG, "Wren") == "not shorter"


def test_a_plural_of_a_name_in_the_notes_is_not_a_made_up_name():
    from rp.stream import why_not

    notes = "- Wren keeps a Marsh Hound called Moss.\n- The Keepers of Gull Rock raised her.\n" * 20
    assert why_not("- Wren keeps Marsh Hounds.\n- Raised by a Keeper.", notes, "Wren") == ""
    assert why_not("- Wren keeps Marsh Dragons.", notes, "Wren") == "a name the notes do not use"


def test_notes_in_the_scene_is_the_layout_the_bot_ships_with():
    from conftest import default_settings

    assert default_settings().rp.sheets == "stream"
