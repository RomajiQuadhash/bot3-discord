"""Read the configured channels since the last checkpoint and update the docs.

Runs once when the bot wakes, then again on a timer. Each source (a channel
or a thread) has its own checkpoint, saved after every batch, so an
interrupted run resumes where it stopped.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
from dataclasses import replace
from pathlib import Path

import discord
from decouple import config
from discord import Interaction, app_commands
from discord.ext import commands, tasks

from rp.collate import (
    CANON_NOTES,
    CANON_TEXT,
    OBSERVED,
    OWNER_NOTES,
    WORLDS,
    Collator,
    SourceMessage,
    chunk_messages,
    merge_rebuilt,
    parse_sheet,
    render_sheet,
)
import access
from rp import notes as notes_tools
from rp import status
from rp import ooc
from rp.content import RESTRICTED_TEXT
from rp.docs import DocsStore
from rp.progress import Progress, summary_line
from rp.rules import ChannelRules, Rule, normalise
from rp.stream import IN_STREAM, UNUSABLE, Summaries, summaries_owed, summarise
from services.llm import LlamaCppBackend
from settings import resolve_path



# What names mean: other names for a sheet, words of the setting, people, and who posts here.
# A job asked for from the command line, with tools/rebuild_notes.py: what was
# asked, and how it is going. The bot reads Discord; the tool only asks.
TOOL_REQUEST = "tool-request.json"
OFF = "Note taking is switched off for this run (collate.enabled = false), so nothing was read."
NAME_LISTS = ("aliases.json", "words.json", "people.json", "players.json")


class Collation(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.settings.collate
        self.docs = DocsStore(resolve_path(bot.settings.paths.docs_dir))
        self.collator = Collator(self.docs, self._notes_llm(), self.cfg)
        self.collator.shared_names = list(getattr(bot.settings.rp, "shared_names", []))
        self.rules = ChannelRules(self.docs.root)
        self.rules.ensure_file()
        self.logger = logging.getLogger(__name__)
        self._running = asyncio.Lock()
        self._unreadable = 0
        self._wake_run_done = False
        self._players: set[str] = set()
        self._progress: Progress | None = None
        self.last_totals: dict[str, int] = {}
        self.last_summary = "No collation run yet."
        self.last_run_at = 0.0
        # What is being worked on, for /status. Only meaningful while
        # self._running is held, which every job below does.
        self._job, self._job_detail, self._job_since = "", "", 0.0

    def _begin(self, job: str) -> None:
        self._job, self._job_detail, self._job_since = job, "", time.time()

    def activity(self) -> tuple[str, str, float] | None:
        """The job in hand as (what, how far, since when), or None when idle."""
        return (self._job, self._job_detail, self._job_since) if self._running.locked() else None

    def _sources(self) -> dict[str, list[int]]:
        """Channel IDs to read, by kind. Worked out on every run, so channels
        created since the last run are picked up."""
        bot = self.bot
        canon = sorted(bot.canon_channel_ids)
        learn_from_rp = self.cfg.include_rp_channels
        if bot.lore_everywhere or (learn_from_rp and bot.rp_everywhere):
            guild = bot.get_guild(bot.guild_id)
            everywhere = [*guild.text_channels, *guild.forums] if guild else []
            lore = [c.id for c in everywhere if bot.is_open_channel(c)]
        else:
            lore = sorted(bot.lore_channel_ids | (bot.rp_channel_ids if learn_from_rp else set()))
        # A channel listed as canon is never also read as roleplay.
        return {"canon": canon, "lore": [c for c in lore if c not in canon]}

    @property
    def off(self) -> bool:
        """Whether note taking is switched off for this run, with collate.enabled = false."""
        return not getattr(getattr(self, "cfg", None), "enabled", True)

    async def cog_load(self) -> None:
        if self.off:
            # No reading on a timer and no jobs from the command line. The
            # checkpoints stay where they are, so the next run with note
            # taking on picks up everything posted in between.
            self.logger.warning("Note taking is switched off (collate.enabled = false): nothing is read for the notes")
            return
        if self.cfg.interval_minutes > 0:
            self.periodic.change_interval(minutes=self.cfg.interval_minutes)
            self.periodic.start()
        self._tool_watch = asyncio.create_task(self._watch_tool_requests())

    async def cog_unload(self) -> None:
        self.periodic.cancel()
        watch = getattr(self, "_tool_watch", None)
        if watch is not None:
            watch.cancel()

    # --- jobs asked for from the command line ------------------------------------
    async def _watch_tool_requests(self) -> None:
        """Look every few seconds for a job asked for with tools/rebuild_notes.py, and do it."""
        await self.bot.wait_until_ready()
        while True:
            await asyncio.sleep(5)
            try:
                await self.run_tool_request()
            except asyncio.CancelledError:
                raise
            except Exception:
                self.logger.exception("A job asked for from the command line failed")

    async def run_tool_request(self) -> str:
        """Do the rebuild or sample a tool has asked for, if one is waiting. Returns its summary, or ''.

        The request may name a model server to take the notes for this one
        job: a larger model than the bot runs, on a machine or service the
        owner chose. It is used for the job and put away after; the setting
        in [notes_llm] is not touched. A job cut short by a restart is still
        marked as running, and is picked up again: a rebuild or a sample
        carries on from its last finished batch.
        """
        path = self.docs.root / "state" / TOOL_REQUEST
        if self.off or not path.exists() or self._running.locked():
            return ""
        request = json.loads(path.read_text(encoding="utf-8"))
        if request.get("state") not in ("waiting", "running"):
            return ""

        def mark(**changes) -> None:
            request.update(changes)
            path.write_text(json.dumps(request, indent=2), encoding="utf-8")

        job = request.get("job", "descriptions")
        mark(state="running", started=request.get("started") or time.strftime("%Y-%m-%d %H:%M"))
        usual, borrowed = getattr(self.bot, "notes_llm", None), None
        try:
            if request.get("url"):
                named = getattr(self.bot.settings, "notes_llm", None)
                borrowed = LlamaCppBackend(
                    request["url"], model=request.get("model") or "its own model",
                    timeout=getattr(named, "timeout_seconds", 600), api_key=config("NOTES_LLM_API_KEY", default=""),
                )
                self.bot.notes_llm, self._tool_same_machine = borrowed, bool(request.get("same_machine"))
                self.logger.info(f"For this job, notes are taken by {borrowed.model} on a server named on the command line")
            if job == "sample":
                wanted = {"where": request.get("where", ""), "limit": int(request.get("limit") or 0),
                          "label": self.sample_label(request.get("label", ""))}
                (self.docs.root / "state" / "sample.json").write_text(json.dumps(wanted), encoding="utf-8")
                summary = await self.sample()
            elif job == "everything":
                summary = await self.rebuild_everything()
            else:
                summary = await self.rebuild_canon()
            mark(state="done", finished=time.strftime("%Y-%m-%d %H:%M"), summary=summary)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            mark(state="failed", finished=time.strftime("%Y-%m-%d %H:%M"), summary=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            if borrowed is not None:
                self.bot.notes_llm, self._tool_same_machine = usual, None
                try:
                    await borrowed.aclose()
                except Exception:
                    pass
        what = {"sample": "sample", "everything": "full rebuild"}.get(job, "rebuild from the descriptions")
        await self._tell_owner(f"The {what} asked for from the command line has finished. {summary}")
        return summary

    # The first run of the loop happens as soon as the bot is ready: that is
    # the catch-up on wake.
    @tasks.loop(minutes=30)
    async def periodic(self) -> None:
        try:
            await self.run()
            if not self._wake_run_done and self.last_totals.get("messages"):
                await self._announce_caught_up()
            # After the read itself: any queued one-off job, then put right
            # anything a new or edited channel rule says was filed wrongly.
            await self._after_scan_tasks()
            await self._carry_on_sample()  # one that a restart interrupted
            await self.apply_rule_changes()
            await self.apply_restrictions()
            await self.fill_in_channels()
            await self.split_long_notes()
            await self.review_content()
            await self.summarise_sheets()
            self._hold_back_descriptions()
        except Exception:
            self.logger.exception("Collation run failed")
        finally:
            self._wake_run_done = True

    async def _announce_caught_up(self) -> None:
        """Say in the roleplay channel that the catch-up read has finished."""
        # Only a big read is worth a line in the channel. A start-up that finds
        # a handful of new messages says nothing.
        if not self.cfg.announce_catch_up or self.last_totals.get("messages", 0) < self.cfg.announce_min_messages:
            return
        channel = self.bot.notice_channel()
        if channel is None:
            self.logger.info("Catch-up finished; no channel to announce it in")
            return
        totals = self.last_totals
        await channel.send(
            f"-# Finished reading the server: {totals['messages']} new messages from "
            f"{totals['sources']} channels and threads. I now have notes on "
            f"{len(self.docs.character_names())} characters"
            + (f" across {len(worlds)} worlds." if (worlds := self.docs.world_names()) else "."),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @periodic.before_loop
    async def _wait_until_ready(self) -> None:
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_configured_server_joined(self) -> None:
        # Invited after start-up: do the catch-up read now rather than at the next tick.
        if self.off:
            return
        try:
            await self.run()
        except Exception:
            self.logger.exception("Collation run failed")

    # --- finding sources ----------------------------------------------------
    async def _expand(self, channel_id: int) -> list[discord.abc.Messageable]:
        """A configured ID plus every thread under it, archived ones included."""
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException as exc:
                self.logger.warning(f"Cannot open a configured channel: {exc}")
                return []
        if getattr(channel, "guild", None) is None or channel.guild.id != self.bot.guild_id:
            self.logger.warning("Skipping a configured channel outside the configured server")
            return []

        # A category stands for every text and forum channel inside it.
        if isinstance(channel, discord.CategoryChannel):
            members = [*channel.text_channels, *channel.forums]
        else:
            members = [channel]

        sources: list[discord.abc.Messageable] = []
        for member in members:
            if self.bot.is_excluded(member):
                continue
            access = member.permissions_for(member.guild.me)
            if not (access.view_channel and access.read_message_history):
                self._unreadable += 1
                continue
            if isinstance(member, (discord.TextChannel, discord.Thread)):
                sources.append(member)
            if isinstance(member, (discord.TextChannel, discord.ForumChannel)):
                sources.extend(member.threads)
                try:
                    async for thread in member.archived_threads(limit=None):
                        sources.append(thread)
                except discord.HTTPException as exc:
                    self.logger.warning(f"Cannot list archived threads: {exc}")
        return [s for s in sources if not self.bot.is_excluded(s)]

    @staticmethod
    def _names_of(source) -> tuple[str, str, str]:
        """A source's own name, its parent channel's (for a thread) and its channel group's."""
        parent = getattr(source, "parent", None)
        group = getattr(source, "category", None)
        return source.name, parent.name if parent else "", group.name if group else ""

    def _rule_for(self, rules: dict[str, Rule], source) -> Rule:
        names = self._names_of(source)
        rule = ChannelRules.lookup(rules, *names)
        # "restricted" is inherited from the channel or the channel group even
        # when the source has a rule of its own.
        if not rule.restricted and ChannelRules.restricted(rules, *names):
            rule = replace(rule, restricted=True)
        return rule

    async def _new_messages(
        self, source, kind: str, from_start: bool = False, since: int | None = None
    ) -> tuple[list[SourceMessage], int | None]:
        """Usable messages since the checkpoint, and the newest message ID seen at all.

        `from_start` ignores the checkpoint, to read a source over again. With
        `since`, that reading starts at the message with that ID and not at
        the very beginning.
        """
        last_seen = None if from_start else self.collator.checkpoint().get(str(source.id))
        after = discord.Object(id=last_seen) if last_seen else None
        if from_start and since:
            after = discord.Object(id=since - 1)
        # On the very first read of a roleplay channel, take only the recent tail.
        limit = self.cfg.first_run_lore_messages if (kind == "lore" and not after) else None
        messages: list[SourceMessage] = []
        newest: int | None = None
        world = self.bot.world_of(source)
        async for msg in source.history(limit=limit, after=after, oldest_first=after is not None):
            newest = max(newest or 0, msg.id)
            # The bot's own replies are never treated as a source of facts.
            if not msg.content or msg.author.id == self.bot.user.id:
                continue
            is_proxy = msg.webhook_id is not None
            if msg.author.bot and not is_proxy:
                continue
            if not is_proxy:
                # Remember who the people are, so a name like "pat | Rook" can
                # be read the right way round.
                self._players.update(
                    n
                    for n in (getattr(msg.author, attr, None) for attr in ("name", "display_name", "global_name"))
                    if n
                )
            messages.append(
                SourceMessage(
                    msg.id, source.name, msg.author.display_name, msg.clean_content, is_proxy, world, source.id
                )
            )
        messages.sort(key=lambda m: m.id)
        self._save_players()
        if kind == "lore":
            messages = self._in_character(source, messages, last_seen, newest)
        return messages, newest

    def _in_character(
        self, source, messages: list[SourceMessage], after: int | None, newest: int | None
    ) -> list[SourceMessage]:
        """A roleplay channel's messages without the out-of-character talk, which is not for the notes.

        Left out: messages that mark themselves as out of character, whatever
        was said while the channel was switched out of character with the
        toggle marker, and runs of messages that read as chat. Whether the
        channel was in or out of character at the end of this read is kept
        for the next one, which carries on from there.
        """
        rp = self.bot.settings.rp
        path = self.docs.root / "state" / "ooc-modes.json"
        modes = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        known = modes.get(str(source.id), {})
        # Only trust the remembered mode if this read starts where that one ended.
        mode = known.get("mode", "rp") if after and known.get("upto") == after else "rp"
        names = [*self.docs.character_names(), *self.docs.other_names()]
        kept: list[tuple[SourceMessage, bool]] = []
        for message in messages:
            switched = ooc.after(message.text, rp.rp_toggle)
            if switched is not None:
                mode = "rp" if mode == "ooc" else "ooc"
                if mode == "rp" and switched:
                    kept.append((replace(message, text=switched), False))
                continue
            if mode == "ooc" or ooc.explicit(message.text):
                continue
            opening = ooc.after(message.text, rp.scene_break)
            if opening is not None:
                if not opening:
                    continue
                message = replace(message, text=opening)
            # Posts made through a character proxy are in character by nature.
            kept.append((message, not message.is_proxy and ooc.chat_like(message.text, names)))
        if newest and (mode != "rp" or str(source.id) in modes):
            modes[str(source.id)] = {"mode": mode, "upto": newest}
            path.write_text(json.dumps(modes), encoding="utf-8")
        chatter = ooc.in_chat_run([reads_as_chat for _, reads_as_chat in kept], self.cfg.ooc_run)
        return [message for (message, _), dropped in zip(kept, chatter) if not dropped]

    def _save_players(self) -> None:
        path = self.docs.root / "state" / "players.json"
        known = set(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else set()
        if not self._players <= known:
            path.write_text(json.dumps(sorted(known | self._players), ensure_ascii=False), encoding="utf-8")

    def _notes_llm(self):
        """The model that takes the notes: a server of its own where one is named, else the reply model."""
        return getattr(self.bot, "notes_llm", None) or self.bot.llm

    def _notes_elsewhere(self) -> bool:
        """Whether notes are taken on another machine, so that replies here have nothing to wait for."""
        named = getattr(self.bot.settings, "notes_llm", None)
        # A server named for one job from the command line says for itself where it is.
        for_this_job = getattr(self, "_tool_same_machine", None)
        same_machine = getattr(named, "same_machine", False) if for_this_job is None else for_this_job
        return self._notes_llm() is not self.bot.llm and not same_machine

    async def _politely(self, make_work):
        """Run one piece of model work, giving way whenever a roleplay reply wants the model.

        `make_work` returns a fresh coroutine each time it is called. A batch can
        take minutes on slow hardware. If a reply comes due meanwhile, the work
        is abandoned (nothing has been saved for it yet) and started again after.
        """
        if self.off:
            # Every job that reads for the notes comes through here, so
            # nothing reaches the model by a way the checks above missed.
            raise RuntimeError(OFF)
        if self._notes_elsewhere():
            # Another machine does this work. The model here stays free for
            # replies throughout, and Folding@home is left running.
            return await make_work()
        while True:
            await self.bot.replies_idle.wait()
            async with self.bot.llm_lock:
                work = asyncio.create_task(make_work())
                interrupt = asyncio.create_task(self.bot.reply_wanted.wait())
                await asyncio.wait({work, interrupt}, return_when=asyncio.FIRST_COMPLETED)
                interrupt.cancel()
                if work.done():
                    return work.result()
                # Dropping the request makes llama-server stop generating.
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
            if self._progress:
                self._progress.paused()
            self.logger.info("Paused note-taking to let a reply through")

    # --- the run ------------------------------------------------------------
    async def run(self) -> str:
        if self.off:
            return OFF
        if self._running.locked():
            return "A collation run is already in progress."
        async with self._running:
            self._begin("Checking for new messages")
            self._split_joint_sheets()
            totals = {"messages": 0, "characters": 0, "world": 0, "sources": 0}
            self._unreadable = 0
            # The progress files describe the big read at start-up; a routine
            # check that finds nothing new leaves them alone.
            progress = Progress(self.docs.root)
            show = not self._wake_run_done
            progress.begin_survey() if show else progress.begin_survey_quietly()

            # First pass: fetch what is waiting everywhere, so the total is
            # known before the slow part starts. This uses no model time.
            waiting = []
            rules = self.rules.load()
            for kind, channel_ids in self._sources().items():
                for channel_id in channel_ids:
                    for source in await self._expand(channel_id):
                        rule = self._rule_for(rules, source)
                        if rule.skip:
                            continue
                        try:
                            messages, newest = await self._new_messages(source, kind)
                        except discord.HTTPException as exc:
                            self.logger.warning(f"Cannot read a source: {exc}")
                            continue
                        progress.surveyed(kind, len(messages), sum(len(m.text) for m in messages), show)
                        if not messages:
                            # Nothing usable, but remember how far we have looked.
                            if newest:
                                self.collator.save_checkpoint(source.id, newest)
                            continue
                        waiting.append((kind, source, messages, newest, rule))
            pending = sum(len(entry[2]) for entry in waiting)
            self.logger.info(f"Survey: {pending} new messages in {len(waiting)} channels or threads")
            show = show or pending > 0
            if show:
                progress.begin_reading()
            if pending:
                self._begin("Reading new messages")
                self._job_detail = summary_line(progress.data)

            # Second pass: the model turns each batch into notes.
            self._progress = progress
            for kind, source, messages, newest, rule in waiting:
                totals["sources"] += 1
                for chunk in chunk_messages(messages, self.cfg.chunk_chars):
                    added = await self._politely(
                        lambda chunk=chunk, kind=kind, rule=rule: self.collator.ingest(chunk, kind, rule)
                    )
                    self.collator.save_checkpoint(source.id, chunk[-1].id)
                    totals["messages"] += len(chunk)
                    totals["characters"] += added["characters"]
                    totals["world"] += added["world"]
                    progress.batch_done(
                        kind,
                        len(chunk),
                        sum(len(m.text) for m in chunk),
                        added,
                        len(self.docs.character_names()),
                        len(self.docs.world_names()),
                    )
                    self._job_detail = summary_line(progress.data)
                    self.logger.info(
                        f"Collated {totals['messages']} of {pending} messages "
                        f"(+{added['characters']} character notes, +{added['world']} world notes). "
                        + summary_line(progress.data)
                    )
                progress.source_done(kind)
                self.collator.save_checkpoint(source.id, newest)
            if show:
                progress.finish()
            self.last_summary = (
                f"Read {totals['messages']} new messages from {totals['sources']} channels or threads; "
                f"added {totals['characters']} character notes and {totals['world']} world notes."
            )
            if self._unreadable:
                self.last_summary += (
                    f" Skipped {self._unreadable} channels the bot cannot view or read history in."
                )
            self.logger.info(self.last_summary)
            self.last_totals = totals
            self.last_run_at = time.time()
            if totals["messages"]:
                self.bot.dispatch("docs_updated", totals)
            return self.last_summary

    # --- after a rule is added or edited -------------------------------------
    async def apply_rule_changes(self) -> str:
        """Re-read the channels whose rule is new or changed, and undo what was misfiled.

        Runs after a read, never instead of one. Only the channels with a
        changed rule are read again; everything else is left as it is.
        """
        if self.off:
            return ""
        rules = self.rules.load()
        applied_path = self.docs.root / "state" / "rules-applied.json"
        applied = json.loads(applied_path.read_text(encoding="utf-8")) if applied_path.exists() else {}
        # A rule never seen before counts as changed only if it says more than
        # "restricted", which is applied separately and needs no re-read.
        changed = {n: r for n, r in rules.items() if applied.get(n, Rule().fingerprint()) != r.fingerprint()}
        if not changed:
            return "No channel rules have changed."
        async with self._running:
            self.logger.info(f"Applying {len(changed)} new or changed channel rule(s)")
            self._begin(f"Applying {len(changed)} new or changed channel rule(s)")
            self._backup_sheets()
            self.collator._report(f"\n## Rules applied {time.strftime('%Y-%m-%d %H:%M')}\n")
            reread = removed = moved = 0
            used: set[str] = set()
            for kind, channel_ids in self._sources().items():
                for channel_id in channel_ids:
                    for source in await self._expand(channel_id):
                        hit = ChannelRules.matched(changed, *self._names_of(source))
                        if not hit:
                            continue
                        used.add(hit)
                        rule = self._rule_for(changed, source)
                        if ChannelRules.restricted(rules, *self._names_of(source)):
                            rule = replace(rule, restricted=True)
                        if rule.skip:
                            continue
                        try:
                            messages, newest = await self._new_messages(source, kind, from_start=True)
                        except discord.HTTPException as exc:
                            self.logger.warning(f"Cannot re-read a source: {exc}")
                            continue
                        self._advance_checkpoint(source.id, newest)
                        lore_facts: list[str] = []
                        for chunk in chunk_messages(messages, self.cfg.chunk_chars):
                            await self._politely(
                                lambda chunk=chunk, kind=kind, rule=rule: self.collator.ingest(
                                    chunk, kind, rule, reread=True
                                )
                            )
                            lore_facts += self.collator.last_world_facts
                            reread += len(chunk)
                            self._job_detail = f"{reread} messages re-read so far."
                        if rule.only == "world" and lore_facts:
                            # Setting lore that had been filed as notes about a character.
                            removed += self.collator.drop_notes_matching(lore_facts, "setting lore, not about them")

            # Versions that shared a sheet: separate what can be told apart.
            for rule in changed.values():
                prefix = rule.character_prefix
                if not prefix:
                    continue
                for plain, versioned in self.collator.version_pairs(prefix):
                    removed += self.collator.unpool_version(plain, versioned, prefix)
                    if self.cfg.tidy_with_model:
                        moved += await self._politely(
                            lambda p=plain, v=versioned, x=prefix, n=rule.note: (
                                self.collator.sort_version_with_model(p, v, x, n)
                            )
                        )

            # A rule that matched nothing is not marked as applied: most likely
            # its name is slightly off, and it should take effect once corrected
            # or once a channel by that name appears.
            unmatched = sorted(set(changed) - used)
            for name in unmatched:
                self.logger.warning(
                    f"Channel rule '{name}' matched no channel, thread or channel group the bot reads"
                )
            applied = {n: r.fingerprint() for n, r in rules.items() if n not in unmatched}
            applied_path.write_text(json.dumps(applied, indent=2), encoding="utf-8")
            summary = (
                f"Applied {len(used)} channel rule(s): re-read {reread} messages, removed "
                f"{removed} misfiled notes and moved {moved}. Details are in tidy-report.md."
            )
            if unmatched:
                summary += f" {len(unmatched)} rule(s) matched no channel: {', '.join(unmatched)}."
            self.logger.info(summary)
            return summary

    # --- rebuilding the canon layer -------------------------------------------
    def _first_read(self) -> dict[int | str, int]:
        """For each roleplay source, the earliest message notes were ever taken from.

        Kept by the source's ID. A note taken before IDs were recorded has
        only the source's name, which channels in different groups can
        share, so those are kept by name and used only where no ID is.
        """
        log = self.docs.root / "state" / "provenance.jsonl"
        first: dict[int | str, int] = {}
        if log.exists():
            for line in log.read_text(encoding="utf-8").splitlines():
                entry = json.loads(line) if line.strip() else {}
                if entry.get("kind") == "lore" and entry.get("first"):
                    key = entry.get("channel") or entry.get("source", "")
                    first[key] = min(first.get(key, entry["first"]), entry["first"])
        return first

    @staticmethod
    def _since(first_read: dict, source) -> int | None:
        """Where to start reading a roleplay source again: the earliest message notes were taken from there."""
        known = [first_read[key] for key in (source.id, source.name) if key in first_read]
        return min(known) if known else None

    async def rebuild_everything(self) -> str:
        """Read the descriptions and the roleplay again, and replace the bot's own notes with what that gives.

        The same as rebuild_canon, with the notes seen in roleplay rebuilt as
        well. Each roleplay channel is read again from the earliest message
        notes were ever taken from, under today's rules for what counts as
        roleplay: channels since excluded are not read, and out-of-character
        talk and scene markers are handled as they are now. The owner's own
        notes, and notes a person removed, are kept as they are.
        """
        return await self.rebuild_canon(everything=True)

    async def rebuild_canon(self, everything: bool = False) -> str:
        """Throw away everything taken from the description channels and read them again.

        Canon text and canon notes come only from those channels, so they can
        be rebuilt exactly. Notes observed in roleplay are kept. A sheet left
        with nothing in it afterwards was never a real character (for example
        one made for the person who posted) and is set aside.

        The new canon is built in a side folder and put into the live sheets
        at the end, so replies given meanwhile keep using complete notes, and
        anything else in a sheet (roleplay notes, the owner's notes, edits
        made by hand in the meantime) is left as it is.
        """
        async with self._running:
            self._begin(
                "Rebuilding all of its notes from the descriptions and the roleplay" if everything
                else "Rebuilding its notes from the description channels"
            )
            self._backup_sheets()
            self.collator._report(
                f"\n## {'Everything' if everything else 'Canon'} rebuilt {time.strftime('%Y-%m-%d %H:%M')}\n"
            )
            root = self.docs.root
            staging = root / "state" / "rebuild"
            # A rebuild takes an hour or more. If the bot stopped part-way, the
            # side folder and its record of finished sources are still there,
            # and the work carries on from them instead of starting over.
            record_path = staging / "done.json"
            record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.exists() else None
            if record is not None and bool(record.get("everything")) != everything:
                record = None  # a rebuild of the other kind was left half done: start this one clean
            if record is not None:
                self.logger.info(
                    f"Resuming a rebuild: {len(record['sources'])} channels or threads already done"
                )
                if everything:
                    await self._notice(
                        "Carrying on with the full rebuild of my notes after a restart: "
                        f"{record['read']} messages re-read so far."
                    )
            else:
                if everything:
                    await self._notice(
                        "Starting a full rebuild of my notes. I am reading every description channel and every "
                        "roleplay channel again, to check what I have on file against the server. This takes "
                        "many hours. I still answer in the meantime, a little slower, from the notes as they "
                        "were; the checked notes replace them all at once when I finish, and I will say so here."
                    )
                if staging.exists():
                    shutil.rmtree(staging)
                for folder in ("characters", "species", "worlds"):
                    shutil.copytree(root / folder, staging / folder)
                if (root / "world.md").exists():
                    shutil.copy2(root / "world.md", staging / "world.md")
                cleared = [*(staging / "characters").glob("*.md"), *(staging / "species").glob("*.md"), *(staging / "worlds").glob("*.md"), staging / "world.md"]
                for path in cleared:
                    if not path.exists():
                        continue
                    title, sections = parse_sheet(path.read_text(encoding="utf-8"))
                    sections.pop(CANON_TEXT, None)
                    sections.pop(RESTRICTED_TEXT, None)
                    sections.pop(CANON_NOTES, None)
                    if everything:
                        sections.pop(OBSERVED, None)
                    path.write_text(render_sheet(title, sections), encoding="utf-8")
                record = {"sources": [], "partial": {}, "read": 0, "notes": 0, "everything": everything}
                self._save_record(record_path, record)
            staged = Collator(DocsStore(staging), self._notes_llm(), self.cfg)
            staged.log_root = root  # the report and the source log stay in the real folder
            self._lend_name_lists(staging)
            staged.shared_names = list(getattr(self.collator, "shared_names", []))

            rules = self.rules.load()
            read, notes = record["read"], record["notes"]
            # How far into a half-finished channel the last run got: the ID of
            # the last message whose batch was completed.
            partial = record.setdefault("partial", {})
            first_read = self._first_read() if everything else {}
            wanted = [
                (kind, channel_id) for kind in (("canon", "lore") if everything else ("canon",))
                for channel_id in self._sources()[kind]
            ]
            # Count first, so that progress can be given as a share of the whole
            # and a time left worked out. This only fetches; no model is used.
            if "total" not in record:
                self._job_detail = "Counting the messages there are to read."
                total = 0
                for kind, channel_id in wanted:
                    for source in await self._expand(channel_id):
                        if self._rule_for(rules, source).skip:
                            continue
                        try:
                            messages, _ = await self._new_messages(
                                source, kind, from_start=True, since=self._since(first_read, source) if kind == "lore" else None
                            )
                        except discord.HTTPException:
                            continue
                        total += len(messages)
                record["total"] = total
                self._save_record(record_path, record)
                self.logger.info(f"Rebuild: {total} messages to read in all")
            began, read_at_start = time.time(), read

            async def progressed() -> None:
                """Say how far along this is, and tell the owner each time another step of it is done."""
                total = max(record["total"], read)
                share = int(100 * read / total) if total else 100
                done_now = read - read_at_start
                left = (total - read) * (time.time() - began) / done_now if done_now else None
                about = f" About {status.duration(left)} left." if left is not None and read < total else ""
                self._job_detail = f"{read} of {total} messages re-read ({share}%), {notes} notes so far.{about}"
                # How often is a setting: every 10% suits a rebuild of many hours,
                # and is a flood of messages when a faster machine does it in minutes.
                step = int(getattr(self.cfg, "owner_progress_percent", 10))
                reached = share - share % step if step > 0 else 0
                if 0 < reached < 100 and reached > record.get("told_percent", 0):
                    record["told_percent"] = reached
                    self._save_record(record_path, record)
                    what = "full rebuild of my notes" if everything else "rebuild of my notes from the descriptions"
                    await self._tell_owner(
                        f"The {what} is {reached}% done: {read} of {total} messages re-read, {notes} notes so far.{about}"
                    )

            for kind, channel_id in wanted:
                for source in await self._expand(channel_id):
                    rule = self._rule_for(rules, source)
                    if rule.skip or source.id in record["sources"]:
                        continue
                    try:
                        # Roleplay is read again from where notes were first taken; a
                        # channel never read before gets the usual recent stretch.
                        messages, newest = await self._new_messages(
                            source, kind, from_start=True, since=self._since(first_read, source) if kind == "lore" else None
                        )
                    except discord.HTTPException as exc:
                        self.logger.warning(f"Cannot re-read a source: {exc}")
                        continue
                    already = partial.get(str(source.id), 0)
                    messages = [m for m in messages if m.id > already]
                    for chunk in chunk_messages(messages, self.cfg.chunk_chars):
                        added = await self._politely(
                            lambda chunk=chunk, rule=rule, kind=kind: staged.ingest(chunk, kind, rule)
                        )
                        read += len(chunk)
                        notes += added["characters"] + added["world"]
                        # Saved after every batch, so a stop loses one batch at most.
                        partial[str(source.id)] = chunk[-1].id
                        record["read"], record["notes"] = read, notes
                        self._save_record(record_path, record)
                        self.logger.info(f"Rebuild: {read} of {record['total']} messages re-read, {notes} notes so far")
                        await progressed()
                    # Everything up to here has now been read, so a later routine
                    # read must not take the same messages again.
                    self._advance_checkpoint(source.id, newest)
                    record["sources"].append(source.id)
                    partial.pop(str(source.id), None)
                    record["read"], record["notes"] = read, notes
                    self._save_record(record_path, record)

            # Put the rebuilt canon into the live sheets. Only the two canon
            # sections are replaced: anything else in a live sheet (roleplay
            # notes, the owner's notes, hand edits made meanwhile) is kept.
            stamp = time.strftime("%Y-%m-%d-%H%M")
            staged_files = {
                path.relative_to(staging): path
                for path in [*(staging / "characters").glob("*.md"), *(staging / "species").glob("*.md"), *(staging / "worlds").glob("*.md"), staging / "world.md"]
                if path.exists()
            }
            live_files = {
                path.relative_to(root): path
                for path in [*(root / "characters").glob("*.md"), *(root / "species").glob("*.md"), *(root / "worlds").glob("*.md"), root / "world.md"]
                if path.exists()
            }
            for relative in sorted(set(staged_files) | set(live_files)):
                rebuilt_title, rebuilt = (
                    parse_sheet(staged_files[relative].read_text(encoding="utf-8")) if relative in staged_files else ("", {})
                )
                live_title, live = (
                    parse_sheet(live_files[relative].read_text(encoding="utf-8")) if relative in live_files else ("", {})
                )
                if relative in live_files:
                    sections = merge_rebuilt(live, rebuilt, observed=everything)
                else:
                    # A sheet the rebuild created: take it whole.
                    sections = dict(rebuilt)
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(render_sheet(live_title or rebuilt_title, sections), encoding="utf-8")
            shutil.rmtree(staging, ignore_errors=True)

            # Whatever is now empty had nothing but misfiled material.
            aside = root / "_superseded" / f"{stamp}-emptied"
            emptied = 0
            for path in (root / "characters").glob("*.md"):
                title, sections = parse_sheet(path.read_text(encoding="utf-8"))
                if not any(sections.get(s) for s in (OWNER_NOTES, CANON_TEXT, RESTRICTED_TEXT, CANON_NOTES, OBSERVED)):
                    aside.mkdir(parents=True, exist_ok=True)
                    path.rename(aside / path.name)
                    self.collator._report(f"- Set aside the empty sheet **{title}**")
                    emptied += 1
            if everything:
                # Every source has just been read under the rules as they stand.
                applied_path = root / "state" / "rules-applied.json"
                applied_path.write_text(json.dumps({n: r.fingerprint() for n, r in rules.items()}), encoding="utf-8")
            summary = (
                (f"Rebuilt all of my notes: re-read {read} messages from the description and roleplay channels, "
                 if everything else
                 f"Rebuilt the canon layer: re-read {read} messages from the description channels, ")
                + f"took {notes} notes, and set aside {emptied} sheets that were left empty."
            )
            self.logger.info(summary)
            return summary

    def _lend_name_lists(self, folder: Path) -> None:
        """Give a side folder the live lists of what names mean.

        Notes taken in a side folder are filed by that folder's own lists.
        Without these it would not know which names a moderator said are a
        person, a word of the setting, or another name for a species.
        """
        (folder / "state").mkdir(parents=True, exist_ok=True)
        for name in NAME_LISTS:
            source = self.docs.root / "state" / name
            if source.exists():
                shutil.copy2(source, folder / "state" / name)

    # --- a sample, for comparing note-takers -----------------------------------
    @staticmethod
    def sample_label(text: str) -> str:
        """A folder name for a sample: what was asked for, made safe, or the date and time."""
        kept = "".join(c if c.isalnum() or c in "-_" else "-" for c in text.strip().lower()).strip("-")[:40]
        return kept or time.strftime("sample-%Y-%m-%d-%H%M")

    def start_sample(self, where: str, limit: int, label: str) -> str:
        """Begin a sample in the background. Returns its label, or '' if it cannot start now."""
        label = self.sample_label(label)
        record = self.docs.root / "samples" / label / "done.json"
        if self._running.locked() or (record.exists() and json.loads(record.read_text(encoding="utf-8")).get("finished")):
            return ""
        request = {"where": where, "limit": limit, "label": label}
        (self.docs.root / "state" / "sample.json").write_text(json.dumps(request), encoding="utf-8")
        self._sample_task = asyncio.create_task(self._carry_on_sample())
        return label

    async def _carry_on_sample(self) -> None:
        """Run the sample that was asked for, if there is one, and tell the owner how it went."""
        if not (self.docs.root / "state" / "sample.json").exists():
            return
        try:
            await self._tell_owner(await self.sample())
        except Exception:
            self.logger.exception("The sample read failed")

    async def sample(self) -> str:
        """Take notes from part of the server into a side folder, and leave the bot's own notes alone.

        For comparing note-taking models: the same messages can be read by
        each in turn, into a folder apiece under samples/, and the sheets set
        side by side. The folder starts with no notes at all, only the names
        of the species and the lists of what names mean, so every note in it
        was taken by the model in use. Nothing is put into the live notes and
        no checkpoint moves. A restart carries on from the last finished batch.
        """
        request_path = self.docs.root / "state" / "sample.json"
        request = json.loads(request_path.read_text(encoding="utf-8"))
        label, limit = request["label"], int(request.get("limit") or 0)
        places = {normalise(part) for part in request.get("where", "").split(",") if part.strip()}
        async with self._running:
            self._begin("Taking a sample of notes into a side folder")
            folder = self.docs.root / "samples" / label
            record_path = folder / "done.json"
            fresh = not record_path.exists()
            side_docs = DocsStore(folder)
            if fresh:
                # Known by name alone here, so that a species is not made a character of.
                for name in self.docs.species():
                    side_docs.set_species(name, True)
                record = {"sources": [], "partial": {}, "read": 0, "notes": 0, "seconds": 0.0}
                self._save_record(record_path, record)
            else:
                record = json.loads(record_path.read_text(encoding="utf-8"))
            self._lend_name_lists(folder)
            side = Collator(side_docs, self._notes_llm(), self.cfg)
            side.shared_names = list(getattr(self.collator, "shared_names", []))

            # Decide what is in the sample before any of it is read with the model.
            self._job_detail = "Counting the messages in the sample."
            rules = self.rules.load()
            first_read = self._first_read()
            plan, total = [], 0
            for kind in ("canon", "lore"):
                for channel_id in self._sources()[kind]:
                    for source in await self._expand(channel_id):
                        rule = self._rule_for(rules, source)
                        if rule.skip or (places and not places & {normalise(n) for n in self._names_of(source) if n}):
                            continue
                        try:
                            messages, _ = await self._new_messages(
                                source, kind, from_start=True, since=self._since(first_read, source) if kind == "lore" else None
                            )
                        except discord.HTTPException as exc:
                            self.logger.warning(f"Cannot read a source for the sample: {exc}")
                            continue
                        if limit:
                            messages = messages[: max(0, limit - total)]
                        if messages:
                            plan.append((kind, source, rule, messages))
                            total += len(messages)
            self.logger.info(f"Sample {label}: {total} messages from {len(plan)} channels or threads")

            read, notes = record["read"], record["notes"]
            began, read_at_start = time.time(), read
            for kind, source, rule, messages in plan:
                if source.id in record["sources"]:
                    continue
                already = record["partial"].get(str(source.id), 0)
                for chunk in chunk_messages([m for m in messages if m.id > already], self.cfg.chunk_chars):
                    started = time.time()
                    added = await self._politely(
                        lambda chunk=chunk, rule=rule, kind=kind: side.ingest(chunk, kind, rule)
                    )
                    read += len(chunk)
                    notes += added["characters"] + added["world"]
                    record["seconds"] += time.time() - started
                    record["partial"][str(source.id)] = chunk[-1].id
                    record["read"], record["notes"] = read, notes
                    self._save_record(record_path, record)
                    done_now = read - read_at_start
                    left = (total - read) * (time.time() - began) / done_now if done_now and read < total else None
                    about = f" About {status.duration(left)} left." if left is not None else ""
                    share = int(100 * read / total) if total else 100
                    self._job_detail = f"{read} of {total} messages read ({share}%), {notes} notes so far.{about}"
                    self.logger.info(f"Sample {label}: {read} of {total} messages read, {notes} notes so far")
                record["sources"].append(source.id)
                record["partial"].pop(str(source.id), None)
                self._save_record(record_path, record)

            model = getattr(self._notes_llm(), "model", "") or "the reply model"
            sheets = len(side_docs.character_names())
            facts = [
                f"Sample: {label}",
                f"Model: {model}",
                f"Taken from: {request.get('where') or 'everywhere the bot reads'}",
                f"Most messages to read: {limit or 'no limit'}",
                f"Messages read: {read}",
                f"Notes taken: {notes}",
                f"Character sheets: {sheets}",
                f"Species with notes: {len(side_docs.species_names())}",
                f"Worlds: {len(side_docs.world_names())}",
                f"Time spent with the model: {status.duration(record['seconds'])}",
                f"Finished: {time.strftime('%Y-%m-%d %H:%M')}",
            ]
            (folder / "summary.txt").write_text("\n".join(facts) + "\n", encoding="utf-8")
            record["finished"] = True
            self._save_record(record_path, record)
            request_path.unlink(missing_ok=True)
            summary = (
                f"The sample \"{label}\" is done: {read} messages read with {model}, {notes} notes taken onto "
                f"{sheets} character sheets, in {status.duration(record['seconds'])} with the model. It is in "
                f"samples/{label} in the docs folder. My own notes were not changed."
            )
            self.logger.info(summary)
            return summary

    @staticmethod
    def _save_record(path: Path, record: dict) -> None:
        """Write the rebuild's record so that a stop mid-write cannot leave it half-written."""
        scratch = path.with_suffix(".tmp")
        scratch.write_text(json.dumps(record), encoding="utf-8")
        os.replace(scratch, path)

    def _advance_checkpoint(self, source_id: int, newest: int | None) -> None:
        """Move a source's checkpoint forward to `newest`, never backwards."""
        if newest and newest > self.collator.checkpoint().get(str(source_id), 0):
            self.collator.save_checkpoint(source_id, newest)

    async def _after_scan_tasks(self) -> None:
        """One-off jobs queued in state/after-scan.json, run once a read has finished."""
        queue_path = self.docs.root / "state" / "after-scan.json"
        if not queue_path.exists():
            return
        queue = json.loads(queue_path.read_text(encoding="utf-8"))
        if queue.get("rebuild_everything"):
            summary = await self.rebuild_everything()
            await self._notice(
                f"Finished the full rebuild. My notes are now the checked ones. {summary} "
                "What changed is in tidy-report.md, and the notes as they were are backed up."
            )
            queue.pop("rebuild_everything")
            queue.pop("rebuild_canon", None)  # it has just been done as part of this
            queue_path.write_text(json.dumps(queue), encoding="utf-8")
        if queue.get("rebuild_canon"):
            summary = await self.rebuild_canon()
            await self._notice(f"Finished re-reading the descriptions with the corrected rules. {summary}")
            queue.pop("rebuild_canon")
            queue_path.write_text(json.dumps(queue), encoding="utf-8")
        if queue.get("merge_tagged") or queue.get("review_notes"):
            # Rules first, so later steps see sheets that are already separated.
            await self.apply_rule_changes()
        if queue.get("merge_tagged"):
            async with self._running:
                self._begin("Merging sheets whose names carried a player tag")
                self._backup_sheets()
                self.collator._report(f"\n## Tagged names merged {time.strftime('%Y-%m-%d %H:%M')}\n")
                merged = notes_tools.merge_tagged(self.docs, self.collator.players())
                for tagged, kept in merged:
                    self.collator._report(f"- Folded **{tagged}** into **{kept}**")
                self.logger.info(f"Merged {len(merged)} sheets whose names carried a player tag")
            queue.pop("merge_tagged")
            queue_path.write_text(json.dumps(queue), encoding="utf-8")
        if queue.get("review_notes"):
            summary = await self.review_notes()
            await self._notice(f"Finished checking my notes. {summary}")
        if queue.get("find_species"):
            await self._notice(await self.find_species())
        if queue.get("apply_species"):
            await self._notice(await self.apply_species())
        queue_path.unlink()

    # --- species ---------------------------------------------------------------
    def busy_with(self) -> str:
        """The job in hand, in a few words, or '' when no job is running."""
        return self._job if self._running.locked() else ""

    def start_finding_species(self) -> bool:
        """Begin the pass in the background, and post a line when it is done. False if a job is running."""
        if self._running.locked():
            return False

        async def work() -> None:
            try:
                await self._notice(await self.find_species())
            except Exception:
                self.logger.exception("The pass for species failed")

        self._species_task = asyncio.create_task(work())
        return True

    async def find_species(self) -> str:
        """Have the model read every sheet for names of species, and write them out for a person to review.

        Nothing is marked and no note is moved. The pass can take an hour;
        how far it has got is saved after each piece, so a restart carries on.
        """
        async with self._running:
            self._begin("Looking through its notes for species")
            chunks = self.collator.species_reading(self.cfg.chunk_chars)
            state_path = self.docs.root / "state" / "species-scan.json"
            saved = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
            done: dict[str, list[str]] = {}
            for number, chunk in enumerate(chunks, 1):
                key = self.collator._fingerprint(chunk)
                if key in saved:
                    done[key] = saved[key]
                else:
                    done[key] = await self._politely(lambda chunk=chunk: self.collator.species_in(chunk))
                    self._save_record(state_path, done | {k: v for k, v in saved.items() if k not in done})
                found = len({name.lower() for names in done.values() for name in names})
                self._job_detail = f"{number} of {len(chunks)} parts read, {found} names so far."
                if number % 10 == 0:
                    self.logger.info(f"Species pass: {number} of {len(chunks)} parts read, {found} names so far")
            names = [name for names in done.values() for name in names]
            # Sheets whose name the notes use as a kind count too, whatever the model said.
            names += [name for name, _ in notes_tools.likely_species(self.docs)]
            path, count = self.collator.write_species_candidates(names)
            state_path.unlink(missing_ok=True)
            summary = (
                f"Finished looking through my notes for species. {count} presumed species are listed in "
                f"`{path.name}` in the docs folder, one per line. Nothing has been changed. Delete the lines "
                "that are not species, then run `/notes species apply`."
            )
            self.logger.info(summary)
            return summary

    async def apply_species(self) -> str:
        """Mark the species a person approved in the list, and sort the notes accordingly. Uses no model."""
        async with self._running:
            self._begin("Sorting its notes by the approved species")
            review = self.collator.read_review()
            if review is None:
                return "There is no list of species to apply yet. Run `/notes species find` first."
            self._backup_sheets()
            self.collator._report(f"\n## Species list applied {time.strftime('%Y-%m-%d %H:%M')}\n")
            counts = self.collator.apply_review(review)
            extra = (f" {counts['merged']} other names were folded into their species." if counts["merged"] else "") + (
                f" {counts['words']} words were marked as neither species nor character." if counts["words"] else "")
            summary = (
                f"Applied the list of {len(review.species)} species: {counts['marked']} newly marked.{extra} Moved "
                f"{counts['to_characters']} notes about a named character off a species' sheet onto their own; "
                "they are listed in tidy-report.md, and the sheets were backed up first. No other note was moved."
            )
            self.logger.info(summary)
            return summary

    async def review_notes(self) -> str:
        """Go back over the notes and move the ones filed under the wrong character."""
        async with self._running:
            self._begin("Reviewing its notes for ones filed under the wrong character")
            self._backup_sheets()
            self.collator._report(f"\n## Notes reviewed {time.strftime('%Y-%m-%d %H:%M')}\n")
            by_name = self.collator.move_notes_by_subject()
            by_model = checked = 0
            if self.cfg.tidy_with_model:
                sheets = self.docs.character_names()
                for name in sheets:
                    by_model += await self._politely(
                        lambda name=name: self.collator.review_sheet_with_model(name)
                    )
                    checked += 1
                    self._job_detail = f"{checked} of {len(sheets)} sheets checked, {by_model} notes moved."
                    if checked % 20 == 0:
                        self.logger.info(f"Notes review: {checked} sheets checked, {by_model} notes moved")
            summary = (
                f"Moved {by_name} notes that named a different character, and {by_model} more "
                f"on the model's judgement after checking {checked} sheets. Every move is listed "
                "in tidy-report.md, and the sheets were backed up first."
            )
            self.logger.info(summary)
            return summary

    def _hold_back_descriptions(self) -> str:
        """Keep descriptions in step with the restricted marks on their notes. Quick, and uses no model."""
        if self._running.locked():
            return ""  # a job is rewriting sheets: next time
        moved, back = self.collator.hold_back_descriptions()
        if not moved and not back:
            return ""
        summary = f"Held back {moved} descriptions with restricted notes and put {back} back."
        self.logger.info(summary)
        return summary

    async def review_content(self) -> str:
        """Have the model mark restricted material in whatever it has not judged yet.

        The first time this covers every note on file and takes a long while;
        after that it only looks at what a read has added. Off unless
        content.mark_with_model is set.
        """
        cfg = self.bot.settings.content
        if not cfg.mark_with_model:
            return ""
        files = self.collator.content_unjudged()
        if not files:
            return ""
        async with self._running:
            self._begin("Checking its notes for restricted content")
            big = len(files) >= 20
            if big:
                self._backup_sheets()
                self.collator._report(f"\n## Content reviewed {time.strftime('%Y-%m-%d %H:%M')}\n")
                self.logger.info(f"Content review: {len(files)} sheets to check")
            judged = marked = 0
            for done, path in enumerate(files, 1):
                looked_at, flagged = await self._politely(
                    lambda path=path: self.collator.review_content_of(path, cfg.restricted_means)
                )
                judged, marked = judged + looked_at, marked + flagged
                self._job_detail = f"{done} of {len(files)} sheets checked, {marked} items marked restricted."
                if big and done % 20 == 0:
                    self.logger.info(f"Content review: {done} of {len(files)} sheets checked, {marked} items marked")
        summary = (
            f"Checked {judged} notes and descriptions on {len(files)} sheets for restricted content "
            f"and marked {marked}."
        )
        self.logger.info(summary)
        if big:
            await self._notice(
                f"Finished checking my notes for restricted content. {summary} Each one is listed in "
                "tidy-report.md, and a mark can be lifted with /notes restrict."
            )
        return summary

    async def summarise_sheets(self) -> str:
        """Write the short version of every long sheet that has none, for the layout that places notes in a scene.

        A scene gives a long sheet as a summary where there is one, and cut
        to size where there is not. A slow model cannot make one while a
        reply waits, so they are made here, in the idle time, ahead of need:
        after each read, for the sheets that are new or have changed. Each
        gives way to a reply like any other note-taking.
        """
        rp = self.bot.settings.rp
        if getattr(rp, "sheets", "") != IN_STREAM:
            return ""
        from rp import content

        kept = Summaries(self.docs.root)
        sheets = {
            name: [content.visible(sheet, False), content.visible(sheet, True)]
            for name in self.docs.character_names()
            if (sheet := self.docs.character_sheet(name)).strip()
        }
        owed = summaries_owed(sheets, rp.style, rp, kept)
        if not owed:
            return ""
        async with self._running:
            self._begin("Writing short versions of its long sheets")
            made = 0
            for done, (name, source, key) in enumerate(owed, 1):
                summary = await self._politely(
                    lambda name=name, source=source: summarise(self._notes_llm(), name, source, rp.stream_summary_words)
                )
                kept.put(key, summary or UNUSABLE)
                made += bool(summary)
                self._job_detail = f"{done} of {len(owed)} long sheets, {made} short versions kept."
        summary = (f"Wrote short versions of {made} of {len(owed)} long sheets. "
                   f"{len(owed) - made} could not be trusted and are cut to size as before.")
        self.logger.info(summary)
        return summary

    async def split_long_notes(self) -> str:
        """Split the long notes already on file into single facts. Each is tried once."""
        todo = self.collator.long_notes()
        if not todo:
            return ""
        async with self._running:
            self._begin("Splitting long notes into single facts")
            self._backup_sheets()
            self.collator._report(f"\n## Long notes split {time.strftime('%Y-%m-%d %H:%M')}\n")
            split = made = 0
            for done, (path, section, note) in enumerate(todo, 1):
                parts = await self._politely(
                    lambda path=path, section=section, note=note: self.collator.split_on_file(path, section, note)
                )
                split, made = split + bool(parts), made + parts
                self._job_detail = f"{done} of {len(todo)} long notes looked at, {split} split."
        summary = (f"Looked at {len(todo)} long notes and split {split} of them into {made} single facts. "
                   f"{len(todo) - split} were left as they were.")
        self.logger.info(summary)
        return summary

    async def fill_in_channels(self) -> str:
        """Give notes taken before channel IDs were recorded the ID of the channel they came from. Uses no model.

        Such a note has its channel's name, its world and the messages it
        was read from. A name that only one channel has settles it. Of
        several with one name, the one in the group named for the note's
        world is meant; failing that, the one that holds the message. A
        source whose channel cannot be told is marked as tried, with no ID,
        and is not looked for again.
        """
        log = self.docs.root / "state" / "provenance.jsonl"

        def waiting() -> list[dict]:
            if not log.exists():
                return []
            entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
            return [entry for entry in entries if "channel" not in entry and entry.get("source")]

        def key(entry: dict) -> tuple:
            return entry.get("source"), entry.get("world") or "", entry.get("first")

        if not waiting():
            return ""
        async with self._running:
            self._begin("Finding which channel each note came from")
            places: dict[str, dict[int, object]] = {}
            for channel_ids in self._sources().values():
                for channel_id in channel_ids:
                    for source in await self._expand(channel_id):
                        places.setdefault(source.name, {})[source.id] = source
            todo = waiting()
            answers: dict[tuple, int] = {}
            held: dict[tuple, int] = {}  # (name, message) -> the channel that has it, or 0
            for done, entry in enumerate(todo, 1):
                if key(entry) in answers:
                    continue
                named = list(places.get(entry["source"], {}).values())
                if not named:
                    continue  # no channel of that name was found this time: left for another day
                if len(named) > 1:
                    world = normalise(entry.get("world") or "")
                    there = [p for p in named if world and world in {
                        normalise(self.bot.world_of(p) or ""), normalise(self._names_of(p)[2])}]
                    if len(there) == 1:
                        named = there
                    else:
                        asked = (entry["source"], entry.get("first"))
                        if asked not in held:
                            held[asked] = await self._which_holds(there or named, entry.get("first"), entry.get("last"))
                        answers[key(entry)] = held[asked]
                        self._job_detail = f"{done} of {len(todo)} sources looked up."
                        continue
                answers[key(entry)] = named[0].id
            # The log is read again and written in one go, with nothing awaited in
            # between, so a note filed while channels were being asked is not lost.
            lines, filled, unknown = [], 0, 0
            for line in log.read_text(encoding="utf-8").splitlines():
                entry = json.loads(line) if line.strip() else None
                if entry is not None and "channel" not in entry and key(entry) in answers:
                    entry["channel"] = answers[key(entry)]
                    filled, unknown = filled + bool(entry["channel"]), unknown + (not entry["channel"])
                    line = json.dumps(entry, ensure_ascii=False)
                lines.append(line)
            if filled or unknown:
                kept = log.with_name("provenance-before-channel-ids.jsonl")
                if not kept.exists():
                    shutil.copy2(log, kept)
                fresh = log.with_name("provenance.jsonl.new")
                fresh.write_text("\n".join(lines) + "\n", encoding="utf-8")
                fresh.replace(log)
        if not (filled or unknown):
            return ""
        summary = (f"Recorded the channel for {filled} note sources that had only a channel's name"
                   + (f"; for {unknown} the channel could not be told." if unknown else "."))
        self.logger.info(summary)
        return summary

    async def _which_holds(self, places: list, *message_ids) -> int:
        """The ID of the one channel among these that has any of the messages, or 0."""
        for message_id in filter(None, message_ids):
            for place in places:
                try:
                    await place.fetch_message(message_id)
                except (discord.HTTPException, AttributeError):
                    continue
                return place.id
        return 0

    async def apply_restrictions(self) -> str:
        """Bring the restricted marks on filed notes in line with the channel rules. Uses no model."""
        rules = self.rules.load()
        gained, lost = self.collator.restriction_changes(rules)
        if not gained and not lost:
            return ""
        async with self._running:
            self._begin("Updating which notes are restricted")
            self._backup_sheets()
            marked, unmarked, moved = self.collator.apply_restrictions(rules)
        summary = (
            f"Restricted setting changed on {len(gained) + len(lost)} channel rule(s): marked {marked} notes, "
            f"unmarked {unmarked}, moved {moved} descriptions."
        )
        self.logger.info(summary)
        return summary

    async def _notice(self, text: str) -> None:
        """A small-print line in the status channel, or failing that the first roleplay channel."""
        channel = self.bot.notice_channel()
        if channel is not None:
            await channel.send(f"-# {text}"[:1900], allowed_mentions=discord.AllowedMentions.none())

    def _split_joint_sheets(self) -> int:
        """Take apart sheets filed under several characters' names at once, after a backup."""
        if not self.collator.joint_sheets():
            return 0
        self._backup_sheets()
        self.collator._report(f"\n## Joint sheets split {time.strftime('%Y-%m-%d %H:%M')}\n")
        done = self.collator.split_joint_sheets()
        self.logger.info(f"Split {len(done)} sheets that were filed under several characters' names")
        return len(done)

    async def _tell_owner(self, text: str) -> None:
        """A line to the bot's owner in a direct message. In small print, so it is no part of any scene there."""
        try:
            owner = self.bot.get_user(self.bot.dev_id) or await self.bot.fetch_user(self.bot.dev_id)
            await owner.send(f"-# {text}"[:1900], allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as error:
            self.logger.warning(f"Could not send the owner a direct message: {error}")

    def _backup_sheets(self) -> None:
        """Copy the sheets aside before a correction pass changes them."""
        stamp = time.strftime("%Y-%m-%d-%H%M")
        target = self.docs.root / "_superseded" / f"{stamp}-before-rules"
        for folder in ("characters", "species", "worlds"):
            source = self.docs.root / folder
            if source.exists() and not (target / folder).exists():
                shutil.copytree(source, target / folder)

    @app_commands.command(name="collate", description="Read new messages now and update the notes.")
    async def collate(self, i: Interaction) -> None:
        if await access.server_only(i):
            return
        if not access.is_moderator(self.bot, i):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        await i.response.defer(ephemeral=True, thinking=True)
        summary = await self.run()
        rules = await self.apply_rule_changes()
        marks = await self.apply_restrictions()
        held = self._hold_back_descriptions()
        await i.followup.send(f"-# {summary} {rules} {marks} {held}".strip(), ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Collation(bot))
