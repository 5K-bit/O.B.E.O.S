"""Let O.B.E.O.S. inside WSL use the Ollama that is already running on Windows.

WSL cannot reach a Windows program that listens only on 127.0.0.1. This listens on Linux's own
127.0.0.1 and carries each connection through a Windows Python started over WSL interop, so there is
no WSL setting to change and nothing is opened to the network. Only the standard library is used.

    python3 tools/windows_model_link.py /mnt/c/path/to/python.exe
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib

LINUX_PORT = 11435
WINDOWS_PORT = 11434

# Runs on Windows: joins this process's stdin and stdout to Ollama.
WINDOWS_SIDE = """
import os, socket, sys, threading
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])), 10)
s.settimeout(None)
def send():
    while True:
        data = os.read(0, 65536)
        if not data:
            break
        s.sendall(data)
    os._exit(0)
threading.Thread(target=send, daemon=True).start()
while True:
    data = s.recv(65536)
    if not data:
        break
    while data:
        data = data[os.write(1, data):]
os._exit(0)
"""


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()


async def carry(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, command: list[str]) -> None:
    """Carry one connection until either side closes it, then close the other."""
    process = None
    copies: list[asyncio.Task] = []
    try:
        process = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
        )
        copies = [
            asyncio.create_task(_copy(reader, process.stdin)),
            asyncio.create_task(_copy(process.stdout, writer)),
        ]
        await asyncio.wait(copies, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for copy in copies:
            copy.cancel()
        await asyncio.gather(*copies, return_exceptions=True)
        writer.close()
        if process is not None:
            # Closing stdin ends the Windows side, which makes Ollama stop an abandoned reply.
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()


async def serve(windows_python: str, port: int, windows_port: int) -> None:
    command = [windows_python, "-I", "-c", WINDOWS_SIDE, str(windows_port)]
    server = await asyncio.start_server(lambda r, w: carry(r, w, command), "127.0.0.1", port)
    async with server:
        await server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("windows_python", help="a Windows python.exe, as a /mnt/... path")
    parser.add_argument("--port", type=int, default=LINUX_PORT)
    parser.add_argument("--windows-port", type=int, default=WINDOWS_PORT)
    args = parser.parse_args()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(serve(args.windows_python, args.port, args.windows_port))


if __name__ == "__main__":
    main()
