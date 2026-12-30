"""Real rclone mount + encryption + bridge, with a folder standing in for Telegram.
Usage: KALAVARA_RCLONE=/path/rclone python tests/e2e.py"""
import filecmp, hashlib, os, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path

T = Path(tempfile.mkdtemp(prefix="kv-"))
for k, v in dict(XDG_CONFIG_HOME="c", XDG_DATA_HOME="d", XDG_CACHE_HOME="k", XDG_RUNTIME_DIR="r",
                 KALAVARA_MOUNTS="m").items():
    (T / v).mkdir(); os.environ[k] = str(T / v)
from kalavara import config as cf, engine as en
from kalavara import recover
import socket, json, threading
cf.setup()
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
cf.write_private(cf.TG, json.dumps(dict(test_folder=str(T / "tg"), test_delay=0.05, token="tok", port=port)))
base = dict(type="webdav", url=f"http://127.0.0.1:{port}", vendor="owncloud", bearer_token="tok")


def bridge():
    p = subprocess.Popen([sys.executable, "-m", "kalavara", "_bridge"])
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 1).close(); return p
        except OSError: time.sleep(.1)
    raise SystemExit("bridge did not start")


def mount(d):
    cf.mountpoint(d).mkdir(exist_ok=True); en.sock(d).unlink(missing_ok=True)
    left = recover.take(d)
    p = subprocess.Popen(en.mount_args(d), env=en.mount_env())
    threading.Thread(target=recover.give_back, args=(d, left, en.is_mounted), daemon=True).start()
    for _ in range(100):
        if en.is_mounted(cf.mountpoint(d)): return p
        time.sleep(.1)
    raise SystemExit("mount failed")


def drain(d, limit=60):
    t = time.time()
    while en.pending(d):
        assert time.time() - t < limit, en.status(d)
        time.sleep(.2)
    return time.time() - t


def ok(name, cond, extra=""):
    print("PASS" if cond else "FAIL", name, extra, flush=True)
    if not cond: ok.bad = True


ok.bad = False
b = m = None
try:
    b = bridge()
    d = en.add("My Drive", "telegram", base, "Files", "correct horse", 2)
    m = mount(d); mp = cf.mountpoint(d)
    big = T / "big.bin"; big.write_bytes(os.urandom(120 << 20))
    t = time.time(); shutil.copy2(big, mp / "big.bin"); t = time.time() - t
    ok("copy 120 MB in", True, f"{120 / t:.0f} MB/s")
    small = T / "small"; small.mkdir()
    for i in range(200): (small / f"n{i}.txt").write_text(f"file {i} " * 50)
    shutil.copytree(small, mp / "മലയാളം folder")
    ok("upload finishes", True, f"{drain(d):.1f}s")
    ok("small files packed", len(list((T / "tg").glob("*.bin"))) < 40, f"{len(list((T/'tg').glob('*.bin')))} messages for 201 files")
    with open(mp / "doc.txt", "w") as f: f.write("one")
    with open(mp / "doc.txt", "a") as f: f.write(" two")
    with open(mp / "doc.txt", "r+") as f: f.seek(0); f.write("ONE")
    ok("edit in place", (mp / "doc.txt").read_text() == "ONE two")
    os.rename(mp / "മലയാളം folder", mp / "renamed"); os.remove(mp / "renamed/n0.txt")
    os.rename(mp / "doc.txt", mp / "renamed/doc.txt"); drain(d)
    raw = b"".join(p.read_bytes() for p in (T / "tg").glob("*.bin"))
    ok("nothing readable in cloud", b"file 7 " not in raw and b"doc.txt" not in raw and b"renamed" not in raw)
    ok("drive type lets COSMIC Files use the trash", " fuse.rclone-kalavara " in next(x for x in open("/proc/mounts") if "My\\040Drive" in x))
    ok("disk size shown", en.usage(d)[1] > 1 << 40)
    ok("mtime kept", abs((mp / "big.bin").stat().st_mtime - big.stat().st_mtime) < 2)
    ok("search", len(list(en.search("n19"))) == 11)
    # trash: what a file manager does, then our restore
    from kalavara import trash
    (mp / "del").mkdir(); (mp / "del/a b.txt").write_text("v1"); (mp / "fold/in").mkdir(parents=True); (mp / "fold/in/x").write_text("x")
    r = subprocess.run(["gio", "trash", str(mp / "del/a b.txt"), str(mp / "fold")], capture_output=True, text=True)
    es = trash.entries(d)
    ok("file manager delete goes to drive trash", r.returncode == 0 and {e["origin"] for e in es} == {"del/a b.txt", "fold"}, r.stderr)
    (mp / "del/a b.txt").write_text("v2")
    got = {trash.restore(d, e).name for e in es}
    ok("restore never overwrites", got == {"a b (restored).txt", "fold"} and (mp / "del/a b.txt").read_text() == "v2"
       and (mp / "del/a b (restored).txt").read_text() == "v1" and (mp / "fold/in/x").read_text() == "x")
    trash.put(d, mp / "fold"); trash.put(d, mp / "del/a b.txt")
    ok("trash hidden from search", not list(en.search("a b.txt")) and trash.auto_empty(d) == 0)
    e = next(e for e in trash.entries(d) if e["name"] == "fold")
    e["info"].write_text("[Trash Info]\nPath=fold\nDeletionDate=2020-01-01T00:00:00\n"); d["trash_days"] = 30
    ok("only old trash is emptied", trash.auto_empty(d) == 1 and [e["name"] for e in trash.entries(d)] == ["a b.txt"])
    e["info"].parent.joinpath("evil.trashinfo").write_text("[Trash Info]\nPath=../../evil\n"); (home := trash.home(d) / "files/evil").write_text("z")
    ok("bad path stays on the drive", next(e for e in trash.entries(d) if e["name"] == "evil")["origin"] == "evil")
    # upload cut off by a crash must resume
    (mp / "late.txt").write_text("saved before crash"); (mp / "grow.txt").write_text("first"); (mp / "gone.txt").write_text("x")
    time.sleep(.2)      # rclone needs a few ms to note the file on disk; killed inside that, it is lost
    m.kill(); m.wait(); en.clear_stale(mp)
    m = mount(d); time.sleep(.5); drain(d); time.sleep(1)
    ok("interrupted upload still reads right", (mp / "late.txt").read_text() == "saved before crash")
    with open(mp / "grow.txt", "a") as f: f.write(" second")
    (mp / "gone.txt").unlink(); drain(d)
    m.send_signal(signal.SIGTERM); m.wait(30); ok("clean eject", not en.is_mounted(mp)); b.send_signal(signal.SIGTERM); b.wait(60)
    # "new PC": wipe cache and index, keep only the channel
    shutil.rmtree(cf.CACHE); [p.unlink() for p in cf.DATA.glob("telegram-index*")]; cf.setup()
    b = bridge()
    try:
        en.add("Wrong", "telegram", base, "Files", "bad passphrase", 2); ok("wrong passphrase refused", False)
    except RuntimeError: ok("wrong passphrase refused", True)
    m = mount(d)
    ok("crash upload resumed", (mp / "late.txt").read_text() == "saved before crash")
    ok("adding to a recovered file keeps the rest", (mp / "grow.txt").read_text() == "first second")
    ok("deleting a recovered file deletes it", not (mp / "gone.txt").exists())
    with open(mp / "big.bin", "rb") as f:
        t = time.time(); f.seek(100 << 20); f.read(4096); t = time.time() - t
    ok("jump inside a cloud file", t < 5, f"{t:.2f}s")
    t = time.time(); same = filecmp.cmp(big, mp / "big.bin", False)
    ok("big file identical after recovery", same, f"{120 / (time.time() - t):.0f} MB/s at 50 ms delay")
    ok("small files identical", all((mp / "renamed" / p.name).read_text() == p.read_text() for p in small.iterdir() if p.name != "n0.txt"))
    ok("deleted stays deleted", not (mp / "renamed/n0.txt").exists())
    ok("trash survives a new PC", "a b.txt" in [e["name"] for e in trash.entries(d)])
    ok("moved file", (mp / "renamed/doc.txt").read_text() == "ONE two")
    d["backups"] = [str(small)]; r = en.backup(d); ok("folder backup", r and len(os.listdir(mp / "Backup/small")) == 200)
finally:
    for p in (m, b):
        if p and p.poll() is None: p.send_signal(signal.SIGTERM); p.wait(60)
    if cf.DRIVES.exists():
        for x in cf.DRIVES.iterdir(): en.clear_stale(x)
    shutil.rmtree(T, ignore_errors=True)
sys.exit(ok.bad)
