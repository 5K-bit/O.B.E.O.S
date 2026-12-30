import asyncio
import contextlib
import importlib.util
import sys
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "windows_model_link", Path(__file__).resolve().parents[1] / "tools" / "windows_model_link.py"
)
link = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(link)


def test_replies_stream_through_and_hanging_up_reaches_the_model():
    async def scenario():
        hung_up = asyncio.Event()

        async def model(reader, writer):
            question = await reader.readexactly(200_000)
            writer.write(b"first")
            await writer.drain()
            assert await reader.readexactly(4) == b"more"
            writer.write(question[::-1])
            await writer.drain()
            with contextlib.suppress(ConnectionResetError):  # how Windows reports a hang-up
                await reader.read()
            hung_up.set()
            writer.close()

        ollama = await asyncio.start_server(model, "127.0.0.1", 0)
        command = [sys.executable, "-I", "-c", link.WINDOWS_SIDE, str(ollama.sockets[0].getsockname()[1])]
        front = await asyncio.start_server(lambda r, w: link.carry(r, w, command), "127.0.0.1", 0)
        reader, writer = await asyncio.open_connection(*front.sockets[0].getsockname())
        question = bytes(range(250)) * 800
        writer.write(question)
        assert await reader.readexactly(5) == b"first"  # arrives while the reply is still open
        writer.write(b"more")
        assert await reader.readexactly(len(question)) == question[::-1]
        writer.close()
        await hung_up.wait()
        front.close()
        ollama.close()

    asyncio.run(asyncio.wait_for(scenario(), 30))
