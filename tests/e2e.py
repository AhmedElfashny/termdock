"""End-to-end tests: the installed app against real SSH, RDP and VNC servers.

Run as the client test user, with DISPLAY pointing at a virtual X server.
Setup is done by tests/setup_env.sh.
"""

import faulthandler
import filecmp
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import warnings

warnings.simplefilter("ignore")
faulthandler.dump_traceback_later(float(os.environ.get("TD_DUMP", "240")))
sys.path.insert(0, os.environ.get("TERMDOCK_LIB", "/opt/TermDock/lib"))

from termdock import commands, store, ui  # noqa: E402
from termdock.window import MainWindow  # noqa: E402

Gtk, Gio, Vte = ui.Gtk, ui.Gio, ui.Vte
SRV_HOME = "/home/tdsrv"
PASSWORD = "Secret-test-pw1"
KEY = os.path.expanduser("~/.ssh/testkey")

errors_shown = []
confirms_shown = []
answers = {"confirm": True, "text": []}
ui.error = lambda parent, title, detail="": errors_shown.append((title, detail))
ui.confirm = lambda parent, title, detail="", *a, **kw: (
    confirms_shown.append(title), answers["confirm"])[1]
ui.ask_text = lambda *a, **kw: answers["text"].pop(0)

callback_errors = []
sys.excepthook = lambda t, v, tb: callback_errors.append(
    "".join(traceback.format_exception(t, v, tb)))


def pump(seconds=0.0):
    end = time.time() + seconds
    while True:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if time.time() >= end:
            return
        time.sleep(0.01)


def wait(condition, what, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        pump(0.05)
        if condition():
            return
    raise AssertionError("timed out waiting for " + what)


def screen(tab):
    return tab.terminal.get_text_format(Vte.Format.TEXT) or ""


def sh(*argv, **kw):
    process = subprocess.Popen(argv, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, **kw)
    end = time.time() + 60
    while True:
        try:
            out, err = process.communicate(timeout=0.02)
            break
        except subprocess.TimeoutExpired:
            pump()
            if time.time() > end:
                process.kill()
    return process.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def make_session(name, **extra):
    s = dict(store.SESSION_DEFAULTS, id=store.new_id(), name=name,
             host="127.0.0.1", port=2222, user="tdsrv", identity_file=KEY)
    s.update(extra)
    assert store.validate_session(s) is None, store.validate_session(s)
    return s


def ready(tab):
    wait(lambda: "$ " in screen(tab), "shell prompt in %s" % tab.title)


def run_line(tab, line, expect):
    tab.send(line + "\r")
    wait(lambda: expect in screen(tab), "%r in %s" % (expect, tab.title))


def xwindows(pattern):
    code, out, _ = sh("xdotool", "search", "--onlyvisible", "--name", pattern)
    return out.split() if code == 0 else []


def activate(window_id):
    sh("xdotool", "windowactivate", "--sync", window_id)
    pump(0.4)


def type_into_app(tab, text):
    """Real keystrokes through the X server into a terminal tab."""
    win.tabs.set_current_page(win.tabs.page_num(tab))
    activate(str(win.get_window().get_xid()))
    tab.terminal.grab_focus()
    pump(0.3)
    for index, line in enumerate(text.split("\n")):
        if index:
            sh("xdotool", "key", "Return")
        if line:
            sh("xdotool", "type", "--delay", "15", "--", line)
    pump(0.5)


def digest(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def server_run(tab, command):
    """Run a command on the test server through a separate key-based ssh."""
    code, out, err = sh("ssh", "-p", "2222", "-i", KEY, "-o", "BatchMode=yes",
                        "tdsrv@127.0.0.1", command)
    assert code == 0, err
    return out


# ------------------------------------------------------------------ tests

def test_ssh_key_login():
    tab = win.open_session(make_session("key"))
    ready(tab)
    run_line(tab, "echo MARK-$((40+2))", "MARK-42")
    wait(lambda: tab.files.client is not None, "file panel")
    assert tab.files.path == SRV_HOME, tab.files.path
    assert win.files_stack.get_visible_child() is tab.files
    win.close_tab(tab, ask=False)
    pump(1)
    assert not os.path.exists(tab.control_path)


def test_password_login_and_sftp_reuses_it():
    tab = win.open_session(make_session("pw", identity_file=""))
    wait(lambda: "password:" in screen(tab).lower(), "password prompt")
    pump(1)
    assert tab.files.client is None, "files opened before login"
    tab.send(PASSWORD + "\r")
    ready(tab)
    wait(lambda: tab.files.client is not None, "file panel after password login")
    log = open("/tmp/sshd/log").read() if os.access("/tmp/sshd/log", os.R_OK) else ""
    assert "Failed password" not in log
    win.close_tab(tab, ask=False)


def test_reconnect_after_exit():
    tab = win.open_session(make_session("re"))
    ready(tab)
    # the file panel shares the connection and must not keep the session alive
    wait(lambda: tab.files.client is not None, "files before exit")
    tab.send("exit 3\r")
    wait(lambda: not tab.running, "session end")
    assert tab.info.get_visible() and "status 3" in tab.info_label.get_text()
    assert tab.files.client is None
    old = tab.control_path
    tab.info.response(1)
    wait(lambda: tab.running and tab.control_path != old, "respawn")
    wait(lambda: tab.files.client is not None, "files after reconnect")
    # ending the shell in the middle of a transfer also ends the session
    server_run(tab, "head -c 300000000 /dev/zero > ~/huge-exit")
    target = tempfile.mkdtemp()
    tab.files.download_to([SRV_HOME + "/huge-exit"], target)
    wait(lambda: os.listdir(target), "transfer start")
    ready(tab)
    tab.send("exit\r")
    wait(lambda: not tab.running, "session end during transfer")
    pump(1)
    assert os.listdir(target) == [], os.listdir(target)
    server_run(tab, "rm -f ~/huge-exit")
    win.close_tab(tab, ask=False)


def test_x11_forwarding():
    for mode in ("trusted", "restricted"):
        tab = win.open_session(make_session("x11-" + mode, x11=mode))
        ready(tab)
        run_line(tab, "echo D=[$DISPLAY]", "D=[localhost:")
        run_line(tab, "xdpyinfo >/dev/null && echo X-$((1+1))-OK", "X-2-OK")
        tab.send("xlogo -title remote-%s &\r" % mode)
        wait(lambda: xwindows("remote-" + mode), "remote window on local display")
        tab.send("kill %1\r")
        pump(0.5)
        win.close_tab(tab, ask=False)
    tab = win.open_session(make_session("x11-off", x11="off"))
    ready(tab)
    run_line(tab, "echo D=[$DISPLAY]END", "D=[]END")
    win.close_tab(tab, ask=False)


def test_sftp_operations():
    tab = win.open_session(make_session("files"))
    ready(tab)
    files = tab.files
    wait(lambda: files.client is not None, "file panel")
    server_run(tab, "rm -rf ~/work && mkdir ~/work")
    files.change_directory("work")
    wait(lambda: files.path == SRV_HOME + "/work", "enter folder")

    source = tempfile.mkdtemp()
    tree = os.path.join(source, "tree dir")
    os.makedirs(os.path.join(tree, "sub", "empty"))
    big = os.path.join(source, "big.bin")
    with open(big, "wb") as fh:
        fh.write(os.urandom(12 * 1024 * 1024))
    with open(os.path.join(tree, "sub", "ünïcode name.txt"), "w") as fh:
        fh.write("hello\n")
    open(os.path.join(tree, "zero"), "w").close()
    os.symlink(source, os.path.join(tree, "loop"))

    files.upload_paths([big, tree])
    wait(lambda: len(files.rows) == 2 and not files.pending, "upload", 60)
    got = server_run(tab, "cd ~/work && sha256sum big.bin && find . | sort")
    assert digest(big) in got
    assert "./tree dir/sub/ünïcode name.txt" in got and "./tree dir/sub/empty" in got
    assert "./tree dir/zero" in got and "loop" not in got

    target = tempfile.mkdtemp()
    files.download_to([files.path + "/big.bin", files.path + "/tree dir"], target)
    wait(lambda: not files.pending, "download", 60)
    assert filecmp.cmp(big, os.path.join(target, "big.bin"), shallow=False)
    assert open(os.path.join(target, "tree dir", "sub", "ünïcode name.txt")).read() == "hello\n"
    assert os.path.isdir(os.path.join(target, "tree dir", "sub", "empty"))
    assert not [n for n in os.listdir(target) if n.endswith(".part")]

    # refusing to overwrite leaves the local file alone
    with open(os.path.join(target, "big.bin"), "w") as fh:
        fh.write("mine")
    answers["confirm"] = False
    files.download_to([files.path + "/big.bin"], target)
    pump(1)
    answers["confirm"] = True
    assert open(os.path.join(target, "big.bin")).read() == "mine"

    answers["text"] = ["made"]
    files.new_folder()
    wait(lambda: any(r[0] == "made" for r in files.rows), "new folder")

    def select(name):
        files.view.get_selection().unselect_all()
        for row in files.store:
            if row[1] == name:
                files.view.get_selection().select_iter(row.iter)

    select("made")
    answers["text"] = ["renamed"]
    files.rename_selected()
    wait(lambda: any(r[0] == "renamed" for r in files.rows), "rename")

    # deleting a folder that holds a link must not follow the link
    server_run(tab, "mkdir -p ~/keep && echo safe > ~/keep/f && ln -s ~/keep ~/work/renamed/ln")
    select("renamed")
    files.delete_selected()
    wait(lambda: not any(r[0] == "renamed" for r in files.rows), "delete")
    assert server_run(tab, "cat ~/keep/f") == "safe\n"

    # a failed operation is reported and the panel keeps working
    before = len(errors_shown)
    files.change_directory("/root")
    wait(lambda: len(errors_shown) > before, "permission error")
    files.refresh()
    pump(1)
    assert files.client is not None

    # cancel in the middle of a download
    server_run(tab, "head -c 400000000 /dev/zero > ~/work/huge")
    cancel_to = tempfile.mkdtemp()
    files.download_to([files.path + "/huge"], cancel_to)
    wait(lambda: os.listdir(cancel_to), "transfer start")
    files.cancel()
    wait(lambda: not files.pending, "cancel", 40)
    assert os.listdir(cancel_to) == [], os.listdir(cancel_to)
    files.refresh()
    wait(lambda: len(files.rows) >= 3, "listing after cancel")
    server_run(tab, "rm -f ~/work/huge")

    # cancelling an upload keeps the old server file and leaves nothing behind
    big_up = os.path.join(source, "replace.bin")
    with open(big_up, "wb") as fh:
        fh.truncate(400000000)
    server_run(tab, "echo original > ~/work/replace.bin && chmod 640 ~/work/replace.bin")
    files.upload_paths([big_up])
    wait(lambda: ".part" in server_run(tab, "ls ~/work"), "upload start")
    files.cancel()
    wait(lambda: not files.pending, "upload cancel", 40)
    out = server_run(tab, "cat ~/work/replace.bin; ls ~/work")
    assert out.startswith("original\n") and ".part" not in out, out
    # a finished replacement keeps the permissions of the old file
    with open(big_up, "w") as fh:
        fh.write("new content\n")
    files.upload_paths([big_up])
    wait(lambda: server_run(tab, "cat ~/work/replace.bin") == "new content\n", "replace")
    wait(lambda: not files.pending, "replace end")
    assert server_run(tab, "stat -c %a ~/work/replace.bin") == "640\n"
    server_run(tab, "rm -f ~/work/replace.bin")
    win.close_tab(tab, ask=False)
    shutil.rmtree(source)
    shutil.rmtree(target)


def curl(*args):
    return sh("curl", "-sS", "-m", "5", "--noproxy", "", *args)


def test_tunnels():
    web = tempfile.mkdtemp()
    with open(os.path.join(web, "index.html"), "w") as fh:
        fh.write("TUNNEL-PAYLOAD")
    server = subprocess.Popen(
        [sys.executable, "-m", "http.server", "18765", "--bind", "127.0.0.1",
         "--directory", web], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    session = make_session("tunnel-via")
    win.store.upsert(win.store.sessions, session)

    def add(**kw):
        item = dict(store.TUNNEL_DEFAULTS, id=store.new_id(), session_id=session["id"],
                    dest_host="127.0.0.1", dest_port=18765, **kw)
        assert store.validate_tunnel(item, win.store.sessions) is None
        win.store.upsert(win.store.tunnels, item)
        win.tunnels.refresh()
        return item["id"]

    def state(i):
        return win.tunnels.running[i].state

    try:
        pump(1)
        local = add(name="L", kind="local", listen_port=18081)
        socks = add(name="D", kind="dynamic", listen_port=18082)
        remote = add(name="R", kind="remote", listen_port=18083)
        for i in (local, socks, remote):
            win.tunnels.start(i)
        wait(lambda: all(state(i) == "Active" for i in (local, socks, remote)), "tunnels")
        pump(1)
        assert curl("http://127.0.0.1:18081/")[1] == "TUNNEL-PAYLOAD"
        assert curl("--socks5-hostname", "127.0.0.1:18082",
                    "http://127.0.0.1:18765/")[1] == "TUNNEL-PAYLOAD"
        assert curl("http://127.0.0.1:18083/")[1] == "TUNNEL-PAYLOAD"
        clash = add(name="clash", kind="local", listen_port=18081)
        win.tunnels.start(clash)
        wait(lambda: state(clash) == "Failed", "port clash failure")
        assert "in use" in win.tunnels.running[clash].detail.lower() or \
            "forward" in win.tunnels.running[clash].detail.lower()
        for i in (local, socks, remote, clash):
            win.tunnels.stop(i)
        pump(1)
        assert curl("http://127.0.0.1:18081/")[0] != 0, "still listening after stop"

        # password login for a tunnel goes through the dialog
        session2 = make_session("tunnel-pw", identity_file="")
        win.store.upsert(win.store.sessions, session2)
        session = session2
        pw = add(name="pw", kind="local", listen_port=18084)
        win.tunnels.start(pw)
        wait(lambda: xwindows("SSH tunnel"), "askpass dialog")
        activate(xwindows("SSH tunnel")[0])
        sh("xdotool", "type", "--delay", "15", PASSWORD)
        sh("xdotool", "key", "Return")
        wait(lambda: state(pw) == "Active", "password tunnel")
        pump(1)
        assert curl("http://127.0.0.1:18084/")[1] == "TUNNEL-PAYLOAD"
        win.tunnels.stop(pw)
    finally:
        server.kill()


def test_macros():
    tab = win.open_session(make_session("macro"))
    ready(tab)
    server_run(tab, "rm -f /tmp/macro.txt")
    item = dict(store.MACRO_DEFAULTS, id="m1", name="two lines", delay_ms=100,
                text="echo one >> /tmp/macro.txt\necho two >> /tmp/macro.txt\n")
    win.macros.run(item)
    pump(2)
    assert server_run(tab, "cat /tmp/macro.txt") == "one\ntwo\n"

    saved = []
    win.macros.new = lambda text="": saved.append(text)
    win.macros.record_button.set_active(True)
    type_into_app(tab, "echo recorded-$((2+3))\n")
    wait(lambda: "recorded-5" in screen(tab), "typed command")
    win.macros.record_button.set_active(False)
    pump(0.5)
    assert saved == ["echo recorded-$((2+3))\n"], saved

    # recording must stop before a password is captured
    saved.clear()
    win.macros.record_button.set_active(True)
    type_into_app(tab, "read -s -p 'Password: ' x\n")
    pump(0.5)
    type_into_app(tab, "TopSecretValue\n")
    assert win.macros.recorder is None
    assert saved and "TopSecretValue" not in saved[0] and "Password" in saved[0], saved
    assert "T" != saved[0][-1]
    del win.macros.new
    win.close_tab(tab, ask=False)


def test_multi_exec():
    first = win.open_session(make_session("multi1"))
    second = win.open_session(make_session("multi2"))
    third = win.open_session(make_session("multi3"))
    for tab in (first, second, third):
        ready(tab)
    server_run(first, "rm -f /tmp/multi.txt /tmp/single.txt")
    win.multi_button.set_active(True)
    pump(0.5)
    assert set(win.multi_targets()) == {first, second, third}
    win.target_checks[third].set_active(False)
    type_into_app(first, "echo $SSH_CONNECTION >> /tmp/multi.txt\n")
    pump(1.5)
    lines = server_run(first, "cat /tmp/multi.txt").split("\n")[:-1]
    assert len(lines) == 2 and lines[0] != lines[1], lines
    assert "multi.txt" not in screen(third)
    # typing in an unticked tab stays there
    type_into_app(third, "echo x >> /tmp/single.txt\n")
    pump(1.5)
    assert server_run(first, "cat /tmp/single.txt") == "x\n"
    # a full-screen program queries the terminal; replies must not be mirrored
    type_into_app(first, "printf '\\033[6n'; sleep 1\n")
    pump(2)
    # each terminal got exactly its own reply, none from the other one
    for tab in (first, second):
        assert screen(tab).count("^[[") == 1, screen(tab)
    # tabs opened while multi-exec is on start unticked
    late = win.open_local()
    pump(1)
    assert late not in win.multi_targets()
    win.multi_button.set_active(False)
    pump(0.3)
    assert win.multi_targets() == [] and not win.multi_bar.get_visible()
    for tab in (first, second, third, late):
        win.close_tab(tab, ask=False)


def test_local_terminal_and_clean_environment():
    tab = win.open_local()
    pump(1)
    tab.send("echo P=[$PYTHONPATH]E\r")
    wait(lambda: "P=[]E" in screen(tab), "clean environment")
    assert not tab.needs_confirmation(), "idle shell should close silently"
    tab.send("sleep 30\r")
    pump(1)
    assert tab.needs_confirmation()
    win.close_tab(tab, ask=False)


def test_copy_id():
    server_run(None, "cp ~/.ssh/authorized_keys /tmp/ak.bak")
    shutil.rmtree(os.path.expanduser("~/.ssh/gen"), ignore_errors=True)
    session = make_session("copyid", identity_file="~/.ssh/gen/newkey")
    argv = commands.copy_id_argv(session)
    from termdock.terminal import TerminalTab
    tab = TerminalTab(win, "command", "Key login", argv=argv)
    win.add_tab(tab)
    wait(lambda: "passphrase" in screen(tab), "passphrase prompt")
    tab.send("\r")
    wait(lambda: "same passphrase" in screen(tab), "passphrase repeat")
    pump(0.5)  # ssh-keygen discards input typed before its prompt is ready
    tab.send("\r")
    wait(lambda: "password:" in screen(tab).lower(), "server password")
    tab.send(PASSWORD + "\r")
    wait(lambda: not tab.running, "ssh-copy-id end")
    assert "Finished successfully" in tab.info_label.get_text(), screen(tab)
    code, out, err = sh("ssh", "-p", "2222", "-i", os.path.expanduser("~/.ssh/gen/newkey"),
                        "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                        "tdsrv@127.0.0.1", "echo NEWKEY")
    assert out == "NEWKEY\n", err
    server_run(None, "cp /tmp/ak.bak ~/.ssh/authorized_keys")
    win.close_tab(tab, ask=False)


def test_rdp():
    s = make_session("rdp-test", type="rdp", port=3390, user="rdpuser",
                     identity_file="", resolution="800x600")
    answers["text"] = [PASSWORD]
    tab = win.open_session(s)
    wait(lambda: xwindows("TermDock - rdp-test"), "RDP window", 30)
    pump(5)
    assert tab.running, tab.status.get_text()
    ps = sh("ps", "-eo", "args")[1]
    assert "xfreerdp3 /args-from:stdin" in ps and PASSWORD not in ps
    tab.stop()
    wait(lambda: not tab.running, "RDP stop")
    pump(0.5)
    assert tab.status.get_text() == "Disconnected."
    # a wrong password is reported, not silently ignored
    answers["text"] = ["wrong-password"]
    tab.start()
    wait(lambda: not tab.running, "RDP refusal", 30)
    pump(0.5)
    assert "exit status" in tab.status.get_text(), tab.status.get_text()
    answers["text"] = [None]
    tab.start()
    assert tab.status.get_text() == "Cancelled."
    win.close_tab(tab, ask=False)


def test_vnc():
    tab = win.open_session(make_session("vnc-test", type="vnc", port=5907,
                                        user="", identity_file=""))
    wait(lambda: xwindows("VNC authentication"), "VNC password dialog", 30)
    activate(xwindows("VNC authentication")[0])
    sh("xdotool", "type", "--delay", "20", "vncpass1")
    sh("xdotool", "key", "Return")
    wait(lambda: xwindows("vnc-server-under-test"), "VNC desktop window", 30)
    pump(2)
    assert tab.running
    win.close_tab(tab, ask=False)
    pump(1)
    assert not xwindows("vnc-server-under-test")


def test_copy_on_select():
    tab = win.open_local()
    pump(1)
    tab.send("clear; echo pickme\r")
    wait(lambda: "\npickme" in "\n" + screen(tab), "word on screen")
    clipboard = Gtk.Clipboard.get(ui.Gdk.SELECTION_CLIPBOARD)
    activate(str(win.get_window().get_xid()))
    row = next(i for i, text in enumerate(screen(tab).split("\n")) if text == "pickme")
    origin = tab.terminal.get_window().get_origin()
    x, y = origin[-2], origin[-1]
    area = tab.terminal.get_allocation()
    if not tab.terminal.get_has_window():
        x, y = x + area.x, y + area.y
    width, height = tab.terminal.get_char_width(), tab.terminal.get_char_height()
    x += int(width * 2.5)
    y += int(height * (row + 0.5)) + 1

    def double_click():
        pump(0.6)  # keep separate clicks from merging
        sh("xdotool", "mousemove", str(x), str(y), "click", "--repeat", "2",
           "--delay", "60", "1")
        pump(0.8)

    for enabled, expected in ((True, "pickme"), (False, "untouched")):
        assert win.store.settings["copy_on_select"] is enabled
        clipboard.set_text("untouched", -1)
        tab.terminal.unselect_all()
        double_click()
        assert tab.terminal.get_has_selection(), "nothing got selected"
        assert clipboard.wait_for_text() == expected, clipboard.wait_for_text()
        tab.toggle_copy_on_select()
        assert store.Store().settings["copy_on_select"] is not enabled
    assert win.store.settings["copy_on_select"] is True
    # dragging across text copies it too
    clipboard.set_text("untouched", -1)
    tab.terminal.unselect_all()
    pump(0.6)
    # (start inside the text: the sidebar's resize handle overlaps the left edge)
    sh("xdotool", "mousemove", str(x + int(width * 3)), str(y), "mousedown", "1")
    pump(0.2)
    for step in (2.0, 1.0, 0.0, -1.0):  # a real drag sends several movements
        sh("xdotool", "mousemove", "--sync", str(x + int(width * step)), str(y))
        pump(0.1)
    sh("xdotool", "mouseup", "1")
    pump(0.8)
    copied = clipboard.wait_for_text()
    assert len(copied) >= 3 and copied in "pickme", copied
    win.close_tab(tab, ask=False)


def test_sidebar_arrow():
    tab = win.open_local()
    pump(1)
    paned = win.sidebar.get_parent()
    paned.set_position(360)  # a width chosen by the user
    pump(0.5)

    def click_arrow():
        activate(str(win.get_window().get_xid()))
        button = win.sidebar_button
        _x, ox, oy = win.get_window().get_origin()
        area = button.get_allocation()
        bx, by = button.translate_coordinates(win, area.width // 2, area.height // 2)
        # window coordinates include the client-side header bar
        sh("xdotool", "mousemove", "--sync", str(ox + bx), str(oy + by), "click", "1")
        pump(0.8)

    wide = tab.terminal.get_column_count()
    assert win.sidebar.get_visible() and not win.store.settings["sidebar_hidden"]
    click_arrow()
    assert not win.sidebar.get_visible(), "panel still visible"
    assert tab.terminal.get_column_count() > wide + 20, "terminal did not widen"
    assert win.sidebar_button.get_mapped() and tab.terminal.has_focus()
    assert store.Store().settings["sidebar_hidden"] is True
    # a new window starts the way the panel was left
    other = MainWindow(app, store.Store())
    pump(0.5)
    assert not other.sidebar.get_visible() and other.sidebar_button.get_visible()
    other.shutdown()
    other.destroy()
    pump(0.3)
    click_arrow()
    assert win.sidebar.get_visible() and paned.get_position() == 360, paned.get_position()
    assert tab.terminal.get_column_count() == wide
    assert store.Store().settings["sidebar_hidden"] is False
    # keyboard shortcut, both ways
    for visible in (False, True):
        sh("xdotool", "key", "ctrl+shift+b")
        pump(0.8)
        assert win.sidebar.get_visible() is visible
    win.close_tab(tab, ask=False)


def test_dialogs_and_validation():
    from termdock import dialogs
    from termdock.window import parse_quick_connect

    def answer(response, seen):
        for top in Gtk.Window.list_toplevels():
            if isinstance(top, dialogs.Form) and top.get_visible():
                seen.append(top.message.get_text())
                top.response(response)
                return False
        return True

    def run(function, *args, responses=(Gtk.ResponseType.OK,)):
        seen = []
        for number, response in enumerate(responses):
            ui.GLib.timeout_add(300 * (number + 1), answer, response, seen)
        return function(*args), seen

    for kind, port in (("ssh", 22), ("rdp", 3389), ("vnc", 5900)):
        preset = dict(type=kind, name=kind, host="10.0.0.5", port=port)
        result, _ = run(dialogs.edit_session, win, preset)
        assert result and result["type"] == kind and result["port"] == port, result
    bad = dict(name="bad", host="-oProxyCommand=id")
    result, seen = run(dialogs.edit_session, win, bad,
                       responses=(Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL))
    assert result is None and "Host must be" in seen[-1], seen
    sessions = [make_session("for-tunnel")]
    result, _ = run(dialogs.edit_tunnel, win, None, sessions,
                    responses=(Gtk.ResponseType.CANCEL,))
    assert result is None
    result, _ = run(dialogs.edit_tunnel, win,
                    dict(name="t", session_id=sessions[0]["id"], kind="dynamic"), sessions)
    assert result and result["kind"] == "dynamic"
    result, _ = run(dialogs.edit_macro, win, dict(name="m", text="uptime\n"))
    assert result and result["text"] == "uptime\n", result

    for host in ("-x", "a b", "a;id", "$(id)", ""):
        assert store.validate_session(dict(make_session("v"), host=host)), host
    for user in ("-x", "a b", "a;id"):
        assert store.validate_session(dict(make_session("v"), user=user)), user
    assert parse_quick_connect("me@example.org:2200")["port"] == 2200
    assert parse_quick_connect("me@[::1]:22")["host"] == "::1"
    assert parse_quick_connect("-oProxyCommand=id") is None
    assert parse_quick_connect("me@host:\u00b2") is None
    args = commands.rdp_args(make_session("r", type="rdp", port=3389), "pw")
    assert "/cert:tofu" in args and "/p:pw" in args
    try:
        commands.rdp_args(make_session("r", type="rdp"), "pw\n/cert:ignore")
    except ValueError:
        pass
    else:
        raise AssertionError("line break in password accepted")


def test_saved_data():
    data = store.Store()
    assert data.sessions and data.tunnels
    mode = os.stat(data.path).st_mode & 0o777
    assert mode == 0o600, oct(mode)
    text = open(data.path).read()
    assert PASSWORD not in text and "password" not in text.lower()


def test_quit_cleans_up():
    tab = win.open_session(make_session("quit"))
    ready(tab)
    wait(lambda: tab.files.client is not None, "files")
    session = make_session("quit-tunnel")
    win.store.upsert(win.store.sessions, session)
    item = dict(store.TUNNEL_DEFAULTS, id="qq", name="q", session_id=session["id"],
                listen_port=18090)
    win.store.upsert(win.store.tunnels, item)
    win.tunnels.start("qq")
    pump(2)
    answers["confirm"] = False
    assert win._delete_event() is True and tab.running
    answers["confirm"] = True
    assert win._delete_event() is False
    pump(2)
    left = sh("pgrep", "-u", str(os.getuid()), "-af", "^ssh ")[1]
    assert left == "", left


os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp())
app = Gtk.Application(application_id="org.termdock.Test",
                      flags=Gio.ApplicationFlags.NON_UNIQUE)
app.register(None)
win = MainWindow(app, store.Store())
win.move(0, 0)
pump(1)

only = sys.argv[1:]
failed = 0
for name, function in list(globals().items()):
    if not name.startswith("test_") or (only and name not in only):
        continue
    callback_errors.clear()
    started = time.time()
    try:
        function()
        assert not callback_errors, "errors in callbacks:\n" + "".join(callback_errors)
        print("PASS %-45s %.1fs" % (name, time.time() - started), flush=True)
    except Exception:
        failed += 1
        print("FAIL", name, flush=True)
        traceback.print_exc()
        for text in callback_errors:
            print(text)
        for tab in win.all_tabs():
            if hasattr(tab, "terminal"):
                print("---- screen of", tab.title, "\n", screen(tab).rstrip()[-1500:])
        print("errors shown:", errors_shown[-3:])
        win.multi_button.set_active(False)
        for tab in win.all_tabs():
            win.close_tab(tab, ask=False)
        pump(1)
print("FAILED: %d" % failed if failed else "ALL PASSED")
sys.exit(1 if failed else 0)
