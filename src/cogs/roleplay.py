"""Roleplay in the configured channels as a character from the docs folder."""
from __future__ import annotations

import asyncio
import logging
import re

import discord
from discord import Interaction, app_commands
from discord.ext import commands

from rp.docs import ChannelSettings, DocsStore
from rp.length import ORDER, plan_length, trim_to_sentence
from rp.prompt import (
    SceneMessage,
    build_messages,
    build_system_prompt,
    clean_reply,
    stop_sequences,
)
from services.llm import GenParams
from settings import resolve_path

LENGTH_CHOICES = [app_commands.Choice(name=m, value=m) for m in ["auto", *ORDER]]
RESPOND_CHOICES = [
    app_commands.Choice(name="when addressed (mention, reply or name)", value="addressed"),
    app_commands.Choice(name="to every message", value="always"),
]
DISCORD_LIMIT = 2000


class Roleplay(commands.GroupCog, name="rp"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.settings
        self.docs = DocsStore(resolve_path(self.cfg.paths.docs_dir))
        self.logger = logging.getLogger(__name__)
        self._waiting: dict[int, asyncio.Task] = {}

    # --- deciding whether to reply ------------------------------------------
    def _in_scope(self, channel: discord.abc.Messageable) -> bool:
        ids = self.bot.rp_channel_ids
        return channel.id in ids or getattr(channel, "parent_id", None) in ids

    def _addressed(self, message: discord.Message, settings: ChannelSettings) -> bool:
        if settings.respond == "always":
            return True
        if self.bot.user in message.mentions:
            return True
        ref = message.reference.resolved if message.reference else None
        if isinstance(ref, discord.Message) and ref.author.id == self.bot.user.id:
            return True
        names = {settings.character, settings.character.split()[0]}
        return any(
            re.search(rf"\b{re.escape(n)}\b", message.content, re.IGNORECASE) for n in names if n
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or message.guild.id != self.bot.guild_id:
            return
        if message.author.id == self.bot.user.id:
            return
        # Character-proxy tools post through webhooks; other bots are ignored.
        if message.author.bot and message.webhook_id is None:
            return
        if not self._in_scope(message.channel):
            return
        settings = self.docs.channel(message.channel.id)
        if not settings.character or not self._addressed(message, settings):
            return

        # Debounce: proxy tools delete and repost messages, and players often
        # send a burst. Wait briefly, then answer the scene as it stands.
        # Only a reply that is still waiting is replaced; one already being
        # generated finishes, and the newer message gets its own reply after.
        waiting = self._waiting.pop(message.channel.id, None)
        if waiting and not waiting.done():
            waiting.cancel()
        self._waiting[message.channel.id] = asyncio.create_task(self._reply_soon(message.channel))

    async def _reply_soon(self, channel: discord.abc.Messageable) -> None:
        await asyncio.sleep(self.cfg.rp.debounce_seconds)
        self._waiting.pop(channel.id, None)
        try:
            await self._reply(channel)
        except Exception:
            self.logger.exception("Failed to generate a reply")

    # --- generating ---------------------------------------------------------
    async def _scene_history(self, channel: discord.abc.Messageable) -> list[SceneMessage]:
        history: list[SceneMessage] = []
        async for msg in channel.history(limit=self.cfg.rp.history_messages):
            if not msg.content:
                continue
            is_bot = msg.author.id == self.bot.user.id
            if msg.author.bot and not is_bot and msg.webhook_id is None:
                continue
            history.append(SceneMessage(msg.author.display_name, msg.clean_content, is_bot))
        history.reverse()
        return history

    def _others_present(self, character: str, history: list[SceneMessage]) -> dict[str, str]:
        scene_text = " ".join(f"{m.author} {m.text}" for m in history if not m.is_bot).lower()
        present: dict[str, str] = {}
        for name in self.docs.character_names():
            if name.lower() == character.lower() or name.lower() not in scene_text:
                continue
            present[name] = self.docs.character_sheet(name, self.cfg.rp.other_sheet_chars)
            if len(present) >= self.cfg.rp.max_other_characters:
                break
        return present

    async def _reply(self, channel: discord.abc.Messageable) -> None:
        settings = self.docs.channel(channel.id)
        character = settings.character
        async with self.bot.llm_lock, channel.typing():
            history = await self._scene_history(channel)
            partner_texts = [m.text for m in history if not m.is_bot]
            system = build_system_prompt(
                character,
                self.docs.character_sheet(character, self.cfg.rp.sheet_chars),
                self.docs.premise(),
                self.docs.world(self.cfg.rp.world_chars),
                self._others_present(character, history),
            )
            # Plan once to see the prompt, ask how much can be written in the
            # time left after reading it, then plan again within that budget.
            ctx_size = self.cfg.llama.ctx_size
            draft = build_messages(
                system, character, history, plan_length(settings.length, partner_texts), ctx_size
            )
            budget = self.bot.llm.pace.budget_tokens(draft, self.cfg.llm.max_seconds)
            if budget is not None:
                # When reading a fresh prompt eats the whole budget, a late
                # reply of usable size beats a late fragment.
                budget = max(budget, self.cfg.rp.min_reply_tokens)
            plan = plan_length(settings.length, partner_texts, budget)
            messages = build_messages(system, character, history, plan, ctx_size)
            sampling = self.cfg.sampling
            result = await self.bot.llm.chat(
                messages,
                GenParams(
                    max_tokens=plan.max_tokens,
                    temperature=sampling.temperature,
                    top_p=sampling.top_p,
                    min_p=sampling.min_p,
                    repeat_penalty=sampling.repeat_penalty,
                    stop=stop_sequences(history),
                ),
            )

        text = clean_reply(result.text, character)
        if result.truncated:
            text = trim_to_sentence(text)
        if not text:
            self.logger.warning("Model returned an empty reply")
            return

        for start in range(0, len(text), DISCORD_LIMIT):
            await channel.send(text[start : start + DISCORD_LIMIT])
        if result.seconds > self.cfg.llm.max_seconds:
            self.logger.warning(
                f"Reply took {result.seconds:.0f}s, over the {self.cfg.llm.max_seconds}s budget"
            )
        speed = f"{result.tokens_per_second:.1f} tok/s" if result.tokens_per_second else "n/a"
        self.docs.append_output(
            character,
            text,
            f"{result.model} | {plan.mode} | {result.seconds:.1f}s | {speed} | "
            f"{result.prompt_tokens}+{result.completion_tokens} tok",
        )

    # --- commands -----------------------------------------------------------
    def _may_configure(self, i: Interaction) -> bool:
        return i.user.guild_permissions.manage_messages or i.user.id == self.bot.dev_id

    async def _character_autocomplete(self, i: Interaction, current: str):
        names = [n for n in self.docs.character_names() if current.lower() in n.lower()]
        return [app_commands.Choice(name=n, value=n) for n in names[:25]]

    @app_commands.command(description="Have the bot play a character in this channel.")
    @app_commands.autocomplete(character=_character_autocomplete)
    async def play(self, i: Interaction, character: str) -> None:
        if not self._may_configure(i):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        if not self._in_scope(i.channel):
            await i.response.send_message("-# This channel is not set up for roleplay.", ephemeral=True)
            return
        settings = self.docs.channel(i.channel_id)
        settings.character = character.strip()
        self.docs.save_channel(i.channel_id, settings)
        known = "" if self.docs.character_sheet(character) else " No sheet on file, so I will improvise."
        await i.response.send_message(f"-# Now playing **{settings.character}** here.{known}")

    @app_commands.command(description="Stop roleplaying in this channel.")
    async def stop(self, i: Interaction) -> None:
        if not self._may_configure(i):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        settings = self.docs.channel(i.channel_id)
        settings.character = ""
        self.docs.save_channel(i.channel_id, settings)
        await i.response.send_message("-# Stopped roleplaying here.")

    @app_commands.command(description="Set how long replies are in this channel.")
    @app_commands.choices(mode=LENGTH_CHOICES)
    async def length(self, i: Interaction, mode: app_commands.Choice[str]) -> None:
        if not self._may_configure(i):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        settings = self.docs.channel(i.channel_id)
        settings.length = mode.value
        self.docs.save_channel(i.channel_id, settings)
        await i.response.send_message(f"-# Reply length set to **{mode.value}**.")

    @app_commands.command(description="Set when the bot replies in this channel.")
    @app_commands.choices(mode=RESPOND_CHOICES)
    async def respond(self, i: Interaction, mode: app_commands.Choice[str]) -> None:
        if not self._may_configure(i):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        settings = self.docs.channel(i.channel_id)
        settings.respond = mode.value
        self.docs.save_channel(i.channel_id, settings)
        await i.response.send_message(f"-# I will reply {mode.name}.")

    @app_commands.command(description="Show the roleplay setup for this channel.")
    async def status(self, i: Interaction) -> None:
        settings = self.docs.channel(i.channel_id)
        if not self._in_scope(i.channel):
            text = "This channel is not set up for roleplay."
        elif not settings.character:
            text = "No character set. Use `/rp play`."
        else:
            text = (
                f"Playing **{settings.character}** | length: {settings.length} | "
                f"replies: {settings.respond}"
            )
        await i.response.send_message(f"-# {text}", ephemeral=True)

    @app_commands.command(description="List the characters the bot has notes on.")
    async def characters(self, i: Interaction) -> None:
        names = self.docs.character_names()
        text = ", ".join(names) if names else "No character sheets yet."
        await i.response.send_message(f"-# {text[:1900]}", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Roleplay(bot))
