"""The background service between rclone and Telegram."""
import asyncio
import logging
import os
import signal
import socket

from aiohttp import web

from . import config as cf
from .dav import make_app
from .index import Index
from .store import Store
from .telegram import Backend, FolderBackend, client


def notify(msg):
    a = os.environ.get("NOTIFY_SOCKET")
    if a:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(msg.encode(), "\0" + a[1:] if a[0] == "@" else a)


async def serve():
    cf.setup()
    cfg = cf.load(cf.TG, None)
    if not cfg:
        raise SystemExit("Telegram is not set up yet.")
    ix, c = Index(cf.INDEX), None
    if cfg.get("test_folder"):
        be = FolderBackend(cfg["test_folder"], cfg.get("test_delay", 0))
    else:
        c = client(cfg, cf.SESSION)
        await c.connect()
        if not await c.is_user_authorized():
            print("Telegram signed this PC out. Sign in again from Kalavara.", flush=True)
            raise SystemExit(78)        # systemd: do not keep retrying
        be = Backend(c, cfg["channel"], cfg["hash"])
    store = Store(ix, be)
    if ix.meta("ready") != "1":
        notify("EXTEND_TIMEOUT_USEC=3600000000")
        n = await store.recover()
        ix.meta("ready", "1")
        logging.info("index ready, %d files", n)
    runner = web.AppRunner(make_app(store, cfg["token"]), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", cfg["port"]).start()
    stop = asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(s, stop.set)
    keeper = asyncio.ensure_future(store.keep_snapshots())
    notify("READY=1")
    await stop.wait()
    keeper.cancel()
    await runner.cleanup()
    if ix.dirty:
        try:
            await asyncio.wait_for(store.snapshot(), 60)
        except Exception:
            logging.exception("last index backup failed; the local index is intact")
    if c:
        await c.disconnect()
    ix.close()


def main():
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    asyncio.run(serve())
