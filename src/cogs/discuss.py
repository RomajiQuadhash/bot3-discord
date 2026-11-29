"""/discuss: ask the bot what it knows about the world, in plain words. Not roleplay."""
from __future__ import annotations

import logging

from discord import Interaction, app_commands
from discord.ext import commands

import access
import sharing
from rp import correct
from rp.discuss import build_messages, footer, gather
from rp.docs import DocsStore
from rp.length import trim_to_sentence
from services.llm import GenParams
from settings import resolve_path

MAX_QUESTION = 300


class Discuss(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.settings.discuss
        self.docs = DocsStore(resolve_path(bot.settings.paths.docs_dir))
        self.logger = logging.getLogger(__name__)

    def _allowed(self, i: Interaction) -> bool:
        if self.cfg.who == "everyone":
            return True
        return access.is_moderator(self.bot, i)

    @app_commands.command(
        name="discuss", description="Ask what the bot knows about the world or a character. Not roleplay."
    )
    @app_commands.describe(question="Your question, in plain words")
    async def discuss(self, i: Interaction, question: str) -> None:
        if await access.server_only(i):
            return
        if not self._allowed(i):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        question = " ".join(question.split())[:MAX_QUESTION]
        if not question:
            await i.response.send_message("-# Ask a question, in plain words.", ephemeral=True)
            return
        # The model takes a while: tell Discord an answer is coming.
        await i.response.defer(ephemeral=True, thinking=True)

        # An answer can be shown to the whole channel, so it draws on
        # restricted notes only where the channel allows them.
        open_here = self.bot.restricted_allowed(i.channel, self.docs.channel(i.channel_id).content)
        found = gather(self.docs, question, self.cfg.context_chars, self.bot.world_of(i.channel), open_here)
        # Notes nobody has marked can still be explicit, so where restricted
        # notes are left out the answer is also asked to stay general.
        general = not open_here and self.bot.settings.content.general_audience_elsewhere
        messages = build_messages(question, found, self.cfg.max_words, general)
        sampling = self.bot.settings.sampling
        # Like a roleplay reply, this goes ahead of background note-taking.
        with self.bot.reply_priority():
            async with self.bot.llm_lock:
                budget = self.bot.llm.pace.budget_tokens(messages, self.cfg.max_seconds)
                tokens = self.cfg.max_tokens if budget is None else min(self.cfg.max_tokens, max(budget, 120))
                try:
                    result = await self.bot.llm.chat(
                        messages,
                        GenParams(
                            max_tokens=tokens,
                            temperature=self.cfg.temperature,
                            top_p=sampling.top_p,
                            min_p=sampling.min_p,
                            repeat_penalty=sampling.repeat_penalty,
                        ),
                    )
                except Exception:
                    self.logger.exception("Failed to answer a question")
                    await i.followup.send("-# The model could not answer just now. Try again in a moment.", ephemeral=True)
                    return

        answer = trim_to_sentence(result.text.strip()) if result.truncated else result.text.strip()
        if not answer:
            await i.followup.send("-# The model gave no answer. Try wording the question differently.", ephemeral=True)
            return
        room = sharing.LIMIT - len(question) - len(footer(found)) - 30
        text = f"**Q:** {question}\n{answer[:room]}\n-# {footer(found)}"
        await sharing.send_private(self.bot, i, text, "/discuss", followup=True)
        # Kept so that /correct can go back to the very notes this answer used.
        correct.remember(self.bot, i.user.id, correct.Discussion(question, answer, found.notes, found.sources))

        speed = f"{result.tokens_per_second:.1f} tok/s" if result.tokens_per_second else "n/a"
        # Only the bot's own writing goes in the output file, never the question.
        self.docs.append_output(
            "Discussion",
            answer,
            f"{result.model} | /discuss | {len(found.sources)} sources | {result.seconds:.1f}s | "
            f"{speed} | {result.prompt_tokens}+{result.completion_tokens} tok",
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Discuss(bot))
