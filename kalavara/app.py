"""The window."""
import io
import os
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import config as cf, engine as en, trash  # noqa: E402

APP_ID = "io.github.mishabvibes.Kalavara"
KINDS = {
    "telegram": ("Telegram", "No stated size limit. Uses a private channel on your account.", "send-to-symbolic"),
    "drive": ("Google Drive", "15 GB free. Sign in with the browser.", "folder-remote-symbolic"),
    "onedrive": ("OneDrive", "5 GB free. Sign in with the browser.", "folder-remote-symbolic"),
    "dropbox": ("Dropbox", "2 GB free. Sign in with the browser.", "folder-remote-symbolic"),
    "oracle": ("Oracle Cloud", "20 GB always free. Needs an access key.", "network-server-symbolic"),
    "s3": ("S3 storage", "Cloudflare R2, Backblaze B2, Wasabi, MinIO…", "network-server-symbolic"),
}
KEEP = [("Until I empty it", 0), ("30 days", 30), ("90 days", 90)]
LIMITS = [("No limit", ""), ("10 MB/s", "10M"), ("5 MB/s", "5M"), ("1 MB/s", "1M"), ("256 KB/s", "256K")]


def size(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u in ("B", "KB") else f"{n:.1f} {u}"
        n /= 1024


def files(n):
    return f"{n} file" if n == 1 else f"{n} files"


def bg(work, done=lambda r: None, fail=lambda e: None):
    def run():
        try:
            r = work()
        except Exception as e:
            GLib.idle_add(lambda e=e: fail(e) and False)
        else:
            GLib.idle_add(lambda: done(r) and False)
    threading.Thread(target=run, daemon=True).start()


def clear(box):
    while c := box.get_first_child():
        box.remove(c)


def button(label=None, icon=None, tip=None, css=(), cb=None):
    b = Gtk.Button(valign=Gtk.Align.CENTER)
    if icon:
        b.set_icon_name(icon)
    else:
        b.set_label(label)
    if tip or icon:
        b.set_tooltip_text(tip)
        b.update_property([Gtk.AccessibleProperty.LABEL], [tip or label])
    for c in css:
        b.add_css_class(c)
    if cb:
        b.connect("clicked", lambda *_: cb())
    return b


def page(title, child, header=None):
    tv = Adw.ToolbarView()
    tv.add_top_bar(header or Adw.HeaderBar())
    tv.set_content(child)
    return Adw.NavigationPage(title=title, child=tv)


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Kalavara", default_width=720, default_height=640)
        self.set_size_request(360, 400)
        self.nav, self.toasts = Adw.NavigationView(), Adw.ToastOverlay()
        self.toasts.set_child(self.nav)
        self.set_content(self.toasts)
        self.busy, self.state, self.detail, self.login = {}, {}, None, None
        self.polling = False
        self._home()
        bg(en.prepare)
        self.refresh()
        GLib.timeout_add(1000, self._tick)

    def say(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))

    def alert(self, title, text):
        d = Adw.AlertDialog(heading=title, body=str(text))
        d.add_response("ok", "OK")
        d.present(self)

    def about(self):
        from . import __version__
        Adw.AboutDialog(application_name="Kalavara", application_icon=APP_ID, version=__version__,
                        developer_name="Mishab NK", website="https://github.com/mishabvibes/kalavara",
                        issue_url="https://github.com/mishabvibes/kalavara/issues", license_type=Gtk.License.MIT_X11,
                        comments="Cloud storage as a normal drive. Free and open source. Not affiliated with Telegram or "
                                 "any storage provider.").present(self)

    # -- home
    def _home(self):
        h = Adw.HeaderBar()
        h.pack_start(button(icon="list-add-symbolic", tip="Add a drive", cb=self.add_page))
        h.pack_end(button(icon="help-about-symbolic", tip="About", cb=self.about))
        h.pack_end(button(icon="system-search-symbolic", tip="Search files", cb=self.search_page))
        self.group = Adw.PreferencesGroup(title="Drives")
        self.stack = Gtk.Stack()
        p = Adw.PreferencesPage()
        p.add(self.group)
        empty = Adw.StatusPage(icon_name="drive-harddisk-symbolic", title="Add your first drive",
                               description="Cloud storage that opens in Files like an external disk.")
        empty.set_child(button("Add a drive", css=("pill", "suggested-action"), cb=self.add_page))
        empty.get_child().set_halign(Gtk.Align.CENTER)
        self.stack.add_named(p, "list")
        self.stack.add_named(empty, "empty")
        self.nav.add(page("Kalavara", self.stack, h))
        self.rows = {}

    def refresh(self):
        for r in self.rows.values():
            self.group.remove(r)
        self.rows = {}
        for d in cf.drives():
            r = Adw.ActionRow(title=GLib.markup_escape_text(d["name"]), activatable=True, subtitle_lines=2)
            r.add_prefix(Gtk.Image(icon_name="drive-harddisk-symbolic", pixel_size=32, margin_top=8, margin_bottom=8))
            r.open = button("Open", css=("suggested-action",), cb=lambda d=d: self.open(cf.mountpoint(d)))
            r.power = button("Connect", cb=lambda d=d: self.power(d))
            r.spin = Gtk.Spinner()
            for w in (r.spin, r.open, r.power, Gtk.Image(icon_name="go-next-symbolic")):
                r.add_suffix(w)
            r.connect("activated", lambda _, d=d: self.drive_page(d["id"]))
            self.group.add(r)
            self.rows[d["id"]] = r
        self.stack.set_visible_child_name("list" if self.rows else "empty")
        self.paint()

    def _tick(self):
        if not self.polling:
            self.polling = True

            def work():
                return {d["id"]: (en.status(d)) for d in cf.drives()}

            def done(s):
                self.polling = False
                self.state = s
                self.paint()

            def fail(_):
                self.polling = False
            bg(work, done, fail)
        return True

    def line(self, id):
        s = self.state.get(id)
        if id in self.busy:
            return self.busy[id]
        if not s:
            return ""
        if not s["on"]:
            return "Not connected"
        if s["full"]:
            return "This PC's disk is nearly full. Free some space so uploads can continue."
        n = max(s["uploading"] + s["queued"], len(s["files"]))
        if n:
            tail = f" at {size(s['speed'])}/s" if s["speed"] else ""
            retry = ". Some had to be retried" if any(f[3] > 1 for f in s["files"]) else ""
            return f"Uploading {files(n)}{tail}{retry}"
        return "Connected. Everything is uploaded"

    def paint(self):
        for id, r in self.rows.items():
            on, busy = self.state.get(id, {}).get("on"), id in self.busy
            r.set_subtitle(GLib.markup_escape_text(self.line(id)))
            r.open.set_visible(bool(on) and not busy)
            r.power.set_visible(not busy)
            r.power.set_label("Eject" if on else "Connect")
            r.spin.set_visible(busy)
            r.spin.set_spinning(busy)
        if self.detail:
            self.detail()

    def open(self, path):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).launch(self, None, None)

    # -- connect / eject
    def _run(self, d, text, work, ok):
        self.busy[d["id"]] = text
        self.paint()

        def end(msg=None, err=None):
            self.busy.pop(d["id"], None)
            self.state[d["id"]] = en.status(d)
            self.paint()
            if msg:
                self.say(msg)
            if err:
                self.alert(f"{d['name']}: something went wrong", err)
        bg(work, lambda _: end(msg=ok), lambda e: end(err=e))

    def power(self, d):
        if not self.state.get(d["id"], {}).get("on"):
            d = cf.drive(d["id"])
            return self._run(d, "Connecting…", lambda: en.connect(d), f"{d['name']} is ready")

        def wait_and_eject():
            while en.pending(d):
                time.sleep(0.5)
            en.eject(d)
        if not en.pending(d):
            return self._run(d, "Ejecting…", lambda: en.eject(d), f"{d['name']} is safely ejected")
        q = Adw.AlertDialog(heading="Files are still uploading",
                            body="You can wait, or eject now. If you eject now, the rest stays on this PC and "
                                 "uploads the next time you connect.")
        for k, t in (("cancel", "Cancel"), ("now", "Eject now"), ("wait", "Wait, then eject")):
            q.add_response(k, t)
        q.set_response_appearance("wait", Adw.ResponseAppearance.SUGGESTED)

        def chosen(_, k):
            if k == "now":
                self._run(d, "Ejecting…", lambda: en.eject(d, True), f"{d['name']} is ejected")
            elif k == "wait":
                self._run(d, "Finishing uploads, then ejecting…", wait_and_eject, f"{d['name']} is safely ejected")
        q.connect("response", chosen)
        q.present(self)

    # -- one drive
    def drive_page(self, id):
        d = cf.drive(id)
        p = Adw.PreferencesPage()
        now = Adw.PreferencesGroup()
        state = Adw.ActionRow(title="Status")
        used, cache = Adw.ActionRow(title="Used in the cloud"), Adw.ActionRow(title="Kept on this PC for speed")
        for r in (state, used, cache):
            now.add(r)
        ups = Adw.PreferencesGroup(title="Uploads")
        p.add(now)
        p.add(ups)
        shown = []

        def paint():
            s = self.state.get(id) or {}
            state.set_subtitle(GLib.markup_escape_text(self.line(id)))
            cache.set_subtitle(f"{size(s.get('cached', 0))} of {d['cache_gb']} GB")
            for r in shown:
                ups.remove(r)
            shown.clear()
            fs = s.get("files", [])
            for name, n, active, tries in fs[:8]:
                r = Adw.ActionRow(title=GLib.markup_escape_text(os.path.basename(name)), title_lines=1,
                                  subtitle=("Uploading" if active else "Waiting") + f", {size(n)}")
                shown.append(r)
                ups.add(r)
            if len(fs) > 8:
                shown.append(Adw.ActionRow(title=f"and {len(fs) - 8} more"))
                ups.add(shown[-1])
            ups.set_visible(bool(fs))
        bg(lambda: en.usage(d) if en.is_mounted(cf.mountpoint(d)) else None,
           lambda u: used.set_subtitle(size(u[0]) if u else "Connect to see this"))

        bk = Adw.PreferencesGroup(title="Folder backup",
                                  description="Copied every hour into the Backup folder. Older versions are kept, and "
                                              "deleting a file here never deletes its backup.")
        tools = Gtk.Box(spacing=6)
        run = button("Back up now", css=("flat",), cb=lambda: backup_now())
        tools.append(run)
        tools.append(button("Add folder", css=("flat",), cb=lambda: add_folder()))
        bk.set_header_suffix(tools)
        p.add(bk)
        bk_rows = []

        def backup_now():
            run.set_sensitive(False)
            out = []

            def done(ok):
                run.set_sensitive(True)
                self.say("Backup finished") if ok else self.alert("Backup had a problem", "\n".join(out))
            bg(lambda: en.backup(d, out.append), done, lambda e: (run.set_sensitive(True), self.alert("Backup failed", e)))

        def paint_backups():
            for r in bk_rows:
                bk.remove(r)
            bk_rows.clear()
            for f in d["backups"]:
                r = Adw.ActionRow(title=GLib.markup_escape_text(os.path.basename(f)),
                                  subtitle=GLib.markup_escape_text(f))
                r.add_suffix(button(icon="user-trash-symbolic", tip="Stop backing up this folder", css=("flat",),
                                    cb=lambda f=f: (d["backups"].remove(f), cf.save_drive(d), paint_backups())))
                bk_rows.append(r)
                bk.add(r)
            if not d["backups"]:
                bk_rows.append(Adw.ActionRow(title="No folders yet"))
                bk.add(bk_rows[0])
            run.set_visible(bool(d["backups"]))

        def add_folder():
            def got(dlg, res):
                try:
                    f = dlg.select_folder_finish(res).get_path()
                except GLib.Error:
                    return
                if not f:
                    return
                if os.path.realpath(f).startswith(os.path.realpath(cf.DRIVES) + os.sep):
                    return self.alert("Choose another folder", "That folder is already on a cloud drive.")
                if os.path.basename(f) in map(os.path.basename, d["backups"]):
                    return self.alert("Choose another folder", "A folder with that name is already backed up here.")
                d["backups"].append(f)
                cf.save_drive(d)
                paint_backups()
            Gtk.FileDialog(title="Folder to back up").select_folder(self, None, got)
        paint_backups()

        st = Adw.PreferencesGroup(title="Settings")
        auto = Adw.SwitchRow(title="Connect when I log in", active=d.get("auto", True))

        def set_auto(*_):
            d["auto"] = auto.get_active()
            cf.save_drive(d)
            bg(lambda: en.ctl("enable" if d["auto"] else "disable", en.unit(d)))
        auto.connect("notify::active", set_auto)
        gb = Adw.SpinRow(title="Space to use on this PC", subtitle="In GB. More space means more files open instantly. "
                         "Applies the next time you connect.",
                         adjustment=Gtk.Adjustment(lower=1, upper=2000, step_increment=5, value=d["cache_gb"]))

        def set_gb(*_):
            d["cache_gb"] = int(gb.get_value())
            cf.save_drive(d)
        gb.connect("notify::value", set_gb)
        lim = Adw.ComboRow(title="Upload speed", model=Gtk.StringList.new([a for a, _ in LIMITS]))
        lim.set_selected([b for _, b in LIMITS].index(d.get("limit", "")))
        lim.connect("notify::selected", lambda *_: bg(lambda: en.set_limit(d, LIMITS[lim.get_selected()][1]),
                                                     fail=lambda e: self.alert("Could not change the speed", e)))
        tr = Adw.ActionRow(title="Trash", subtitle="See, restore or empty deleted files", activatable=True)
        tr.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        tr.connect("activated", lambda *_: self.trash_page(d))
        now.add(tr)
        rm = Adw.ActionRow(title="Remove from this PC", subtitle="Your files stay in the cloud.")
        rm.add_suffix(button("Remove…", css=("destructive-action",), cb=lambda: self.remove(d)))
        for r in (auto, gb, lim, rm):
            st.add(r)
        p.add(st)
        self.detail = paint
        paint()
        pg = page(d["name"], p)
        pg.connect("hidden", lambda *_: setattr(self, "detail", None))
        self.nav.push(pg)

    def remove(self, d):
        q = Adw.AlertDialog(heading=f"Remove {d['name']}?",
                            body="Files stay in the cloud. To open them again you need your sign-in" +
                                 (" and the passphrase." if d["encrypted"] else "."))
        q.add_response("no", "Cancel")
        q.add_response("yes", "Remove")
        q.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE)

        def go(_, k):
            if k == "yes":
                bg(lambda: en.remove(d), lambda _: (self.nav.pop(), self.refresh(), self.say("Drive removed")),
                   lambda e: self.alert("Could not remove it yet", e))
        q.connect("response", go)
        q.present(self)

    # -- trash
    def trash_page(self, d):
        if not en.is_mounted(cf.mountpoint(d)):
            return self.alert("Connect the drive first", "The trash is kept on the drive itself.")
        p, g, st = Adw.PreferencesPage(), Adw.PreferencesGroup(), Gtk.Stack()
        opt = Adw.PreferencesGroup()
        keep = Adw.ComboRow(title="Keep deleted files", model=Gtk.StringList.new([a for a, _ in KEEP]))
        keep.set_selected([b for _, b in KEEP].index(d.get("trash_days", 0)))

        def set_keep(*_):
            d["trash_days"] = KEEP[keep.get_selected()][1]
            cf.save_drive(d)
        keep.connect("notify::selected", set_keep)
        opt.add(keep)
        p.add(opt)
        p.add(g)
        st.add_named(Adw.StatusPage(icon_name="user-trash-symbolic", title="Trash is empty",
                                    description="Files you delete in the file manager show up here."), "empty")
        st.add_named(p, "list")
        st.add_named(Adw.StatusPage(title="Loading…"), "wait")
        st.set_visible_child_name("wait")
        rows, found = [], []
        h = Adw.HeaderBar()
        empty = button("Empty trash", css=("destructive-action",), cb=lambda: ask(list(found)))
        empty.set_visible(False)
        h.pack_end(empty)

        def failed(e):
            self.alert("That did not work", e)
            load()

        def load():
            bg(lambda: trash.entries(d), show, lambda e: self.alert("Could not read the trash", e))

        def show(es):
            for r in rows:
                g.remove(r)
            rows.clear()
            found[:] = es
            g.set_title(files(len(es)) if not any(e["dir"] for e in es) else f"{len(es)} deleted items")
            for e in es[:200]:
                where = os.path.dirname(e["origin"]) or d["name"]
                when = time.strftime("%d %b %Y, %H:%M", time.localtime(e["when"])) if e["when"] else "unknown date"
                r = Adw.ActionRow(title=GLib.markup_escape_text(e["name"]), title_lines=1,
                                  subtitle=GLib.markup_escape_text(f"From {where}, {when}"))
                r.add_prefix(Gtk.Image(icon_name="folder-symbolic" if e["dir"] else "text-x-generic-symbolic"))
                r.add_suffix(button("Restore", cb=lambda e=e: put_back(e)))
                r.add_suffix(button(icon="edit-delete-symbolic", tip="Delete forever", css=("flat",),
                                    cb=lambda e=e: ask([e])))
                rows.append(r)
                g.add(r)
            if len(es) > 200:
                rows.append(Adw.ActionRow(title=f"and {len(es) - 200} more"))
                g.add(rows[-1])
            empty.set_visible(bool(es))
            st.set_visible_child_name("list" if es else "empty")

        def put_back(e):
            g.set_sensitive(False)
            bg(lambda: trash.restore(d, e),
               lambda path: (g.set_sensitive(True), self.say(f"Restored {path.name}"), load()),
               lambda x: (g.set_sensitive(True), failed(x)))

        def ask(es):
            what = es[0]["name"] if len(es) == 1 else f"{len(es)} items"
            q = Adw.AlertDialog(heading=f"Delete {what} forever?", body="This cannot be undone.")
            q.add_response("no", "Cancel")
            q.add_response("yes", "Delete forever")
            q.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE)

            def go(_, k):
                if k == "yes":
                    st.set_visible_child_name("wait")
                    empty.set_visible(False)
                    bg(lambda: [trash.purge(e) for e in es], lambda _: load(), failed)
            q.connect("response", go)
            q.present(self)
        load()
        self.nav.push(page("Trash", st, h))

    # -- search
    def search_page(self):
        e = Gtk.SearchEntry(placeholder_text="File or folder name", hexpand=True)
        h = Adw.HeaderBar(title_widget=Adw.Clamp(child=e, maximum_size=420))
        lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        lst.add_css_class("boxed-list")
        note = Adw.StatusPage(icon_name="system-search-symbolic", title="Search your connected drives")
        st = Gtk.Stack()
        st.add_named(note, "note")
        st.add_named(Gtk.ScrolledWindow(child=Adw.Clamp(child=lst, margin_top=18, margin_bottom=18, margin_start=12,
                                                        margin_end=12)), "list")
        run = [0]

        def changed(*_):
            run[0] += 1
            me, text = run[0], e.get_text().strip()
            if not text:
                note.set_title("Search your connected drives")
                return st.set_visible_child_name("note")

            def done(found):
                if me != run[0]:
                    return
                clear(lst)
                for d, path in found:
                    r = Adw.ActionRow(title=GLib.markup_escape_text(os.path.basename(path)), activatable=True,
                                      subtitle=GLib.markup_escape_text(os.path.dirname(os.path.relpath(path, cf.DRIVES))))
                    r.connect("activated", lambda _, p=path: self.open(p))
                    r.add_suffix(button(icon="folder-open-symbolic", tip="Show in its folder", css=("flat",),
                                        cb=lambda p=path: self.open(os.path.dirname(p))))
                    lst.append(r)
                note.set_title("Nothing found")
                st.set_visible_child_name("list" if found else "note")
            bg(lambda: list(en.search(text, lambda: me != run[0])), done)
        e.connect("search-changed", changed)
        self.nav.push(page("Search", st, h))
        e.grab_focus()

    # -- adding a drive
    def add_page(self):
        p, g = Adw.PreferencesPage(), Adw.PreferencesGroup(title="Where are the files stored?")
        have_tg = any(d["type"] == "telegram" for d in cf.drives())
        for k, (t, sub, icon) in KINDS.items():
            r = Adw.ActionRow(title=t, subtitle=sub, activatable=True)
            r.add_prefix(Gtk.Image(icon_name=icon))
            r.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            if k == "telegram" and have_tg:
                r.set_sensitive(False)
                r.set_subtitle("Already added")
            r.connect("activated", lambda _, k=k: self.tg_page() if k == "telegram" and not cf.TG.exists()
                      else self.form(k))
            g.add(r)
        p.add(g)
        self.nav.push(page("Add a drive", p))

    def form(self, kind, existed=False):
        p = Adw.PreferencesPage()
        g = Adw.PreferencesGroup()
        p.add(g)
        names = [d["name"] for d in cf.drives()]
        title = KINDS[kind][0]
        n = Adw.EntryRow(title="Drive name", text=title if title not in names else f"{title} {len(names) + 1}")
        g.add(n)
        f = {}
        fields = {"oracle": [("ns", "Object storage namespace"), ("region", "Region, like ap-mumbai-1")],
                  "s3": [("endpoint", "Endpoint address"), ("region", "Region (optional)")]}.get(kind, [])
        if fields:
            fields = fields + [("bucket", "Bucket name"), ("key", "Access key"), ("secret", "Secret key")]
        for k, t in fields:
            f[k] = (Adw.PasswordEntryRow if k == "secret" else Adw.EntryRow)(title=t)
            g.add(f[k])
        if kind == "drive":
            adv = Adw.ExpanderRow(title="Use my own Google client ID", subtitle="Optional. Gives you a faster, private quota.")
            for k, t in (("client_id", "Client ID"), ("client_secret", "Client secret")):
                f[k] = Adw.EntryRow(title=t)
                adv.add_row(f[k])
            g.add(adv)
        s = Adw.PreferencesGroup(title="Privacy")
        enc = Adw.SwitchRow(title="Encrypt files and names", active=True,
                            subtitle="Only this passphrase can open them. It cannot be reset, so write it down.")
        p1 = Adw.PasswordEntryRow(title="Passphrase")
        p2 = Adw.PasswordEntryRow(title="Repeat passphrase")
        if existed:
            s.set_description("Your earlier Kalavara Drive was found. Enter the passphrase you used for it, or turn "
                              "encryption off if you had it off.")
        for w in (enc, p1, p2):
            s.add(w)
        enc.connect("notify::active", lambda *_: [w.set_visible(enc.get_active()) for w in (p1, p2)])
        p.add(s)
        b = Adw.PreferencesGroup()
        go = button("Add drive", css=("pill", "suggested-action"))
        go.set_halign(Gtk.Align.CENTER)
        spin = Gtk.Spinner(margin_top=12)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(go)
        box.append(spin)
        b.add(box)
        p.add(b)

        def submit():
            v = {k: w.get_text().strip() for k, w in f.items()}
            pw = p1.get_text() if enc.get_active() else None
            try:
                name = cf.check_name(n.get_text())
                if any(not v[k] for k, _ in fields if not (kind == "s3" and k == "region")):
                    raise ValueError("Fill in every field.")
                if pw is not None and len(pw) < 8:
                    raise ValueError("Use a passphrase with at least 8 characters.")
                if pw is not None and pw != p2.get_text():
                    raise ValueError("The two passphrases are different.")
            except ValueError as e:
                return self.alert("Check the details", e)
            go.set_sensitive(False)
            go.set_label("Finish signing in in your browser…" if kind in ("drive", "onedrive", "dropbox") else "Connecting…")
            spin.start()

            def done(d):
                self.nav.pop_to_page(self.nav.get_navigation_stack().get_item(0))
                self.refresh()
                self.power(d)

            def fail(e):
                go.set_sensitive(True)
                go.set_label("Add drive")
                spin.stop()
                self.alert("Could not add the drive", e)
            bg(lambda: self.make(kind, name, v, pw), done, fail)
        go.connect("clicked", lambda *_: submit())
        self.nav.push(page(title, p))

    @staticmethod
    def make(kind, name, v, pw):
        path = "Kalavara"
        if kind == "telegram":
            r = en.ctl("restart", "kalavara-telegram.service", timeout=3600)
            if r.returncode:
                raise RuntimeError("Telegram did not start.\n" + en.sh(
                    "journalctl", "--user", "-u", "kalavara-telegram", "-n", "3", "-o", "cat", "--no-pager").stdout)
            t = cf.load(cf.TG, {})
            base = dict(type="webdav", url=f"http://127.0.0.1:{t['port']}", vendor="owncloud", bearer_token=t["token"])
        elif kind in ("drive", "onedrive", "dropbox"):
            extra = []
            if v.get("client_id"):
                extra = ["client_id", v["client_id"], "client_secret", v["client_secret"]]
            if kind == "drive":
                extra += ["scope", "drive.file"]       # only files this app made
            base = en.oauth(cf.new_id(name), kind, extra)
        else:
            url = v.get("endpoint") or f"https://{v['ns']}.compat.objectstorage.{v['region']}.oraclecloud.com"
            base = dict(type="s3", provider="Other", endpoint=url, region=v["region"] or "auto",
                        access_key_id=v["key"], secret_access_key=v["secret"], no_check_bucket="true")
            path = f"{v['bucket']}/Kalavara"
        free = en.shutil.disk_usage(cf.CACHE).free // en.GB
        return en.add(name, kind, base, path, pw, cache_gb=max(2, min(50, free // 4)))

    def tg_page(self):
        from .login import Login
        p = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title="1. Get your own Telegram key", description="Free, takes two minutes. Sign in at "
                                 "my.telegram.org, open API development tools, type any app name, then copy the two values here.")
        g.set_header_suffix(button("Open website", css=("flat",),
                                   cb=lambda: Gtk.UriLauncher.new("https://my.telegram.org/apps").launch(self, None, None)))
        aid, ah = Adw.EntryRow(title="API ID"), Adw.PasswordEntryRow(title="API hash")
        go = button("Continue", css=("suggested-action",))
        row = Adw.ActionRow(title="Heavy use can get an account limited",
                            subtitle="Telegram does not promise storage. Keep another copy of anything you cannot lose.")
        row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
        row.add_suffix(go)
        for w in (aid, ah, row):
            g.add(w)
        q = Adw.PreferencesGroup(title="2. Scan with your phone", visible=False,
                                 description="Telegram on your phone: Settings, Devices, Link Desktop Device.")
        pic = Gtk.Picture(width_request=240, height_request=240, halign=Gtk.Align.CENTER, can_shrink=False,
                          alternative_text="Telegram sign-in QR code")
        q.add(pic)
        ph = Adw.EntryRow(title="Or type your phone number, with +91", show_apply_button=True)
        code = Adw.EntryRow(title="Code Telegram sent you", show_apply_button=True, visible=False)
        alt = Adw.PreferencesGroup(visible=False)
        alt.add(ph)
        alt.add(code)
        pwg = Adw.PreferencesGroup(title="Two-step password", visible=False)
        pw = Adw.PasswordEntryRow(title="Your Telegram password")
        pw.add_suffix(button("Continue", css=("suggested-action",), cb=lambda: L.password(pw.get_text())))
        pwg.add(pw)
        for x in (g, q, alt, pwg):
            p.add(x)
        ui = lambda fn: (lambda *a: GLib.idle_add(lambda: fn(*a) and False))  # noqa: E731

        def on_qr(url):
            import segno
            b = io.BytesIO()
            segno.make(url).save(b, kind="png", scale=6, border=3)
            pic.set_paintable(Gdk.Texture.new_from_bytes(GLib.Bytes.new(b.getvalue())))
            for w in (q, alt):
                w.set_visible(True)

        def on_password():
            q.set_visible(False)
            alt.set_visible(False)
            pwg.set_visible(True)
            pw.grab_focus()

        def on_done(existed):
            L.stop()
            self.login = None
            self.nav.pop()
            self.form("telegram", existed)

        def on_error(t):
            go.set_sensitive(True)
            self.alert("Telegram sign-in", t)
        L = self.login = Login(ui(on_qr), ui(on_password), ui(on_done), ui(on_error))

        def start():
            if not aid.get_text().strip().isdigit() or len(ah.get_text().strip()) != 32:
                return self.alert("Check the key", "The API ID is a number and the API hash has 32 characters.")
            go.set_sensitive(False)
            L.start(aid.get_text().strip(), ah.get_text().strip())
        go.connect("clicked", lambda *_: start())
        ph.connect("apply", lambda *_: (L.send_code(ph.get_text().strip()), code.set_visible(True), code.grab_focus()))
        code.connect("apply", lambda *_: L.code(code.get_text().strip()))
        pg = page("Telegram", p)

        def gone(*_):
            if self.login:
                self.login.stop()
                self.login = None
        pg.connect("hidden", gone)
        self.nav.push(pg)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_activate(self):
        (self.get_active_window() or Window(self)).present()


def main():
    return App().run([])
