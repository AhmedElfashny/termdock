"""Small GTK helpers shared by all panels."""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango, Vte  # noqa: E402,F401


def post(function, *args):
    """Run `function` once on the UI thread. Safe to call from any thread."""
    def run():
        function(*args)
        return False
    GLib.idle_add(run)


REQUIRED_ICONS = (
    "go-up-symbolic", "go-home-symbolic", "view-refresh-symbolic",
    "document-send-symbolic", "folder-open-symbolic", "document-save-symbolic",
    "folder-new-symbolic", "document-edit-symbolic", "edit-delete-symbolic",
    "edit-copy-symbolic", "media-record-symbolic", "network-server-symbolic",
    "folder", "text-x-generic")


def ensure_icons():
    """Use Adwaita icons if the desktop's icon theme lacks ones we need."""
    theme = Gtk.IconTheme.get_default()
    if not all(theme.has_icon(name) for name in REQUIRED_ICONS):
        Gtk.Settings.get_default().props.gtk_icon_theme_name = "Adwaita"


def _message(parent, kind, buttons, title, detail):
    dialog = Gtk.MessageDialog(
        transient_for=parent, modal=True, message_type=kind,
        buttons=buttons, text=title)
    if detail:
        dialog.format_secondary_text(detail)
    return dialog


def error(parent, title, detail=""):
    dialog = _message(parent, Gtk.MessageType.ERROR, Gtk.ButtonsType.CLOSE,
                      title, detail)
    dialog.connect("response", lambda d, _r: d.destroy())
    dialog.show_all()


def confirm(parent, title, detail="", action="OK", destructive=False):
    dialog = _message(parent, Gtk.MessageType.QUESTION, Gtk.ButtonsType.NONE,
                      title, detail)
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    button = dialog.add_button(action, Gtk.ResponseType.OK)
    if destructive:
        button.get_style_context().add_class("destructive-action")
    dialog.set_default_response(Gtk.ResponseType.CANCEL)
    answer = dialog.run()
    dialog.destroy()
    return answer == Gtk.ResponseType.OK


def ask_text(parent, title, label, value="", secret=False):
    """Return the entered text, or None if cancelled."""
    dialog = Gtk.Dialog(title=title, transient_for=parent, modal=True)
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    dialog.add_button("OK", Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.OK)
    box = dialog.get_content_area()
    box.set_border_width(12)
    box.set_spacing(8)
    prompt = Gtk.Label(label=label, xalign=0)
    prompt.set_line_wrap(True)
    prompt.set_max_width_chars(60)
    entry = Gtk.Entry(text=value, activates_default=True, width_chars=40)
    entry.set_visibility(not secret)
    box.add(prompt)
    box.add(entry)
    dialog.show_all()
    answer = dialog.run()
    text = entry.get_text()
    dialog.destroy()
    return text if answer == Gtk.ResponseType.OK else None


def icon_button(icon, tooltip, handler=None, toggle=False):
    button = Gtk.ToggleButton() if toggle else Gtk.Button()
    button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.SMALL_TOOLBAR))
    button.set_tooltip_text(tooltip)
    button.set_relief(Gtk.ReliefStyle.NONE)
    button.get_accessible().set_name(tooltip)
    if handler:
        button.connect("toggled" if toggle else "clicked", handler)
    return button


def text_button(label, handler, tooltip=None):
    button = Gtk.Button(label=label)
    if tooltip:
        button.set_tooltip_text(tooltip)
    button.connect("clicked", handler)
    return button


def scrolled(child):
    window = Gtk.ScrolledWindow()
    window.set_hexpand(True)
    window.set_vexpand(True)
    window.add(child)
    return window


def menu_popup(entries, event):
    """entries: (label, callback), (label, callback, ticked) or None (separator)."""
    menu = Gtk.Menu()
    for entry in entries:
        if entry is None:
            menu.append(Gtk.SeparatorMenuItem())
            continue
        label, callback = entry[:2]
        if len(entry) == 3:
            item = Gtk.CheckMenuItem(label=label)
            item.set_active(entry[2])  # before connecting, so it does not fire
        else:
            item = Gtk.MenuItem(label=label)
        item.connect("activate", lambda _i, cb=callback: cb())
        menu.append(item)
    menu.show_all()
    menu.popup_at_pointer(event)
    return menu
