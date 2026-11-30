"""Saved SSH port forwards and the background processes that carry them."""

import os
import subprocess
import tempfile

from . import commands, dialogs, ui
from .ui import GLib, Gtk, Pango

ASKPASS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "bin", "termdock-askpass")

STOPPED, CONNECTING, ACTIVE, FAILED = "Stopped", "Connecting…", "Active", "Failed"


class Tunnel:
    """One running ssh process."""

    def __init__(self, session, tunnel):
        self.control_path = commands.new_control_path()
        self.errors = tempfile.TemporaryFile()
        env = dict(os.environ)
        # no terminal here, so password and host-key questions use a dialog
        env["SSH_ASKPASS"] = ASKPASS
        env["SSH_ASKPASS_REQUIRE"] = "force"
        self.process = subprocess.Popen(
            commands.tunnel_argv(session, tunnel, self.control_path),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=self.errors, env=env, start_new_session=True)
        self.state = CONNECTING
        self.detail = ""

    def update(self):
        """Refresh the state; return True if it changed."""
        before = self.state
        if self.state in (CONNECTING, ACTIVE):
            if self.process.poll() is not None:
                self.state = FAILED
                self.errors.seek(0)
                lines = self.errors.read().decode("utf-8", "replace").strip().splitlines()
                self.detail = "\n".join(lines[-4:]) or (
                    "ssh ended with status %d" % self.process.returncode)
                self._cleanup()
            elif os.path.exists(self.control_path):
                self.state = ACTIVE
        return before != self.state

    def _cleanup(self):
        try:
            os.unlink(self.control_path)
        except OSError:
            pass

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.state = STOPPED
        self._cleanup()
        self.errors.close()


class TunnelPanel(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.set_border_width(4)
        self.window = window
        self.store = window.store
        self.running = {}

        bar = Gtk.Box()
        for icon, tip, handler in (
                ("list-add-symbolic", "New tunnel", self.new),
                ("media-playback-start-symbolic", "Start tunnel", self.start_selected),
                ("media-playback-stop-symbolic", "Stop tunnel", self.stop_selected),
                ("document-edit-symbolic", "Edit tunnel", self.edit_selected),
                ("edit-delete-symbolic", "Delete tunnel", self.delete_selected)):
            bar.pack_start(ui.icon_button(icon, tip, lambda _b, h=handler: h()),
                           False, False, 0)
        self.pack_start(bar, False, False, 0)

        self.model = Gtk.ListStore(str, str)
        self.view = Gtk.TreeView(model=self.model, headers_visible=False)
        cell = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        self.view.append_column(Gtk.TreeViewColumn("Tunnel", cell, markup=1))
        self.view.connect("row-activated", lambda *_a: self.toggle_selected())
        self.view.get_selection().connect("changed", lambda _s: self._show_detail())
        self.pack_start(ui.scrolled(self.view), True, True, 0)

        self.detail = Gtk.Label(xalign=0, selectable=True)
        self.detail.set_line_wrap(True)
        self.detail.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.detail.set_max_width_chars(32)
        self.pack_start(self.detail, False, False, 0)
        self.refresh()
        self._timer = GLib.timeout_add(500, self._poll)

    def refresh(self):
        selected = self.selected_id()
        self.model.clear()
        for item in self.store.tunnels:
            live = self.running.get(item["id"])
            state = live.state if live else STOPPED
            color = {ACTIVE: "#2e9e5b", CONNECTING: "#c98a1b",
                     FAILED: "#d1434b"}.get(state)
            state_text = ("<span foreground='%s'><b>%s</b></span>" % (color, state)
                          if color else state)
            kind = {"local": "-L", "remote": "-R", "dynamic": "-D"}[item["kind"]]
            markup = "<b>%s</b>  %s\n<small>%s %s</small>" % (
                GLib.markup_escape_text(item["name"]), state_text, kind,
                GLib.markup_escape_text(commands.forward_spec(item)))
            row = self.model.append([item["id"], markup])
            if item["id"] == selected:
                self.view.get_selection().select_iter(row)
        self._show_detail()

    def _show_detail(self):
        item = self.selected()
        if not item:
            self.detail.set_text("")
            return
        live = self.running.get(item["id"])
        session = self.store.session(item["session_id"])
        text = "Through: %s" % (session["name"] if session else "(session was deleted)")
        if live and live.detail:
            text += "\n" + live.detail
        self.detail.set_text(text)

    def selected_id(self):
        model, row = self.view.get_selection().get_selected()
        return model[row][0] if row else None

    def selected(self):
        return self.store.find(self.store.tunnels, self.selected_id())

    def _poll(self):
        changed = [t.update() for t in list(self.running.values())]
        if any(changed):
            self.refresh()
        return True

    def active_count(self):
        return sum(t.state in (CONNECTING, ACTIVE) for t in self.running.values())

    # actions ----------------------------------------------------------
    def new(self):
        if not any(s["type"] == "ssh" for s in self.store.sessions):
            ui.error(self.window, "Save an SSH session first",
                     "A tunnel travels through a saved SSH session.")
            return
        item = dialogs.edit_tunnel(self.window, None, self.store.sessions)
        if item:
            self.store.upsert(self.store.tunnels, item)
            self.refresh()

    def edit_selected(self):
        item = self.selected()
        if not item:
            return
        changed = dialogs.edit_tunnel(self.window, item, self.store.sessions)
        if changed:
            self.stop(item["id"])
            self.store.upsert(self.store.tunnels, changed)
            self.refresh()

    def delete_selected(self):
        item = self.selected()
        if item and ui.confirm(self.window, "Delete tunnel “%s”?" % item["name"],
                               action="Delete", destructive=True):
            self.stop(item["id"])
            self.store.remove(self.store.tunnels, item["id"])
            self.refresh()

    def start(self, tunnel_id):
        item = self.store.find(self.store.tunnels, tunnel_id)
        if not item:
            return
        live = self.running.get(tunnel_id)
        if live and live.state in (CONNECTING, ACTIVE):
            return
        session = self.store.session(item["session_id"])
        if not session:
            ui.error(self.window, "The SSH session for this tunnel was deleted",
                     "Edit the tunnel and choose another one.")
            return
        if live:
            live.stop()
        try:
            self.running[tunnel_id] = Tunnel(session, item)
        except (OSError, RuntimeError) as exc:
            ui.error(self.window, "Could not start the tunnel", str(exc))
        self.refresh()

    def stop(self, tunnel_id):
        live = self.running.pop(tunnel_id, None)
        if live:
            live.stop()
            self.refresh()

    def start_selected(self):
        if self.selected_id():
            self.start(self.selected_id())

    def stop_selected(self):
        if self.selected_id():
            self.stop(self.selected_id())

    def toggle_selected(self):
        live = self.running.get(self.selected_id())
        if live and live.state in (CONNECTING, ACTIVE):
            self.stop_selected()
        else:
            self.start_selected()

    def shutdown(self):
        GLib.source_remove(self._timer)
        for live in self.running.values():
            live.stop()
        self.running.clear()
