"""A tab that supervises an RDP or VNC viewer window."""

import subprocess
import threading

from . import commands, ui
from .ui import Gtk

MAX_LOG_LINES = 400

PROGRAMS = {
    "rdp": (("xfreerdp3", "xfreerdp"), "freerdp3-x11"),
    "vnc": (("xtigervncviewer", "vncviewer"), "tigervnc-viewer"),
}


class RemoteTab(Gtk.Box):
    def __init__(self, window, session):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_border_width(16)
        self.window = window
        self.session = session
        self.kind = session["type"]
        self.title = session["name"]
        self.process = None
        self.closed = False
        self.stopping = False

        heading = Gtk.Label(xalign=0)
        heading.set_markup("<big><b>%s</b></big>" % ui.GLib.markup_escape_text(
            "%s  —  %s %s:%d" % (session["name"], self.kind.upper(),
                                 session["host"], session["port"])))
        self.pack_start(heading, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.pack_start(self.status, False, False, 0)

        row = Gtk.Box(spacing=8)
        self.connect_button = ui.text_button("Connect", lambda _b: self.start())
        self.disconnect_button = ui.text_button("Disconnect", lambda _b: self.stop())
        row.pack_start(self.connect_button, False, False, 0)
        row.pack_start(self.disconnect_button, False, False, 0)
        self.pack_start(row, False, False, 0)

        self.log = Gtk.TextView(editable=False, monospace=True,
                                wrap_mode=Gtk.WrapMode.WORD_CHAR)
        expander = Gtk.Expander(label="Viewer messages")
        expander.add(ui.scrolled(self.log))
        self.expander = expander
        self.pack_start(expander, True, True, 0)
        self.show_all()
        self._set_running(False, "Not connected.")

    @property
    def icon(self):
        return "computer-symbolic"

    @property
    def running(self):
        return self.process is not None and self.process.poll() is None

    def _set_running(self, running, text):
        self.status.set_text(text)
        self.connect_button.set_sensitive(not running)
        self.disconnect_button.set_sensitive(running)

    def start(self):
        if self.running:
            return
        names, package = PROGRAMS[self.kind]
        program = commands.find_program(*names)
        if not program:
            self._set_running(False, "The viewer is not installed. Install it with: "
                                     "sudo apt install " + package)
            return
        stdin_text = None
        if self.kind == "rdp":
            password = ui.ask_text(
                self.window, "RDP password",
                "Password for %s on %s (it is not saved):" % (
                    self.session["user"] or "the remote user", self.session["host"]),
                secret=True)
            if password is None:
                self._set_running(False, "Cancelled.")
                return
            try:
                args = commands.rdp_args(self.session, password)
            except ValueError as exc:
                self._set_running(False, str(exc))
                return
            argv = [program, "/args-from:stdin"]
            stdin_text = "".join(a + "\n" for a in args)
        else:
            argv = commands.vnc_argv(program, self.session)
        self.log.get_buffer().set_text("")
        try:
            process = subprocess.Popen(
                argv, stdin=subprocess.PIPE if stdin_text else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                start_new_session=True)
        except OSError as exc:
            self._set_running(False, "Could not start the viewer: %s" % exc)
            return
        if stdin_text:
            try:
                process.stdin.write(stdin_text.encode("utf-8"))
                process.stdin.close()
            except OSError:
                pass  # the viewer exited early; its messages explain why
        self.process = process
        self.stopping = False
        self._set_running(True, "The remote desktop is open in its own window.")
        threading.Thread(target=self._read, args=(process,), daemon=True).start()
        self.window.tab_state_changed(self)

    def _read(self, process):
        for line in process.stdout:
            ui.post(self._append, line.decode("utf-8", "replace"))
        process.stdout.close()
        ui.post(self._ended, process, process.wait())

    def _append(self, line):
        if self.closed:
            return
        buffer = self.log.get_buffer()
        buffer.insert(buffer.get_end_iter(), line)
        extra = buffer.get_line_count() - MAX_LOG_LINES
        if extra > 0:
            buffer.delete(buffer.get_start_iter(), buffer.get_iter_at_line(extra))

    def _ended(self, process, code):
        if self.closed or process is not self.process:
            return
        if self.stopping or code == 0:
            self._set_running(False, "Disconnected.")
        else:
            self._set_running(False, "The viewer ended with exit status %d. See the "
                                     "messages below." % code)
            self.expander.set_expanded(True)
        self.window.tab_state_changed(self)

    def stop(self):
        if not self.running:
            return
        self.stopping = True
        process = self.process
        process.terminate()

        def force():
            if process.poll() is None:
                process.kill()
            return False
        ui.GLib.timeout_add_seconds(3, force)

    def needs_confirmation(self):
        return self.running

    def close(self):
        self.closed = True
        if self.running:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()

    def focus_content(self):
        self.connect_button.grab_focus()
