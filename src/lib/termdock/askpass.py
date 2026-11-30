"""SSH_ASKPASS helper: a dialog for tunnel passwords and host-key questions."""

import sys

from . import ui

Gtk = ui.Gtk


def main():
    prompt = sys.argv[1] if len(sys.argv) > 1 else "Password:"
    question = "(yes/no" in prompt
    dialog = Gtk.Dialog(title="TermDock — SSH tunnel")
    dialog.set_keep_above(True)
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    dialog.add_button("Yes, trust this host" if question else "OK",
                      Gtk.ResponseType.OK)
    box = dialog.get_content_area()
    box.set_border_width(12)
    box.set_spacing(8)
    label = Gtk.Label(label=prompt, xalign=0, selectable=True)
    label.set_line_wrap(True)
    label.set_max_width_chars(70)
    box.add(label)
    entry = None
    if question:
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
    else:
        dialog.set_default_response(Gtk.ResponseType.OK)
        entry = Gtk.Entry(visibility=False, activates_default=True)
        box.add(entry)
    dialog.show_all()
    if entry:
        entry.grab_focus()
    answer = dialog.run()
    text = entry.get_text() if entry else "yes"
    dialog.destroy()
    if answer != Gtk.ResponseType.OK:
        return 1
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
