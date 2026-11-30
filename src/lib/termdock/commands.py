"""Builds the argument lists for the external programs TermDock drives.

Nothing here goes through a shell, so saved values cannot inject commands.
"""

import glob
import os
import shutil
import stat
import uuid

from .store import DEFAULT_PORTS


def runtime_dir():
    """Private directory for SSH control sockets (short path, mode 0700)."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base and os.path.isdir(base) and len(base) < 60:
        path = os.path.join(base, "termdock")
    else:
        path = "/tmp/termdock-%d" % os.getuid()
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise RuntimeError("%s is not a directory owned by you" % path)
    os.chmod(path, 0o700)
    return path


def new_control_path():
    return os.path.join(runtime_dir(), "cm-" + uuid.uuid4().hex[:10])


def _ssh_path_value(path):
    # ssh expands %-tokens in ControlPath
    return path.replace("%", "%%")


def _target_options(session):
    """-p / -i / -J / -l options shared by every ssh invocation."""
    args = []
    if session.get("port") and session["port"] != DEFAULT_PORTS["ssh"]:
        args += ["-p", str(session["port"])]
    if session.get("identity_file"):
        args += ["-i", os.path.expanduser(session["identity_file"])]
    if session.get("jump_host"):
        args += ["-J", session["jump_host"]]
    if session.get("user"):
        args += ["-l", session["user"]]
    return args


def ssh_argv(session, control_path):
    args = [
        "ssh",
        "-o", "ControlMaster=yes",
        "-o", "ControlPath=" + _ssh_path_value(control_path),
        "-o", "ControlPersist=no",
        "-o", "ServerAliveInterval=30",
    ]
    mode = session.get("x11", "trusted")
    if mode == "trusted":
        args.append("-Y")
    elif mode == "restricted":
        args += ["-X", "-o", "ForwardX11Trusted=no"]
    else:
        args.append("-x")
    return args + _target_options(session) + ["--", session["host"]]


def sftp_argv(session, control_path):
    """Open the SFTP subsystem over an already authenticated connection."""
    return [
        "ssh",
        "-o", "ControlMaster=no",
        "-o", "ControlPath=" + _ssh_path_value(control_path),
        "-o", "BatchMode=yes",
        "-o", "ClearAllForwardings=yes",
        "-x", "-T",
    ] + _target_options(session) + ["-s", "--", session["host"], "sftp"]


def _bracket(host):
    if ":" in host and not host.startswith("["):
        return "[%s]" % host
    return host


def forward_spec(tunnel):
    listen = str(tunnel["listen_port"])
    if tunnel.get("listen_addr"):
        listen = "%s:%s" % (_bracket(tunnel["listen_addr"]), listen)
    if tunnel["kind"] == "dynamic":
        return listen
    return "%s:%s:%d" % (listen, _bracket(tunnel["dest_host"]), tunnel["dest_port"])


def tunnel_argv(session, tunnel, control_path):
    flag = {"local": "-L", "remote": "-R", "dynamic": "-D"}[tunnel["kind"]]
    return [
        "ssh", "-N", "-T", "-x",
        "-o", "ControlMaster=yes",
        "-o", "ControlPath=" + _ssh_path_value(control_path),
        "-o", "ControlPersist=no",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
        flag, forward_spec(tunnel),
    ] + _target_options(session) + ["--", session["host"]]


def default_public_key(session):
    """Public key that ssh-copy-id should install, or None if there is none."""
    identity = session.get("identity_file")
    if identity:
        path = os.path.expanduser(identity)
        pub = path if path.endswith(".pub") else path + ".pub"
        return pub if os.path.exists(pub) else None
    home = os.path.expanduser("~/.ssh")
    for name in ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub"):
        if os.path.exists(os.path.join(home, name)):
            return os.path.join(home, name)
    others = sorted(glob.glob(os.path.join(glob.escape(home), "id_*.pub")))
    return others[0] if others else None


def _copy_id_target(session):
    args = []
    if session.get("port") and session["port"] != DEFAULT_PORTS["ssh"]:
        args += ["-p", str(session["port"])]
    if session.get("jump_host"):
        args += ["-o", "ProxyJump=" + session["jump_host"]]
    target = session["host"]
    if session.get("user"):
        target = "%s@%s" % (session["user"], target)
    return args + [target]


def copy_id_argv(session):
    """Install a public key on the server, creating a key first if needed."""
    pub = default_public_key(session)
    if pub:
        return ["ssh-copy-id", "-i", pub] + _copy_id_target(session)
    identity = session.get("identity_file")
    key = os.path.expanduser(identity or "~/.ssh/id_ed25519")
    if key.endswith(".pub"):
        key = key[:-4]
    if os.path.exists(key):
        raise ValueError(
            "The private key %s exists but its .pub file is missing. Recreate it "
            "with: ssh-keygen -y -f KEY > KEY.pub" % key)
    script = (
        'k=$1; shift; mkdir -p -m 700 "$(dirname "$k")" && '
        'echo "No SSH key yet. Creating one (a passphrase is recommended)." && '
        'ssh-keygen -t ed25519 -f "$k" && exec ssh-copy-id -i "$k.pub" "$@"'
    )
    return ["sh", "-c", script, "sh", key] + _copy_id_target(session)


def find_program(*names):
    for name in names:
        path = shutil.which(name)
        if path:
            return path
    return None


def rdp_args(session, password):
    """Arguments passed to xfreerdp on stdin, so the password never shows in ps."""
    host = _bracket(session["host"])
    args = ["/v:%s:%d" % (host, session["port"]),
            "/title:TermDock - " + session["name"]]
    if session.get("user"):
        args.append("/u:" + session["user"])
    if session.get("domain"):
        args.append("/d:" + session["domain"])
    if password:
        if "\n" in password or "\r" in password:
            raise ValueError("Passwords with line breaks are not supported.")
        args.append("/p:" + password)
    if session.get("fullscreen"):
        args.append("/f")
    else:
        if session.get("resolution"):
            args.append("/size:" + session["resolution"])
        args.append("/dynamic-resolution")
    args.append("+clipboard" if session.get("clipboard", True) else "-clipboard")
    if session.get("share_folder"):
        args.append("/drive:share," + os.path.expanduser(session["share_folder"]))
    args.append("/cert:ignore" if session.get("ignore_cert") else "/cert:tofu")
    return args


def vnc_argv(program, session):
    args = [program]
    if session.get("fullscreen"):
        args.append("-FullScreen=1")
    if session.get("view_only"):
        args.append("-ViewOnly=1")
    args.append("%s::%d" % (_bracket(session["host"]), session["port"]))
    return args
