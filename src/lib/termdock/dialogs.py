"""Editors for sessions, tunnels and macros."""

import copy

from . import store, ui
from .ui import Gtk

X11_LABELS = {
    "trusted": "On (trusted: use only with servers you trust)",
    "restricted": "On, restricted (some apps may not work)",
    "off": "Off",
}
KIND_LABELS = {
    "local": "Local (-L): a port on this laptop leads to the destination",
    "remote": "Remote (-R): a port on the server leads to the destination",
    "dynamic": "Dynamic (-D): SOCKS proxy on this laptop",
}


class Form(Gtk.Dialog):
    def __init__(self, parent, title):
        super().__init__(title=title, transient_for=parent, modal=True)
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.add_button("Save", Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        self.grid = Gtk.Grid(column_spacing=10, row_spacing=6, border_width=12)
        self.message = Gtk.Label(xalign=0)
        self.message.set_line_wrap(True)
        self.message.set_max_width_chars(60)
        box = self.get_content_area()
        box.add(self.grid)
        box.add(self.message)
        self.row = 0

    def add_row(self, label, widget):
        title = Gtk.Label(label=label, xalign=1)
        widget.set_hexpand(True)
        widget.get_accessible().set_name(label or "option")
        self.grid.attach(title, 0, self.row, 1, 1)
        self.grid.attach(widget, 1, self.row, 1, 1)
        self.row += 1
        return title, widget

    def entry(self, label, value="", placeholder=""):
        widget = Gtk.Entry(text=str(value), activates_default=True, width_chars=36)
        widget.set_placeholder_text(placeholder)
        self.add_row(label, widget)
        return widget

    def combo(self, label, options, active):
        widget = Gtk.ComboBoxText()
        for key, text in options:
            widget.append(key, text)
        widget.set_active_id(active)
        self.add_row(label, widget)
        return widget

    def spin(self, label, value, low, high):
        widget = Gtk.SpinButton.new_with_range(low, high, 1)
        widget.set_value(value)
        widget.set_activates_default(True)
        self.add_row(label, widget)
        return widget

    def check(self, label, active):
        widget = Gtk.CheckButton(label=label)
        widget.set_active(active)
        self.add_row("", widget)
        return widget

    def run_until_valid(self, collect, validate):
        """Show the dialog until the input is valid or cancelled."""
        result = None
        while self.run() == Gtk.ResponseType.OK:
            item = collect()
            problem = validate(item)
            if not problem:
                result = item
                break
            self.message.set_markup(
                "<span foreground='#d1434b'>%s</span>"
                % ui.GLib.markup_escape_text(problem))
        self.destroy()
        return result


def _port(widget):
    widget.update()
    return widget.get_value_as_int()


def edit_session(parent, session, groups=()):
    """Return the new or changed session, or None if cancelled."""
    is_new = session is None or not session.get("id")
    item = copy.deepcopy(store.SESSION_DEFAULTS)
    item.update(session or {})
    if not item["id"]:
        item["id"] = store.new_id()
    form = Form(parent, "New session" if is_new else "Edit session")

    kind = form.combo("Type", [("ssh", "SSH (with SFTP files)"),
                               ("rdp", "RDP (remote desktop)"),
                               ("vnc", "VNC")], item["type"])
    name = form.entry("Name", item["name"], "Web server")
    group = Gtk.ComboBoxText.new_with_entry()
    for value in sorted(set(groups)):
        group.append_text(value)
    group.get_child().set_text(item["group"])
    group.get_child().set_placeholder_text("Optional folder in the list")
    form.add_row("Folder", group)
    host = form.entry("Host", item["host"], "IP address or host name")
    port = form.spin("Port", item["port"], 1, 65535)
    user = form.entry("User", item["user"])

    rows = {"ssh": [], "rdp": [], "vnc": []}

    def tagged(tag, widget):
        title = form.grid.get_child_at(0, form.row - 1)
        rows[tag].extend([title, widget])
        return widget

    identity = Gtk.Box(spacing=4)
    identity_entry = Gtk.Entry(text=item["identity_file"], activates_default=True)
    identity_entry.set_placeholder_text("Optional; default keys are used")

    def browse(_button):
        chooser = Gtk.FileChooserNative.new(
            "Private key", form, Gtk.FileChooserAction.OPEN, "Choose", "Cancel")
        chooser.set_show_hidden(True)
        if chooser.run() == Gtk.ResponseType.ACCEPT:
            identity_entry.set_text(chooser.get_filename())
        chooser.destroy()

    identity.pack_start(identity_entry, True, True, 0)
    identity.pack_start(ui.text_button("Browse…", browse), False, False, 0)
    form.add_row("Key file", identity)
    tagged("ssh", identity)
    jump = tagged("ssh", form.entry("Jump host", item["jump_host"],
                                    "Optional: user@gateway:22"))
    x11 = tagged("ssh", form.combo("X11 forwarding", list(X11_LABELS.items()),
                                   item["x11"]))

    domain = tagged("rdp", form.entry("Domain", item["domain"], "Optional"))
    resolution = tagged("rdp", form.entry("Window size", item["resolution"]))
    clipboard = tagged("rdp", form.check("Share the clipboard", item["clipboard"]))
    share = tagged("rdp", form.entry("Share folder", item["share_folder"],
                                     "Optional local folder visible remotely"))
    ignore = tagged("rdp", form.check(
        "Ignore certificate errors (unsafe)", item["ignore_cert"]))
    fullscreen = form.check("Full screen", item["fullscreen"])
    rows["rdp"].append(fullscreen)
    rows["vnc"].append(fullscreen)
    view_only = tagged("vnc", form.check("View only", item["view_only"]))
    note = Gtk.Label(xalign=0, label="Passwords are never saved.")
    form.add_row("", note)

    previous = [item["type"]]

    def show_rows(_combo=None):
        chosen = kind.get_active_id()
        for widgets in rows.values():
            for widget in widgets:
                widget.hide()
        for widget in rows[chosen]:
            widget.show_all()
        old = previous[0]
        if _combo and port.get_value_as_int() == store.DEFAULT_PORTS[old]:
            port.set_value(store.DEFAULT_PORTS[chosen])
        previous[0] = chosen
        user.set_sensitive(chosen != "vnc")
        form.resize(1, 1)

    kind.connect("changed", show_rows)
    form.show_all()
    show_rows()

    def collect():
        out = dict(item)
        out.update(
            type=kind.get_active_id(), name=name.get_text().strip(),
            group=group.get_child().get_text().strip(),
            host=host.get_text().strip(), port=_port(port),
            user=user.get_text().strip(),
            identity_file=identity_entry.get_text().strip(),
            jump_host=jump.get_text().strip(), x11=x11.get_active_id(),
            domain=domain.get_text().strip(),
            resolution=resolution.get_text().strip(),
            clipboard=clipboard.get_active(),
            share_folder=share.get_text().strip(),
            ignore_cert=ignore.get_active(), fullscreen=fullscreen.get_active(),
            view_only=view_only.get_active())
        if not out["name"]:
            out["name"] = out["host"]
        return out

    return form.run_until_valid(collect, store.validate_session)


def edit_tunnel(parent, tunnel, sessions):
    item = copy.deepcopy(store.TUNNEL_DEFAULTS)
    item.update(tunnel or {})
    if not item["id"]:
        item["id"] = store.new_id()
    form = Form(parent, "Edit tunnel" if tunnel else "New tunnel")
    ssh = [s for s in sessions if s["type"] == "ssh"]
    name = form.entry("Name", item["name"], "Database")
    current = item["session_id"] or (ssh[0]["id"] if ssh else "")
    via = form.combo("SSH session", [(s["id"], "%s (%s)" % (s["name"], s["host"]))
                                     for s in ssh], current)
    kind = form.combo("Type", list(KIND_LABELS.items()), item["kind"])
    address = form.entry("Listen address", item["listen_addr"], "127.0.0.1")
    listen = form.spin("Listen port", item["listen_port"], 1, 65535)
    dest = form.entry("Destination host", item["dest_host"],
                      "As seen from the other end")
    dest_port = form.spin("Destination port", item["dest_port"], 1, 65535)
    hint = Gtk.Label(
        xalign=0, label="127.0.0.1 keeps the port private to the listening machine.")
    form.add_row("", hint)

    def changed(_combo):
        needs = kind.get_active_id() != "dynamic"
        dest.set_sensitive(needs)
        dest_port.set_sensitive(needs)

    kind.connect("changed", changed)
    form.show_all()
    changed(kind)

    def collect():
        out = dict(item)
        out.update(
            name=name.get_text().strip(), session_id=via.get_active_id() or "",
            kind=kind.get_active_id(), listen_addr=address.get_text().strip(),
            listen_port=_port(listen), dest_host=dest.get_text().strip(),
            dest_port=_port(dest_port))
        return out

    return form.run_until_valid(
        collect, lambda t: store.validate_tunnel(t, sessions))


def edit_macro(parent, macro, text=""):
    item = copy.deepcopy(store.MACRO_DEFAULTS)
    item.update(macro or {"text": text})
    if not item["id"]:
        item["id"] = store.new_id()
    form = Form(parent, "Edit macro" if macro else "Save macro")
    name = form.entry("Name", item["name"], "Check disk space")
    view = Gtk.TextView(monospace=True)
    view.get_buffer().set_text(item["text"])
    frame = Gtk.Frame()
    area = ui.scrolled(view)
    area.set_size_request(420, 160)
    frame.add(area)
    form.add_row("Keystrokes", frame)
    delay = form.spin("Pause per line (ms)", item["delay_ms"], 0, 60000)
    hint = Gtk.Label(
        xalign=0, label="Each line break presses Enter.\nMacros are stored as plain "
                        "text: do not put passwords in them.")
    form.add_row("", hint)
    form.show_all()

    def collect():
        buffer = view.get_buffer()
        out = dict(item)
        out.update(
            name=name.get_text().strip(),
            text=buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True),
            delay_ms=_port(delay))
        return out

    def validate(m):
        if not m["name"]:
            return "Give the macro a name."
        if not m["text"]:
            return "The macro is empty."
        return None

    return form.run_until_valid(collect, validate)
