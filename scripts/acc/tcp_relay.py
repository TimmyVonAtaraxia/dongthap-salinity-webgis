"""Local TCP relay 127.0.0.1:<listen> -> 127.0.0.1:<target>, used only to simulate losing the acceptance database.

The acceptance app on port 8016 connects to dongthap_gis_acc through this relay. Stopping the relay cuts that
connection without touching the shared PostgreSQL server, other databases or any role.

    python scripts/acc/tcp_relay.py --listen 55433 --target 5432
"""
import argparse
import asyncio


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        writer.close()


async def main(listen, target):
    async def handle(client_reader, client_writer):
        try:
            server_reader, server_writer = await asyncio.open_connection("127.0.0.1", target)
        except OSError:
            client_writer.close()
            return
        await asyncio.gather(pipe(client_reader, server_writer), pipe(server_reader, client_writer))

    server = await asyncio.start_server(handle, "127.0.0.1", listen)
    print(f"relay 127.0.0.1:{listen} -> 127.0.0.1:{target}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen", type=int, required=True)
    parser.add_argument("--target", type=int, required=True)
    args = parser.parse_args()
    asyncio.run(main(args.listen, args.target))
