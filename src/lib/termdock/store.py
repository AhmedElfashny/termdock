"""Saved sessions, tunnels, macros and settings.

Everything lives in ~/.config/termdock/config.json (mode 0600).
No passwords are ever written: there is no field for one.
"""

import copy
import json
import os
import re
import tempfile
import time
import uuid

SESSION_TYPES = ("ssh", "rdp", "vnc")
DEFAULT_PORTS = {"ssh": 22, "rdp": 3389, "vnc": 5900}
X11_MODES = ("trusted", "restricted", "off")
TUNNEL_KINDS = ("local", "remote", "dynamic")

SESSION_DEFAULTS = {
    "id": "",
    "name": "",
    "group": "",
    "type": "ssh",
    "host": "",
    "port": 22,
    "user": "",
    # SSH
    "identity_file": "",
    "jump_host": "",
    "x11": "trusted",
    # RDP
    "domain": "",
    "resolution": "1600x900",
    "fullscreen": False,
    "clipboard": True,
    "share_folder": "",
    "ignore_cert": False,
    # VNC
    "view_only": False,
}

TUNNEL_DEFAULTS = {
    "id": "",
    "name": "",
    "session_id": "",
    "kind": "local",
    "listen_addr": "127.0.0.1",
    "listen_port": 8080,
    "dest_host": "localhost",
    "dest_port": 80,
}

MACRO_DEFAULTS = {"id": "", "name": "", "text": "", "delay_ms": 300}

SETTINGS_DEFAULTS = {"font": "Monospace 11", "scrollback": 10000,
                     "copy_on_select": True, "sidebar_hidden": False}


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "termdock")


def new_id():
    return uuid.uuid4().hex[:12]


# --------------------------------------------------------------- validation

_HOST_RE = re.compile(r"^[A-Za-z0-9_.:%\[\]-]+$")
_USER_RE = re.compile(r"^[^\s\x00-\x1f'\"`;|&<>()]+$")


def _bad_host(value):
    return not value or value.startswith("-") or not _HOST_RE.match(value)


def _bad_port(value):
    return not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 65535


def _has_control_chars(value):
    return any(ord(c) < 32 or ord(c) == 127 for c in value)


def validate_session(s):
    """Return an error message, or None if the session is usable."""
    if s.get("type") not in SESSION_TYPES:
        return "Unknown session type."
    if not str(s.get("name", "")).strip():
        return "Give the session a name."
    if _bad_host(s.get("host", "")):
        return "Host must be a name or IP address (no spaces, not starting with '-')."
    if _bad_port(s.get("port")):
        return "Port must be between 1 and 65535."
    user = s.get("user", "")
    if user and s.get("type") == "ssh" and (
            user.startswith("-") or not _USER_RE.match(user)):
        return "User name contains characters that are not allowed."
    for key in ("name", "user", "identity_file", "domain", "share_folder",
                "resolution"):
        if _has_control_chars(str(s.get(key, ""))):
            return "Fields must not contain line breaks or control characters."
    jump = s.get("jump_host", "")
    if jump and (jump.startswith("-") or not re.match(r"^[A-Za-z0-9_.:@,\[\]-]+$", jump)):
        return "Jump host must look like user@host:port (comma-separate several)."
    if s.get("type") == "ssh" and s.get("x11") not in X11_MODES:
        return "Unknown X11 mode."
    if s.get("type") == "rdp":
        res = s.get("resolution", "")
        if res and not re.match(r"^\d{3,5}x\d{3,5}$", res):
            return "Resolution must look like 1600x900."
        share = s.get("share_folder", "")
        if share and "," in share:
            return "The shared folder path must not contain a comma."
    return None


def validate_tunnel(t, sessions):
    if not str(t.get("name", "")).strip():
        return "Give the tunnel a name."
    if t.get("kind") not in TUNNEL_KINDS:
        return "Unknown tunnel type."
    if not any(s["id"] == t.get("session_id") and s["type"] == "ssh" for s in sessions):
        return "Choose a saved SSH session to carry the tunnel."
    addr = t.get("listen_addr", "")
    if addr and addr != "*" and _bad_host(addr):
        return "Listen address is not valid."
    if _bad_port(t.get("listen_port")):
        return "Listen port must be between 1 and 65535."
    if t["kind"] != "dynamic":
        if _bad_host(t.get("dest_host", "")):
            return "Destination host is not valid."
        if _bad_port(t.get("dest_port")):
            return "Destination port must be between 1 and 65535."
    return None


# --------------------------------------------------------------- storage

def _merge(defaults, item):
    """Fill missing keys and drop values whose type does not match."""
    out = copy.deepcopy(defaults)
    for key, default in defaults.items():
        value = item.get(key, default)
        if type(value) is type(default):
            out[key] = value
    if "id" in out and not out["id"]:
        out["id"] = new_id()
    return out


class Store:
    def __init__(self, directory=None):
        self.directory = directory or config_dir()
        self.path = os.path.join(self.directory, "config.json")
        self.sessions = []
        self.tunnels = []
        self.macros = []
        self.settings = dict(SETTINGS_DEFAULTS)
        self.load_warning = None
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                raise ValueError("top level is not an object")
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            backup = "%s.broken-%d" % (self.path, int(time.time()))
            try:
                os.replace(self.path, backup)
            except OSError:
                backup = "(could not be moved)"
            self.load_warning = (
                "The settings file could not be read (%s). It was kept as %s "
                "and TermDock started with an empty list." % (exc, backup))
            return

        def items(key, defaults):
            raw = data.get(key, [])
            if not isinstance(raw, list):
                return []
            return [_merge(defaults, i) for i in raw if isinstance(i, dict)]

        self.sessions = items("sessions", SESSION_DEFAULTS)
        self.tunnels = items("tunnels", TUNNEL_DEFAULTS)
        self.macros = items("macros", MACRO_DEFAULTS)
        if isinstance(data.get("settings"), dict):
            self.settings = _merge(SETTINGS_DEFAULTS, data["settings"])

    def save(self):
        os.makedirs(self.directory, mode=0o700, exist_ok=True)
        os.chmod(self.directory, 0o700)
        data = {
            "version": 1,
            "sessions": self.sessions,
            "tunnels": self.tunnels,
            "macros": self.macros,
            "settings": self.settings,
        }
        fd, tmp = tempfile.mkstemp(prefix=".config-", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    # generic helpers -------------------------------------------------
    @staticmethod
    def find(items, item_id):
        return next((i for i in items if i["id"] == item_id), None)

    def session(self, session_id):
        return self.find(self.sessions, session_id)

    def upsert(self, items, item):
        for index, existing in enumerate(items):
            if existing["id"] == item["id"]:
                items[index] = item
                break
        else:
            if not item.get("id"):
                item["id"] = new_id()
            items.append(item)
        self.save()

    def remove(self, items, item_id):
        items[:] = [i for i in items if i["id"] != item_id]
        self.save()
