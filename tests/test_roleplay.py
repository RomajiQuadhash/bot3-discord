"""The roleplay commands and message handling, against stand-ins for Discord and the model."""
import pytest

import cogs.roleplay as rpc
from conftest import run
from rp import content
from rp.collate import CANON_NOTES
from standins import LISTED, MEMBER, STRANGER, Channel, DM, Interaction, make_roleplay, say

RP_ON, OOC = "\N{PERFORMING ARTS}", "\N{SPEECH BALLOON}"


@pytest.fixture
def notes_on_file(sheet, docs):
    sheet("Wren", **{CANON_NOTES: f"- Wren keeps the Gull Rock lighthouse.\n- {content.MARK}Wren has a restricted note for testing."})
    sheet("Rook", **{CANON_NOTES: "- Rook is a locksmith."})
    (docs.root / "worlds" / "saltmere.md").write_text("# Saltmere\n\n## Canon notes\n\n- Storms close the channels for days.\n", encoding="utf-8")
    (docs.root / "worlds" / "upper-shelf.md").write_text("# Upper Shelf\n\n## Canon notes\n\n- The Upper Shelf has no sea.\n", encoding="utf-8")


# --- a server channel ---------------------------------------------------------------
def test_a_named_character_is_answered_with_the_name_above(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "Wren, is the lamp lit?")
        assert channel.sent == ['**Wren**\n*She looks up from the lamp.* "You came by boat in this fog?"']
        assert "Wren keeps the Gull Rock lighthouse." in model.system
        assert "restricted note for testing" not in model.system, "an ordinary channel is filtered by default"
        assert "came by boat" in (docs.root / "output" / "rp_output.md").read_text(encoding="utf-8")
    run(go())


def test_a_message_that_names_nobody_is_left_alone(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        await say(cog, Channel(1), "The fog rolls in over the harbour.")
        assert model.prompts == []
    run(go())


def test_three_dashes_pause_the_roleplay_and_resume_it_in_a_new_scene(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "Wren, is the lamp lit?")
        assert await say(cog, channel, "---") == [OOC]
        assert docs.channel(1).mode == "ooc"
        await say(cog, channel, "Wren, should we order pizza?")
        assert len(model.prompts) == 1, "nothing is answered while paused, even with a name in it"
        assert await say(cog, channel, "--- Rook, are you open this morning?") == [RP_ON]
        assert model.scene == ["Dana: Rook, are you open this morning?"], "nothing from before the break is carried over"
    run(go())


def test_a_line_wholly_in_brackets_is_out_of_character(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "(Wren is my favourite, honestly)")
        assert model.prompts == []
        await say(cog, channel, "Wren, are you in?")
        assert model.scene == ["Dana: Wren, are you in?"], "and it is not part of the scene either"
    run(go())


def test_the_scene_marker_starts_a_new_scene(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "Wren, is the lamp lit?")
        await say(cog, channel, "-|- Morning at the harbour. Rook, are you open?")
        assert model.scene == ["Dana: Morning at the harbour. Rook, are you open?"]
    run(go())


def test_replies_do_not_guess_from_runs_of_chat(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        docs.save_channel(1, docs.channel(1).__class__(respond="always"))
        channel = Channel(1)
        for text in ("lol", "brb getting tea", "omg https://example.com/cat.gif"):
            await say(cog, channel, text)
        assert len(model.prompts) == 3
    run(go())


def test_lifting_the_restriction_for_one_channel(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        i = Interaction(channel, moderator=True)
        await rpc.Roleplay.content_level.callback(cog, i, mode=type("Choice", (), {"value": content.OPEN})())
        assert docs.channel(1).content == content.OPEN
        await say(cog, channel, "Wren, is the lamp lit?")
        assert "restricted note for testing" in model.system and "general audience" not in model.system
    run(go())


# --- the scene starter ----------------------------------------------------------------
def test_start_with_an_opening_is_answered_at_once(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "Wren, is the lamp lit?")
        await say(cog, channel, "---")
        i = Interaction(channel)
        await rpc.Roleplay.start.callback(cog, i, opening="Dawn at the harbour. Rook unlocks his shop and finds the door open.")
        await cog._waiting[1]
        assert i.private is False and i.text.startswith("-# New scene, started by Dana.")
        assert docs.channel(1).mode == "rp"
        assert model.scene == ["Dana: Dawn at the harbour. Rook unlocks his shop and finds the door open."]
        assert model.next_turn == "choose who responds", "Rook is written by the person who started the scene"
    run(go())


def test_start_without_an_opening_waits_for_the_next_message(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await rpc.Roleplay.start.callback(cog, Interaction(channel), opening="")
        assert model.prompts == [] and docs.channel(1).scene_open
        await say(cog, channel, "The fog lifts over the rocks. A boat is missing.")
        assert len(model.prompts) == 1, "the opener is answered though it names nobody"
        await say(cog, channel, "Someone on the quay shrugs.", name="Sam")
        assert len(model.prompts) == 1
    run(go())


def test_only_a_moderator_can_start_a_scene_where_replies_are_off(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        docs.save_channel(2, docs.channel(2).__class__(respond="off"))
        channel = Channel(2)
        i = Interaction(channel)
        await rpc.Roleplay.start.callback(cog, i, opening="A quiet night.")
        assert i.private and "turned off" in i.text and docs.channel(2).respond == "off"
        await rpc.Roleplay.start.callback(cog, Interaction(channel, moderator=True), opening="A quiet night.")
        assert docs.channel(2).respond == "conversational"
    run(go())


# --- direct messages ------------------------------------------------------------------
def test_direct_messages_are_ignored_unless_turned_on(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs, dm=False)
        channel = DM(5)
        await say(cog, channel, "Wren, are you there?")
        assert channel.sent == [] and model.prompts == []
    run(go())


def test_a_member_gets_a_greeting_once_and_a_reply(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = DM(5)
        await say(cog, channel, "Wren, are you there?")
        assert channel.sent[0].startswith("-# This is a private roleplay") and channel.sent[1].startswith("**Wren**")
        await say(cog, channel, "I rowed over. Is the lamp lit?")
        assert len(model.prompts) == 2, "every line is answered, name or not"
        assert sum(text.startswith("-# This is a private roleplay") for text in channel.sent) == 1
        assert "private roleplay" not in " ".join(model.scene)
        assert cog.bot.membership_checks == [MEMBER], "Discord is asked about a person once, not per message"
    run(go())


def test_a_private_reply_is_not_written_to_the_output_file(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs)
        await say(cog, DM(5), "Wren, are you there?")
        out = (docs.root / "output" / "rp_output.md").read_text(encoding="utf-8")
        assert "came by boat" not in out and rpc.DM_NOT_RECORDED in out and "| direct message" in out
    run(go())


def test_someone_outside_the_server_is_told_once(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = DM(5)
        await say(cog, channel, "Wren?", user=STRANGER)
        await say(cog, channel, "Hello?", user=STRANGER)
        assert channel.sent == [rpc.DM_REFUSAL] and model.prompts == []
    run(go())


def test_an_allow_list_replaces_membership(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs, allowed_ids=(LISTED,))
        listed, member = DM(5), DM(6)
        await say(cog, listed, "Wren?", user=LISTED)
        await say(cog, member, "Wren?", user=MEMBER)
        assert len(listed.sent) == 2 and member.sent == [rpc.DM_REFUSAL]
    run(go())


def test_restricted_notes_in_a_direct_message_follow_the_servers_setting(docs, notes_on_file):
    async def go():
        for allow_in, expected in ((("age_restricted",), False), (("threads", "dms"), True)):
            cog, model = make_roleplay(docs, allow_in=allow_in)
            await say(cog, DM(5), "Wren, are you there?")
            assert ("restricted note for testing" in model.system) is expected
            assert ("general audience" in model.system) is not expected
    run(go())


def test_typed_commands_set_up_a_private_scene(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = DM(5)

        async def typed(text):
            await say(cog, channel, text)
            return channel.sent[-1]

        assert "Worlds: Saltmere, Upper Shelf." in await typed("!world")
        assert await typed("!world salt") == "-# This scene is now set in **Saltmere**."
        assert "do not have a world" in await typed("!world nowhere")
        assert await typed("!pin rook") == "-# Pinned to **Rook** here."
        assert "improvise" in await typed("!pin Somebody New")
        assert await typed("!length short") == "-# Reply length set to **short**."
        assert "Choose one of" in await typed("!length huge")
        assert await typed("!unpin") == "-# No pinned character. I will work out who should speak."
        assert "set in **Saltmere**" in await typed("!status")
        assert model.prompts == [], "none of those is roleplay"
        await say(cog, channel, "!what a storm that was")
        assert len(model.prompts) == 1, "a line that only looks like a command is roleplay"
        assert "This scene takes place in: Saltmere" in model.system and "Storms close the channels" in model.system
        assert "no sea" not in model.system
        assert not any("!world" in line or "Pinned" in line for line in model.scene)
    run(go())


def test_start_typed_in_a_direct_message(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = DM(5)
        await say(cog, channel, "Wren, are you there?")
        await say(cog, channel, "!start Night. Rook picks the lock of the harbour office.")
        assert model.scene == ["Dana: Night. Rook picks the lock of the harbour office."]
        await say(cog, channel, "!start")
        assert docs.channel(5).scene_open
        await say(cog, channel, "Morning. Wren, the lamp is out.")
        assert model.scene == ["Dana: Morning. Wren, the lamp is out."] and not docs.channel(5).scene_open
    run(go())


def test_pausing_a_direct_message_is_said_in_words(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = DM(5)
        await say(cog, channel, "Wren, are you there?")
        await say(cog, channel, "---")
        assert channel.sent[-1].startswith("-# Out of character")
        await say(cog, channel, "sorry, my cat is on the keyboard")
        assert len(model.prompts) == 1
        await say(cog, channel, "---")
        assert channel.sent[-1] == "-# Back in character, in a new scene."
    run(go())


# --- characters kept for the players ---------------------------------------------
def test_a_reserved_character_is_left_to_the_players(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        i = Interaction(channel)
        await rpc.Roleplay.reserve.callback(cog, i, character="wren")
        assert i.private is False and i.text.startswith("-# I will not play **Wren** in this scene.")
        await say(cog, channel, "Wren, is the lamp lit?")
        assert model.prompts == [], "her name alone draws no reply now"
        model.text = 'Rook: "Not since the tide turned."'
        await say(cog, channel, "Rook, have you seen Wren?")
        assert channel.sent[-1].startswith("**Rook**") and model.next_turn == "Rook"
        assert "Wren (a player's character" in model.system and "### Wren\n" not in model.system
        status = Interaction(channel)
        await rpc.Roleplay.status.callback(cog, status)
        assert "never played by me in this scene: Wren" in status.text
        again = Interaction(channel)
        await rpc.Roleplay.release.callback(cog, again, character="Wren")
        assert again.text == "-# I may play **Wren** again." and docs.channel(1).reserved == []
    run(go())


def test_a_reply_written_as_a_reserved_character_is_dropped(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await rpc.Roleplay.reserve.callback(cog, Interaction(channel), character="Wren")
        notices = len(channel.sent)
        # The stand-in model always answers as Wren, whatever it was told.
        await say(cog, channel, "Rook, have you seen her?")
        assert len(model.prompts) == 1 and len(channel.sent) == notices
    run(go())


def test_every_way_of_starting_a_scene_releases_them(docs, notes_on_file):
    async def go():
        cog, _ = make_roleplay(docs)
        channel = Channel(1)

        async def reserve():
            await rpc.Roleplay.reserve.callback(cog, Interaction(channel), character="Wren")
            assert docs.channel(1).reserved == ["Wren"]

        await reserve()
        await say(cog, channel, "-|- Morning at the harbour.")
        assert docs.channel(1).reserved == []
        await reserve()
        await say(cog, channel, "---")
        assert docs.channel(1).reserved == [], "pausing ends the scene"
        await reserve()
        await say(cog, channel, "---")
        assert docs.channel(1).reserved == ["Wren"], "a claim made during the pause is for the scene that follows"
        await rpc.Roleplay.start.callback(cog, Interaction(channel), opening="")
        assert docs.channel(1).reserved == []
    run(go())


def test_reserving_in_a_direct_message(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = DM(5)
        await say(cog, channel, "!reserve Somebody New")
        assert channel.sent[-1].startswith("-# I will not play **Somebody New** in this scene.")
        await say(cog, channel, "!reserve somebody new")
        assert "already kept" in channel.sent[-1]
        await say(cog, channel, "!status")
        assert "never played by me in this scene: Somebody New" in channel.sent[-1]
        await say(cog, channel, "!release")
        assert docs.channel(5).reserved == [] and model.prompts == []
    run(go())


# --- instructions given out of character ---------------------------------------------
def test_an_out_of_character_line_can_keep_a_character_for_the_players(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "((the bot should not play Wren))")
        assert docs.channel(1).reserved == ["Wren"] and channel.sent[-1].startswith("-# I will not play **Wren**")
        assert model.prompts == []
        await say(cog, channel, "(bot, you can play Wren again)")
        assert docs.channel(1).reserved == [] and channel.sent[-1] == "-# I may play **Wren** again."
        await say(cog, channel, "// I'm playing Rook tonight")
        assert docs.channel(1).reserved == ["Rook"]
        quiet = len(channel.sent)
        await say(cog, channel, "(I'm playing a board game later, brb)")
        await say(cog, channel, "((that was a great scene))")
        assert len(channel.sent) == quiet and docs.channel(1).reserved == ["Rook"]
    run(go())


def test_what_is_said_to_the_bot_during_a_pause_reaches_the_next_scene(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "Wren, is the lamp lit?")
        await say(cog, channel, "---")
        await say(cog, channel, "bot, keep Rook quiet and wary this time")
        await say(cog, channel, "anyone want pizza")
        await say(cog, channel, "the bot shouldn't play Wren")
        model.text = 'Rook: "Morning."'
        await say(cog, channel, "--- Rook, are you open this morning?")
        assert docs.channel(1).reserved == ["Wren"]
        assert "## Directions from the players" in model.system
        assert "- Dana: bot, keep Rook quiet and wary this time" in model.system and "pizza" not in model.system
        assert model.scene == ["Dana: Rook, are you open this morning?"], "directions are not part of the scene"
    run(go())


def test_a_line_about_the_bot_within_a_scene_is_passed_on(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "((bot: slow the pace down please))")
        await say(cog, channel, "((my cat is on the keyboard))")
        await say(cog, channel, "Wren, is the lamp lit?")
        assert "- Dana: bot: slow the pace down please" in model.system and "cat" not in model.system
    run(go())


# --- people are not characters ---------------------------------------------------------
def test_a_sheet_named_after_a_person_is_not_played(docs, notes_on_file, sheet):
    async def go():
        sheet("Dana", **{CANON_NOTES: "- Dana likes tea."})
        (docs.root / "state" / "players.json").write_text('["Dana", "dana_k"]', encoding="utf-8")
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        await say(cog, channel, "Dana, what do you think?", name="Sam")
        assert model.prompts == [], "a person's name is not a character being called"
        model.text = 'Dana: "I think so."'
        await say(cog, channel, "Wren, ask Dana what she thinks.", name="Sam")
        assert len(model.prompts) == 1 and not any(text.startswith("**Dana**") for text in channel.sent)
        assert "### Dana" not in model.system and "account it was posted from" in model.system
        i = Interaction(channel)
        await rpc.Roleplay.characters.callback(cog, i)
        assert "(2)" in i.text and "belongs to a person here: Dana" in i.text
        cog.cfg.rp.shared_names = ["Dana"]
        await say(cog, channel, "Dana, what do you think?", name="Sam")
        assert channel.sent[-1].startswith("**Dana**")
    run(go())


# --- play styles -------------------------------------------------------------------------
def test_the_play_style_decides_how_much_of_a_sheet_is_used(docs, sheet):
    async def go():
        from rp.collate import CANON_TEXT, OBSERVED
        sheet("Wren", **{CANON_TEXT: "A long description of Wren the lighthouse keeper.",
                         CANON_NOTES: "- Wren keeps the Gull Rock lighthouse.", OBSERVED: "- Wren was seen buying rope."})
        (docs.root / "worlds" / "saltmere.md").write_text("# Saltmere\n\n## Canon notes\n\n- Storms close the channels.\n", encoding="utf-8")
        cog, model = make_roleplay(docs)
        channel = DM(5)
        await say(cog, channel, "!world saltmere")
        seen = {}
        for style in ("strict", "loose", "freeform"):
            await say(cog, channel, f"!style {style}")
            assert channel.sent[-1] == f"-# Play style set to **{style}**."
            await say(cog, channel, "Wren, is the lamp lit?")
            seen[style] = model.system
        assert "A long description" in seen["strict"] and "buying rope" in seen["strict"] and "Treat the notes above as true" in seen["strict"]
        assert "keeps the Gull Rock" in seen["loose"] and "A long description" not in seen["loose"] and "buying rope" not in seen["loose"]
        assert "background, not a script" in seen["loose"] and "Storms close" in seen["loose"]
        assert "keeps the Gull Rock" not in seen["freeform"] and "Storms close" not in seen["freeform"]
        assert "Little is recorded about Wren" in seen["freeform"] and "### Wren" in seen["freeform"]
        assert all("not that character" in text for text in seen.values())
        await say(cog, channel, "!style default")
        await say(cog, channel, "!status")
        assert docs.channel(5).style == "" and "style: loose" in channel.sent[-1]
    run(go())


def test_a_second_speakers_turn_is_cut_off(docs, notes_on_file):
    async def go():
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        model.text = 'Wren: The lamp hums.\n\nPip: "Greetings.'
        await say(cog, channel, "Wren, is the lamp lit?")
        assert channel.sent == ["**Wren**\nThe lamp hums."]
    run(go())
