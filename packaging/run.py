"""Starts Kalavara from a packaged folder without touching the system's Python path."""
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [here, os.path.join(here, "vendor")]
if os.environ.pop("KALAVARA_BUNDLE", None):
    # AppImage: load our GTK while its settings are in place, then hide them from programs we open.
    os.environ.pop("PYTHONHOME", None)
    if len(sys.argv) < 2 or sys.argv[1] == "app":
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, GdkPixbuf, Gtk  # noqa: F401
        GdkPixbuf.Pixbuf.get_formats()
    for k in ("GI_TYPELIB_PATH", "GDK_PIXBUF_MODULE_FILE", "GSETTINGS_SCHEMA_DIR"):
        os.environ.pop(k, None)
from kalavara.__main__ import main  # noqa: E402

sys.exit(main())
