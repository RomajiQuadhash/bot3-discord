"""Let the server's owner correct the bot's notes from Discord.

All of these answer privately (only the person who ran the command sees the
reply) and need the Manage Messages permission or to be the configured owner.
"""
from __future__ import annotations

import io
import json
import logging

import discord
from discord import Interaction, app_commands
from discord.ext import commands

import access
import sharing
from rp import check, content, notes
from rp.collate import SPECIES_FILE, Collator
from rp.docs import DocsStore, alias_key
from settings import resolve_path


class CheckView(discord.ui.View):
    """The verdicts a person can give on the note in front of them."""

    def __init__(self, cog: "Notes", user_id: int, note: check.Note, name: str) -> None:
        super().__init__(timeout=1800)
        self.cog, self.user_id, self.note, self.name = cog, user_id, note, name
        for label, verdict, style in (
            ("Right", check.RIGHT, discord.ButtonStyle.success),
            ("Wrong: remove it", check.WRONG, discord.ButtonStyle.danger),
            ("True, wrong sheet", check.MISFILED, discord.ButtonStyle.secondary),
            ("Incomplete", check.INCOMPLETE, discord.ButtonStyle.secondary),
        ):
            button = discord.ui.Button(label=label, style=style)
            button.callback = self._judging(verdict)
            self.add_item(button)
        # Incomplete, and put right on the spot: a box opens with the note in it.
        complete = discord.ui.Button(label="Complete it", style=discord.ButtonStyle.primary)
        complete.callback = self._complete
        self.add_item(complete)
        unsure = discord.ui.Button(label="Not sure", style=discord.ButtonStyle.secondary, row=1)
        unsure.callback = self._judging(check.UNSURE)
        self.add_item(unsure)
        stop = discord.ui.Button(label="Stop and show results", style=discord.ButtonStyle.secondary, row=1)
        stop.callback = self._stop
        self.add_item(stop)

    def _judging(self, verdict: str):
        async def callback(i: Interaction) -> None:
            await self.cog.judge(i, self.note, verdict, self.name)
        return callback

    async def _complete(self, i: Interaction) -> None:
        if not self.cog._checker(i):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        # Closing the box without sending it leaves this note and its buttons as they are.
        await i.response.send_modal(CompleteForm(self.cog, self.note, self.name))

    async def _stop(self, i: Interaction) -> None:
        await i.response.edit_message(content=check.report(self.cog.docs)[:1900], view=None)


class CompleteForm(discord.ui.Modal):
    """A box holding an incomplete note as it stands, for a person to fill in what it leaves out."""

    def __init__(self, cog: "Notes", note: check.Note, name: str) -> None:
        super().__init__(title="Complete this note")
        self.cog, self.note, self.name = cog, note, name
        self.wording = discord.ui.TextInput(
            label=f"The note on {note.title}, completed"[:45],
            style=discord.TextStyle.paragraph,
            default=content.plain(note.text)[:4000],
            max_length=4000,
            required=True,
        )
        self.add_item(self.wording)

    async def on_submit(self, i: Interaction) -> None:
        await self.cog.judge(i, self.note, check.INCOMPLETE, self.name, completed=self.wording.value or "")


class Notes(commands.GroupCog, name="notes"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.docs = DocsStore(resolve_path(bot.settings.paths.docs_dir))
        self.logger = logging.getLogger(__name__)

    async def _denied(self, i: Interaction) -> bool:
        if await access.server_only(i):
            return True
        if access.is_moderator(self.bot, i):
            return False
        await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
        return True

    def _checker(self, i: Interaction) -> bool:
        """A moderator, or a person with the role the owner named for checking notes. That role gives nothing else."""
        if access.is_moderator(self.bot, i):
            return True
        wanted = str(getattr(getattr(getattr(self.bot, "settings", None), "notes", None), "check_role", "") or "")
        held = {str(getattr(role, "name", "")).casefold() for role in getattr(i.user, "roles", [])}
        return bool(wanted.strip()) and wanted.strip().casefold() in held

    async def _names(self, i: Interaction, current: str):
        if access.in_dm(i):
            return []  # nothing here works in a direct message, so nothing is offered
        names = self.docs.character_names() + self.docs.species()
        names += [f"world: {w}" for w in self.docs.world_names()] + ["world: general"]
        hits = [n for n in names if current.lower() in n.lower()]
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in hits[:25]]

    @app_commands.command(description="Show the bot's notes on a character or world, numbered.")
    @app_commands.describe(name="A character, or 'world: Name' for a world's notes")
    @app_commands.autocomplete(name=_names)
    async def show(self, i: Interaction, name: str) -> None:
        if await self._denied(i):
            return
        path, _ = notes.target_path(self.docs, name)
        # The numbers shown now stay valid for this person until they look again.
        notes.freeze(self.docs, i.user.id, name)
        text = notes.describe(path, limit=100_000)
        # A sheet too long for one message arrives as an attached file.
        await sharing.send_private(self.bot, i, text, f"/notes show {name}")

    @app_commands.command(description="Remove wrong notes. The bot will not file them there again.")
    @app_commands.describe(name="Character, or 'world: Name'",
                           numbers="Numbers from your last /notes show, e.g. 3 or 3, 5, 8-10",
                           reason="Optional: why they are wrong")
    @app_commands.autocomplete(name=_names)
    async def remove(self, i: Interaction, name: str, numbers: str, reason: str = "") -> None:
        if await self._denied(i):
            return
        try:
            wanted = notes.parse_numbers(numbers)
        except ValueError:
            await i.response.send_message("-# Give the numbers like `3` or `3, 5, 8-10`.", ephemeral=True)
            return
        removed, missing = notes.remove_notes(self.docs, i.user.id, name, wanted, reason)
        lines = [f"Removed {len(removed)} from **{name}**. `/notes undo` puts them back."] if removed else []
        lines += [f"`{number}` {text}" for number, text in removed]
        if missing:
            lines.append(
                "Not found: " + ", ".join(map(str, missing))
                + ". Numbers are the ones from your last `/notes show`; a note already removed stays removed."
            )
        await i.response.send_message("\n".join(lines)[:1900] or "-# Nothing to remove.", ephemeral=True,
                                      allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Mark notes as restricted, or lift the mark. Restricted notes are used only where allowed.")
    @app_commands.describe(name="Character, or 'world: Name'",
                           numbers="Numbers from your last /notes show, e.g. 3 or 3, 5, 8-10",
                           restricted="True marks them restricted (the default); False lifts the mark")
    @app_commands.autocomplete(name=_names)
    async def restrict(self, i: Interaction, name: str, numbers: str, restricted: bool = True) -> None:
        if await self._denied(i):
            return
        try:
            wanted = notes.parse_numbers(numbers)
        except ValueError:
            await i.response.send_message("-# Give the numbers like `3` or `3, 5, 8-10`.", ephemeral=True)
            return
        changed, missing = notes.restrict_notes(self.docs, i.user.id, name, wanted, restricted)
        what = "Marked as restricted" if restricted else "No longer restricted"
        lines = [f"{what} on **{name}**: {len(changed)}. `/notes undo` reverses it."] if changed else []
        lines += [f"`{number}` {text}" for number, text in changed]
        if missing:
            lines.append("Unchanged: " + ", ".join(map(str, missing)) + ". Either not found, or already as asked.")
        await i.response.send_message("\n".join(lines)[:1900] or "-# Nothing to change.", ephemeral=True,
                                      allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Undo your last remove, move, edit or add.")
    async def undo(self, i: Interaction) -> None:
        if await self._denied(i):
            return
        done = notes.undo(self.docs)
        await i.response.send_message(f"-# {done or 'There is nothing to undo.'}", ephemeral=True)

    @app_commands.command(description="List notes removed from a sheet, to restore one.")
    @app_commands.describe(name="Character, or 'world: Name'")
    @app_commands.autocomplete(name=_names)
    async def removed(self, i: Interaction, name: str) -> None:
        if await self._denied(i):
            return
        entries = notes.removed_from(self.docs, name)
        if not entries:
            await i.response.send_message(f"-# Nothing has been removed from **{name}**."[:1900], ephemeral=True)
            return
        lines = [f"Removed from **{name}**, newest first. Restore one with `/notes restore`."]
        lines += [f"`{n}` {e['fact']}" for n, e in enumerate(entries, 1)]
        text = "\n".join(lines)
        if len(text) <= 1900:
            await i.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        else:
            file = discord.File(io.BytesIO(text.encode("utf-8")), filename="removed.md")
            await i.response.send_message("-# The list is attached.", file=file, ephemeral=True)

    @app_commands.command(description="Put a removed note back on its sheet.")
    @app_commands.describe(name="Character, or 'world: Name'", number="The note's number from /notes removed")
    @app_commands.autocomplete(name=_names)
    async def restore(self, i: Interaction, name: str, number: int) -> None:
        if await self._denied(i):
            return
        text = notes.restore(self.docs, name, number)
        reply = f"Restored to **{name}**: {text}" if text else "There is no removed note with that number. Check /notes removed."
        await i.response.send_message(f"-# {reply}"[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Move a note that is about someone else to their sheet.")
    @app_commands.describe(name="Where the note is now", number="The note's number from /notes show",
                           to="Character it belongs to, or 'world: Name'")
    @app_commands.autocomplete(name=_names, to=_names)
    async def move(self, i: Interaction, name: str, number: int, to: str) -> None:
        if await self._denied(i):
            return
        moved = notes.move_note(self.docs, name, number, to, viewer=i.user.id)
        reply = (
            f"Moved from **{name}** to **{to}**: {moved}" if moved
            else "No note with that number is on the sheet now. Numbers are from your last /notes show."
        )
        await i.response.send_message(f"-# {reply}"[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Reword a note that is nearly right. Your wording replaces the bot's.")
    @app_commands.describe(name="Character, or 'world: Name'", number="The note's number from /notes show",
                           text="The corrected note, as one sentence")
    @app_commands.autocomplete(name=_names)
    async def edit(self, i: Interaction, name: str, number: int, text: str) -> None:
        if await self._denied(i):
            return
        old = notes.edit_note(self.docs, name, number, text, viewer=i.user.id)
        reply = (
            f"Reworded on **{name}**. Was: {old} Now: {' '.join(text.split())}"
            if old else "There is no note with that number. Check /notes show."
        )
        await i.response.send_message(f"-# {reply}"[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Add a note in your own words. It outranks what the bot gathered.")
    @app_commands.describe(name="Character, or 'world: Name'", text="The fact, as one sentence")
    @app_commands.autocomplete(name=_names)
    async def add(self, i: Interaction, name: str, text: str) -> None:
        if await self._denied(i):
            return
        notes.add_note(self.docs, name, text)
        await i.response.send_message(f"-# Added to **{name}** under Owner's notes."[:1900], ephemeral=True,
                                      allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Fold one character's sheet into another's (for duplicates).")
    @app_commands.describe(source="The duplicate sheet, which is emptied and set aside", into="The sheet to keep")
    @app_commands.autocomplete(source=_names, into=_names)
    async def merge(self, i: Interaction, source: str, into: str) -> None:
        if await self._denied(i):
            return
        moved = notes.merge_sheets(self.docs, source, into)
        reply = (
            f"Merged **{source}** into **{into}**: {moved} notes carried over. The old sheet was set aside, not deleted."
            if moved is not None else "Could not find that sheet, or the two names are the same sheet."
        )
        await i.response.send_message(f"-# {reply}"[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="List sheets that look like the same character, for merging.")
    async def duplicates(self, i: Interaction) -> None:
        if await self._denied(i):
            return
        pairs = notes.find_duplicates(self.docs)
        if not pairs:
            await i.response.send_message("-# No likely duplicates found.", ephemeral=True)
            return
        lines = [f"{len(pairs)} likely duplicates. Nothing has been merged. To merge one, run "
                 "`/notes merge` with the second name as source and the first as into.\n"]
        lines += [f"- keep **{keep}**, fold in **{dup}** ({why})" for keep, dup, why in pairs]
        text = "\n".join(lines)
        if len(text) <= 1900:
            await i.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        else:
            file = discord.File(io.BytesIO(text.encode("utf-8")), filename="duplicates.md")
            await i.response.send_message("-# The list is attached.", file=file, ephemeral=True)

    @app_commands.command(description="Say whether a sheet is one character, or a species: a kind of creature or people.")
    @app_commands.describe(name="The sheet", kind="A species is never played as one character. Its notes describe all of its kind.")
    @app_commands.choices(kind=[app_commands.Choice(name="species", value="species"),
                                app_commands.Choice(name="character", value="character"),
                                app_commands.Choice(name="word: neither, just a word of the setting", value="word"),
                                app_commands.Choice(name="person: someone on the server, not a character", value="person")])
    @app_commands.autocomplete(name=_names)
    async def kind(self, i: Interaction, name: str, kind: app_commands.Choice[str]) -> None:
        if await self._denied(i):
            return
        name = " ".join(name.split())
        sheet = next((n for n in self.docs.character_names() if alias_key(n) == alias_key(name)), None)
        marked = next((n for n in self.docs.species() if alias_key(n) == alias_key(name)), None)
        title = sheet or marked or name
        if not name or name.lower().startswith(notes.WORLD_PREFIX):
            await i.response.send_message("-# Give the name of a character sheet, or of a species.", ephemeral=True)
            return
        if kind.value == "person":
            count = Collator(self.docs, self.bot.llm, self.bot.settings.collate).retire_person(title)
            reply = (
                f"**{title}** is now down as a person here, not a character. I will not play them, and I will not "
                "file anything under that name again."
                + (f" The sheet was set aside, not deleted, with its {count} notes. They were not moved anywhere, "
                   "since I cannot tell which character each was really about." if sheet else "")
            )
        elif kind.value == "word":
            moved = Collator(self.docs, self.bot.llm, self.bot.settings.collate).retire_word(title)
            reply = (
                f"**{title}** is now a word of the setting: not a character, and not a species. I will not file "
                "anything under it as a character again."
                + (f" Its sheet was set aside, not deleted, and its {moved} notes moved to the world's notes; "
                   "they are listed in tidy-report.md." if sheet else "")
            )
        elif kind.value == "species" and sheet:
            self.docs.set_word(title, False)
            self.docs.set_species(title, True)
            moved = Collator(self.docs, self.bot.llm, self.bot.settings.collate).move_individuals_off(title)
            reply = (
                f"**{title}** is now a species. I will not play it as one character. Its notes are what I know of "
                "the kind, and I am given them whenever one of that kind is in a scene."
                + (f" Moved {moved} notes that were about a named character to that character's own sheet; "
                   "they are listed in tidy-report.md, and the sheet was copied aside first." if moved else "")
                + f" Check what is left with `/notes show {title}`."
            )
        elif kind.value == "species":
            # No sheet yet: the name is marked all the same, so that none is made for a character of it.
            self.docs.set_word(title, False)
            self.docs.set_species(title, True)
            reply = (
                f"**{title}** is now a species. I have no sheet under that name, and I will not make a character "
                "of it. What I learn about the whole kind will be filed under it; one of that kind who has a name "
                "is filed under their own."
            )
        elif sheet or marked or alias_key(name) in {alias_key(w) for w in [*self.docs.words(), *self.docs.confirmed_people()]}:
            had_notes = bool(marked) and title in self.docs.species_names()
            self.docs.set_species(title, False)
            self.docs.set_word(title, False)
            self.docs.set_person(title, False)
            reply = (
                f"**{title}** is a character again, and I may play them." if sheet or had_notes
                else f"**{title}** is no longer marked as a species."
            )
        else:
            await i.response.send_message("-# There is no sheet or species under that name.", ephemeral=True)
            return
        notes._log(self.docs, "kind", name=title, kind=kind.value)
        await i.response.send_message(f"-# {reply}"[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="List the species on file, find more with the model, or apply the reviewed list.")
    @app_commands.describe(action="Leave empty to list. find: the model reads every sheet and writes a list to review. "
                                  "apply: mark the species left in that list and sort the notes.")
    @app_commands.choices(action=[app_commands.Choice(name="find", value="find"),
                                  app_commands.Choice(name="apply", value="apply")])
    async def species(self, i: Interaction, action: app_commands.Choice[str] | None = None) -> None:
        if await self._denied(i):
            return
        if action is not None:
            collation = self.bot.get_cog("Collation")
            if collation is None or (getattr(collation, "off", False) and action.value == "find"):
                await i.response.send_message("-# Note-taking is not running, so I cannot do that now.", ephemeral=True)
            elif collation.busy_with():
                await i.response.send_message(
                    f"-# I am in the middle of another job ({collation.busy_with().lower()}). Try again when it is done.",
                    ephemeral=True)
            elif action.value == "find":
                collation.start_finding_species()
                await i.response.send_message(
                    "-# Started. I am reading every world and character sheet for names of species, which can take "
                    f"an hour. When I finish I post a line, and the list is in `{SPECIES_FILE}` in the docs folder, "
                    "one per line. Nothing is marked until you run `/notes species apply`.", ephemeral=True)
            else:
                await i.response.defer(ephemeral=True, thinking=True)
                await i.followup.send(f"-# {await collation.apply_species()}"[:1900], ephemeral=True)
            return
        marked, likely = self.docs.species(), notes.likely_species(self.docs)
        lines = [f"**Species ({len(marked)})**: " + (", ".join(marked) or "none marked yet")]
        if self.docs.words():
            lines.append("**Words of the setting, never filed as characters**: " + ", ".join(self.docs.words()))
        if self.docs.confirmed_people():
            lines.append("**People here, never filed as characters**: " + ", ".join(self.docs.confirmed_people()))
        if likely:
            lines += ["", f"{len(likely)} sheets look like a species, from how the notes use the name (\"a Name\", "
                      "\"Names\"). Nothing has been changed. To mark one, run `/notes kind` with its name and `species`.", ""]
            lines += [f"- **{name}** ({count} notes)" for name, count in likely]
        else:
            lines.append("-# No other sheet looks like a species.")
        text = "\n".join(lines)
        if len(text) <= 1900:
            await i.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        else:
            file = discord.File(io.BytesIO(text.encode("utf-8")), filename="species.md")
            await i.response.send_message("-# The list is attached.", file=file, ephemeral=True)

    @app_commands.command(description="Re-read the description channels from scratch, e.g. after editing them.")
    @app_commands.describe(everything="Also read the roleplay channels again and rebuild the notes taken from them. Takes many hours.")
    async def rebuild(self, i: Interaction, everything: bool = False) -> None:
        if await self._denied(i):
            return
        queue_path = self.docs.root / "state" / "after-scan.json"
        queue = json.loads(queue_path.read_text(encoding="utf-8")) if queue_path.exists() else {}
        queue["rebuild_everything" if everything else "rebuild_canon"] = True
        queue_path.write_text(json.dumps(queue), encoding="utf-8")
        await i.response.send_message(
            ("-# Queued. After its next routine read the bot rebuilds all of its notes, from the description "
             "channels and from the roleplay, under the rules as they are now. That takes many hours; it says in "
             "the status channel when it starts and when it has finished."
             if everything else
             "-# Queued. The bot rebuilds its notes from the description channels after its next "
             "routine read, and posts a line here when it has finished."), ephemeral=True)

    @app_commands.command(description="Take notes from part of the server into a side folder, to compare note-taking models.")
    @app_commands.describe(
        where="Channels, forums or channel groups to read, by name, with commas between. Empty: everywhere I read.",
        limit="The most messages to read. 0 for no limit.",
        label="A name for this sample's folder, such as the model's name. Empty: the date and time.",
    )
    async def sample(
        self, i: Interaction, where: str = "", limit: app_commands.Range[int, 0, 5000] = 200, label: str = ""
    ) -> None:
        if await self._denied(i):
            return
        collation = self.bot.get_cog("Collation")
        if collation is None or getattr(collation, "off", False):
            await i.response.send_message("-# Note-taking is not running, so I cannot do that now.", ephemeral=True)
            return
        if collation.busy_with():
            await i.response.send_message(
                f"-# I am in the middle of another job ({collation.busy_with().lower()}). Try again when it is done.",
                ephemeral=True)
            return
        started = collation.start_sample(where, limit, label)
        if not started:
            await i.response.send_message(
                f"-# There is already a finished sample called `{collation.sample_label(label)}`. Give this one "
                "another label.", ephemeral=True)
            return
        await i.response.send_message(
            f"-# Started the sample `{started}`. I read "
            + (f"up to {limit} messages" if limit else "every message")
            + (f" from {where}" if where.strip() else " from everywhere I read")
            + f" and take notes into `samples/{started}` in the docs folder. My own notes are not touched. "
            "`/status` shows how far along it is, and I send you a direct message when it is done.", ephemeral=True)

    # --- checking the notes by sample ------------------------------------------
    async def _link(self, guild, source: dict | None) -> str:
        """A link to the first message a note was read from.

        A note records the ID of the channel it was read from, and that
        settles it. A note taken before IDs were recorded has only the
        channel's name, and several channels can share a name, one in each
        channel group. Then the one in the group named for the note's world
        is meant; failing that, the one that holds the message. No link is
        better than a link to the wrong channel.
        """
        if guild is None or not source or not source.get("first"):
            return ""
        if source.get("channel"):
            return f"https://discord.com/channels/{guild.id}/{source['channel']}/{source['first']}"
        places = [place for place in [*getattr(guild, "text_channels", []), *getattr(guild, "threads", [])]
                  if place.name == source.get("source")]
        if len(places) > 1:
            world = str(source.get("world") or "").casefold()
            there = [place for place in places if world and self._group(place).casefold() == world]
            places = there if len(there) == 1 else [
                place for place in [await self._holding(there or places, source["first"])] if place is not None]
        return f"https://discord.com/channels/{guild.id}/{places[0].id}/{source['first']}" if places else ""

    @staticmethod
    def _group(place) -> str:
        """The name of the channel group a channel is in, or a thread's channel is in."""
        category = getattr(place, "category", None) or getattr(getattr(place, "parent", None), "category", None)
        return str(getattr(category, "name", "") or "")

    @staticmethod
    async def _holding(places: list, message_id: int):
        """Which of these channels has the message, or None if none does or none will say."""
        for place in places:
            try:
                await place.fetch_message(message_id)
            except (discord.HTTPException, AttributeError):
                continue
            return place
        return None

    async def _next_card(
        self, i: Interaction, name: str, before: str = "", note: check.Note | None = None
    ) -> tuple[str, discord.ui.View | None]:
        """The next note to judge, with its buttons; or the results, when there is none left. `note`: this one again."""
        # Only a moderator is shown a restricted note.
        note = note or check.draw(self.docs, name, open_only=not access.is_moderator(self.bot, i))
        if note is None:
            done = "There is nothing left to check" + (f" on {name}." if name else ": every note I took has a verdict.")
            return "\n".join(filter(None, [before, done, check.report(self.docs)]))[:1900], None
        source = check.source_of(self.docs, note)
        count = sum(entry["verdict"] != check.UNSURE for entry in check.judged(self.docs))
        text = "\n".join(filter(None, [
            f"-# {before}" if before else "",
            f"**Check a note** ({count} checked so far" + (f", on {name} only" if name else "") + ")",
            check.card(note, source, await self._link(i.guild, source)),
        ]))
        return text[:1900], CheckView(self, i.user.id, note, name)

    async def judge(self, i: Interaction, note: check.Note, verdict: str, name: str, completed: str | None = None) -> None:
        """Keep one verdict and put the next note in front of the person.

        `completed` is the note as a person filled it in. Sent back as it
        was, nothing was completed: no verdict is kept, and the same note is
        shown again to be judged.
        """
        if not self._checker(i):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        if completed is not None and " ".join(completed.split()) in ("", content.plain(note.text)):
            text, view = await self._next_card(i, name, before="Nothing was changed, so no verdict was kept.", note=note)
        else:
            done = check.record(self.docs, note, verdict, i.user.id, completed or "")
            text, view = await self._next_card(i, name, before=done)
        await i.response.edit_message(content=text, view=view, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="check", description="Judge notes picked at random, to learn how good the notes are without reading them all.")
    @app_commands.describe(
        name="Check one sheet only: a character, a species, or 'world: Name'. Empty: any note on file.",
        action="results: what the checks so far say. start over: put the verdicts away, after a rebuild or a new model.",
    )
    @app_commands.autocomplete(name=_names)
    @app_commands.choices(action=[app_commands.Choice(name="results", value="results"),
                                  app_commands.Choice(name="start over", value="start over")])
    async def check_notes(self, i: Interaction, name: str = "", action: app_commands.Choice[str] | None = None) -> None:
        if await access.server_only(i):
            return
        starting_over = action is not None and action.value != "results"
        # Checking is open to the people the owner named for it. Putting the verdicts away is not.
        if not (access.is_moderator(self.bot, i) if starting_over else self._checker(i)):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        if action is not None and action.value == "results":
            await i.response.send_message(check.report(self.docs)[:1900], ephemeral=True)
        elif action is not None:
            put_away = check.start_over(self.docs)
            await i.response.send_message(
                f"-# Put away {put_away} verdicts. The next `/notes check` starts a new count; notes already "
                "judged can come up again.", ephemeral=True)
        else:
            text, view = await self._next_card(i, name)
            if view is None:
                await i.response.send_message(text, ephemeral=True)
            else:
                await i.response.send_message(text, view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Notes(bot))
