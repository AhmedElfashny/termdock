"""SFTP over the SSH tab's own connection, plus safe recursive transfers.

OpenSSH carries the connection (keys, agent, ~/.ssh/config, jump hosts,
known_hosts). paramiko only speaks the SFTP protocol over its pipe.
"""

import os
import posixpath
import queue
import select
import stat
import subprocess
import tempfile
import threading
import uuid
import warnings

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import paramiko


class Cancelled(Exception):
    pass


class PipeChannel:
    """The minimal socket-like object paramiko.SFTPClient needs."""

    def __init__(self, argv):
        self._errors = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self._errors, bufsize=0, start_new_session=True)

    def send(self, data):
        try:
            return os.write(self.proc.stdin.fileno(), data)
        except (OSError, ValueError):
            return 0  # paramiko turns this into EOFError

    def recv(self, size):
        try:
            return os.read(self.proc.stdout.fileno(), size)
        except (OSError, ValueError):
            return b""

    def recv_ready(self):
        """True if the server has replies waiting (used by pipelined uploads)."""
        try:
            return bool(select.select([self.proc.stdout], [], [], 0)[0])
        except (OSError, ValueError):
            return False

    def get_name(self):
        return "ssh-sftp"

    def error_text(self):
        try:
            self._errors.seek(0)
            return self._errors.read(4096).decode("utf-8", "replace").strip()
        except (OSError, ValueError):
            return ""

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        for stream in (self.proc.stdin, self.proc.stdout, self._errors):
            try:
                stream.close()
            except OSError:
                pass


def open_client(argv):
    channel = PipeChannel(argv)
    try:
        client = paramiko.SFTPClient(channel)
        client.chdir(client.normalize("."))
    except Exception as exc:
        detail = channel.error_text()
        channel.close()
        raise OSError(detail or str(exc) or "SFTP could not start") from exc
    return client, channel


def safe_name(name):
    """A single path component that cannot escape its directory."""
    return name not in ("", ".", "..") and "/" not in name and "\x00" not in name


class Progress:
    def __init__(self, report=None, cancel=None):
        self.report = report or (lambda name, done, total: None)
        self.cancel = cancel or threading.Event()
        self.skipped = []

    def check(self):
        if self.cancel.is_set():
            raise Cancelled()

    def callback(self, name):
        def update(done, total):
            self.check()
            self.report(name, done, total)
        return update


def download(client, remote, local, progress):
    """Copy a remote file or folder to the local path `local`."""
    progress.check()
    info = client.lstat(remote)
    if stat.S_ISLNK(info.st_mode):
        try:
            info = client.stat(remote)
        except OSError:
            progress.skipped.append(remote + " (broken link)")
            return
        if stat.S_ISDIR(info.st_mode):
            progress.skipped.append(remote + " (link to a folder)")
            return
    if stat.S_ISDIR(info.st_mode):
        if os.path.islink(local):
            raise OSError("Refusing to write through the local link " + local)
        os.makedirs(local, exist_ok=True)
        for entry in client.listdir_attr(remote):
            if not safe_name(entry.filename):
                progress.skipped.append(repr(entry.filename) + " (unsafe name)")
                continue
            download(client, posixpath.join(remote, entry.filename),
                     os.path.join(local, entry.filename), progress)
    elif stat.S_ISREG(info.st_mode):
        folder = os.path.dirname(local) or "."
        fd, part = tempfile.mkstemp(prefix=".termdock-", suffix=".part", dir=folder)
        try:
            with os.fdopen(fd, "wb") as out:
                client.getfo(remote, out,
                             callback=progress.callback(os.path.basename(local)))
            mask = os.umask(0)
            os.umask(mask)
            mode = 0o777 if info.st_mode & stat.S_IXUSR else 0o666
            os.chmod(part, mode & ~mask)
            os.replace(part, local)
        finally:
            if os.path.exists(part):
                os.unlink(part)
    else:
        progress.skipped.append(remote + " (not a regular file)")


def remote_exists(client, path):
    try:
        client.lstat(path)
        return True
    except FileNotFoundError:
        return False


def upload(client, local, remote, progress):
    """Copy a local file or folder to the remote path `remote`."""
    progress.check()
    if os.path.isdir(local):
        if os.path.islink(local):
            progress.skipped.append(local + " (link to a folder)")
            return
        try:
            info = client.stat(remote)
        except FileNotFoundError:
            client.mkdir(remote)
        else:
            if not stat.S_ISDIR(info.st_mode):
                raise OSError("%s exists on the server and is not a folder" % remote)
        for name in sorted(os.listdir(local)):
            upload(client, os.path.join(local, name),
                   posixpath.join(remote, name), progress)
    elif os.path.isfile(local):
        _upload_file(client, local, remote, progress)
    else:
        progress.skipped.append(local + " (not a regular file)")


def _upload_file(client, local, remote, progress):
    """Send one file without ever leaving a half-written one behind.

    The data goes to a temporary name first, so an existing file on the server
    stays intact until the new copy is complete.
    """
    callback = progress.callback(os.path.basename(local))
    try:
        old = client.lstat(remote)
    except FileNotFoundError:
        old = None
    if old and stat.S_ISLNK(old.st_mode):
        remote = client.normalize(remote)  # replace the target, keep the link
        old = client.stat(remote)
    if old and stat.S_ISDIR(old.st_mode):
        raise OSError("%s exists on the server and is a folder" % remote)
    part = "%s.%s.part" % (remote, uuid.uuid4().hex[:8])
    try:
        client.put(local, part, callback=callback)
        if old:
            client.chmod(part, stat.S_IMODE(old.st_mode))
            try:
                client.posix_rename(part, remote)
            except OSError:  # server without the OpenSSH extension
                client.remove(remote)
                client.rename(part, remote)
        else:
            client.rename(part, remote)
    except BaseException:
        try:
            client.remove(part)
        except (OSError, EOFError, paramiko.SSHException):
            pass  # connection already gone, or nothing was created
        raise


def remove(client, path, progress):
    """Delete a remote file or folder tree. Links are removed, never followed."""
    progress.check()
    info = client.lstat(path)
    if stat.S_ISDIR(info.st_mode):
        for entry in client.listdir_attr(path):
            if safe_name(entry.filename):
                remove(client, posixpath.join(path, entry.filename), progress)
        client.rmdir(path)
    else:
        client.remove(path)


class Worker(threading.Thread):
    """Runs SFTP jobs one at a time, off the user-interface thread."""

    def __init__(self, post):
        super().__init__(daemon=True)
        self.jobs = queue.Queue()
        self.post = post  # post(function, *args) runs it on the UI thread
        self.start()

    def submit(self, job, done=None, failed=None):
        self.jobs.put((job, done, failed))

    def stop(self):
        self.jobs.put(None)

    def run(self):
        while True:
            item = self.jobs.get()
            if item is None:
                return
            job, done, failed = item
            try:
                result = job()
            except Exception as exc:  # reported to the user
                if failed:
                    self.post(failed, exc)
            else:
                if done:
                    self.post(done, result)
