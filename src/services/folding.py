"""Let Folding@home use the processor while the bot is not using the model.

The model's weights stay loaded the whole time; folding needs processor
time, not that memory. What the two cannot share is the processor while a
reply is being written, so the bot pauses folding just before it uses the
model and lets it resume once the model has been left alone for a while.

This talks to the Folding@home client (version 7) already running on the PC,
through its local command port. It installs nothing and changes none of the
client's settings: it only sends "pause" and "unpause". If the client is not
running, nothing happens, and the bot works as usual.
"""
from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)


class Folding:
    def __init__(self, host: str = "127.0.0.1", port: int = 36330, resume_after: float = 120.0) -> None:
        self.host, self.port, self.resume_after = host, port, resume_after
        # Whether folding may be running. True to begin with: the bot cannot know,
        # so the first use of the model sends a pause to be sure.
        self.folding = True
        self._resume: asyncio.Task | None = None
        self._unreachable = False

    async def _send(self, command: str) -> bool:
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), 2)
            try:
                writer.write(f"{command}\nexit\n".encode())
                await asyncio.wait_for(writer.drain(), 2)
                # Wait for the client to finish with the connection, so the
                # command has been read before the model starts work.
                with_timeout = asyncio.wait_for(reader.read(), 2)
                try:
                    await with_timeout
                except asyncio.TimeoutError:
                    pass
            finally:
                writer.close()
        except (OSError, asyncio.TimeoutError) as error:
            if not self._unreachable:
                logger.warning(f"Folding@home client not reachable on port {self.port}: {error}")
            self._unreachable = True
            return False
        if self._unreachable:
            logger.info("Folding@home client is reachable again")
        self._unreachable = False
        return True

    async def busy(self) -> None:
        """The model is about to be used: stop folding, and forget any plan to resume."""
        if self._resume and not self._resume.done():
            self._resume.cancel()
        self._resume = None
        if self.folding:
            self.folding = False
            if await self._send("pause"):
                logger.info("Paused Folding@home while the model is in use")

    def idle(self) -> None:
        """The model was just let go: resume folding if it stays unused for a while."""
        if self._resume and not self._resume.done():
            self._resume.cancel()
        self._resume = asyncio.get_running_loop().create_task(self._resume_later())

    async def _resume_later(self) -> None:
        await asyncio.sleep(self.resume_after)
        if await self._send("unpause"):
            self.folding = True
            logger.info(f"The model has been idle for {self.resume_after:.0f}s: Folding@home resumed")

    async def stop(self) -> None:
        """The bot is stopping: leave folding paused, as it was before the bot took charge of it."""
        if self._resume and not self._resume.done():
            self._resume.cancel()
        self.folding = False
        await self._send("pause")


class ModelLock(asyncio.Lock):
    """The lock on the model, which also tells Folding when the model is wanted and when it is free."""

    def __init__(self, folding: Folding | None = None) -> None:
        super().__init__()
        self.folding = folding

    async def acquire(self) -> bool:
        if self.folding:
            # Before waiting for the model, not after: whoever holds it now
            # benefits too, and folding is out of the way by the time it is ours.
            await self.folding.busy()
        return await super().acquire()

    def release(self) -> None:
        super().release()
        if self.folding and not self.locked():
            self.folding.idle()
