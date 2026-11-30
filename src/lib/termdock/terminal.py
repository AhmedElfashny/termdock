"""A tab holding a terminal: an SSH session, a local shell or a helper command."""

import os
import signal
import termios

from . import commands, ui
from .filepanel import FilePanel
from .ui import Gdk, GLib, Gtk, Pango, Vte

PALETTE = ("#2b3038", "#e06c75", "#8cc265", "#d19a66", "#5aa9e6", "#c07bd8",
           "#4fc1b6", "#c8ced6", "#5c6370", "#ff7b86", "#a5e075", "#f0c27b",
           "#7cc3ff", "#de9bf0", "#6fe0d4", "#ffffff")


def _rgba(value):
    color = Gdk.RGBA()
    color.parse(value)
    return color


class TerminalTab(Gtk.Box):
    """kind is 'ssh', 'local' or 'command'."""

    def __init__(self, window, kind, title, session=None, argv=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self.kind = kind
        self.title = title
        self.session = session
        self.argv = argv
        self.pid = None
        self.running = False
        self.closed = False
        self.control_path = None
        self.files = None
        self._watch_id = 0
        self._selection_changed = False

        self.info = Gtk.InfoBar()
        self.info.set_no_show_all(True)
        self.info_label = Gtk.Label(xalign=0)
        self.info_label.set_line_wrap(True)
        self.info.get_content_area().add(self.info_label)
        self.info_label.show()
        self.info.add_button("Run again" if kind == "command" else "Reconnect", 1)
        self.info.add_button("Close tab", 2)
        self.info.connect("response", self._info_response)
        self.pack_start(self.info, False, False, 0)

        self.terminal = Vte.Terminal()
        settings = window.store.settings
        self.terminal.set_font(Pango.FontDescription(settings["font"]))
        self.terminal.set_scrollback_lines(settings["scrollback"])
        self.terminal.set_colors(_rgba("#d6dbe1"), _rgba("#171b20"),
                                 [_rgba(c) for c in PALETTE])
        self.terminal.set_mouse_autohide(True)
        self.terminal.connect("child-exited", self._child_exited)
        self.terminal.connect("commit", self._commit)
        self.terminal.connect("key-press-event", self._key_press)
        self.terminal.connect("button-press-event", self._button_press)
        self.terminal.connect("button-release-event", self._button_release)
        self.terminal.connect("selection-changed", self._on_selection)
        row = Gtk.Box()
        row.pack_start(self.terminal, True, True, 0)
        row.pack_start(Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL,
                                     adjustment=self.terminal.get_vadjustment()),
                       False, False, 0)
        self.pack_start(row, True, True, 0)
        self.show_all()
        self.start()

    @property
    def icon(self):
        return {"ssh": "network-server-symbolic",
                "local": "utilities-terminal-symbolic"}.get(
                    self.kind, "system-run-symbolic")

    # ---------------------------------------------------------------- process
    def start(self):
        self.info.hide()
        env = None
        if self.kind == "ssh":
            if self.files:
                self.files.close()
                self.files.destroy()
            self.control_path = commands.new_control_path()
            argv = commands.ssh_argv(self.session, self.control_path)
            self.files = FilePanel(self.session, self.control_path)
            self.window.files_changed(self)
            self._watch_shell()
        elif self.kind == "local":
            argv = [os.environ.get("SHELL") or "/bin/bash"]
        else:
            argv = self.argv
        self.running = True
        self.terminal.spawn_async(
            Vte.PtyFlags.DEFAULT, os.path.expanduser("~"), argv, env,
            GLib.SpawnFlags.SEARCH_PATH, None, None, -1, None, self._spawned)

    def _watch_shell(self):
        """Release the file panel as soon as the remote shell has ended.

        ssh stays alive while anything else shares its connection, so `exit`
        would hang for as long as the file panel is attached. When the shell
        channel closes, ssh switches the local terminal out of raw mode.
        """
        self._unwatch()
        seen_raw = [False]

        def check():
            pty = self.terminal.get_pty()
            if not pty or not self.running:
                return True
            try:
                line_mode = termios.tcgetattr(pty.get_fd())[3] & termios.ICANON
            except (termios.error, OSError):
                return True
            if not line_mode:
                seen_raw[0] = True
            elif seen_raw[0]:
                self._watch_id = 0
                self.files.disconnected()
                return False
            return True

        self._watch_id = GLib.timeout_add(300, check)

    def _unwatch(self):
        if self._watch_id:
            GLib.source_remove(self._watch_id)
            self._watch_id = 0

    def _spawned(self, _terminal, pid, error, *_data):
        if error or pid is None or pid < 0:
            self.running = False
            self._show_ended("Could not start: %s" %
                             (error.message if error else "unknown error"))
            return
        self.pid = pid
        if self.closed:
            self._hangup()

    def _child_exited(self, _terminal, status):
        self.running = False
        self.pid = None
        self._unwatch()
        if self.control_path and os.path.exists(self.control_path):
            try:
                os.unlink(self.control_path)
            except OSError:
                pass
        if self.closed:
            return
        if self.files:
            self.files.disconnected()
        if os.WIFEXITED(status):
            code = os.WEXITSTATUS(status)
            text = ("Finished successfully." if code == 0
                    else "Ended with exit status %d." % code)
        else:
            text = "Ended by a signal."
        self._show_ended(text)
        self.window.tab_state_changed(self)

    def _show_ended(self, text):
        self.info_label.set_text(text)
        self.info.show()

    def _info_response(self, _bar, response):
        if response == 1:
            self.start()
            self.window.tab_state_changed(self)
            self.terminal.grab_focus()
        else:
            self.window.close_tab(self)

    def _hangup(self):
        if self.pid:
            try:
                os.kill(self.pid, signal.SIGHUP)
            except ProcessLookupError:
                pass

    def needs_confirmation(self):
        if not self.running:
            return False
        if self.kind == "ssh":
            return True
        # a local shell only matters when something is running in it
        pty = self.terminal.get_pty()
        if not pty or not self.pid:
            return False
        try:
            return os.tcgetpgrp(pty.get_fd()) != self.pid
        except OSError:
            return False

    def close(self):
        self.closed = True
        self._unwatch()
        if self.files:
            self.files.close()
            self.files.destroy()  # it lives in the sidebar, not in this tab
            self.files = None
        self._hangup()

    # ---------------------------------------------------------------- input
    def send(self, text):
        if self.running:
            self.terminal.feed_child(text.encode("utf-8"))

    def current_line(self):
        """Text of the line the cursor is on."""
        _column, row = self.terminal.get_cursor_position()
        result = self.terminal.get_text_range_format(
            Vte.Format.TEXT, row, 0, row, self.terminal.get_column_count())
        text = result[0] if isinstance(result, tuple) else result
        return text or ""

    def _commit(self, _terminal, text, _size):
        self.window.terminal_input(self, text)

    def copy(self):
        if self.terminal.get_has_selection():
            self.terminal.copy_clipboard_format(Vte.Format.TEXT)

    def _on_selection(self, _terminal):
        self._selection_changed = True

    def copy_new_selection(self):
        """Copy a freshly made selection if "Copy on select" is on."""
        if self.closed:
            return False
        changed, self._selection_changed = self._selection_changed, False
        if changed and self.window.store.settings["copy_on_select"]:
            self.copy()
        return False

    def _button_release(self, _widget, event):
        if event.button == 1:
            # let the terminal finish the selection first
            GLib.idle_add(self.copy_new_selection)
        return False

    def select_all(self):
        self.terminal.select_all()
        GLib.idle_add(self.copy_new_selection)

    def toggle_copy_on_select(self):
        settings = self.window.store.settings
        settings["copy_on_select"] = not settings["copy_on_select"]
        self.window.store.save()

    def paste(self):
        self.terminal.paste_clipboard()

    def zoom(self, step):
        scale = 1.0 if step == 0 else self.terminal.get_font_scale() + step * 0.1
        self.terminal.set_font_scale(min(max(scale, 0.5), 3.0))

    def _key_press(self, _widget, event):
        ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        shift = event.state & Gdk.ModifierType.SHIFT_MASK
        key = Gdk.keyval_name(event.keyval) or ""
        if ctrl and shift and key in ("C", "c"):
            self.copy()
        elif ctrl and shift and key in ("V", "v"):
            self.paste()
        elif ctrl and key in ("plus", "equal", "KP_Add"):
            self.zoom(1)
        elif ctrl and key in ("minus", "KP_Subtract"):
            self.zoom(-1)
        elif ctrl and key in ("0", "KP_0"):
            self.zoom(0)
        else:
            return False
        return True

    def _button_press(self, _widget, event):
        if event.button != 3:
            return False
        ui.menu_popup([
            ("Copy", self.copy),
            ("Paste", self.paste),
            ("Select all", self.select_all),
            ("Copy on select", self.toggle_copy_on_select,
             self.window.store.settings["copy_on_select"]),
            None,
            ("Larger text", lambda: self.zoom(1)),
            ("Smaller text", lambda: self.zoom(-1)),
            ("Normal text size", lambda: self.zoom(0)),
        ], event)
        return True

    def focus_content(self):
        self.terminal.grab_focus()
