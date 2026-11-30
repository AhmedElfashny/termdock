"""The main window: saved sessions on the left, tabs on the right."""

import copy

from . import APP_NAME, __version__, commands, dialogs, store, textfilter, ui
from .macros import MacroPanel
from .remote import RemoteTab
from .terminal import TerminalTab
from .tunnels import TunnelPanel
from .ui import Gdk, GLib, Gtk, Pango

CSS = b"""
.multiexec { background: #8f2f36; padding: 4px 8px; }
.multiexec label, .multiexec checkbutton { color: #ffffff; }
.welcome-title { font-size: 22px; font-weight: bold; }
.sidebar-arrow { padding: 0 1px; min-width: 16px; border-radius: 0; }
"""


def parse_quick_connect(text):
    """'user@host:port' -> unsaved SSH session, or None if it does not parse."""
    text = text.strip()
    user, host = "", text
    if "@" in text:
        user, host = text.rsplit("@", 1)
    port = 22
    if host.startswith("["):
        end = host.find("]")
        rest = host[end + 1:]
        host = host[1:end] if end > 0 else ""
        if rest:
            if not (rest.startswith(":") and rest[1:].isdecimal()):
                return None
            port = int(rest[1:])
    elif host.count(":") == 1:
        host, value = host.split(":")
        if not value.isdecimal():
            return None
        port = int(value)
    session = copy.deepcopy(store.SESSION_DEFAULTS)
    session.update(id=store.new_id(), name=text, host=host, port=port, user=user)
    return None if store.validate_session(session) else session


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app, data):
        super().__init__(application=app, title=APP_NAME)
        self.store = data
        self.mirroring = False
        self.closing = False
        self.target_checks = {}
        ui.ensure_icons()
        self.set_default_size(1200, 760)
        self.set_icon_name("termdock")

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self._build_header()
        outer = Gtk.Paned()
        self.sidebar = Gtk.Notebook()
        self.sidebar.append_page(self._build_sessions(), Gtk.Label(label="Sessions"))
        self.files_stack = Gtk.Stack()
        placeholder = Gtk.Label(label="Select a connected SSH tab\nto browse its files.")
        placeholder.set_justify(Gtk.Justification.CENTER)
        self.files_stack.add_named(placeholder, "none")
        self.sidebar.append_page(self.files_stack, Gtk.Label(label="Files"))
        self.tunnels = TunnelPanel(self)
        self.sidebar.append_page(self.tunnels, Gtk.Label(label="Tunnels"))
        self.macros = MacroPanel(self)
        self.sidebar.append_page(self.macros, Gtk.Label(label="Macros"))
        self.sidebar.set_size_request(300, -1)
        outer.pack1(self.sidebar, False, False)

        # the arrow stays beside the divider, so it is reachable in both states
        edge = Gtk.Box()
        self.sidebar_button = ui.icon_button(
            "pan-start-symbolic", "Hide the left panel",
            lambda _b: self.toggle_sidebar())
        self.sidebar_button.get_style_context().add_class("sidebar-arrow")
        self.sidebar_button.set_can_focus(False)  # typing stays in the terminal
        edge.pack_start(self.sidebar_button, False, False, 0)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.multi_bar = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                                     max_children_per_line=12)
        self.multi_bar.get_style_context().add_class("multiexec")
        self.multi_bar.set_no_show_all(True)
        right.pack_start(self.multi_bar, False, False, 0)
        self.stack = Gtk.Stack()
        self.stack.add_named(self._build_welcome(), "welcome")
        self.tabs = Gtk.Notebook(scrollable=True, show_border=False)
        self.tabs.connect("switch-page", self._switched)
        self.tabs.connect("page-reordered", self.tab_state_changed_by_order)
        self.stack.add_named(self.tabs, "tabs")
        right.pack_start(self.stack, True, True, 0)
        edge.pack_start(right, True, True, 0)
        outer.pack2(edge, True, False)
        outer.set_position(330)
        self.add(outer)

        self.connect("key-press-event", self._key_press)
        self.connect("delete-event", self._delete_event)
        self.refresh_sessions()
        self.show_all()
        self._apply_sidebar()
        if data.load_warning:
            GLib.idle_add(lambda: ui.error(self, "Settings problem",
                                           data.load_warning) and False)

    # ---------------------------------------------------------------- layout
    def _build_header(self):
        header = Gtk.HeaderBar(title=APP_NAME, show_close_button=True)
        header.pack_start(ui.text_button(
            "New session", lambda _b: self.new_session(), "Save a new connection"))
        header.pack_start(ui.text_button(
            "Local terminal", lambda _b: self.open_local(), "Ctrl+Shift+T"))
        self.multi_button = Gtk.ToggleButton(label="Multi-exec")
        self.multi_button.set_tooltip_text("Type into several terminals at once")
        self.multi_button.connect("toggled", self._multi_toggled)
        header.pack_start(self.multi_button)
        about = ui.icon_button("help-about-symbolic", "About", self._about)
        header.pack_end(about)
        self.quick = Gtk.Entry(width_chars=26)
        self.quick.set_placeholder_text("Quick SSH: user@host:port")
        self.quick.connect("activate", self._quick_connect)
        header.pack_end(self.quick)
        self.set_titlebar(header)

    def _build_welcome(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        title = Gtk.Label(label=APP_NAME)
        title.get_style_context().add_class("welcome-title")
        text = Gtk.Label(label="Double-click a saved session on the left,\n"
                               "or create one to get started.")
        text.set_justify(Gtk.Justification.CENTER)
        box.add(title)
        box.add(text)
        box.add(ui.text_button("New session", lambda _b: self.new_session()))
        box.add(ui.text_button("Local terminal", lambda _b: self.open_local()))
        return box

    def _build_sessions(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, border_width=4)
        bar = Gtk.Box()
        for icon, tip, handler in (
                ("list-add-symbolic", "New session", self.new_session),
                ("media-playback-start-symbolic", "Connect", self.connect_selected),
                ("document-edit-symbolic", "Edit session", self.edit_selected),
                ("edit-copy-symbolic", "Duplicate session", self.duplicate_selected),
                ("dialog-password-symbolic", "Set up key login (ssh-copy-id)",
                 self.copy_key_selected),
                ("edit-delete-symbolic", "Delete session", self.delete_selected)):
            bar.pack_start(ui.icon_button(icon, tip, lambda _b, h=handler: h()),
                           False, False, 0)
        box.pack_start(bar, False, False, 0)
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Search sessions")
        self.search.connect("search-changed", lambda _e: self.refresh_sessions())
        box.pack_start(self.search, False, False, 0)
        self.session_model = Gtk.TreeStore(str, str, str)  # id, icon, markup
        self.session_view = Gtk.TreeView(model=self.session_model,
                                         headers_visible=False)
        column = Gtk.TreeViewColumn("Session")
        pixbuf = Gtk.CellRendererPixbuf()
        text = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        column.pack_start(pixbuf, False)
        column.pack_start(text, True)
        column.add_attribute(pixbuf, "icon-name", 1)
        column.add_attribute(text, "markup", 2)
        self.session_view.append_column(column)
        self.session_view.connect("row-activated", self._session_activated)
        self.session_view.connect("button-press-event", self._session_click)
        box.pack_start(ui.scrolled(self.session_view), True, True, 0)
        return box

    def refresh_sessions(self):
        selected = self.selected_session_id()
        needle = self.search.get_text().lower()
        self.session_model.clear()
        folders = {}
        for s in sorted(self.store.sessions,
                        key=lambda s: (s["group"].lower(), s["name"].lower())):
            if needle and needle not in " ".join(
                    (s["name"], s["host"], s["user"], s["group"])).lower():
                continue
            parent = None
            if s["group"]:
                parent = folders.get(s["group"])
                if parent is None:
                    parent = folders[s["group"]] = self.session_model.append(
                        None, ["", "folder",
                               "<b>%s</b>" % GLib.markup_escape_text(s["group"])])
            target = s["host"]
            if s["user"] and s["type"] != "vnc":
                target = "%s@%s" % (s["user"], target)
            icon = ("network-server-symbolic" if s["type"] == "ssh"
                    else "computer-symbolic")
            markup = "%s\n<small>%s  %s:%d</small>" % (
                GLib.markup_escape_text(s["name"]), s["type"].upper(),
                GLib.markup_escape_text(target), s["port"])
            row = self.session_model.append(parent, [s["id"], icon, markup])
            if s["id"] == selected:
                self.session_view.expand_to_path(self.session_model.get_path(row))
                self.session_view.get_selection().select_iter(row)
        self.session_view.expand_all()

    # ---------------------------------------------------------------- sidebar
    def toggle_sidebar(self):
        settings = self.store.settings
        settings["sidebar_hidden"] = not settings["sidebar_hidden"]
        self.store.save()
        self._apply_sidebar()
        tab = self.current_tab()
        if tab:
            tab.focus_content()

    def _apply_sidebar(self):
        hidden = self.store.settings["sidebar_hidden"]
        # the divider keeps its position while the panel is hidden
        self.sidebar.set_visible(not hidden)
        text = "%s the left panel" % ("Show" if hidden else "Hide")
        self.sidebar_button.set_image(Gtk.Image.new_from_icon_name(
            "pan-end-symbolic" if hidden else "pan-start-symbolic",
            Gtk.IconSize.SMALL_TOOLBAR))
        self.sidebar_button.set_tooltip_text(text + " (Ctrl+Shift+B)")
        self.sidebar_button.get_accessible().set_name(text)

    # ---------------------------------------------------------------- sessions
    def selected_session_id(self):
        model, row = self.session_view.get_selection().get_selected()
        return model[row][0] if row else None

    def selected_session(self):
        return self.store.session(self.selected_session_id())

    def _groups(self):
        return [s["group"] for s in self.store.sessions if s["group"]]

    def new_session(self, preset=None):
        item = dialogs.edit_session(self, preset, self._groups())
        if item:
            self.store.upsert(self.store.sessions, item)
            self.refresh_sessions()
        return item

    def edit_selected(self):
        session = self.selected_session()
        if session:
            item = dialogs.edit_session(self, session, self._groups())
            if item:
                self.store.upsert(self.store.sessions, item)
                self.refresh_sessions()
                self.tunnels.refresh()

    def duplicate_selected(self):
        session = self.selected_session()
        if session:
            item = dict(session, id=store.new_id(), name=session["name"] + " (copy)")
            self.store.upsert(self.store.sessions, item)
            self.refresh_sessions()

    def delete_selected(self):
        session = self.selected_session()
        if not session:
            return
        used = [t["name"] for t in self.store.tunnels
                if t["session_id"] == session["id"]]
        detail = ("These tunnels use it and will stop working: " + ", ".join(used)
                  if used else "")
        if ui.confirm(self, "Delete session “%s”?" % session["name"], detail,
                      "Delete", destructive=True):
            self.store.remove(self.store.sessions, session["id"])
            self.refresh_sessions()
            self.tunnels.refresh()

    def connect_selected(self):
        session = self.selected_session()
        if session:
            self.open_session(session)

    def copy_key_selected(self):
        session = self.selected_session()
        if not session or session["type"] != "ssh":
            ui.error(self, "Select an SSH session first")
            return
        try:
            argv = commands.copy_id_argv(session)
        except ValueError as exc:
            ui.error(self, "Cannot set up key login", str(exc))
            return
        self.add_tab(TerminalTab(self, "command", "Key login: " + session["name"],
                                 argv=argv))

    def _session_activated(self, view, path, _column):
        session = self.store.session(view.get_model()[path][0])
        if session:
            self.open_session(session)
        elif view.row_expanded(path):
            view.collapse_row(path)
        else:
            view.expand_row(path, False)

    def _session_click(self, view, event):
        if event.button != 3:
            return False
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        if not hit:
            return False
        view.get_selection().select_path(hit[0])
        session = self.selected_session()
        if not session:
            return False
        entries = [("Connect", self.connect_selected), ("Edit…", self.edit_selected),
                   ("Duplicate", self.duplicate_selected)]
        if session["type"] == "ssh":
            entries.append(("Set up key login…", self.copy_key_selected))
        entries += [None, ("Delete…", self.delete_selected)]
        ui.menu_popup(entries, event)
        return True

    # ---------------------------------------------------------------- tabs
    def open_session(self, session):
        problem = store.validate_session(session)
        if problem:
            ui.error(self, "This session cannot be opened", problem)
            return None
        session = dict(session)
        if session["type"] == "ssh":
            tab = TerminalTab(self, "ssh", session["name"], session=session)
            self.add_tab(tab)
        else:
            tab = RemoteTab(self, session)
            self.add_tab(tab)
            tab.start()
        return tab

    def open_local(self):
        tab = TerminalTab(self, "local", "Local")
        self.add_tab(tab)
        return tab

    def _quick_connect(self, entry):
        session = parse_quick_connect(entry.get_text())
        if not session:
            ui.error(self, "Type the target as user@host or user@host:port")
            return
        entry.set_text("")
        self.open_session(session)

    def _tab_label(self, tab):
        box = Gtk.Box(spacing=6)
        box.pack_start(Gtk.Image.new_from_icon_name(tab.icon, Gtk.IconSize.MENU),
                       False, False, 0)
        label = Gtk.Label(label=tab.title)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_width_chars(min(len(tab.title), 12))
        label.set_max_width_chars(24)
        box.pack_start(label, True, True, 0)
        box.pack_start(ui.icon_button("window-close-symbolic", "Close tab",
                                      lambda _b: self.close_tab(tab)), False, False, 0)
        box.show_all()
        return box

    def add_tab(self, tab):
        tab.show()
        index = self.tabs.append_page(tab, self._tab_label(tab))
        self.tabs.set_tab_reorderable(tab, True)
        self.stack.set_visible_child_name("tabs")
        self.tabs.set_current_page(index)
        self.files_changed(tab)
        if self.multi_button.get_active():
            self._rebuild_targets()
        tab.focus_content()

    def all_tabs(self):
        return [self.tabs.get_nth_page(i) for i in range(self.tabs.get_n_pages())]

    def current_tab(self):
        index = self.tabs.get_current_page()
        return self.tabs.get_nth_page(index) if index >= 0 else None

    def current_terminal(self):
        tab = self.current_tab()
        return tab if isinstance(tab, TerminalTab) and tab.running else None

    def close_tab(self, tab, ask=True):
        if ask and tab.needs_confirmation() and not ui.confirm(
                self, "Close “%s”?" % tab.title,
                "The connection or program in this tab will end.", "Close tab",
                destructive=True):
            return
        self.macros.tab_closed(tab)
        tab.close()
        self.target_checks.pop(tab, None)
        index = self.tabs.page_num(tab)
        if index >= 0:
            self.tabs.remove_page(index)
        tab.destroy()
        if not self.tabs.get_n_pages():
            self.stack.set_visible_child_name("welcome")
            self.files_stack.set_visible_child_name("none")
        if self.multi_button.get_active():
            self._rebuild_targets()

    def tab_state_changed(self, _tab):
        if self.multi_button.get_active():
            self._rebuild_targets()

    def tab_state_changed_by_order(self, _notebook, page, _index):
        self.tab_state_changed(page)  # multi-exec labels carry tab numbers

    def files_changed(self, tab):
        """Show the file browser belonging to `tab` in the sidebar."""
        panel = getattr(tab, "files", None)
        if panel is None:
            self.files_stack.set_visible_child_name("none")
            return
        if panel.get_parent() is None:
            self.files_stack.add(panel)
        panel.show()
        if self.current_tab() in (tab, None):
            self.files_stack.set_visible_child(panel)

    def _switched(self, _notebook, page, _index):
        panel = getattr(page, "files", None)
        if panel is not None and panel.get_parent() is not None:
            self.files_stack.set_visible_child(panel)
        else:
            self.files_stack.set_visible_child_name("none")
        GLib.idle_add(lambda: (not page.closed and page.focus_content()) and False)

    # ---------------------------------------------------------------- multi-exec
    def _multi_toggled(self, button):
        if button.get_active():
            self.target_checks = {}
            self._rebuild_targets(initial=True)
        else:
            self.multi_bar.hide()
            self.target_checks = {}

    def _rebuild_targets(self, initial=False):
        old = {tab: check.get_active() for tab, check in self.target_checks.items()}
        for child in self.multi_bar.get_children():
            child.destroy()
        self.target_checks = {}
        warning = Gtk.Label(xalign=0)
        warning.set_markup("<b>MULTI-EXEC</b>  typing goes to every ticked tab:")
        self.multi_bar.add(warning)
        for number, tab in enumerate(self.all_tabs(), 1):
            if not isinstance(tab, TerminalTab) or not tab.running:
                continue
            check = Gtk.CheckButton(label="%d: %s" % (number, tab.title))
            # tabs opened later must be ticked by hand
            check.set_active(old.get(tab, initial and tab.kind == "ssh"))
            self.multi_bar.add(check)
            self.target_checks[tab] = check
        self.multi_bar.set_no_show_all(False)
        self.multi_bar.show_all()
        self.multi_bar.set_no_show_all(True)

    def multi_targets(self):
        if not self.multi_button.get_active():
            return []
        return [tab for tab, check in self.target_checks.items()
                if check.get_active() and tab.running and not tab.closed]

    def macro_targets(self):
        targets = self.multi_targets()
        if targets:
            return targets
        tab = self.current_terminal()
        return [tab] if tab else []

    def send_without_mirroring(self, tab, text):
        previous, self.mirroring = self.mirroring, True
        try:
            tab.send(text)
        finally:
            self.mirroring = previous

    def terminal_input(self, source, text):
        """Called for everything a terminal sends to its program."""
        if self.mirroring:
            return
        self.macros.input_from(source, text)
        targets = self.multi_targets()
        if source in targets and not textfilter.is_terminal_report(text):
            for tab in targets:
                if tab is not source:
                    self.send_without_mirroring(tab, text)

    # ---------------------------------------------------------------- window
    def _key_press(self, _widget, event):
        ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        shift = event.state & Gdk.ModifierType.SHIFT_MASK
        key = Gdk.keyval_name(event.keyval) or ""
        if ctrl and shift and key in ("B", "b"):
            self.toggle_sidebar()
        elif ctrl and shift and key in ("T", "t"):
            self.open_local()
        elif ctrl and shift and key in ("W", "w"):
            if self.current_tab():
                self.close_tab(self.current_tab())
        elif ctrl and key == "Page_Down":
            self.tabs.next_page()
        elif ctrl and key == "Page_Up":
            self.tabs.prev_page()
        else:
            return False
        return True

    def _about(self, _button):
        dialog = Gtk.AboutDialog(
            transient_for=self, modal=True, program_name=APP_NAME,
            version=__version__, logo_icon_name="termdock",
            comments="SSH, SFTP, X11, RDP, VNC, tunnels, macros and multi-exec "
                     "in one window.\nSettings: " + self.store.path)
        dialog.run()
        dialog.destroy()

    def shutdown(self):
        if self.closing:
            return
        self.closing = True
        for tab in self.all_tabs():
            tab.close()
        self.tunnels.shutdown()

    def _delete_event(self, *_args):
        live = sum(tab.needs_confirmation() for tab in self.all_tabs())
        tunnels = self.tunnels.active_count()
        if (live or tunnels) and not ui.confirm(
                self, "Quit %s?" % APP_NAME,
                "%d open session(s) and %d running tunnel(s) will be closed."
                % (live, tunnels), "Quit", destructive=True):
            return True
        self.shutdown()
        return False
