"""Scenes the bot opens, ends, writes again and writes alone, against stand-ins for Discord and the model."""
from types import SimpleNamespace

import pytest

import cogs.conclude as conclude_cog
import cogs.roleplay as rpc
from conftest import run
from rp.collate import CANON_NOTES
from services.llm import GenResult
from standins import MEMBER, OWNER, Channel, DM, Interaction, Model, make_roleplay, say

ARROWS = "\N{ANTICLOCKWISE DOWNWARDS AND UPWARDS OPEN CIRCLE ARROWS}"


@pytest.fixture
def notes_on_file(sheet):
    sheet("Wren", **{CANON_NOTES: "- Wren keeps the Gull Rock lighthouse."})
    sheet("Rook", **{CANON_NOTES: "- Rook is a locksmith."})


class InTurn(Model):
    """Answers as whoever the prompt says speaks next, with a line that says which post it is."""

    async def chat(self, messages, params):
        self.prompts.append(messages)
        self.params.append(params)
        speaker = self.next_turn if self.next_turn in ("Wren", "Rook") else "Wren"
        return GenResult(f"{speaker}: Post number {len(self.prompts)}.", 5.0, 800, 30, "stop", "fake", "fake-model")


def reaction(channel, message, emoji=ARROWS, user=MEMBER):
    private = isinstance(channel, DM)
    return SimpleNamespace(
        user_id=user, emoji=emoji, guild_id=None if private else 7, member=None if private else SimpleNamespace(bot=False),
        channel_id=channel.id, message_id=message.id,
    )


# --- propose ----------------------------------------------------------------------------------------
def test_a_setup_is_opened_by_the_bot_and_stays_a_direction_for_the_scene(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "Wren, an old scene that should be left behind.")
        i = Interaction(channel)
        await rpc.Roleplay.propose.callback(
            cog, i, setup="  Night at the Gull Rock lighthouse. Wren finds a stranger at the door.\nI will play Rook. ")
        await cog._waiting[channel.id]
        assert channel.sent[-2] == ("-# New scene, proposed by Dana. I am writing the opening.\n"
                                    "-# Setup: Night at the Gull Rock lighthouse. Wren finds a stranger at the door. I will play Rook.")
        assert channel.sent[-1].startswith("**Wren**"), "a character the setup describes is the bot's to open with"
        assert "Write the opening post of that scene" in model.system and "Wren keeps the Gull Rock lighthouse." in model.system
        assert "old scene" not in " ".join(model.scene)
        settings = docs.channel(1)
        assert settings.reserved == ["Rook"], "the character the person said they would play is theirs"
        assert "### Rook\n" not in model.system.split("## Players' characters")[0]

        await say(cog, channel, "Rook shakes the rain from his coat. \"Wren. Let me in.\"")
        assert "## This turn" not in model.system
        assert "The setup this scene was begun from, given by Dana: Night at the Gull Rock lighthouse." in model.system
        assert model.scene[0].startswith("[The scene is already under way.]") or "Setup:" not in " ".join(model.scene)

        # The setup lasts for its scene only.
        await rpc.Roleplay.start.callback(cog, Interaction(channel), opening="")
        assert docs.channel(1).scene_setup == ""

        empty = Interaction(channel)
        await rpc.Roleplay.propose.callback(cog, empty, setup="   ")
        assert empty.private and empty.text.startswith("-# Say what the scene is")
    run(go())


# --- another try ------------------------------------------------------------------------------------
def test_a_circling_arrows_reaction_writes_the_latest_reply_again(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        cog.bot.get_channel = lambda channel_id: channel
        await say(cog, channel, "Wren, is the lamp lit?")
        first = channel.log[-1]
        assert "came by boat" in first.content

        model.text = 'Wren: "It has been lit since dusk."'
        await cog.on_raw_reaction_add(reaction(channel, first))
        assert first.content == '**Wren**\n"It has been lit since dusk."' and len(channel.log) == 2, "changed in place"
        assert "came by boat" not in " ".join(model.scene), "the reply being replaced is not part of what the model reads"
        assert model.next_turn == "Wren", "the same character answers"
        assert first.unreacted == [(ARROWS, MEMBER)], "taken off, so the same reaction asks again"
        assert "| another try" in (docs.root / "output" / "rp_output.md").read_text(encoding="utf-8")

        asked = len(model.prompts)
        await cog.on_raw_reaction_add(reaction(channel, first, emoji="\N{THUMBS UP SIGN}"))
        await cog.on_raw_reaction_add(reaction(channel, first, user=cog.bot.user.id))
        cog.cfg.rp.regenerate = False
        await cog.on_raw_reaction_add(reaction(channel, first))
        cog.cfg.rp.regenerate = True
        assert len(model.prompts) == asked, "another emoji, the bot's own reaction, or the setting turned off"

        # Once someone has answered it, a reply stands.
        await say(cog, channel, "Wren, then I will row out tonight.")
        asked = len(model.prompts)
        await cog.on_raw_reaction_add(reaction(channel, first))
        assert len(model.prompts) == asked and first.content.endswith('dusk."')
        latest = channel.log[-1]
        await cog.on_raw_reaction_add(reaction(channel, latest, emoji=rpc.AGAIN[1]))
        assert len(model.prompts) == asked + 1, "either arrow, on the latest reply"
    run(go())


def test_a_reply_written_again_is_recorded_with_what_came_before_and_what_changed(docs, notes_on_file):
    import os
    import time
    from datetime import datetime, timezone

    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        channel.name = "harbour"
        cog.bot.get_channel = lambda channel_id: channel
        for line in ("Rook, mind the step.", "Rook, the tide is in.", "The gulls are loud today.", "Wren, is the lamp lit?"):
            await say(cog, channel, line)
        first = channel.log[-1]
        first.created_at = datetime.fromtimestamp(time.time() - 600, timezone.utc)  # posted ten minutes ago
        record = docs.root / "output" / "rp_regenerated.md"
        sheets = docs.root / "characters"
        for sheet_file in sheets.glob("*.md"):
            os.utime(sheet_file, (time.time() - 9 * 86400,) * 2)  # no notes touched lately

        model.text = 'Wren: "It has been lit since dusk."'
        await cog.on_raw_reaction_add(reaction(channel, first))
        text = record.read_text(encoding="utf-8")
        assert "| Wren | try 1 at this reply | #harbour" in text and "- Model: fake-model | style: " in text
        assert "- Changes: the same speaker; 13 words before, 6 after; " in text and "- Notes:" not in text
        before = text.split("### Before it\n")[1].split("\n\n### Replaced")[0].splitlines()
        assert len(before) == 3 and before[-1] == "**Dana:** Wren, is the lamp lit?", "the three messages before it"
        assert "Rook, mind the step." not in text
        assert '### Replaced\n*She looks up from the lamp.* "You came by boat in this fog?"' in text
        assert '### Written instead\n"It has been lit since dusk."' in text

        # A note on the character is put right, and the reply asked for again: that points at the notes.
        os.utime(sheets / "wren.md", None)
        model.text = "Rook: *He shrugs.*"
        await cog.on_raw_reaction_add(reaction(channel, first))
        second = record.read_text(encoding="utf-8").split("\n## ")[-1]
        assert "| Rook | try 2 at this reply |" in second and "the speaker changed from Wren to Rook" in second
        assert ("- Notes: The notes on Wren changed after the replaced try was written and before this one. "
                "This may have been a notes issue, not a writing one.") in second

        cog.cfg.rp.record_regenerated = False
        await cog.on_raw_reaction_add(reaction(channel, first))
        assert record.read_text(encoding="utf-8").count("\n## ") == 1, "turned off, nothing more is kept"
    run(go())


def test_someone_elses_private_scene_is_recorded_without_its_words(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        record = docs.root / "output" / "rp_regenerated.md"
        for user, place in ((MEMBER, DM(5)), (OWNER, DM(6))):
            cog.bot.get_channel = lambda channel_id, place=place: place
            await say(cog, place, "Wren, are you there?", user=user)
            model.text = 'Wren: "I am here, by the lamp."'
            await cog.on_raw_reaction_add(reaction(place, place.log[-1], user=user))
            model.text = 'Wren: *She looks up from the lamp.* "You came by boat in this fog?"'
        theirs, mine = record.read_text(encoding="utf-8").split("\n## ")
        assert "| a direct message\n" in theirs and "The words are not recorded" in theirs
        assert "by the lamp" not in theirs and "are you there" not in theirs and "- Changes: the same speaker" in theirs
        assert "| a direct message (the owner's)\n" in mine and "by the lamp" in mine and "are you there" in mine
    run(go())


def test_a_long_reply_in_several_messages_is_written_again_as_one(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        cog.bot.get_channel = lambda channel_id: channel
        model.text = "Wren: " + "The lamp turns. " * 200
        await say(cog, channel, "Wren, tell me about the lamp.")
        assert len(channel.log) == 3, "one message from a person, and a reply too long for one"
        model.text = 'Wren: "It turns."'
        await cog.on_raw_reaction_add(reaction(channel, channel.log[-1]))
        assert [m.content for m in channel.log[1:]] == ['**Wren**\n"It turns."']
    run(go())


# --- conclude ---------------------------------------------------------------------------------------
def test_concluding_ends_the_scene_and_keeps_the_feedback(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "Wren, is the lamp lit?")
        i = Interaction(channel)
        await cog.conclude(i, "  Too flowery.\nWren talks for too long.  ")
        assert i.text == ("-# Scene concluded by Dana. Your feedback is kept for the owner. "
                          "What was said before this is no longer part of the scene.")
        kept = (docs.root / "output" / "rp_feedback.md").read_text(encoding="utf-8")
        assert "Too flowery.\nWren talks for too long." in kept
        assert "fake | style: " in kept and "1 posts of mine, 1 from people | voices: Wren" in kept and f"from {MEMBER}" in kept
        assert "came by boat" not in kept and "lamp lit" not in kept, "what was said of the writing, not the writing"

        await say(cog, channel, "Wren, a new day. Is the boat in?")
        assert len(model.scene) == 1 and "lamp lit" not in model.scene[0]

        # With nothing said, a box opens; sent empty, the scene just ends.
        cog.bot.cogs = {"rp": cog}
        asked = Interaction(channel)
        await conclude_cog.Conclude.conclude.callback(conclude_cog.Conclude(cog.bot), asked, feedback="")
        form = asked.modal
        assert form.title == "Conclude this scene" and asked.text is None
        sent = Interaction(channel)
        await form.on_submit(sent)
        assert sent.text.startswith("-# Scene concluded by Dana. What was said")
        assert (docs.root / "output" / "rp_feedback.md").read_text(encoding="utf-8") == kept

        elsewhere = Interaction(Channel(2))
        cog.bot.is_rp_channel = lambda place: False
        await conclude_cog.Conclude.conclude.callback(conclude_cog.Conclude(cog.bot), elsewhere, feedback="Good.")
        assert elsewhere.private and elsewhere.text == "-# This channel is not set up for roleplay."
    run(go())


# --- autoplay ---------------------------------------------------------------------------------------
def test_autoplay_writes_a_scene_alone_and_asks_what_next(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs)
        model = cog.bot.llm = InTurn()
        dm = DM(5)
        i = Interaction(dm, user=OWNER)
        await rpc.Roleplay.autoplay.callback(cog, i, messages=3, starter="Wren and Rook wait out the storm in the lighthouse.")
        await cog._auto[5]
        assert dm.sent[0].startswith("-# Autoplay: a new scene, 3 posts. I write every character.")
        assert dm.sent[0].endswith("\nWren and Rook wait out the storm in the lighthouse.")
        assert [text.split("\n")[0] for text in dm.sent[1:4]] == ["**Wren**", "**Rook**", "**Wren**"], "the speakers take turns"
        assert "No person is writing in this scene" in model.system and "played by a person" not in model.system
        assert model.scene[0].startswith("Narrator: Wren and Rook wait out the storm")
        assert dm.sent[4].startswith("-# Autoplay: wrote 3 of 3 posts.") and 5 not in cog._auto
        assert "written alone" in (docs.root / "output" / "rp_output.md").read_text(encoding="utf-8")

        view = dm.log[-1].view
        assert [button.label for button in view.children] == ["Continue: 3 more", "Conclude with feedback"]
        press = Interaction(dm, user=OWNER)
        await view.children[0].callback(press)
        await cog._auto[5]
        assert press.edits == [{"view": None}] and len(model.prompts) == 6
        assert dm.sent[-1].startswith("-# Autoplay: wrote 3 of 3 posts.")

        # Feedback from the button ends the scene, and says how it was written.
        end = Interaction(dm, user=OWNER)
        await dm.log[-1].view.children[1].callback(end)
        end.modal.feedback._value = "Rook repeats himself."
        done = Interaction(dm, user=OWNER)
        await end.modal.on_submit(done)
        kept = (docs.root / "output" / "rp_feedback.md").read_text(encoding="utf-8")
        assert "6 posts of mine" in kept and "written alone | direct message" in kept and "Rook repeats himself." in kept
        assert not docs.channel(5).scene_auto
    run(go())


def test_a_person_who_writes_in_an_autoplay_scene_has_joined_it(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs)
        model = cog.bot.llm = InTurn()
        dm = DM(5)
        await rpc.Roleplay.autoplay.callback(cog, Interaction(dm, user=OWNER), messages=1, starter="Wren trims the lamp. Rook watches.")
        await cog._auto[5]
        assert docs.channel(5).scene_auto
        await say(cog, dm, "Rook, hand me the oil.", user=OWNER, name="Pat")
        assert not docs.channel(5).scene_auto
        assert "No person is writing in this scene" not in model.system and "Pat is played by a person" in model.system

        # With no starter, autoplay carries on what is there.
        again = Interaction(dm, user=OWNER)
        await rpc.Roleplay.autoplay.callback(cog, again, messages=2)
        await cog._auto[5]
        assert again.text == "-# Autoplay: carrying the scene on for 2 posts." and "hand me the oil" in " ".join(model.scene)
    run(go())


def test_autoplay_is_the_owners_and_for_direct_messages(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        server = Interaction(Channel(1), user=OWNER)
        await rpc.Roleplay.autoplay.callback(cog, server, messages=3, starter="A storm.")
        assert server.private and "direct message" in server.text
        member = Interaction(DM(6))
        await rpc.Roleplay.autoplay.callback(cog, member, messages=3, starter="A storm.")
        assert member.private and "the owner's to use" in member.text
        nothing = Interaction(DM(7), user=OWNER)
        await rpc.Roleplay.autoplay.callback(cog, nothing, messages=3)
        assert nothing.text == "-# There is no scene here to carry on. Give a starter."
        assert model.prompts == [] and cog._auto == {}

        cog.cfg.rp.autoplay, cog.cfg.rp.autoplay_max_messages = "everyone", 2
        dm = DM(6)
        allowed = Interaction(dm)
        await rpc.Roleplay.autoplay.callback(cog, allowed, messages=9, starter="Wren waits.")
        await cog._auto[6]
        assert "2 posts (the most at a time is 2)" in dm.sent[0] and len(model.prompts) == 2
    run(go())
