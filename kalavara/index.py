"""SQLite index: which file lives where inside which Telegram message."""
import gzip
import os
import posixpath
import sqlite3
import tempfile
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS node(
  path TEXT PRIMARY KEY, parent TEXT NOT NULL, dir INTEGER NOT NULL,
  size INTEGER NOT NULL DEFAULT 0, mtime INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS node_parent ON node(parent);
CREATE TABLE IF NOT EXISTS extent(
  path TEXT NOT NULL, pos INTEGER NOT NULL, len INTEGER NOT NULL,
  msg INTEGER NOT NULL, off INTEGER NOT NULL, PRIMARY KEY(path, pos));
CREATE INDEX IF NOT EXISTS extent_msg ON extent(msg);
CREATE TABLE IF NOT EXISTS dead(msg INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def norm(path):
    p = posixpath.normpath("/" + path.strip("/"))
    return "/" if p in ("/", "//", ".") else p


class Index:
    def __init__(self, file):
        self.file = str(file)
        self.db = sqlite3.connect(self.file)
        os.chmod(self.file, 0o600)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)
        self.dirty = False
        self.changed = 0.0
        if not self.get("/"):
            self.db.execute("INSERT INTO node VALUES('/','',1,0,?)", (int(time.time()),))
            self.db.commit()

    # -- reading
    def get(self, path):
        r = self.db.execute("SELECT path,dir,size,mtime FROM node WHERE path=?", (path,)).fetchone()
        return r and dict(path=r[0], dir=bool(r[1]), size=r[2], mtime=r[3])

    def children(self, path):
        q = "SELECT path,dir,size,mtime FROM node WHERE parent=?"
        return [dict(path=r[0], dir=bool(r[1]), size=r[2], mtime=r[3]) for r in self.db.execute(q, (path,))]

    def extents(self, path):
        return self.db.execute("SELECT pos,len,msg,off FROM extent WHERE path=? ORDER BY pos", (path,)).fetchall()

    def used(self):
        return self.db.execute("SELECT COALESCE(SUM(size),0) FROM node").fetchone()[0]

    def empty(self):
        return self.db.execute("SELECT COUNT(*) FROM node").fetchone()[0] <= 1

    def meta(self, k, v=None):
        if v is not None:
            with self.db:
                self.db.execute("REPLACE INTO meta VALUES(?,?)", (k, str(v)))
            return v
        r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r and r[0]

    # -- writing
    def _touch(self):
        self.dirty = True
        self.changed = time.time()

    def _drop(self, path):
        """Remove a path and everything under it; orphaned messages go to `dead`."""
        cond = "(path=? OR substr(path,1,?)=?)"
        a = (path, len(path) + 1, path + "/")
        msgs = [r[0] for r in self.db.execute(f"SELECT DISTINCT msg FROM extent WHERE {cond}", a)]
        self.db.execute(f"DELETE FROM extent WHERE {cond}", a)
        self.db.execute(f"DELETE FROM node WHERE {cond}", a)
        for m in msgs:
            self.db.execute("INSERT OR IGNORE INTO dead SELECT ? WHERE NOT EXISTS"
                            "(SELECT 1 FROM extent WHERE msg=?)", (m, m))

    def _parents(self, path):
        p = posixpath.dirname(path)
        while p != "/":
            self.db.execute("INSERT OR IGNORE INTO node VALUES(?,?,1,0,?)",
                            (p, posixpath.dirname(p), int(time.time())))
            p = posixpath.dirname(p)

    def put(self, path, size, mtime, extents):
        with self.db:
            self._drop(path)
            self._parents(path)
            self.db.execute("INSERT INTO node VALUES(?,?,0,?,?)", (path, posixpath.dirname(path), size, mtime))
            self.db.executemany("INSERT INTO extent VALUES(?,?,?,?,?)", [(path, *e) for e in extents])
            self.db.executemany("DELETE FROM dead WHERE msg=?", [(e[2],) for e in extents])
        self._touch()

    def mkdir(self, path):
        with self.db:
            self.db.execute("INSERT INTO node VALUES(?,?,1,0,?)", (path, posixpath.dirname(path), int(time.time())))
        self._touch()

    def delete(self, path):
        with self.db:
            self._drop(path)
        self._touch()

    def _tree(self, src):
        return self.db.execute("SELECT path FROM node WHERE path=? OR substr(path,1,?)=?",
                               (src, len(src) + 1, src + "/")).fetchall()

    def move(self, src, dst):
        with self.db:
            self._drop(dst)
            for (p,) in self._tree(src):
                n = dst + p[len(src):]
                self.db.execute("UPDATE node SET path=?,parent=? WHERE path=?", (n, posixpath.dirname(n), p))
                self.db.execute("UPDATE extent SET path=? WHERE path=?", (n, p))
        self._touch()

    def copy(self, src, dst):
        with self.db:
            self._drop(dst)
            for (p,) in self._tree(src):
                n = dst + p[len(src):]
                self.db.execute("INSERT INTO node SELECT ?,?,dir,size,mtime FROM node WHERE path=?",
                                (n, posixpath.dirname(n), p))
                self.db.execute("INSERT INTO extent SELECT ?,pos,len,msg,off FROM extent WHERE path=?", (n, p))
        self._touch()

    def dead(self):
        return [r[0] for r in self.db.execute("SELECT msg FROM dead")]

    def bury(self, msgs):
        with self.db:
            self.db.executemany("DELETE FROM dead WHERE msg=?", [(m,) for m in msgs])

    # -- snapshots
    def snapshot(self):
        with tempfile.TemporaryDirectory(dir=os.path.dirname(self.file)) as d:
            f = os.path.join(d, "s.db")
            out = sqlite3.connect(f)
            self.db.backup(out)
            out.execute("PRAGMA journal_mode=DELETE")
            out.close()
            with open(f, "rb") as fh:
                return gzip.compress(fh.read(), 6)

    def restore(self, blob):
        with tempfile.TemporaryDirectory(dir=os.path.dirname(self.file)) as d:
            f = os.path.join(d, "s.db")
            with open(f, "wb") as fh:
                fh.write(gzip.decompress(blob))
            src = sqlite3.connect(f)
            src.backup(self.db)
            src.close()
        self.db.execute("PRAGMA journal_mode=WAL")

    def close(self):
        self.db.close()
