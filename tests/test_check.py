"""Checking the notes by sample: notes drawn at random, a verdict on each, and what that says about the rest."""
import json
import random
from types import SimpleNamespace

import cogs.notes as notes_cog
from conftest import run
from rp import check
from rp.collate import CANON_NOTES, OBSERVED, OWNER_NOTES, parse_sheet
from rp.content import MARK
from standins import OWNER, Channel, Interaction


def on_file(docs, sheet):
    sheet("Wren", **{OWNER_NOTES: "- Wren is left-handed.", CANON_NOTES: "- Wren keeps the lighthouse.",
                     OBSERVED: f"- Wren sold a brass key.\n- {MARK}Wren owes the chandler."})
    sheet("Marsh Hound", folder="species", **{CANON_NOTES: "- Marsh Hounds hunt in threes."})
    sheet("Saltmere", folder="worlds", **{OBSERVED: "- The ferry runs at dusk."})
    (docs.root / "state" / "provenance.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in [
        {"file": "characters/wren.md", "section": OBSERVED, "fact": "Wren sold a brass key.", "source": "old-name",
         "world": "", "kind": "lore", "first": 10, "last": 19},
        {"file": "characters/wren.md", "section": OBSERVED, "fact": "Wren sold a brass key.", "source": "harbour",
         "world": "Saltmere", "kind": "lore", "first": 55, "last": 60},
        {"file": "characters/wren.md", "section": OBSERVED, "fact": "Wren owes the chandler.", "source": "harbour",
         "world": "Saltmere", "kind": "lore", "first": 61, "last": 70, "restricted": True},
    ]), encoding="utf-8")


def note(docs, text):
    return next(n for n in check.pool(docs) if text in n.text)


# --- what can be drawn -----------------------------------------------------------------------
def test_only_the_notes_the_bot_took_are_checked_and_each_only_once(docs, sheet):
    on_file(docs, sheet)
    texts = sorted(n.text for n in check.pool(docs))
    assert texts == sorted(["Wren keeps the lighthouse.", "Wren sold a brass key.", f"{MARK}Wren owes the chandler.",
                            "Marsh Hounds hunt in threes.", "The ferry runs at dusk."]), "not the owner's own note"
    assert [n.text for n in check.pool(docs, "world: Saltmere")] == ["The ferry runs at dusk."]

    rng, drawn = random.Random(4), []
    while (picked := check.draw(docs, rng=rng)) is not None:
        drawn.append(picked.text)
        check.record(docs, picked, check.RIGHT)
    assert sorted(drawn) == texts, "every note comes up, and none twice"
    assert check.draw(docs, "Wren") is None


def test_a_note_is_shown_with_where_it_came_from(docs, sheet):
    on_file(docs, sheet)
    key = note(docs, "brass key")
    source = check.source_of(docs, key)
    assert (source["source"], source["first"]) == ("harbour", 55), "the latest reading that gave it"
    card = check.card(key, source, "https://example.test/55")
    assert card.splitlines()[:2] == ["On the sheet of the character **Wren**, seen in roleplay:", "> Wren sold a brass key."]
    assert "Taken from #harbour in Saltmere" in card and card.endswith("https://example.test/55")
    # A restricted note is found by its words, with or without its mark.
    assert check.source_of(docs, note(docs, "chandler"))["first"] == 61
    lost = note(docs, "lighthouse")
    assert check.source_of(docs, lost) is None and "no record of where this came from" in check.card(lost, None)
    assert "the species **Marsh Hound**, from the descriptions" in check.card(note(docs, "threes"), None)


# --- verdicts -----------------------------------------------------------------------------------
def test_a_note_judged_wrong_is_removed_for_good_and_can_be_put_back(docs, sheet):
    on_file(docs, sheet)
    said = check.record(docs, note(docs, "brass key"), check.WRONG, by=OWNER)
    assert said.startswith("Marked wrong and removed.")
    wren = parse_sheet(docs.character_sheet("Wren"))[1]
    assert "brass key" not in wren[OBSERVED] and "chandler" in wren[OBSERVED]
    rejected = [json.loads(line) for line in (docs.root / "state" / "rejected.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rejected[0]["fact"] == "Wren sold a brass key." and rejected[0]["reason"] == "found wrong in a check"
    from rp import notes
    assert notes.undo(docs) and "brass key" in docs.character_sheet("Wren")


def test_other_verdicts_leave_the_note_where_it_is(docs, sheet):
    on_file(docs, sheet)
    before = docs.character_sheet("Wren")
    assert "`/notes move`" in check.record(docs, note(docs, "brass key"), check.MISFILED)
    assert "does not count" in check.record(docs, note(docs, "lighthouse"), check.UNSURE)
    assert check.record(docs, note(docs, "chandler"), check.RIGHT) == "Marked right."
    assert docs.character_sheet("Wren") == before
    assert [entry["verdict"] for entry in check.judged(docs)] == ["misfiled", "unsure", "right"]


def test_an_incomplete_note_counts_against_the_notes_and_can_be_completed(docs, sheet):
    on_file(docs, sheet)
    assert check.record(docs, note(docs, "lighthouse"), check.INCOMPLETE).startswith("Marked incomplete. It stays as it is")
    assert "lighthouse" in parse_sheet(docs.character_sheet("Wren"))[1][CANON_NOTES]

    said = check.record(docs, note(docs, "chandler"), check.INCOMPLETE, by=OWNER,
                        completed="  Wren owes the chandler\nfor forty fathoms of rope. ")
    assert said.startswith("Marked incomplete, and completed in your words.")
    wren = parse_sheet(docs.character_sheet("Wren"))[1]
    # The person's wording is kept with the owner's notes, still restricted, and the old one will not be filed again.
    assert f"- {MARK}Wren owes the chandler for forty fathoms of rope." in wren[OWNER_NOTES].splitlines()
    assert "chandler" not in wren[OBSERVED]
    rejected = [json.loads(line) for line in (docs.root / "state" / "rejected.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rejected[-1]["fact"] == f"{MARK}Wren owes the chandler." and rejected[-1]["reason"].startswith("reworded as:")
    assert check.judged(docs)[-1]["now"] == "Wren owes the chandler for forty fathoms of rope."
    assert all("forty fathoms" not in n.text for n in check.pool(docs)), "a person's wording is not drawn to be checked"

    check.record(docs, note(docs, "threes"), check.RIGHT)
    text = check.report(docs)
    assert "Right: 1. Wrong: 0. True but on the wrong sheet: 0. Incomplete: 2 (1 completed)." in text
    assert "about 67% of my notes have something wrong" in text

    from rp import notes
    assert notes.undo(docs) and "- " + MARK + "Wren owes the chandler." in docs.character_sheet("Wren")


# --- what the verdicts say ---------------------------------------------------------------------
def test_the_range_narrows_as_more_are_checked():
    few, many = check.interval(2, 10), check.interval(20, 100)
    assert few[0] < 0.2 < few[1] and many[0] < 0.2 < many[1]
    assert many[1] - many[0] < (few[1] - few[0]) / 2
    assert check.interval(0, 0) == (0.0, 1.0)
    assert check.interval(0, 50)[0] == 0.0 and 0 < check.interval(0, 50)[1] < 0.08, "none wrong is not proof of none"


def test_the_results_estimate_the_whole_from_the_part(docs, sheet):
    on_file(docs, sheet)
    assert check.report(docs).startswith("No notes have been checked yet. There are 5 on file")
    check.record(docs, note(docs, "lighthouse"), check.RIGHT)
    check.record(docs, note(docs, "threes"), check.RIGHT)
    check.record(docs, note(docs, "ferry"), check.MISFILED)
    check.record(docs, note(docs, "chandler"), check.UNSURE)
    check.record(docs, note(docs, "brass key"), check.WRONG)
    text = check.report(docs)
    # The wrong one is off the sheet now, so four are on file; the undecided one counts neither way.
    assert "**Notes checked:** 4 of the 4 I took" in text
    assert "Right: 2. Wrong: 1. True but on the wrong sheet: 1. Incomplete: 0. Left undecided: 1." in text
    assert "about 50% of my notes have something wrong" in text and "very likely between" in text
    assert "from the descriptions: 0 of 2 not right; seen in roleplay: 2 of 2 not right." in text
    assert "Under 30 checked" in text

    assert check.start_over(docs) == 5 and check.judged(docs) == []
    assert len(list((docs.root / "state").glob("checks-*.jsonl"))) == 1, "put away, not thrown away"
    assert check.draw(docs) is not None


# --- the command -----------------------------------------------------------------------------------
def cog_for(docs):
    cog = notes_cog.Notes.__new__(notes_cog.Notes)
    cog.bot, cog.docs = SimpleNamespace(dev_id=OWNER), docs
    return cog


def test_the_command_shows_a_note_with_buttons_and_each_press_brings_the_next(docs, sheet):
    async def go():
        on_file(docs, sheet)
        cog = cog_for(docs)
        i = Interaction(Channel(1), moderator=True)
        i.guild = SimpleNamespace(id=7, text_channels=[SimpleNamespace(id=88, name="harbour")], threads=[])
        await notes_cog.Notes.check_notes.callback(cog, i, name="Wren")
        assert i.private and i.text.startswith("**Check a note** (0 checked so far, on Wren only)")
        labels = [item.label for item in i.view.children]
        assert labels == ["Right", "Wrong: remove it", "True, wrong sheet", "Incomplete", "Complete it", "Not sure",
                          "Stop and show results"]

        seen, view = [i.view.note.text], i.view
        for _ in range(2):
            press = Interaction(Channel(1), moderator=True)
            press.guild = i.guild
            await view.children[0].callback(press)  # Right
            assert press.edits[-1]["content"].startswith("-# Marked right.\n**Check a note**")
            view = press.edits[-1]["view"]
            seen.append(view.note.text)
        assert len(set(seen)) == 3, "three different notes of Wren's"

        last = Interaction(Channel(1), moderator=True)
        await view.children[1].callback(last)  # Wrong: remove it
        assert last.edits[-1]["view"] is None and "There is nothing left to check on Wren." in last.edits[-1]["content"]
        assert "**Notes checked:** 3 of the" in last.edits[-1]["content"]
    run(go())


def test_complete_it_opens_a_box_with_the_note_and_closing_it_changes_nothing(docs, sheet):
    async def go():
        on_file(docs, sheet)
        cog = cog_for(docs)
        i = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.check_notes.callback(cog, i, name="Marsh Hound")
        view = i.view
        complete = next(item for item in view.children if item.label == "Complete it")

        press = Interaction(Channel(1), moderator=True)
        await complete.callback(press)
        form = press.modal
        assert form.title == "Complete this note" and form.wording.default == "Marsh Hounds hunt in threes."
        # Closed without sending: nothing was asked of the bot, so nothing is on record and the buttons still stand.
        assert check.judged(docs) == [] and press.edits == []

        # Sent back as it was: no verdict, and the same note again.
        same = Interaction(Channel(1), moderator=True)
        await cog.judge(same, view.note, check.INCOMPLETE, "Marsh Hound", completed="Marsh Hounds hunt in threes. ")
        assert same.edits[-1]["content"].startswith("-# Nothing was changed, so no verdict was kept.\n**Check a note**")
        assert same.edits[-1]["view"].note == view.note and check.judged(docs) == []

        # Filled in and sent.
        sent = Interaction(Channel(1), moderator=True)
        form.wording._value = "Marsh Hounds hunt in threes, and only after dusk."
        await form.on_submit(sent)
        assert sent.edits[-1]["content"].startswith("Marked incomplete, and completed in your words.")
        assert "There is nothing left to check on Marsh Hound." in sent.edits[-1]["content"]
        assert "only after dusk" in docs.species_sheet("Marsh Hound")

        stranger = Interaction(Channel(1))
        await complete.callback(stranger)
        assert stranger.modal is None and stranger.text == "-# You do not have permission to do that."
    run(go())


def test_a_link_leads_to_the_messages_a_note_was_read_from(docs, sheet):
    async def go():
        on_file(docs, sheet)
        cog = cog_for(docs)
        guild = SimpleNamespace(id=7, text_channels=[SimpleNamespace(id=88, name="harbour")], threads=[])
        source = check.source_of(docs, note(docs, "brass key"))
        assert await cog._link(guild, source) == "https://discord.com/channels/7/88/55"
        assert await cog._link(guild, {**source, "source": "a-channel-since-renamed"}) == ""
        assert await cog._link(None, source) == "" and await cog._link(guild, None) == ""
    run(go())


def test_of_channels_with_one_name_the_link_leads_to_the_one_the_note_came_from(docs, sheet):
    import discord

    class Place:
        def __init__(self, id, group, holds=()):
            self.id, self.name, self.holds, self.asked = id, "harbour", set(holds), 0
            self.category = SimpleNamespace(name=group) if group else None

        async def fetch_message(self, message_id):
            self.asked += 1
            if message_id not in self.holds:
                raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "unknown message")

    async def go():
        on_file(docs, sheet)
        cog = cog_for(docs)
        source = check.source_of(docs, note(docs, "brass key"))  # from #harbour in Saltmere, message 55
        first, right = Place(80, "Zero"), Place(81, "saltmere")
        guild = SimpleNamespace(id=7, text_channels=[first, right], threads=[])
        assert await cog._link(guild, source) == "https://discord.com/channels/7/81/55", "the one in the note's world"
        assert first.asked == right.asked == 0, "the group's name settled it"

        # No world on record, or none of that name: the channel that holds the message.
        holder = Place(82, "", holds={55})
        guild.text_channels = [first, holder, right]
        assert await cog._link(guild, {**source, "world": ""}) == "https://discord.com/channels/7/82/55"
        assert await cog._link(guild, {**source, "world": "Elsewhere"}) == "https://discord.com/channels/7/82/55"
        # Two in the same world: again the one with the message. None has it: no link, not a wrong one.
        twin = Place(83, "Saltmere", holds={55})
        guild.text_channels = [first, right, twin]
        assert await cog._link(guild, source) == "https://discord.com/channels/7/83/55"
        guild.text_channels = [first, right]
        assert await cog._link(guild, {**source, "world": ""}) == ""
        # A note that recorded its channel's ID needs none of this, whatever the channel is called now.
        asked = first.asked, right.asked
        assert await cog._link(guild, {**source, "world": "", "channel": 4242}) == "https://discord.com/channels/7/4242/55"
        assert (first.asked, right.asked) == asked, "nothing was asked of Discord"
    run(go())


def test_a_role_lets_other_people_check_but_not_see_restricted_notes_or_start_over(docs, sheet):
    async def go():
        on_file(docs, sheet)
        cog = cog_for(docs)
        cog.bot.settings = SimpleNamespace(notes=SimpleNamespace(check_role="Note Checker"))

        def helper():
            i = Interaction(Channel(1))
            i.user.roles = [SimpleNamespace(name="everyone"), SimpleNamespace(name="note checker")]
            return i

        i = helper()
        await notes_cog.Notes.check_notes.callback(cog, i, name="Wren")
        assert i.private and i.text.startswith("**Check a note**")
        seen, view = [i.view.note.text], i.view
        press = helper()
        await view.children[1].callback(press)  # Wrong: remove it
        assert press.edits[-1]["content"].startswith("-# Marked wrong and removed.")
        seen.append(press.edits[-1]["view"].note.text)
        last = helper()
        await press.edits[-1]["view"].children[0].callback(last)
        assert last.edits[-1]["view"] is None, "the restricted note is not offered"
        assert sorted(seen) == ["Wren keeps the lighthouse.", "Wren sold a brass key."]
        assert {entry["by"] for entry in check.judged(docs)} == {str(i.user.id)}

        await notes_cog.Notes.check_notes.callback(cog, i, action=SimpleNamespace(value="results"))
        assert i.text.startswith("**Notes checked:** 2 of the")
        await notes_cog.Notes.check_notes.callback(cog, i, action=SimpleNamespace(value="start over"))
        assert i.text == "-# You do not have permission to do that." and len(check.judged(docs)) == 2

        # A note the source log calls restricted is kept back too, marked on the sheet or not.
        text = docs.character_sheet("Wren").replace(MARK, "")
        (docs.root / "characters" / "wren.md").write_text(text, encoding="utf-8")
        assert check.draw(docs, "Wren", open_only=True) is None and check.draw(docs, "Wren").text == "Wren owes the chandler."

        # Without the role, or with no role named, a member may not.
        stranger = Interaction(Channel(1))
        stranger.user.roles = [SimpleNamespace(name="everyone")]
        await notes_cog.Notes.check_notes.callback(cog, stranger)
        assert stranger.text == "-# You do not have permission to do that."
        cog.bot.settings.notes.check_role = ""
        refused = helper()
        refused.user.roles.append(SimpleNamespace(name=""))
        await notes_cog.Notes.check_notes.callback(cog, refused)
        assert refused.text == "-# You do not have permission to do that."
    run(go())


def test_results_and_starting_over_from_the_command_and_only_moderators_may_judge(docs, sheet):
    async def go():
        on_file(docs, sheet)
        cog = cog_for(docs)
        check.record(docs, note(docs, "lighthouse"), check.RIGHT)
        i = Interaction(Channel(1), moderator=True)
        await notes_cog.Notes.check_notes.callback(cog, i, action=SimpleNamespace(value="results"))
        assert i.private and i.text.startswith("**Notes checked:** 1 of the 5")

        stranger = Interaction(Channel(1))
        await notes_cog.Notes.check_notes.callback(cog, stranger)
        assert stranger.text == "-# You do not have permission to do that."
        await cog.judge(stranger, note(docs, "brass key"), check.WRONG, "")
        assert "brass key" in docs.character_sheet("Wren") and len(check.judged(docs)) == 1

        await notes_cog.Notes.check_notes.callback(cog, i, action=SimpleNamespace(value="start over"))
        assert "Put away 1 verdicts" in i.text and check.judged(docs) == []
    run(go())
