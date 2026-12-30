"""The standard Linux trash folder kept on each drive (freedesktop.org Trash spec).

File managers put deleted files in <drive>/.Trash-<uid>; this lists, restores and
empties it. Programs that delete directly (rm, for example) skip the trash, as on
any external disk.
"""
import os
import shutil
import time
from pathlib import Path
from urllib.parse import quote, unquote

from . import config as cf


def home(d):
    return cf.mountpoint(d) / f".Trash-{os.getuid()}"


def entries(d):
    """Newest first: dicts with name, origin (relative path), when, file, info."""
    out, base = [], home(d)
    try:
        infos = [f for f in os.listdir(base / "info") if f.endswith(".trashinfo")]
        present = {e.name: e for e in os.scandir(base / "files")}
    except FileNotFoundError:
        return out
    top = str(cf.mountpoint(d))
    for f in infos:
        key = f[:-len(".trashinfo")]
        if key not in present:
            continue
        origin, when = key, 0.0
        try:
            for line in (base / "info" / f).read_text(errors="replace").splitlines():
                k, _, v = line.partition("=")
                if k == "Path":
                    p = unquote(v)
                    p = os.path.normpath(p[len(top):] if p.startswith(top + "/") else p).lstrip("/")
                    if p and p != "." and ".." not in p.split("/"):
                        origin = p
                elif k == "DeletionDate":
                    when = time.mktime(time.strptime(v[:19], "%Y-%m-%dT%H:%M:%S"))
        except (OSError, ValueError):
            pass
        out.append(dict(name=os.path.basename(origin), origin=origin, when=when, dir=present[key].is_dir(),
                        file=base / "files" / key, info=base / "info" / f))
    return sorted(out, key=lambda e: -e["when"])


def restore(d, e):
    """Put it back. Never overwrites: a taken name gets " (restored)". Returns the new path."""
    want = cf.mountpoint(d) / e["origin"]
    want.parent.mkdir(parents=True, exist_ok=True)
    dst, i = want, 1
    while os.path.lexists(dst):
        dst = want.with_name(f"{want.stem} (restored{'' if i == 1 else f' {i}'}){want.suffix}")
        i += 1
    os.rename(e["file"], dst)
    e["info"].unlink(missing_ok=True)
    return dst


def put(d, path):
    """Move something on the drive to its trash."""
    path, top = Path(os.path.abspath(path)), cf.mountpoint(d)
    rel = path.relative_to(top)
    if rel.parts[:1] in ((), (home(d).name,)):
        raise ValueError("That cannot be moved to the trash.")
    if not os.path.lexists(path):
        raise FileNotFoundError(f"{path} does not exist")
    for x in ("files", "info"):
        (home(d) / x).mkdir(parents=True, exist_ok=True)
    key, i = path.name, 2
    while True:
        try:
            with open(home(d) / "info" / f"{key}.trashinfo", "x") as f:
                f.write(f"[Trash Info]\nPath={quote(str(rel))}\nDeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
            break
        except FileExistsError:
            key, i = f"{path.stem}.{i}{path.suffix}", i + 1
    try:
        os.rename(path, home(d) / "files" / key)
    except OSError:
        (home(d) / "info" / f"{key}.trashinfo").unlink(missing_ok=True)
        raise


def purge(e):
    """Delete for good."""
    if e["file"].is_dir() and not e["file"].is_symlink():
        shutil.rmtree(e["file"])
    else:
        e["file"].unlink(missing_ok=True)
    e["info"].unlink(missing_ok=True)


def auto_empty(d):
    """Only when the user picked a number of days. Unknown dates are never touched."""
    days, n = d.get("trash_days", 0), 0
    if days and os.path.ismount(cf.mountpoint(d)):
        for e in entries(d):
            if e["when"] and time.time() - e["when"] > days * 86400:
                purge(e)
                n += 1
    return n
