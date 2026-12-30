"""Files that were waiting to upload when the drive stopped.

rclone uploads these itself after a restart, but until its issue 9876 is fixed they then read
as empty, and adding to one drops its old content. So before mounting we take them out of
rclone's cache, and once the drive is up we copy them back in like any other new file.
"""
import configparser
import json
import os
import shutil
import time

from . import config as cf

PART = ".kalavara-part"


def shelf(d):
    return cf.CACHE / d["id"] / "recover"


def waiting(d):
    return sum(len(f) for _, _, f in os.walk(shelf(d)))


def _root(d):
    """rclone names its cache folders after the storage and the path in it."""
    c = configparser.RawConfigParser()
    c.read(cf.remote_file(d["id"]))
    return "drive" if c["drive"]["type"] == "crypt" else "base/" + c["drive"]["remote"].partition(":")[2].strip("/")


def _whole(j):
    """False if parts of the file were never downloaded; only rclone can fill those in."""
    end = 0
    for r in sorted(j.get("Rs") or [], key=lambda r: r["Pos"]):
        if r["Pos"] > end:
            return False
        end = max(end, r["Pos"] + r["Size"])
    return end >= j["Size"]


def take(d):
    """Before mounting. Returns files left to rclone, which must be opened before it uploads them."""
    base, left = cf.CACHE / d["id"], []
    metas, datas = base / "vfsMeta" / _root(d), base / "vfs" / _root(d)
    for folder, _, names in os.walk(metas):
        for n in names:
            meta = os.path.join(folder, n)
            rel = os.path.relpath(meta, metas)
            try:
                with open(meta) as f:
                    j = json.load(f)
            except ValueError:
                continue
            data, keep = datas / rel, shelf(d) / rel
            if not j.get("Dirty"):
                continue
            if n.endswith(PART):            # our own unfinished copy; the original is on the shelf
                data.unlink(missing_ok=True)
            elif data.exists():
                if not _whole(j):
                    left.append(rel)
                    continue
                keep.parent.mkdir(parents=True, exist_ok=True)
                os.replace(data, keep)
            elif not keep.exists():
                continue
            os.unlink(meta)
    return left


def give_back(d, left=(), mounted=os.path.ismount):
    """After mounting. Safe to interrupt: a file leaves the shelf only once the drive has it."""
    mp = cf.mountpoint(d)
    for _ in range(36000):
        if mounted(mp):
            break
        time.sleep(.1)
    for rel in left:
        try:
            open(mp / rel, "rb").close()
        except OSError:
            pass
    while todo := [os.path.join(f, n) for f, _, names in os.walk(shelf(d)) for n in names]:
        for src in sorted(todo):
            dst = mp / os.path.relpath(src, shelf(d))
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                st = os.stat(src)
                part = dst.with_name(dst.name + PART)
                shutil.copyfile(src, part)
                os.utime(part, ns=(st.st_mtime_ns, st.st_mtime_ns))
                if dst.exists() and dst.stat().st_mtime > st.st_mtime + 1:      # changed meanwhile: keep both
                    i, first = 1, dst
                    while dst.exists():
                        dst = first.with_name(f"{first.stem} (recovered{'' if i == 1 else f' {i}'}){first.suffix}")
                        i += 1
                os.replace(part, dst)
                os.unlink(src)
            except OSError as e:
                if not mounted(mp):
                    return
                print(f"{dst.name}: {e}; trying again", flush=True)
                time.sleep(5)
    shutil.rmtree(shelf(d), ignore_errors=True)
