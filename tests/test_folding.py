"""Folding@home is paused while the model is in use, against a stand-in for its client."""
import asyncio

from conftest import run
from services.folding import Folding, ModelLock


async def fake_client(received: list[str]):
    async def serve(reader, writer):
        while line := (await reader.readline()).decode().strip():
            if line == "exit":
                break
            received.append(line)
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


def test_folding_runs_only_while_the_model_is_left_alone():
    async def go():
        received: list[str] = []
        server, port = await fake_client(received)
        folding = Folding(port=port, resume_after=0.05)
        lock = ModelLock(folding)
        async with lock:
            pass
        assert received == ["pause"], "paused to be sure on first use, and no resuming straight away"
        received.clear()
        await asyncio.sleep(0.3)
        assert received == ["unpause"] and folding.folding
        async with lock:
            assert received == ["unpause", "pause"]
        async with lock:  # back in use before the wait is over
            pass
        async with lock:
            await asyncio.sleep(0.2)
            assert received == ["unpause", "pause"], "never resumed while the model is held"
        await asyncio.sleep(0.3)
        assert received == ["unpause", "pause", "unpause"]
        await folding.stop()
        assert received[-1] == "pause" and not folding.folding
        server.close()
    run(go())


def test_a_missing_client_changes_nothing():
    async def go():
        folding = Folding(port=1, resume_after=0.01)
        lock = ModelLock(folding)
        async with lock:
            pass
        await asyncio.sleep(0.1)
        async with lock:
            pass
        await folding.stop()
    run(go())
