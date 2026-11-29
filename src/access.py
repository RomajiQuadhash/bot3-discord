"""Who may run a command, and where.

The bot's commands are registered once, for its server and for direct
messages with it. Three questions come up in more than one place:

- May this person use the bot here at all? In its server, yes. In a direct
  message, only where direct messages are turned on and the person is one the
  bot would roleplay with: a member of its server, or someone on the owner's
  list. In any other server, no.
- Is this person a moderator? That is a role in the server, so it has no
  meaning in a direct message, where only the owner counts as one.
- Is this a command that works on the notes the whole server shares? Those
  are run on the server, never from a direct message.
"""
from __future__ import annotations

import discord
from discord import Interaction

SERVER_ONLY = (
    "-# This works on the notes the whole server shares and can set off updates to them, "
    "so it must be done on the server, not in a direct message."
)
NOT_THIS_SERVER = "-# I only work in the server I belong to."
NO_DIRECT_MESSAGES = (
    "-# I am not set up to take commands from you in direct messages. That is decided by the owner of "
    "the server I belong to."
)


def in_dm(i: Interaction) -> bool:
    """Whether a command was run in a direct message, not in a server."""
    return getattr(i, "guild_id", None) is None and getattr(i, "guild", None) is None


def is_moderator(bot, i: Interaction) -> bool:
    """Manage Messages in the server, or the bot's owner. A direct message has no roles."""
    permissions = getattr(i.user, "guild_permissions", None)
    return bool(permissions and permissions.manage_messages) or i.user.id == bot.dev_id


async def server_only(i: Interaction) -> bool:
    """Say that this command belongs on the server, if it was run in a direct message. True when it was."""
    if not in_dm(i):
        return False
    await i.response.send_message(SERVER_ONLY, ephemeral=True)
    return True


async def refusal(bot, i: Interaction) -> str:
    """Why this person may not use the bot here, or '' when they may."""
    if not in_dm(i):
        guild_id = getattr(i, "guild_id", None) or getattr(i.guild, "id", None)
        return "" if guild_id == bot.guild_id else NOT_THIS_SERVER
    if i.user.id == bot.dev_id:
        return ""
    # The same test a direct message has to pass before the bot answers it.
    roleplay = next((cog for cog in bot.cogs.values() if hasattr(cog, "_dm_partner_ok")), None)
    if roleplay is None or not bot.settings.dm.enabled or not await roleplay._dm_partner_ok(i.user):
        return NO_DIRECT_MESSAGES
    return ""


class Tree(discord.app_commands.CommandTree):
    """The command tree, with the check above made before any command runs."""

    async def interaction_check(self, i: Interaction) -> bool:
        why = await refusal(self.client, i)
        if not why:
            return True
        # Only a command can be answered with a message; a name being typed cannot.
        if i.type == discord.InteractionType.application_command:
            try:
                await i.response.send_message(why, ephemeral=True)
            except discord.HTTPException:
                pass
        return False
