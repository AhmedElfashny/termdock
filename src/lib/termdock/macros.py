"""Saved keystroke macros: write them, record them, replay them."""

from . import dialogs, textfilter, ui
from .ui import GLib, Gtk, Pango

MAX_RECORDING = 20000


class Recorder:
    def __init__(self, tab):
        self.tab = tab
        self.parts = []
        self.size = 0

    def text(self):
        return "".join(self.parts).replace("\r", "\n")

    def feed(self, data):
        """Add typed input. Return a reason string if recording must stop."""
        if textfilter.is_terminal_report(data):
            return None
        if textfilter.looks_like_password_prompt(self.tab.current_line()):
            return ("A password prompt appeared. Recording stopped before the "
                    "password so that it is not saved.")
        self.parts.append(data)
        self.size += len(data)
        if self.size > MAX_RECORDING:
            return "The recording reached its size limit."
        return None


class MacroPanel(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.set_border_width(4)
        self.window = window
        self.store = window.store
        self.recorder = None

        bar = Gtk.Box()
        for icon, tip, handler in (
                ("list-add-symbolic", "New macro", self.new),
                ("media-playback-start-symbolic", "Run macro", self.run_selected),
                ("document-edit-symbolic", "Edit macro", self.edit_selected),
                ("edit-delete-symbolic", "Delete macro", self.delete_selected)):
            bar.pack_start(ui.icon_button(icon, tip, lambda _b, h=handler: h()),
                           False, False, 0)
        self.record_button = ui.icon_button(
            "media-record-symbolic", "Record a macro from the current terminal",
            self._record_toggled, toggle=True)
        bar.pack_start(self.record_button, False, False, 0)
        self.pack_start(bar, False, False, 0)

        self.model = Gtk.ListStore(str, str)
        self.view = Gtk.TreeView(model=self.model, headers_visible=False)
        cell = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        self.view.append_column(Gtk.TreeViewColumn("Macro", cell, text=1))
        self.view.connect("row-activated", lambda *_a: self.run_selected())
        self.pack_start(ui.scrolled(self.view), True, True, 0)
        self.status = Gtk.Label(
            xalign=0, label="Double-click a macro to type it into the current "
                            "terminal, or into all multi-exec targets.")
        self.status.set_line_wrap(True)
        self.status.set_max_width_chars(32)
        self.pack_start(self.status, False, False, 0)
        self.refresh()

    def refresh(self):
        self.model.clear()
        for item in self.store.macros:
            self.model.append([item["id"], item["name"]])

    def selected(self):
        model, row = self.view.get_selection().get_selected()
        return self.store.find(self.store.macros, model[row][0]) if row else None

    def new(self, text=""):
        item = dialogs.edit_macro(self.window, None, text)
        if item:
            self.store.upsert(self.store.macros, item)
            self.refresh()

    def edit_selected(self):
        item = self.selected()
        if not item:
            return
        changed = dialogs.edit_macro(self.window, item)
        if changed:
            self.store.upsert(self.store.macros, changed)
            self.refresh()

    def delete_selected(self):
        item = self.selected()
        if item and ui.confirm(self.window, "Delete macro “%s”?" % item["name"],
                               action="Delete", destructive=True):
            self.store.remove(self.store.macros, item["id"])
            self.refresh()

    def run_selected(self):
        item = self.selected()
        if item:
            self.run(item)

    def run(self, item):
        targets = self.window.macro_targets()
        if not targets:
            ui.error(self.window, "Open a terminal tab to run a macro in.")
            return
        chunks = textfilter.macro_chunks(item["text"])
        delay = max(item.get("delay_ms", 300), 0)

        def step():
            if not chunks:
                return False
            chunk = chunks.pop(0)
            for tab in targets:
                if not tab.closed:
                    self.window.send_without_mirroring(tab, chunk)
            if chunks:
                GLib.timeout_add(delay, step)
            return False

        step()
        targets[0].focus_content()

    # recording --------------------------------------------------------
    def _record_toggled(self, button):
        if button.get_active():
            tab = self.window.current_terminal()
            if not tab:
                button.set_active(False)
                ui.error(self.window, "Open a terminal tab before recording.")
                return
            self.recorder = Recorder(tab)
            self.status.set_text("Recording “%s”. Type in the terminal, then press "
                                 "the record button again." % tab.title)
            tab.focus_content()
        elif self.recorder:
            self.finish("")

    def input_from(self, tab, data):
        if not self.recorder or tab is not self.recorder.tab:
            return
        reason = self.recorder.feed(data)
        if reason:
            # finish outside the terminal's input signal
            GLib.idle_add(lambda: self.finish(reason) and False)

    def tab_closed(self, tab):
        if self.recorder and tab is self.recorder.tab:
            self.finish("The tab was closed.")

    def finish(self, reason):
        recorder, self.recorder = self.recorder, None
        if not recorder:
            return
        self.record_button.set_active(False)
        self.status.set_text(reason or "Recording finished.")
        if reason:
            ui.error(self.window, "Recording stopped", reason)
        if recorder.text():
            self.new(recorder.text())
