"""Telegram side: login, the private channel, and parallel block transfers."""
import asyncio
import hashlib
import logging
import os
import secrets

from telethon import TelegramClient, errors, functions, types, helpers

from .store import BLOCK, MB

log = logging.getLogger("kalavara.telegram")
TITLE = "Kalavara Drive"
ABOUT = "Private storage for the Kalavara app. Do not delete messages here. [kalavara-drive-v1]"


def client(cfg, session, updates=False):
    return TelegramClient(str(session), int(cfg["api_id"]), cfg["api_hash"], device_model="Linux PC",
                          app_version="Kalavara 0.1", flood_sleep_threshold=3600, request_retries=8,
                          connection_retries=None, retry_delay=3, receive_updates=updates)


async def find_or_create_channel(c):
    """Returns (channel id, access hash, already existed)."""
    async for d in c.iter_dialogs():
        e = d.entity
        if isinstance(e, types.Channel) and e.creator and e.title == TITLE:
            full = await c(functions.channels.GetFullChannelRequest(e))
            if "[kalavara-drive-v1]" in (full.full_chat.about or ""):
                return e.id, e.access_hash, True
    r = await c(functions.channels.CreateChannelRequest(title=TITLE, about=ABOUT, broadcast=True))
    e = r.chats[0]
    return e.id, e.access_hash, False


class Backend:
    def __init__(self, c, channel_id, access_hash):
        self.c = c
        self.peer = types.InputPeerChannel(int(channel_id), int(access_hash))
        self.up = asyncio.Semaphore(8)
        self.down = asyncio.Semaphore(16)
        self.docs = {}

    async def put(self, chunks, size, caption):
        """Upload an async iterator of 512 KiB blocks, several in flight."""
        fid, total = helpers.generate_random_long(), -(-size // BLOCK)
        big, md5 = size > 10 * MB, hashlib.md5()
        running, n = set(), 0

        async def send(i, data):
            try:
                req = functions.upload.SaveBigFilePartRequest(fid, i, total, data) if big else \
                    functions.upload.SaveFilePartRequest(fid, i, data)
                for attempt in range(6):
                    try:
                        if await self.c(req):
                            return
                    except (ConnectionError, asyncio.TimeoutError, errors.ServerError):
                        if attempt == 5:
                            raise
                    await asyncio.sleep(2 ** attempt)
                raise IOError("Telegram refused a block")
            finally:
                self.up.release()
        try:
            async for data in chunks:
                if not big:
                    md5.update(data)
                await self.up.acquire()
                running.add(asyncio.ensure_future(send(n, data)))
                n += 1
                done = {t for t in running if t.done()}
                running -= done
                for t in done:
                    t.result()
            await asyncio.gather(*running)
        except BaseException:
            for t in running:
                t.cancel()
            await asyncio.gather(*running, return_exceptions=True)
            raise
        if n != total:
            raise IOError("block count mismatch")
        name = secrets.token_hex(12) + ".bin"
        handle = types.InputFileBig(fid, total, name) if big else types.InputFile(fid, total, name, md5.hexdigest())
        msg = await self.c.send_file(self.peer, handle, caption=caption, force_document=True, silent=True,
                                     parse_mode=None, attributes=[types.DocumentAttributeFilename(name)])
        return msg.id

    async def _doc(self, msg, fresh=False):
        if fresh or msg not in self.docs:
            m = await self.c.get_messages(self.peer, ids=msg)
            if not m or not m.document:
                raise IOError(f"message {msg} is missing from the channel")
            if len(self.docs) > 5000:
                self.docs.clear()
            self.docs[msg] = m.document
        return self.docs[msg]

    async def block(self, msg, n):
        async with self.down:
            for attempt in range(5):
                try:
                    doc = await self._doc(msg, fresh=attempt > 0)
                    if n * BLOCK >= doc.size:
                        return b""
                    async for c in self.c.iter_download(doc, offset=n * BLOCK, limit=1, request_size=BLOCK,
                                                        chunk_size=BLOCK, file_size=doc.size, dc_id=doc.dc_id):
                        return bytes(c)
                    raise IOError("empty answer")
                except (errors.RPCError, ConnectionError, asyncio.TimeoutError, IOError):
                    if attempt == 4:
                        raise
                    await asyncio.sleep(2 ** attempt)

    async def delete(self, msgs):
        for i in range(0, len(msgs), 100):
            await self.c.delete_messages(self.peer, msgs[i:i + 100])

    async def list(self):
        async for m in self.c.iter_messages(self.peer, reverse=True):
            if m.document and m.message:
                yield m.id, m.document.size, m.message


class FolderBackend:
    """Same interface on a local folder. Used by the tests only."""
    def __init__(self, folder, delay=0.0):
        self.d, self.delay, self.puts = str(folder), delay, 0
        os.makedirs(self.d, exist_ok=True)
        ids = [int(f.split(".")[0]) for f in os.listdir(self.d) if f.endswith(".bin")]
        self.n = max(ids, default=0)

    async def put(self, chunks, size, caption):
        data = b"".join([c async for c in chunks])
        assert len(data) == size, (len(data), size)
        await asyncio.sleep(self.delay)
        self.n += 1
        self.puts += 1
        n = self.n
        with open(f"{self.d}/{n}.bin", "wb") as f:
            f.write(data)
        with open(f"{self.d}/{n}.txt", "w") as f:
            f.write(caption)
        return n

    async def block(self, msg, n):
        await asyncio.sleep(self.delay)
        with open(f"{self.d}/{msg}.bin", "rb") as f:
            f.seek(n * BLOCK)
            return f.read(BLOCK)

    async def delete(self, msgs):
        for m in msgs:
            for e in ("bin", "txt"):
                if os.path.exists(f"{self.d}/{m}.{e}"):
                    os.remove(f"{self.d}/{m}.{e}")

    async def list(self):
        for m in sorted(int(f[:-4]) for f in os.listdir(self.d) if f.endswith(".txt")):
            with open(f"{self.d}/{m}.txt") as f:
                yield m, os.path.getsize(f"{self.d}/{m}.bin"), f.read()
