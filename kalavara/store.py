"""Turns files into Telegram messages and back.

Every message ("object") is: payload + JSON footer. The caption says where the
footer starts, so the drive can be rebuilt from the channel alone:
    kv1 obj <footer offset>
    kv1 index <sequence number>
"""
import asyncio
import collections
import json
import logging
import time
import uuid

log = logging.getLogger("kalavara.store")
MB = 1024 * 1024
BLOCK = 512 * 1024          # Telegram's largest request
OBJECT = 1024 * MB          # payload per message; the hard cap is 2000 MiB
SMALL = 8 * MB              # files up to this size are packed together
PACK = 64 * MB
PACK_WAIT = 0.4             # seconds to wait for more small files
READ_AHEAD = 8


async def rechunk(source, size):
    """Re-slice an async byte iterator into exact `size` pieces."""
    buf = bytearray()
    async for c in source:
        buf += c
        while len(buf) >= size:
            yield bytes(buf[:size])
            del buf[:size]
    if buf:
        yield bytes(buf)


class Short(Exception):
    """The client stopped sending before the promised size."""


class Store:
    def __init__(self, index, backend, pack_wait=PACK_WAIT, object_size=OBJECT):
        self.ix, self.be = index, backend
        self.pack_wait, self.object_size = pack_wait, object_size
        self.queue, self.queued, self.timer = [], 0, None
        self.big = asyncio.Semaphore(3)
        self.blocks = collections.OrderedDict()
        self.loading = {}
        self.snap_lock = asyncio.Lock()
        self.tasks = set()

    def _spawn(self, coro):
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        return t

    # -- writing
    async def write(self, path, size, mtime, source):
        if size == 0:
            async for _ in source:
                pass
            self.ix.put(path, 0, mtime, [])
        elif size <= SMALL:
            data = bytearray()
            async for c in source:
                data += c
            if len(data) != size:
                raise Short(path)
            msg, off = await self._pack(path, mtime, bytes(data))
            self.ix.put(path, size, mtime, [(0, size, msg, off)])
        else:
            async with self.big:
                await self._write_big(path, size, mtime, source)

    async def _write_big(self, path, size, mtime, source):
        up = uuid.uuid4().hex
        it = rechunk(source, BLOCK)
        extents, pos = [], 0
        try:
            while pos < size:
                n = min(self.object_size, size - pos)
                foot = json.dumps([dict(p=path, t=mtime, s=size, pos=pos, len=n, off=0, up=up)]).encode()

                async def body():
                    left = n
                    while left:
                        c = await anext(it, None)
                        if c is None or len(c) > left:
                            raise Short(path)
                        left -= len(c)
                        yield c
                    yield foot
                msg = await self.be.put(rechunk(body(), BLOCK), n + len(foot), f"kv1 obj {n}")
                extents.append((pos, n, msg, 0))
                pos += n
        except BaseException:
            if extents:
                self._spawn(self.be.delete([e[2] for e in extents]))
            raise
        self.ix.put(path, size, mtime, extents)

    async def _pack(self, path, mtime, data):
        """Group commit: many small files share one message. Returns once stored."""
        fut = asyncio.get_running_loop().create_future()
        self.queue.append((path, mtime, data, fut))
        self.queued += len(data)
        if self.timer:
            self.timer.cancel()
        if self.queued >= PACK:
            self._flush()
        else:
            self.timer = asyncio.get_running_loop().call_later(self.pack_wait, self._flush)
        return await fut

    def _flush(self):
        items, self.queue, self.queued = self.queue, [], 0
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if items:
            self._spawn(self._send_pack(items))

    async def _send_pack(self, items):
        try:
            off, foot, blob = 0, [], bytearray()
            for path, mtime, data, _ in items:
                foot.append(dict(p=path, t=mtime, s=len(data), pos=0, len=len(data), off=off))
                blob += data
                off += len(data)
            blob += json.dumps(foot).encode()

            async def body():
                for i in range(0, len(blob), BLOCK):
                    yield bytes(blob[i:i + BLOCK])
            msg = await self.be.put(body(), len(blob), f"kv1 obj {off}")
            for f, it in zip(foot, items):
                if not it[3].done():
                    it[3].set_result((msg, f["off"]))
        except BaseException as e:
            for it in items:
                if not it[3].done():
                    it[3].set_exception(e if isinstance(e, Exception) else RuntimeError("stopped"))

    # -- reading
    async def _block(self, msg, n):
        key = (msg, n)
        if key in self.blocks:
            self.blocks.move_to_end(key)
            return self.blocks[key]
        if key not in self.loading:
            async def load():
                try:
                    data = await self.be.block(msg, n)
                    self.blocks[key] = data
                    while len(self.blocks) > 128:
                        self.blocks.popitem(last=False)
                    return data
                finally:
                    self.loading.pop(key, None)
            self.loading[key] = self._spawn(load())
        return await asyncio.shield(self.loading[key])

    async def read(self, extents, start, length):
        """Yield `length` bytes from `start`, fetching several blocks at once."""
        plan = []
        end = start + length
        for pos, ln, msg, off in extents:
            a, b = max(start, pos), min(end, pos + ln)
            while a < b:
                at = off + a - pos
                n, skip = divmod(at, BLOCK)
                take = min(BLOCK - skip, b - a)
                plan.append((msg, n, skip, take))
                a += take
        window, ahead, i = collections.deque(), 2, 0
        try:
            while i < len(plan) or window:
                while i < len(plan) and len(window) < ahead:
                    window.append((plan[i], asyncio.ensure_future(self._block(*plan[i][:2]))))
                    i += 1
                (m, n, skip, take), task = window[0]
                data = await task
                window.popleft()
                piece = data[skip:skip + take]
                if len(piece) != take:
                    raise IOError(f"message {m} is damaged or missing")
                yield piece
                ahead = min(READ_AHEAD, ahead + 1)
        finally:
            for _, t in window:
                t.cancel()

    async def _all(self, msg, start, end):
        return b"".join([c async for c in self.read([(0, end, msg, 0)], start, end - start)])

    # -- index backup and recovery
    async def snapshot(self):
        """Upload the index, then really delete messages nothing refers to."""
        async with self.snap_lock:
            dead = self.ix.dead()
            seq = int(self.ix.meta("seq") or 0) + 1
            self.ix.meta("seq", seq)
            self.ix.dirty = False
            try:
                blob = self.ix.snapshot()

                async def body():
                    for i in range(0, len(blob), BLOCK):
                        yield blob[i:i + BLOCK]
                msg = await self.be.put(body(), len(blob), f"kv1 index {seq}")
            except BaseException:
                self.ix.dirty = True
                raise
            keep = json.loads(self.ix.meta("snaps") or "[]") + [msg]
            old, keep = keep[:-3], keep[-3:]
            self.ix.meta("snaps", json.dumps(keep))
            still = set(self.ix.dead())
            gone = [m for m in dead if m in still]
            if gone or old:
                await self.be.delete(gone + old)
                self.ix.bury(gone)

    async def keep_snapshots(self, quiet=60, longest=600):
        last = time.time()
        while True:
            await asyncio.sleep(min(5, quiet))
            now = time.time()
            if not self.ix.dirty:
                last = now
            elif now - self.ix.changed >= quiet or now - last >= longest:
                try:
                    await self.snapshot()
                    last = time.time()
                except Exception:
                    log.exception("index backup failed, will retry")
                    await asyncio.sleep(30)

    async def recover(self):
        """Rebuild the index from the channel. Returns number of files."""
        objs, snaps = [], []
        async for msg, size, caption in self.be.list():
            w = caption.split()
            if len(w) == 3 and w[0] == "kv1":
                if w[1] == "obj":
                    objs.append((msg, size, int(w[2])))
                elif w[1] == "index":
                    snaps.append((int(w[2]), msg, size))
        base = 0
        for seq, msg, size in sorted(snaps, reverse=True):
            try:
                self.ix.restore(await self._all(msg, 0, size))
                base = msg
                self.ix.meta("seq", seq)
                self.ix.meta("snaps", json.dumps([m for _, m, _ in sorted(snaps)][-3:]))
                break
            except Exception:
                log.exception("index copy %s is unreadable, trying an older one", seq)
        known = {r[0] for r in self.ix.db.execute("SELECT msg FROM extent UNION SELECT msg FROM dead")}
        parts = collections.defaultdict(list)
        for msg, size, foot in sorted(objs):
            # Uploads that finished around the snapshot may have a lower id than it.
            if msg in known:
                continue
            for f in json.loads(await self._all(msg, foot, size)):
                if msg < base and self.ix.get(f["p"]):
                    continue
                key = f.get("up") or (msg, f["p"])
                parts[key].append((f["pos"], f["len"], msg, f["off"]))
                if sum(p[1] for p in parts[key]) == f["s"]:
                    self.ix.put(f["p"], f["s"], f["t"], sorted(parts.pop(key)))
        return self.ix.db.execute("SELECT COUNT(*) FROM node WHERE dir=0").fetchone()[0]
