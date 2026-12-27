"""TCP relay between HUD's control process and the closed networks.

`main` is on the `default` network only. This container joins all three and listens on `default` alone, so the
agent's workstation cannot reach it and never shares a network with the control channel.
"""

import asyncio
import socket

ROUTES = {2222: ("agent", 22), 8090: ("ward-admin", 8090), 8091: ("verifier", 8090)}


async def pump(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        writer.write_eof()
    except OSError:
        writer.close()


def route(target):
    async def accept(reader, writer):
        try:
            far_reader, far_writer = await asyncio.open_connection(*target)
        except OSError:
            writer.close()
            return
        await asyncio.gather(pump(reader, far_writer), pump(far_reader, writer))
        far_writer.close()
        writer.close()

    return accept


async def main():
    own = socket.gethostbyname("gate-control")  # this name exists on `default` only; `gate` is known on every network
    servers = [await asyncio.start_server(route(target), own, port) for port, target in ROUTES.items()]
    await asyncio.gather(*(server.serve_forever() for server in servers))


asyncio.run(main())
