"""Slash commands in a direct message: who may run them, which work there, and what /help lists."""
import importlib
from pathlib import Path
from types import SimpleNamespace

import discord
import pytest
from discord.ext import commands

import access
import cogs.collation as collation_cog
import cogs.correct as correct_cog
import cogs.discuss as discuss_cog
import cogs.guide as guide_cog
import cogs.help as help_cog
import cogs.notes as notes_cog
import cogs.reveal as reveal_cog
import cogs.roleplay as rpc
import sharing
from conftest import ROOT, run
from rp import helptext
from rp.collate import CANON_NOTES
from standins import MEMBER, OWNER, STRANGER, Channel, DM, Interaction, make_bot, make_roleplay

HERE = 5  # a direct-message channel


def a_cog(cls, bot, docs, **extra):
    cog = cls.__new__(cls)
    cog.bot, cog.docs = bot, docs
    for name, value in extra.items():
        setattr(cog, name, value)
    return cog


def setting(docs, channel_id=HERE):
    return docs.channel(channel_id)


# --- who may run a command, and where ---------------------------------------------------
def gate(docs, **options):
    cog, _ = make_roleplay(docs, **options)
    cog.bot.cogs = {"rp": cog}
    return cog.bot


def asked(bot, channel, user=MEMBER, guild=None):
    i = Interaction(channel, user=user)
    if guild is not None:
        i.guild, i.guild_id = SimpleNamespace(id=guild), guild
    return run(access.refusal(bot, i))


def test_anyone_in_the_bots_own_server_may_run_commands_there(docs):
    assert asked(gate(docs), Channel(1), user=STRANGER) == ""


def test_a_command_from_any_other_server_is_refused(docs):
    assert asked(gate(docs), Channel(1), guild=99) == access.NOT_THIS_SERVER


def test_in_a_direct_message_only_those_the_bot_would_roleplay_with(docs):
    bot = gate(docs)
    assert asked(bot, DM(HERE), user=MEMBER) == ""
    assert asked(bot, DM(6), user=STRANGER) == access.NO_DIRECT_MESSAGES


def test_with_direct_messages_turned_off_only_the_owner_gets_through(docs):
    bot = gate(docs, dm=False)
    assert asked(bot, DM(HERE), user=MEMBER) == access.NO_DIRECT_MESSAGES
    assert asked(bot, DM(6), user=OWNER) == ""


def test_the_refusal_is_said_once_privately_and_the_command_does_not_run(docs):
    async def go():
        bot = gate(docs)
        tree = SimpleNamespace(client=bot)
        i = Interaction(DM(6), user=STRANGER)
        assert await access.Tree.interaction_check(tree, i) is False
        assert i.private and i.text == access.NO_DIRECT_MESSAGES
        ok = Interaction(DM(HERE))
        assert await access.Tree.interaction_check(tree, ok) is True and ok.text is None
    run(go())


# --- /rp in a direct message --------------------------------------------------------------
@pytest.fixture
def scene(docs, sheet):
    sheet("Wren", **{CANON_NOTES: "- Wren keeps the Gull Rock lighthouse."})
    sheet("Saltmere", folder="worlds", **{CANON_NOTES: "- Saltmere has one ferry."})
    cog, model = make_roleplay(docs)
    return cog, model, DM(HERE)


def test_the_person_sets_up_their_own_scene_without_being_a_moderator(docs, scene):
    async def go():
        cog, _, dm = scene
        await rpc.Roleplay.pin.callback(cog, Interaction(dm), character="Wren")
        await rpc.Roleplay.length.callback(cog, Interaction(dm), mode=SimpleNamespace(value="brief"))
        await rpc.Roleplay.style.callback(cog, Interaction(dm), mode=SimpleNamespace(value="strict"))
        now = setting(docs)
        assert (now.character, now.length, now.style) == ("Wren", "brief", "strict")
        await rpc.Roleplay.unpin.callback(cog, Interaction(dm))
        assert setting(docs).character == ""
        # The same commands in a channel still need a moderator.
        refused = Interaction(Channel(1))
        await rpc.Roleplay.pin.callback(cog, refused, character="Wren")
        assert "permission" in refused.text and setting(docs, 1).character == ""
    run(go())


def test_what_only_makes_sense_on_the_server_says_so(docs, scene):
    async def go():
        cog, _, dm = scene
        respond = Interaction(dm)
        await rpc.Roleplay.respond.callback(cog, respond, mode=SimpleNamespace(value="off"))
        assert respond.private and "answer every message" in respond.text and setting(docs).respond != "off"
        # Nobody lifts the limit on restricted notes for themselves.
        level = Interaction(dm)
        await rpc.Roleplay.content_level.callback(cog, level, mode=SimpleNamespace(value="open"))
        assert level.private and "owner's setting" in level.text and setting(docs).content == ""
    run(go())


def test_a_scene_can_be_started_and_its_opening_is_answered(docs, scene):
    async def go():
        cog, model, dm = scene
        i = Interaction(dm)
        await rpc.Roleplay.start.callback(cog, i, opening="Wren, the lamp has gone out.")
        assert i.text.startswith("-# New scene, started by Dana.") and "the lamp has gone out" in i.text
        await cog._waiting[dm.id]
        assert model.prompts and "the lamp has gone out" in model.scene[-1]
        assert dm.sent and dm.sent[-1].startswith("**Wren**")
    run(go())


def test_the_world_of_a_private_scene_is_set_there_and_only_there(docs, scene):
    async def go():
        cog, _, dm = scene
        i = Interaction(dm)
        await rpc.Roleplay.world.callback(cog, i, name="saltmere")
        assert "now set in **Saltmere**" in i.text and setting(docs).world == "Saltmere"
        listing = Interaction(dm)
        await rpc.Roleplay.world.callback(cog, listing, name="")
        assert "Worlds: Saltmere" in listing.text
        cleared = Interaction(dm)
        await rpc.Roleplay.world.callback(cog, cleared, name="none")
        assert setting(docs).world == ""
        server = Interaction(Channel(1), moderator=True)
        await rpc.Roleplay.world.callback(cog, server, name="Saltmere")
        assert server.private and "channel group" in server.text and setting(docs, 1).world == ""
    run(go())


def test_status_describes_the_private_scene(docs, scene):
    async def go():
        cog, _, dm = scene
        i = Interaction(dm)
        await rpc.Roleplay.status.callback(cog, i)
        assert i.private and "not set up for roleplay" not in i.text and "speaker chosen from the scene" in i.text
    run(go())


# --- commands that work on the shared notes ---------------------------------------------------
def test_commands_on_the_shared_notes_must_be_run_on_the_server(docs, sheet):
    async def go():
        sheet("Wren", **{CANON_NOTES: "- Wren keeps the Gull Rock lighthouse."})
        bot = make_bot(docs)
        dm = DM(HERE)

        def boom(*a, **k):
            raise AssertionError("nothing should run from a direct message")

        runs = [
            (discuss_cog.Discuss.discuss, a_cog(discuss_cog.Discuss, bot, docs, cfg=bot.settings.discuss), {"question": "Who is Wren?"}),
            (correct_cog.Correct.correct, a_cog(correct_cog.Correct, bot, docs), {"correction": "Wren is tall."}),
            (collation_cog.Collation.collate, a_cog(collation_cog.Collation, bot, docs, run=boom), {}),
            (guide_cog.Guide.guide, a_cog(guide_cog.Guide, bot, docs, post=boom), {}),
            (notes_cog.Notes.show, a_cog(notes_cog.Notes, bot, docs), {"name": "Wren"}),
            (notes_cog.Notes.add, a_cog(notes_cog.Notes, bot, docs), {"name": "Wren", "text": "Wren is tall."}),
            (notes_cog.Notes.rebuild, a_cog(notes_cog.Notes, bot, docs), {}),
            (notes_cog.Notes.species, a_cog(notes_cog.Notes, bot, docs), {}),
            (notes_cog.Notes.sample, a_cog(notes_cog.Notes, bot, docs), {}),
            (notes_cog.Notes.check_notes, a_cog(notes_cog.Notes, bot, docs), {}),
        ]
        for command, cog, arguments in runs:
            # Even the owner: where a command is run decides this, not who runs it.
            i = Interaction(dm, user=OWNER)
            await command.callback(cog, i, **arguments)
            assert i.private and i.text == access.SERVER_ONLY, command.name
        assert not bot.llm.prompts
        assert "tall" not in docs.character_sheet("Wren")
        assert await notes_cog.Notes._names(a_cog(notes_cog.Notes, bot, docs), Interaction(dm), "W") == []
    run(go())


def test_nothing_is_offered_for_showing_to_everyone_in_a_direct_message(docs):
    async def go():
        bot = make_bot(docs)
        i = Interaction(DM(HERE))
        await sharing.send_private(bot, i, "An answer.", "/version")
        assert i.private and i.view is None and sharing.last(bot, MEMBER) is None
        reveal = Interaction(DM(HERE))
        await reveal_cog.Reveal.reveal.callback(a_cog(reveal_cog.Reveal, bot, docs), reveal)
        assert reveal.private and "for the server" in reveal.text
        there = Interaction(Channel(1))
        await sharing.send_private(bot, there, "An answer.", "/version")
        assert there.view is not None and sharing.last(bot, MEMBER).text == "An answer."
    run(go())


# --- /help, from the one table -----------------------------------------------------------------
def commands_in_the_code():
    found = set()
    for path in sorted((ROOT / "src" / "cogs").glob("*.py")):
        module = importlib.import_module(f"cogs.{path.stem}")
        for cls in vars(module).values():
            listed = getattr(cls, "__cog_app_commands__", None)
            if not listed or getattr(cls, "__module__", "") != module.__name__:
                continue
            group = getattr(cls, "__cog_group_name__", None) if getattr(cls, "__cog_is_app_commands_group__", False) else None
            found |= {f"/{group} {command.name}" if group else f"/{command.name}" for command in listed}
    return found


def test_the_table_has_a_row_for_every_command_and_no_others():
    assert helptext.listed() == commands_in_the_code()


def helped(docs, channel, user=MEMBER):
    async def go():
        i = Interaction(channel, user=user)
        await help_cog.Help.show_help.callback(help_cog.Help(make_bot(docs)), i)
        return i
    return run(go())


def test_help_on_the_server_lists_everything_in_one_message(docs):
    i = helped(docs, Channel(1))
    assert i.private and len(i.text) < 2000 and "<http" in i.text and "Manage Messages" in i.text
    for command in ("/rp start", "/discuss", "/correct", "/notes show", "/collate", "/status", "/shutdown", "/reveal"):
        assert command in i.text
    assert "/rp world" not in i.text, "it does nothing on the server"


def test_help_in_a_direct_message_leaves_out_what_does_not_work_there(docs):
    text = helped(docs, DM(HERE)).text
    for command in ("/rp start", "/rp world", "`pin`", "/version"):
        assert command in text
    for gone in ("/discuss", "/correct", "/notes", "/collate", "/guide", "/reveal", "/rp respond", "content",
                 "Manage Messages", "/shutdown"):
        assert gone not in text, gone
    owner = helped(docs, DM(6), user=OWNER).text
    assert "/shutdown" in owner and "/discuss" not in owner


def test_every_row_that_works_in_a_direct_message_is_a_command_that_does():
    server_only = {"/discuss", "/correct", "/collate", "/guide", "/reveal", "/rp respond", "/rp content"}
    in_dms = {command for row in helptext.ROWS if row.dm for command in row.commands}
    assert not in_dms & server_only and not any(command.startswith("/notes") for command in in_dms)


# --- what is registered with Discord -------------------------------------------------------------
def test_commands_are_registered_for_the_server_and_direct_messages_and_reveal_for_the_server_alone():
    async def go():
        bot = commands.Bot(
            command_prefix=":", intents=discord.Intents.none(), tree_cls=access.Tree,
            allowed_contexts=discord.app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=False),
            allowed_installs=discord.app_commands.AppInstallationType(guild=True, user=False),
        )
        payload = {}
        for path in sorted((ROOT / "src" / "cogs").glob("*.py")):
            module = importlib.import_module(f"cogs.{path.stem}")
            for cls in vars(module).values():
                if not getattr(cls, "__cog_app_commands__", None) or getattr(cls, "__module__", "") != module.__name__:
                    continue
                cog = cls.__new__(cls)
                top = [cog.__cog_app_commands_group__] if cog.__cog_app_commands_group__ else cog.__cog_app_commands__
                for command in top:
                    payload[command.name] = command.to_dict(bot.tree)
        guild, bot_dm, group_chat = 0, 1, 2
        assert {"rp", "notes", "help", "discuss", "reveal", "version"} <= set(payload)
        for name, data in payload.items():
            assert data["integration_types"] == [0], name  # added to a server, never to a person's account
            assert group_chat not in data["contexts"], name
            assert (bot_dm in data["contexts"]) == (name != "reveal"), name
            assert guild in data["contexts"], name
    run(go())
