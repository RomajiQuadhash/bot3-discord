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
        # The bot's cogs as it holds them: the command's own cog comes before the roleplay one.
        command = conclude_cog.Conclude(cog.bot)
        cog.bot.cogs = {"Conclude": command, "rp": cog}
        asked = Interaction(channel)
        await conclude_cog.Conclude.conclude.callback(command, asked, feedback="")
        form = asked.modal
        assert form.title == "Conclude this scene" and asked.text is None and form.cog is cog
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
def test_autoplay_writes_both_sides_in_turn_and_asks_what_next(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs)
        model = cog.bot.llm = InTurn()
        dm = DM(5)
        i = Interaction(dm, user=OWNER, name="Pat")
        await rpc.Roleplay.autoplay.callback(
            cog, i, messages=4, starter="Rook unlocks his shop at dawn and calls up to Wren at the lighthouse.")
        await cog._auto[5]
        assert dm.sent[0].startswith("-# Autoplay: a new scene, 4 posts. I write both sides: my own, and a player's, starting")
        assert dm.sent[0].endswith("\nRook unlocks his shop at dawn and calls up to Wren at the lighthouse.")
        # The starter is written from Rook's side, so Rook is the player's: the bot answers as Wren, and the
        # post after that is the player's again.
        posts = dm.log[1:5]
        assert [post.content.split("\n")[0] for post in posts] == ["**Wren**", "**Rook**", "**Wren**", "**Rook**"]
        assert [docs.was_played(post.id) for post in posts] == [False, True, False, True]

        mine, theirs = model.prompts[0][0]["content"], model.prompts[1][0]["content"]
        assert "writing the other side" not in mine and "### Wren\n" in mine
        assert "Rook" in mine.split("## Players' characters")[1].split("\n")[1], "on its own turn, Rook is not the bot's to write"
        assert "you are writing the other side: the part a player would write" in theirs
        assert "as the player's character, Rook" in theirs and "never for Wren" in theirs
        assert "### Rook\n" in theirs.split("## Players' characters")[0], "on the player's turn, Rook is who it writes"
        # From the player's chair the bot's own posts are the other person's.
        assert [m["role"] for m in model.prompts[1][1:]] == ["user", "assistant", "user"]
        assert model.prompts[1][2]["content"].startswith("Pat: Rook unlocks his shop")
        assert model.prompts[1][3]["content"].startswith("Wren: Post number 1.")
        # On its own next turn, what it wrote as the player reads as the player's.
        assert [m["role"] for m in model.prompts[2][1:]] == ["user", "assistant", "user"]
        assert model.prompts[2][3]["content"].startswith("Rook: Post number 2.")

        assert dm.sent[5].startswith("-# Autoplay: wrote 4 of 4 posts.") and 5 not in cog._auto
        assert "| the player's side" in (docs.root / "output" / "rp_output.md").read_text(encoding="utf-8")

        view = dm.log[-1].view
        assert [button.item.label for button in view.children] == ["Continue: 4 more", "Conclude with feedback"]
        assert view.timeout is None and [button.item.custom_id for button in view.children] == ["autoplay|more|4", "autoplay|end|4"]
        press = Interaction(dm, user=OWNER, name="Pat")
        await view.children[0].callback(press)
        await cog._auto[5]
        assert press.edits == [{"view": None}] and len(model.prompts) == 8
        assert dm.sent[-1].startswith("-# Autoplay: wrote 4 of 4 posts.")

        # Feedback from the button ends the scene, and says how it was written.
        end = Interaction(dm, user=OWNER, name="Pat")
        await dm.log[-1].view.children[1].callback(end)
        end.modal.feedback._value = "Rook repeats himself."
        done = Interaction(dm, user=OWNER, name="Pat")
        await end.modal.on_submit(done)
        kept = (docs.root / "output" / "rp_feedback.md").read_text(encoding="utf-8")
        assert "4 posts of mine, 5 from people" in kept and "autoplay | direct message" in kept and "Rook repeats himself." in kept
        assert not docs.channel(5).scene_auto
    run(go())


def test_the_autoplay_buttons_still_work_after_a_restart(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs)
        model = cog.bot.llm = InTurn()
        dm = DM(5)
        await rpc.Roleplay.autoplay.callback(
            cog, Interaction(dm, user=OWNER, name="Pat"), messages=2, starter="Rook knocks at the lighthouse door and calls for Wren.")
        await cog._auto[5]

        # A restart: nothing of the run is left in memory, only the message with its buttons and what is on disk.
        again, _ = make_roleplay(docs)
        model = again.bot.llm = InTurn()
        again.bot.cogs = {"Conclude": conclude_cog.Conclude(again.bot), "rp": again}
        press = Interaction(dm, user=OWNER, name="Pat")
        press.client = again.bot
        button = await rpc.AutoplayButton.from_custom_id(press, None, {"what": "more", "count": "2"})
        await button.callback(press)
        await again._auto[5]
        assert press.edits == [{"view": None}] and len(model.prompts) == 2
        assert [post.content.split("\n")[0] for post in dm.log[1:3] + dm.log[4:6]] == ["**Wren**", "**Rook**", "**Wren**", "**Rook**"]

        end = Interaction(dm, user=OWNER, name="Pat")
        end.client = again.bot
        await (await rpc.AutoplayButton.from_custom_id(end, None, {"what": "end", "count": "2"})).callback(end)
        assert end.modal.title == "Conclude this scene"

        # Not for someone else, and not on the server.
        other = Interaction(DM(6))
        other.client = again.bot
        await (await rpc.AutoplayButton.from_custom_id(other, None, {"what": "more", "count": "2"})).callback(other)
        assert other.private and "not yours to press" in other.text and 6 not in again._auto
    run(go())


def test_the_players_character_can_be_named_when_the_starter_does_not_show_it(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs)
        model = cog.bot.llm = InTurn()
        dm = DM(5)
        cog.bot.get_channel = lambda channel_id: dm
        await rpc.Roleplay.autoplay.callback(
            cog, Interaction(dm, user=OWNER, name="Pat"), messages=2, starter="Wren trims the lamp while Rook waits at the door.", player="rook")
        await cog._auto[5]
        assert "a player's as **Rook**, starting" in dm.sent[0] and docs.channel(5).reserved == ["Rook"]
        assert [post.content.split("\n")[0] for post in dm.log[1:3]] == ["**Wren**", "**Rook**"]
        assert "### Wren\n" in model.prompts[0][0]["content"].split("## Players' characters")[0], (
            "with the player's character named, the others the starter describes are the bot's")

        # Another try at the player's post is written as the player again.
        theirs = dm.log[2]
        await cog.on_raw_reaction_add(reaction(dm, theirs, user=OWNER))
        assert theirs.content == "**Rook**\nPost number 3." and "writing the other side" in model.system
        assert docs.was_played(theirs.id)
        assert "autoplay, the player's side" in (docs.root / "output" / "rp_regenerated.md").read_text(encoding="utf-8")
    run(go())


def test_a_person_who_writes_in_an_autoplay_scene_takes_the_players_side(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs)
        model = cog.bot.llm = InTurn()
        dm = DM(5)
        await rpc.Roleplay.autoplay.callback(
            cog, Interaction(dm, user=OWNER, name="Pat"), messages=2, starter="Rook knocks at the lighthouse door and calls for Wren.")
        await cog._auto[5]
        assert docs.channel(5).scene_auto
        await say(cog, dm, "Rook takes the oil can down from the shelf.", user=OWNER, name="Pat")
        assert not docs.channel(5).scene_auto
        assert "writing the other side" not in model.system and model.next_turn == "Wren"
        assert "Rook" in model.system.split("## Players' characters")[1].split("\n")[1], "Rook stays the player's"

        # With no starter a box opens. A scene is here, so it may be sent empty, and that carries the scene on.
        asked = Interaction(dm, user=OWNER, name="Pat")
        await rpc.Roleplay.autoplay.callback(cog, asked, messages=2)
        form = asked.modal
        assert asked.text is None and form.title == "Autoplay: 2 posts" and not form.starter.required
        assert form.starter.placeholder == "Leave both empty to carry on the scene already here."
        again = Interaction(dm, user=OWNER, name="Pat")
        await form.on_submit(again)
        await cog._auto[5]
        assert again.text == "-# Autoplay: carrying the scene on for 2 posts." and "oil can" in " ".join(model.scene)
    run(go())


def test_autoplay_with_no_starter_opens_a_box_for_one(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs)
        model = cog.bot.llm = InTurn()
        dm = DM(7)
        asked = Interaction(dm, user=OWNER, name="Pat")
        await rpc.Roleplay.autoplay.callback(cog, asked, messages=2, player="rook")
        form = asked.modal
        assert asked.text is None and form.player.default == "rook"
        assert [field.label for field in form.children] == [
            "The player's opening post", "Or a setup, and I write the opening", "The player's character (optional)"]
        assert model.prompts == [] and cog._auto == {}, "closing the box starts nothing"

        form.starter._value = "Wren trims the lamp.\n\nRook waits at the door, hat in hand."
        form.player._value = "rook"
        sent = Interaction(dm, user=OWNER, name="Pat")
        await form.on_submit(sent)
        await cog._auto[7]
        assert "a player's as **Rook**, starting" in dm.sent[0]
        assert dm.sent[0].endswith("\nWren trims the lamp.\n\nRook waits at the door, hat in hand."), "a box keeps its lines"
        assert [post.content.split("\n")[0] for post in dm.log[1:3]] == ["**Wren**", "**Rook**"]

        # Sent with nothing but spaces where there is no scene: said plainly, and nothing starts.
        empty = rpc.AutoplayForm(cog, 2, "", "", False)
        empty.starter._value = "   "
        nothing = Interaction(DM(8), user=OWNER, name="Pat")
        await empty.on_submit(nothing)
        assert nothing.private and nothing.text == "-# There is no scene here to carry on. Give a starter or a setup."
    run(go())


def test_autoplay_from_a_setup_has_the_bot_write_the_opening_and_then_both_sides(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs)
        model = cog.bot.llm = InTurn()
        dm = DM(5)
        i = Interaction(dm, user=OWNER, name="Pat")
        await rpc.Roleplay.autoplay.callback(
            cog, i, messages=3, setup="Night at the lighthouse.  Wren hears a knock at the door.\nI will play Rook.")
        await cog._auto[5]
        assert dm.sent[0] == (
            "-# Autoplay: a new scene from a setup, 3 posts. I write the opening, then both sides in turn: a player's, "
            "and my own. Send a message to step in, or `/conclude` to end it.\n"
            "-# Setup: Night at the lighthouse. Wren hears a knock at the door. I will play Rook.")
        settings = docs.channel(5)
        assert settings.scene_auto and settings.reserved == ["Rook"] and settings.scene_setup.startswith("Night at the lighthouse.")

        # The opening is the bot's own, as /rp propose writes one; then the player's side answers; then the bot again.
        posts = dm.log[1:4]
        assert [post.content.split("\n")[0] for post in posts] == ["**Wren**", "**Rook**", "**Wren**"]
        assert [docs.was_played(post.id) for post in posts] == [False, True, False]
        opening, theirs, mine = (prompt[0]["content"] for prompt in model.prompts)
        assert "Write the opening post of that scene" in opening and "writing the other side" not in opening
        assert "as the player's character, Rook" in theirs and "never for Wren" in theirs
        assert "The setup this scene was begun from, given by Pat: Night at the lighthouse." in theirs
        assert "writing the other side" not in mine and "The setup this scene was begun from" in mine
        assert dm.sent[4].startswith("-# Autoplay: wrote 3 of 3 posts.")

        # From the box, and with a starter as well: the starter opens the scene and the setup stays as a direction.
        dm2 = DM(6)
        form = rpc.AutoplayForm(cog, 2, "", "", False)
        form.starter._value = "Rook knocks at the lighthouse door and calls for Wren."
        form.setup._value = "A storm is coming, and Wren is in a hurry."
        form.player._value = ""
        sent = Interaction(dm2, user=OWNER, name="Pat")
        await form.on_submit(sent)
        await cog._auto[6]
        assert "starting from this post of theirs." in dm2.sent[0] and "\n-# Setup: A storm is coming" in dm2.sent[0]
        assert dm2.sent[0].endswith("\nRook knocks at the lighthouse door and calls for Wren.")
        assert [post.content.split("\n")[0] for post in dm2.log[1:3]] == ["**Wren**", "**Rook**"]
        assert "given by Pat: A storm is coming, and Wren is in a hurry." in model.system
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
        assert server.modal is None and member.modal is None, "no box for someone who may not use it"
        assert model.prompts == [] and cog._auto == {}

        cog.cfg.rp.autoplay, cog.cfg.rp.autoplay_max_messages = "everyone", 2
        dm = DM(6)
        allowed = Interaction(dm)
        await rpc.Roleplay.autoplay.callback(cog, allowed, messages=9, starter="Wren waits.")
        await cog._auto[6]
        assert "2 posts (the most at a time is 2)" in dm.sent[0] and len(model.prompts) == 2
    run(go())


# --- whose notes get the room, before anyone has been played -----------------------------------------
def test_an_opening_shares_the_room_for_notes_and_opens_with_a_character_the_setup_tells_of(docs, notes_on_file, sheet):
    def notes_given(system, name):
        section = system.split(f"### {name}\n", 1)[1].split("\n#", 1)[0]
        return section.count("fact number")

    async def go():
        # A place that ended up with a character sheet, and is named first in the setup.
        for name in ("Wren", "Harbour Steps"):
            sheet(name, **{CANON_NOTES: "\n".join(f"- {name} fact number {n:03d} is on file here." for n in range(400))})
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await rpc.Roleplay.propose.callback(
            cog, Interaction(channel), setup="Harbour Steps, at night. Wren finds a stranger at the door.\nI will play Rook.")
        await cog._waiting[channel.id]
        assert channel.sent[-1].startswith("**Wren**"), "the character the setup tells of opens, not the first name in it"
        wren, place = notes_given(model.system, "Wren"), notes_given(model.system, "Harbour Steps")
        assert place and wren < place * 1.5, "the same room each (the longer name fits fewer lines): nobody has been played yet, so neither sheet is cut short for the other"

        # Once the scene is under way the speaker is known, and gets the larger share again.
        await say(cog, channel, "Rook knocks twice. \"Wren, open up.\"")
        assert notes_given(model.system, "Wren") > wren and "### Harbour Steps" not in model.system
    run(go())
