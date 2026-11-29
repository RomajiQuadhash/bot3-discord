"""The bot belongs to one server, and leaves any other it finds itself in."""
import logging
from types import SimpleNamespace

import bot as botmod
from conftest import run

HOME = 7


def a_bot(guild_ids, leave=True, sees_home=True):
    left = []

    def guild(guild_id):
        async def leave_it():
            left.append(guild_id)

        return SimpleNamespace(id=guild_id, leave=leave_it)

    guilds = [guild(g) for g in guild_ids]
    fake = SimpleNamespace(
        settings=SimpleNamespace(server=SimpleNamespace(leave_other_servers=leave)), guild_id=HOME, guilds=guilds,
        get_guild=lambda guild_id: next((g for g in guilds if g.id == guild_id and sees_home), None),
        logger=logging.getLogger("test"),
    )
    fake._leave_other_servers = lambda: botmod.Bot._leave_other_servers(fake)
    return fake, left


def test_it_leaves_every_server_but_its_own():
    fake, left = a_bot([HOME, 8, 9])
    assert run(fake._leave_other_servers()) == 2 and left == [8, 9]


def test_alone_in_its_own_server_it_does_nothing():
    fake, left = a_bot([HOME])
    assert run(fake._leave_other_servers()) == 0 and left == []


def test_it_leaves_nothing_while_it_cannot_see_its_own_server():
    # A mistyped GUILD_ID must not make it walk out of the server it was meant for.
    fake, left = a_bot([8, 9])
    assert run(fake._leave_other_servers()) == 0 and left == []


def test_the_owner_can_have_it_stay():
    fake, left = a_bot([HOME, 8], leave=False)
    assert run(fake._leave_other_servers()) == 0 and left == []


def test_being_added_to_another_server_while_running_makes_it_leave():
    fake, left = a_bot([HOME, 8])
    run(botmod.Bot.on_guild_join(fake, SimpleNamespace(id=8)))
    assert left == [8]


def test_the_default_is_to_leave(settings):
    assert settings.server.leave_other_servers is True
