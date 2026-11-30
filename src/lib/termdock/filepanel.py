"""The file browser attached to one SSH tab."""

import os
import posixpath
import stat
import threading
import time
from urllib.parse import unquote, urlparse

from . import sftp, ui
from .commands import sftp_argv
from .ui import Gdk, GLib, Gtk, Pango

COL_ICON, COL_NAME, COL_SIZE, COL_TIME, COL_IS_DIR, COL_BYTES, COL_MTIME = range(7)


def human_size(size):
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return "%d %s" % (value, unit) if unit == "B" else "%.1f %s" % (value, unit)
        value /= 1024
    return "%.1f TB" % value


def list_directory(client, path):
    path = client.normalize(path)
    rows = []
    for entry in client.listdir_attr(path):
        if not sftp.safe_name(entry.filename):
            continue
        mode = entry.st_mode or 0
        is_dir = stat.S_ISDIR(mode)
        if stat.S_ISLNK(mode):
            try:
                target = client.stat(posixpath.join(path, entry.filename))
                is_dir = stat.S_ISDIR(target.st_mode)
            except OSError:
                pass
        rows.append((entry.filename, is_dir, entry.st_size or 0, entry.st_mtime or 0))
    rows.sort(key=lambda r: (not r[1], r[0].lower()))
    return path, rows


class FilePanel(Gtk.Box):
    def __init__(self, session, control_path):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.set_border_width(4)
        self.session = session
        self.control_path = control_path
        self.client = None
        self.channel = None
        self.path = "."
        self.home = "."
        self.rows = []
        self.alive = True
        self.cancel_event = None
        self.pending = 0
        self.worker = sftp.Worker(ui.post)
        self._build()
        self._set_state("Waiting for the SSH login to finish…")
        self._wait_id = GLib.timeout_add(500, self._wait_for_connection)

    # ---------------------------------------------------------------- layout
    def _build(self):
        bar = Gtk.Box(spacing=0)
        self.buttons = []
        for icon, tip, handler in (
                ("go-up-symbolic", "Parent folder", self.go_up),
                ("go-home-symbolic", "Home folder", self.go_home),
                ("view-refresh-symbolic", "Refresh", self.refresh),
                ("document-send-symbolic", "Upload files", self.upload_files),
                ("folder-open-symbolic", "Upload a folder", self.upload_folder),
                ("document-save-symbolic", "Download selected", self.download_selected),
                ("folder-new-symbolic", "New folder", self.new_folder),
                ("document-edit-symbolic", "Rename", self.rename_selected),
                ("edit-delete-symbolic", "Delete", self.delete_selected)):
            button = ui.icon_button(icon, tip, lambda _b, h=handler: h())
            bar.pack_start(button, False, False, 0)
            self.buttons.append(button)
        self.pack_start(bar, False, False, 0)

        self.path_entry = Gtk.Entry()
        self.path_entry.connect("activate",
                                lambda e: self.change_directory(e.get_text()))
        self.pack_start(self.path_entry, False, False, 0)

        self.store = Gtk.ListStore(str, str, str, str, bool, float, float)
        self.view = Gtk.TreeView(model=self.store)
        self.view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        name = Gtk.TreeViewColumn("Name")
        icon_cell = Gtk.CellRendererPixbuf()
        text_cell = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.MIDDLE)
        name.pack_start(icon_cell, False)
        name.pack_start(text_cell, True)
        name.add_attribute(icon_cell, "icon-name", COL_ICON)
        name.add_attribute(text_cell, "text", COL_NAME)
        name.set_expand(True)
        name.set_resizable(True)
        name.set_min_width(130)
        name.set_sort_column_id(COL_NAME)
        self.view.append_column(name)
        for title, column, sort in (("Size", COL_SIZE, COL_BYTES),
                                    ("Modified", COL_TIME, COL_MTIME)):
            col = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=column)
            col.set_sort_column_id(sort)
            col.set_resizable(True)
            self.view.append_column(col)
        self.view.connect("row-activated", self._activated)
        self.view.connect("button-press-event", self._button_press)
        self.view.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.view.drag_dest_add_uri_targets()
        self.view.connect("drag-data-received", self._dropped)
        self.pack_start(ui.scrolled(self.view), True, True, 0)

        self.hidden_check = Gtk.CheckButton(label="Show hidden files")
        self.hidden_check.connect("toggled", lambda _c: self._fill())
        self.pack_start(self.hidden_check, False, False, 0)

        progress_row = Gtk.Box(spacing=4)
        self.progress = Gtk.ProgressBar(show_text=True)
        self.progress.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.cancel_button = ui.icon_button(
            "process-stop-symbolic", "Cancel transfer", lambda _b: self.cancel())
        progress_row.pack_start(self.progress, True, True, 0)
        progress_row.pack_start(self.cancel_button, False, False, 0)
        progress_row.set_no_show_all(True)
        self.progress.show()
        self.cancel_button.show()
        self.progress_row = progress_row
        self.pack_start(progress_row, False, False, 0)

        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_max_width_chars(32)
        self.status.set_selectable(True)
        self.pack_start(self.status, False, False, 0)
        self.retry_button = ui.text_button("Retry", lambda _b: self.retry())
        self.retry_button.set_no_show_all(True)
        self.pack_start(self.retry_button, False, False, 0)
        self.show_all()

    def _set_state(self, text, retry=False):
        self.status.set_text(text)
        self.retry_button.set_visible(retry)
        ready = self.client is not None
        for button in self.buttons:
            button.set_sensitive(ready)
        self.path_entry.set_sensitive(ready)

    def _window(self):
        top = self.get_toplevel()
        return top if isinstance(top, Gtk.Window) else None

    # ---------------------------------------------------------------- connection
    def _wait_for_connection(self):
        if not self.alive:
            return False
        if not os.path.exists(self.control_path):
            return True
        self._wait_id = 0
        self._connect()
        return False

    def _connect(self):
        self._set_state("Opening file browser…")
        argv = sftp_argv(self.session, self.control_path)

        def job():
            client, channel = sftp.open_client(argv)
            if not self.alive:
                channel.close()
                raise OSError("closed")
            home = client.normalize(".")
            return client, channel, home, list_directory(client, home)

        def done(result):
            client, channel, home, listing = result
            if not self.alive:
                channel.close()
                return
            self.client, self.channel, self.home = client, channel, home
            self._show_listing(listing)

        def failed(exc):
            if self.alive:
                self._set_state("File browser unavailable: %s" % exc, retry=True)

        self.worker.submit(job, done, failed)

    def retry(self):
        if os.path.exists(self.control_path):
            self._connect()
        else:
            self._set_state("The SSH session is not connected.", retry=True)

    def close(self):
        self.alive = False
        if self._wait_id:
            GLib.source_remove(self._wait_id)
            self._wait_id = 0
        self.cancel()
        self.worker.stop()
        if self.channel:
            self.channel.close()
        self.client = self.channel = None
        # give an interrupted download the chance to delete its partial file
        self.worker.join(timeout=2)

    def disconnected(self):
        self.close()
        self.store.clear()
        self._set_state("Session ended.")

    def _failed(self, exc):
        if not self.alive:
            return
        if self.channel and self.channel.proc.poll() is not None:
            self.channel.close()
            self.client = self.channel = None
            self._set_state("The file connection was lost.", retry=True)
            return
        text = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
        ui.error(self._window(), "File operation failed", text)
        self._set_state("")

    def _run(self, job, done=None):
        if not self.client:
            return
        client = self.client
        self.worker.submit(
            lambda: job(client),
            lambda result: self.alive and done and done(result),
            self._failed)

    # ---------------------------------------------------------------- browsing
    def change_directory(self, path):
        if path.startswith("~"):
            path = self.home + path[1:]
        elif not path.startswith("/"):
            path = posixpath.join(self.path, path)
        self._run(lambda c: list_directory(c, path), self._show_listing)

    def refresh(self):
        self.change_directory(self.path)

    def go_up(self):
        self.change_directory(posixpath.dirname(self.path) or "/")

    def go_home(self):
        self.change_directory(self.home)

    def _show_listing(self, listing):
        self.path, self.rows = listing
        self.path_entry.set_text(self.path)
        self._fill()
        self._set_state("")

    def _fill(self):
        self.store.clear()
        for name, is_dir, size, mtime in self.rows:
            if name.startswith(".") and not self.hidden_check.get_active():
                continue
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime))
            self.store.append([
                "folder" if is_dir else "text-x-generic", name,
                "" if is_dir else human_size(size), when, is_dir,
                float(size), float(mtime)])

    def selected(self):
        model, paths = self.view.get_selection().get_selected_rows()
        return [(model[p][COL_NAME], model[p][COL_IS_DIR]) for p in paths]

    def _activated(self, view, path, _column):
        row = view.get_model()[path]
        if row[COL_IS_DIR]:
            self.change_directory(posixpath.join(self.path, row[COL_NAME]))
        else:
            self.download_selected()

    def _button_press(self, view, event):
        if event.button != 3:
            return False
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        if hit and not view.get_selection().path_is_selected(hit[0]):
            view.get_selection().unselect_all()
            view.get_selection().select_path(hit[0])
        ui.menu_popup([
            ("Download…", self.download_selected),
            ("Upload files…", self.upload_files),
            ("Upload folder…", self.upload_folder),
            None,
            ("New folder…", self.new_folder),
            ("Rename…", self.rename_selected),
            ("Delete…", self.delete_selected),
        ], event)
        return True

    # ---------------------------------------------------------------- changes
    def new_folder(self):
        name = ui.ask_text(self._window(), "New folder", "Folder name:")
        if name is None:
            return
        if not sftp.safe_name(name):
            ui.error(self._window(), "That is not a valid folder name.")
            return
        target = posixpath.join(self.path, name)
        self._run(lambda c: c.mkdir(target), lambda _r: self.refresh())

    def rename_selected(self):
        chosen = self.selected()
        if len(chosen) != 1:
            ui.error(self._window(), "Select exactly one item to rename.")
            return
        old = chosen[0][0]
        new = ui.ask_text(self._window(), "Rename", "New name for %s:" % old, old)
        if new is None or new == old:
            return
        if not sftp.safe_name(new):
            ui.error(self._window(), "That is not a valid name.")
            return
        source = posixpath.join(self.path, old)
        target = posixpath.join(self.path, new)
        # SFTP rename refuses to overwrite, which is what we want
        self._run(lambda c: c.rename(source, target), lambda _r: self.refresh())

    def delete_selected(self):
        chosen = self.selected()
        if not chosen:
            return
        names = "\n".join(n + ("/" if d else "") for n, d in chosen[:10])
        if len(chosen) > 10:
            names += "\n… and %d more" % (len(chosen) - 10)
        if not ui.confirm(
                self._window(),
                "Permanently delete %d item(s) on %s?" % (len(chosen), self.session["host"]),
                names + "\n\nFolders are deleted with everything inside. This cannot be undone.",
                "Delete", destructive=True):
            return
        paths = [posixpath.join(self.path, n) for n, _d in chosen]
        self._transfer("Deleting", lambda c, p: [sftp.remove(c, x, p) for x in paths])

    # ---------------------------------------------------------------- transfers
    def cancel(self):
        if self.cancel_event:
            self.cancel_event.set()

    def _transfer(self, verb, job):
        """Run a cancellable job with the progress bar."""
        if not self.client:
            return
        event = threading.Event()
        last = [0.0]

        def report(name, done, total):
            now = time.monotonic()
            if now - last[0] < 0.1 and done < total:
                return
            last[0] = now
            ui.post(self._show_progress, "%s %s" % (verb, name),
                    done / total if total else 1.0)

        progress = sftp.Progress(report, event)
        self.pending += 1

        def run(client):
            self.cancel_event = event
            ui.post(self._show_progress, verb + "…", 0.0)
            try:
                job(client, progress)
            except sftp.Cancelled:
                return "cancelled"
            return "done"

        def finished(outcome):
            self._transfer_ended()
            self.refresh()
            if outcome == "cancelled":
                GLib.timeout_add(300, lambda: self.alive and
                                 self.status.set_text("%s cancelled." % verb) and False)
            elif progress.skipped:
                ui.error(self._window(), "Some items were skipped",
                         "\n".join(progress.skipped[:20]))

        def failed(exc):
            self._transfer_ended()
            self._failed(exc)

        client = self.client
        self.worker.submit(lambda: run(client),
                           lambda r: self.alive and finished(r), failed)

    def _show_progress(self, text, fraction):
        if self.alive and self.pending:
            self.progress_row.show()
            self.progress.set_text(text)
            self.progress.set_fraction(min(max(fraction, 0.0), 1.0))

    def _transfer_ended(self):
        self.pending -= 1
        if self.pending <= 0:
            self.pending = 0
            self.progress_row.hide()

    def download_selected(self):
        chosen = self.selected()
        if not chosen:
            ui.error(self._window(), "Select the files to download first.")
            return
        sources = [posixpath.join(self.path, n) for n, _d in chosen]
        dialog = Gtk.FileChooserNative.new(
            "Download to folder", self._window(),
            Gtk.FileChooserAction.SELECT_FOLDER, "Download", "Cancel")
        start = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        dialog.set_current_folder(start or os.path.expanduser("~"))
        answer = dialog.run()
        folder = dialog.get_filename()
        dialog.destroy()
        if answer == Gtk.ResponseType.ACCEPT and folder:
            self.download_to(sources, folder)

    def download_to(self, sources, folder):
        pairs = [(s, os.path.join(folder, posixpath.basename(s))) for s in sources]
        existing = [l for _r, l in pairs if os.path.lexists(l)]
        if existing and not ui.confirm(
                self._window(), "Replace %d existing item(s)?" % len(existing),
                "\n".join(existing[:10]), "Replace", destructive=True):
            return
        self._transfer("Downloading",
                       lambda c, p: [sftp.download(c, r, l, p) for r, l in pairs])

    def _choose_local(self, title, action):
        dialog = Gtk.FileChooserNative.new(
            title, self._window(), action, "Upload", "Cancel")
        dialog.set_select_multiple(True)
        answer = dialog.run()
        names = dialog.get_filenames()
        dialog.destroy()
        return names if answer == Gtk.ResponseType.ACCEPT else []

    def upload_files(self):
        self.upload_paths(self._choose_local("Upload files",
                                             Gtk.FileChooserAction.OPEN))

    def upload_folder(self):
        self.upload_paths(self._choose_local("Upload folders",
                                             Gtk.FileChooserAction.SELECT_FOLDER))

    def upload_paths(self, paths):
        if not paths or not self.client:
            return
        folder = self.path
        pairs = [(p, posixpath.join(folder, os.path.basename(p.rstrip("/"))))
                 for p in paths]

        def check(client):
            return [r for _l, r in pairs if sftp.remote_exists(client, r)]

        def proceed(existing):
            if existing and not ui.confirm(
                    self._window(),
                    "Replace %d existing item(s) on the server?" % len(existing),
                    "\n".join(existing[:10]), "Replace", destructive=True):
                return
            self._transfer("Uploading",
                           lambda c, p: [sftp.upload(c, l, r, p) for l, r in pairs])

        self._run(check, proceed)

    def _dropped(self, widget, context, _x, _y, data, _info, when):
        paths = []
        for uri in data.get_uris():
            parsed = urlparse(uri)
            if parsed.scheme == "file":
                paths.append(unquote(parsed.path))
        widget.stop_emission_by_name("drag-data-received")
        Gtk.drag_finish(context, bool(paths), False, when)
        self.upload_paths(paths)
