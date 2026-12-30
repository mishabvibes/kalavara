import sys

from . import config as cf

HELP = """kalavara                  open the app
kalavara list             drives and their state
kalavara connect NAME     connect a drive
kalavara eject NAME       finish uploads, then disconnect
kalavara search WORDS     find files on connected drives
kalavara trash FILE       move a file on a drive to its trash
kalavara backup           run folder backups now"""


def pick(name):
    for d in cf.drives():
        if name in (d["id"], d["name"]):
            return d
    raise SystemExit(f"No drive called {name}. Try: kalavara list")


def main():
    a = sys.argv[1:]
    cmd = a[0] if a else "app"
    if cmd == "--version":
        from . import __version__
        return print("kalavara", __version__)
    cf.setup()
    from . import engine as en
    if cmd == "app":
        from .app import main as app
        return app()
    if cmd == "_mount":
        return en.exec_mount(a[1])
    if cmd == "_bridge":
        from .bridge import main as bridge
        return bridge()
    if cmd == "list":
        for d in cf.drives():
            s = en.status(d)
            print(f"{d['name']:<20} {'connected' if s['on'] else 'off':<10} "
                  f"{en.pending(d) if s['on'] else 0} waiting to upload   {cf.mountpoint(d)}")
    elif cmd == "connect" and len(a) > 1:
        en.connect(pick(a[1]))
    elif cmd == "eject" and len(a) > 1:
        import time
        d = pick(a[1])
        while n := en.pending(d):
            print(f"\r{n} file(s) still uploading... Ctrl+C to leave it connected ", end="", flush=True)
            time.sleep(1)
        en.eject(d)
        print("\nSafe to go.")
    elif cmd == "search" and len(a) > 1:
        for _, p in en.search(" ".join(a[1:])):
            print(p)
    elif cmd == "backup":
        from . import trash
        ok = all([en.backup(d) for d in cf.drives()])
        for d in cf.drives():
            try:
                trash.auto_empty(d)
            except OSError as e:
                print(f"{d['name']}: could not empty old trash: {e}")
                ok = False
        return 0 if ok else 1
    elif cmd == "trash" and len(a) > 1:
        import os
        from . import trash
        for p in a[1:]:
            for d in cf.drives():
                if os.path.abspath(p).startswith(str(cf.mountpoint(d)) + "/"):
                    trash.put(d, p)
                    break
            else:
                raise SystemExit(f"{p} is not on a Kalavara drive.")
    else:
        print(HELP)


if __name__ == "__main__":
    sys.exit(main())
