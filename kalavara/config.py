"""Paths and saved settings. Everything private is 0600 in the user's home."""
import configparser
import json
import os
import re
import subprocess
from pathlib import Path

HOME = Path.home()
CONF = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "kalavara"
DATA = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share")) / "kalavara"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", HOME / ".cache")) / "kalavara"
RUN = Path(os.environ.get("XDG_RUNTIME_DIR", DATA / "run")) / "kalavara"
DRIVES = Path(os.environ.get("KALAVARA_MOUNTS", HOME / "Drives"))
_packed = Path(__file__).resolve().parent.parent / "bin/rclone"       # .deb, .rpm, Arch and AppImage
RCLONE = os.environ.get("KALAVARA_RCLONE") or str(_packed if _packed.exists() else DATA / "bin/rclone")
TG = CONF / "telegram.json"
SESSION = DATA / "telegram.session"
INDEX = DATA / "telegram-index.db"


def setup():
    for d in (CONF, CONF / "remotes", DATA, CACHE, RUN):
        d.mkdir(parents=True, exist_ok=True)
        d.chmod(0o700)
    DRIVES.mkdir(parents=True, exist_ok=True)


def write_private(path, text):
    tmp = Path(str(path) + ".new")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def load(path, default):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default


def drives():
    return load(CONF / "drives.json", [])


def drive(id):
    for d in drives():
        if d["id"] == id:
            return d
    raise KeyError(f"No drive called {id}")


def save_drive(d):
    write_private(CONF / "drives.json", json.dumps([x for x in drives() if x["id"] != d["id"]] + [d], indent=1))


def forget_drive(id):
    write_private(CONF / "drives.json", json.dumps([x for x in drives() if x["id"] != id], indent=1))
    remote_file(id).unlink(missing_ok=True)


def new_id(name):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "drive"
    used, i, n = {d["id"] for d in drives()}, 2, base
    while n in used:
        n, i = f"{base}-{i}", i + 1
    return n


def check_name(name):
    name = name.strip()
    if not name or "/" in name or name.startswith(".") or not name.isprintable():
        raise ValueError("Choose a simple name without / or a leading dot.")
    if name in [d["name"] for d in drives()]:
        raise ValueError(f"There is already a drive called {name}.")
    return name


def remote_file(id):
    return CONF / "remotes" / f"{id}.conf"


def mountpoint(d):
    return DRIVES / d["name"]


def obscure(secret):
    r = subprocess.run([RCLONE, "obscure", "-"], input=secret, capture_output=True, text=True, check=True)
    return r.stdout.strip()


def write_remote(id, base, path="", passphrase=None):
    """`base` is the storage itself; `<id>:` is what gets mounted (encrypted or plain)."""
    f = remote_file(id)
    c = configparser.RawConfigParser()
    c.optionxform = str
    if f.exists():
        c.read(f)
    if base:
        c["base"] = base
    if passphrase:
        c["drive"] = {"type": "crypt", "remote": f"base:{path}", "password": obscure(passphrase),
                      "filename_encryption": "standard", "directory_name_encryption": "true"}
    else:
        c["drive"] = {"type": "alias", "remote": f"base:{path}"}
    import io
    s = io.StringIO()
    c.write(s)
    write_private(f, s.getvalue())
