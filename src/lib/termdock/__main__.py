"""Start TermDock."""

import signal
import sys

from . import APP_NAME, __version__


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if "--version" in argv[1:]:
        print(APP_NAME, __version__)
        return 0
    try:
        from . import ui
        from .store import Store
        from .window import MainWindow
    except (ImportError, ValueError) as exc:
        print("%s cannot start, a system package is missing: %s" % (APP_NAME, exc),
              file=sys.stderr)
        return 1
    Gtk, GLib, Gio = ui.Gtk, ui.GLib, ui.Gio
    GLib.set_prgname("termdock")
    GLib.set_application_name(APP_NAME)

    class Application(Gtk.Application):
        def __init__(self):
            super().__init__(application_id="org.termdock.App",
                             flags=Gio.ApplicationFlags.FLAGS_NONE)
            self.window = None

        def do_activate(self):
            if not self.window:
                self.window = MainWindow(self, Store())
            self.window.present()

        def do_shutdown(self):
            if self.window:
                self.window.shutdown()
            Gtk.Application.do_shutdown(self)

    app = Application()
    for number in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, number,
                             lambda: app.quit() or False)
    return app.run(argv[:1])


if __name__ == "__main__":
    sys.exit(main())
