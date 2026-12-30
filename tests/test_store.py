import asyncio, os, random, tempfile, unittest
from kalavara.index import Index
from kalavara.store import Store, MB
from kalavara.telegram import FolderBackend


async def src(data, step=100_000):
    for i in range(0, len(data), step):
        yield data[i:i + step]


class T(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.be = FolderBackend(self.t.name + "/tg")
        self.st = self.new("a")

    def new(self, n):
        return Store(Index(f"{self.t.name}/{n}.db"), self.be, 0.05, object_size=10 * MB)

    async def get(self, st, p, a=0, n=None):
        size = st.ix.get(p)["size"]
        return b"".join([c async for c in st.read(st.ix.extents(p), a, size - a if n is None else n)])

    async def test_all(self):
        st, small = self.st, {f"/d/{i}": os.urandom(random.randint(1, 5000)) for i in range(40)}
        await asyncio.gather(*[st.write(p, len(b), 5, src(b)) for p, b in small.items()])
        self.assertLessEqual(self.be.puts, 2)                      # packed
        big = os.urandom(27 * MB + 123)
        await st.write("/big", len(big), 7, src(big))
        self.assertEqual(len(st.ix.extents("/big")), 3)
        self.assertEqual(await self.get(st, "/big"), big)
        for _ in range(30):
            a = random.randrange(len(big)); n = random.randint(1, min(3 * MB, len(big) - a))
            self.assertEqual(await self.get(st, "/big", a, n), big[a:a + n])
        st.ix.move("/d", "/e"); st.ix.copy("/big", "/big2"); st.ix.delete("/big")
        self.assertEqual(st.ix.dead(), [])                          # copy still uses it
        await st.snapshot()
        await st.write("/late", 3, 9, src(b"abc"))                  # after the snapshot
        late = os.urandom(21 * MB)
        await st.write("/late-big", len(late), 9, src(late))
        # brand-new PC: only the channel exists
        n = self.new("b")
        self.assertEqual(await n.recover(), 43)
        self.assertEqual(await self.get(n, "/big2"), big)
        self.assertEqual(await self.get(n, "/late-big"), late)
        self.assertEqual(await self.get(n, "/late"), b"abc")
        for p, b in small.items():
            self.assertEqual(await self.get(n, "/e" + p[2:]), b)
        # deletes reach the channel only after a snapshot
        before = len(os.listdir(self.be.d))
        n.ix.delete("/big2")
        self.assertEqual(len(os.listdir(self.be.d)), before)
        await n.snapshot()
        self.assertLess(len(os.listdir(self.be.d)), before)
        # no snapshot at all: rebuild from footers
        async for m, _, cap in self.be.list():
            if "index" in cap: await self.be.delete([m])
        x = self.new("c")
        await x.recover()
        self.assertEqual(await self.get(x, "/late-big"), late)

    async def test_failed_upload_keeps_old_file(self):
        await self.st.write("/f", 3, 1, src(b"old"))
        with self.assertRaises(Exception):
            await self.st.write("/f", 20 * MB, 1, src(b"x" * MB))
        self.assertEqual(await self.get(self.st, "/f"), b"old")


unittest.main() if __name__ == "__main__" else None
