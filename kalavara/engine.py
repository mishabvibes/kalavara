"""Connect, eject, status, backup. rclone does the mounting; systemd keeps it alive."""
import http.client
import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

from . import config as cf, recover

GB = 1024 ** 3
FUSERMOUNT = shutil.which("fusermount3") or shutil.which("fusermount") or "/usr/bin/fusermount3"


def sh(*a, check=False, timeout=60):
    return subprocess.run([str(x) for x in a], capture_output=True, text=True, check=check, timeout=timeout)


def ctl(*a, **k):
    return sh("systemctl", "--user", *a, **k)


def unit(d):
    return f"kalavara-drive@{d['id']}.service"


def is_mounted(path):
    p = str(path).replace("\\", "\\134").replace(" ", "\\040")
    with open("/proc/self/mountinfo") as f:
        return any(line.split()[4] == p for line in f)


def clear_stale(path):
    if is_mounted(path):
        sh(FUSERMOUNT, "-uz", path)


def prepare():
    """First run of a packaged copy: switch on the hourly backup; an AppImage also adds its services."""
    img = os.environ.get("APPIMAGE")
    if img:
        units = Path(os.environ.get("XDG_CONFIG_HOME", cf.HOME / ".config")) / "systemd/user"
        units.mkdir(parents=True, exist_ok=True)
        changed = False
        start = '"' + img.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'
        for f in (Path(__file__).resolve().parent.parent / "units").iterdir():
            text = f.read_text().replace("@BIN@", start)
            if not (units / f.name).exists() or (units / f.name).read_text() != text:
                (units / f.name).write_text(text)
                changed = True
        if changed:
            ctl("daemon-reload")
    if ctl("is-enabled", "kalavara-backup.timer").returncode:
        ctl("enable", "--now", "kalavara-backup.timer")


# -- mounting -----------------------------------------------------------------
def mount_args(d):
    tg = d["type"] == "telegram"
    a = [cf.RCLONE, "mount", "drive:", cf.mountpoint(d), "--config", cf.remote_file(d["id"]),
         "--cache-dir", cf.CACHE / d["id"], "--volname", d["name"], "--devname", "Kalavara:" + d["id"],
         # The local cache is what makes it feel like an SSD.
         "--vfs-cache-mode", "full", "--vfs-cache-max-size", f"{d['cache_gb']}G",
         "--vfs-cache-max-age", "720h", "--vfs-cache-min-free-space", "10G", "--vfs-write-back", "3s",
         "--vfs-fast-fingerprint", "--vfs-read-ahead", "64M", "--buffer-size", "16M",
         "--vfs-read-chunk-size", "8M", "--vfs-read-chunk-streams", "4", "--vfs-refresh",
         "--attr-timeout", "10s", "--dir-cache-time", "720h" if tg else "5m",
         "--umask", "077", "--log-level", "NOTICE",
         "--rc", "--rc-addr", f"unix://{sock(d)}", "--rc-no-auth"]
    # 32 uploads at once lets the bridge pack many small files in one message.
    a += ["--transfers", "32", "--timeout", "0"] if tg else ["--transfers", "8"]
    if d.get("limit"):
        a += ["--bwlimit", f"{d['limit']}:off"]
    return [str(x) for x in a]


def mount_env():
    """Mount as type fuse.rclone-kalavara instead of fuse.rclone.

    COSMIC Files deletes for good on "fuse.rclone" but uses the drive's trash on types it
    does not list as remote. rclone has no option for this, so a tiny fusermount3 wrapper
    placed first in its PATH changes that one word. The name must
    still contain "rclone": rclone looks for it before unmounting on exit.
    """
    d = cf.DATA / "shim"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("fusermount3", "fusermount"):
        tmp = d / f".{name}.{os.getpid()}"
        tmp.write_text('#!/bin/sh\nfor a; do shift; case $a in *subtype=rclone*) '
                       'a="${a%%subtype=rclone*}subtype=rclone-kalavara${a#*subtype=rclone}";; esac; set -- "$@" "$a"; done\n'
                       f'exec {FUSERMOUNT} "$@"\n')
        tmp.chmod(0o700)
        tmp.replace(d / name)
    return dict(os.environ, PATH=f"{d}:{os.environ.get('PATH', '/usr/bin:/bin')}")


def sock(d):
    return cf.RUN / f"{d['id']}.sock"


def exec_mount(id):
    """Runs inside the systemd unit and becomes rclone."""
    cf.setup()
    d = cf.drive(id)
    mp = cf.mountpoint(d)
    clear_stale(mp)
    mp.mkdir(exist_ok=True)
    if any(mp.iterdir()):
        raise SystemExit(f"{mp} has files in it already; move them away first.")
    sock(d).unlink(missing_ok=True)
    if d["type"] == "telegram":
        ctl("start", "kalavara-telegram.service", check=True, timeout=3600)
    left = recover.take(d)
    if (left or recover.waiting(d)) and os.fork() == 0:
        try:
            recover.give_back(d, left, is_mounted)
        finally:
            os._exit(0)
    args = mount_args(d)
    os.execve(args[0], args, mount_env())


def connect(d):
    ctl("reset-failed", unit(d))
    r = ctl("start", unit(d), timeout=3600)
    if r.returncode:
        reason = why(d)
        ctl("stop", unit(d))
        raise RuntimeError(reason)
    ctl("enable" if d.get("auto", True) else "disable", unit(d))


def eject(d, force=False):
    if not force and pending(d):
        raise Busy("Files are still uploading.")
    mp = cf.mountpoint(d)
    if not force and is_mounted(mp) and sh(FUSERMOUNT, "-u", mp).returncode and is_mounted(mp):
        raise RuntimeError("A program is still using this drive. Close its files and folders, then eject again.")
    ctl("stop", unit(d), timeout=120)
    clear_stale(cf.mountpoint(d))
    if is_mounted(cf.mountpoint(d)):
        raise RuntimeError("The drive is still in use.")
    try:
        cf.mountpoint(d).rmdir()
    except OSError:
        pass


class Busy(Exception):
    pass


def why(d):
    r = sh("journalctl", "--user", "-u", unit(d), "-n", "6", "-o", "cat", "--no-pager")
    lines = [x for x in r.stdout.splitlines() if "systemd" not in x and x.strip()]
    return "Could not connect.\n" + "\n".join(lines[-4:])


# -- status -------------------------------------------------------------------
class _Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=5)
        self.p = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.p)


def rc(d, cmd, **args):
    c = _Unix(sock(d))
    try:
        c.request("POST", "/" + cmd, json.dumps(args), {"Content-Type": "application/json"})
        r = c.getresponse()
        body = json.loads(r.read() or b"{}")
        if r.status != 200:
            raise RuntimeError(body.get("error", r.status))
        return body
    finally:
        c.close()


def status(d):
    """Never blocks on the network: only asks the local rclone process."""
    s = dict(on=is_mounted(cf.mountpoint(d)), uploading=0, queued=0, cached=0, speed=0, errors=0, files=[],
             full=False)
    if not s["on"]:
        return s
    try:
        v = rc(d, "vfs/stats").get("diskCache", {})
        q = rc(d, "vfs/queue").get("queue") or []
        t = rc(d, "core/stats")
        s.update(uploading=v.get("uploadsInProgress", 0), queued=v.get("uploadsQueued", 0),
                 cached=v.get("bytesUsed", 0), errors=v.get("erroredFiles", 0), full=v.get("outOfSpace", False),
                 files=[(x["name"], x["size"], x["uploading"], x["tries"]) for x in q])
        s["speed"] = sum(x.get("speedAvg") or 0 for x in t.get("transferring") or [])
    except (OSError, RuntimeError, ValueError):
        s["on"] = is_mounted(cf.mountpoint(d))
        s["quiet"] = True
    return s


def pending(d):
    s = status(d)
    if s.get("quiet"):
        return 1        # unknown: do not promise it is safe
    return max(s["uploading"] + s["queued"], len(s["files"])) + recover.waiting(d)


def usage(d):
    try:
        u = shutil.disk_usage(cf.mountpoint(d))
        return u.used, u.total
    except OSError:
        return 0, 0


def set_limit(d, limit):
    d["limit"] = limit
    cf.save_drive(d)
    if is_mounted(cf.mountpoint(d)):
        rc(d, "core/bwlimit", rate=f"{limit}:off" if limit else "off")


# -- adding -------------------------------------------------------------------
def rclone(d, *a, timeout=60):
    return sh(cf.RCLONE, *a, "--config", cf.remote_file(d["id"]), timeout=timeout)


def add(name, type, base, path="", passphrase=None, cache_gb=20):
    """Save a drive and prove it works before keeping it."""
    d = dict(id=cf.new_id(name), name=cf.check_name(name), type=type, cache_gb=cache_gb, auto=True, limit="",
             encrypted=bool(passphrase), backups=[])
    try:
        cf.write_remote(d["id"], base, path, passphrase)
        rclone(d, "mkdir", "drive:")
        r = rclone(d, "lsf", "drive:", "--contimeout", "15s", "--retries", "1", "--low-level-retries", "2")
        if r.returncode:
            raise RuntimeError("The storage did not accept these details.\n" + r.stderr.strip()[-400:])
        if passphrase and not r.stdout.strip() and rclone(d, "lsf", f"base:{path}").stdout.strip():
            raise RuntimeError("This drive already has files, but the passphrase does not open them.")
    except BaseException:
        cf.remote_file(d["id"]).unlink(missing_ok=True)
        raise
    cf.save_drive(d)
    return d


def oauth(id, kind, extra=()):
    """Opens the browser for Google Drive, OneDrive or Dropbox. Returns the signed-in remote."""
    import configparser
    f = cf.CONF / "remotes" / f".{id}.login"
    f.unlink(missing_ok=True)
    try:
        r = sh(cf.RCLONE, "config", "create", "base", kind, *extra, "--config", f, timeout=600)
        c = configparser.RawConfigParser()
        c.optionxform = str
        c.read(f)
        if r.returncode or not c.has_option("base", "token"):
            raise RuntimeError("Sign-in did not finish.\n" + r.stderr.strip()[-300:])
        return dict(c["base"])
    finally:
        f.unlink(missing_ok=True)


def remove(d):
    """Forget the drive on this PC. Nothing in the cloud is deleted."""
    eject(d)
    ctl("disable", unit(d))
    cf.forget_drive(d["id"])
    shutil.rmtree(cf.CACHE / d["id"], ignore_errors=True)


# -- folder backup ------------------------------------------------------------
def backup(d, log=print):
    ok = True
    for src in d.get("backups", []):
        p = Path(src)
        if not p.is_dir():
            log(f"skipped {src}: folder not found")
            ok = False
            continue
        if d["type"] == "telegram":
            ctl("start", "kalavara-telegram.service")
        r = rclone(d, "copy", p, f"drive:Backup/{p.name}", "--transfers", "16" if d["type"] == "telegram" else "8",
                   "--skip-links", "--backup-dir", f"drive:Backup/.old/{time.strftime('%Y-%m-%d')}/{p.name}",
                   "--log-level", "ERROR", timeout=None)
        log(f"{src}: " + ("backed up" if r.returncode == 0 else r.stderr.strip()[-400:]))
        ok = ok and r.returncode == 0
        if is_mounted(cf.mountpoint(d)):
            try:
                rc(d, "vfs/forget")
            except (OSError, RuntimeError):
                pass
    return ok


# -- search -------------------------------------------------------------------
def search(text, stop=lambda: False, limit=300):
    words, n = text.lower().split(), 0
    for d in cf.drives():
        if not is_mounted(cf.mountpoint(d)):
            continue
        for root, dirs, files in os.walk(cf.mountpoint(d)):
            if stop():
                return
            dirs[:] = [x for x in dirs if not x.startswith(".Trash-")]
            for f in dirs + files:
                if all(w in f.lower() for w in words):
                    yield d, os.path.join(root, f)
                    n += 1
                    if n >= limit:
                        return
