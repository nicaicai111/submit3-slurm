"""OpenSSH transport for a local Codex skill. Requires Python 3.9+ on POSIX."""

import argparse
import contextlib
import fcntl
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess as sp
import sys
import tempfile
import time
from dataclasses import dataclass

OPTIONS = [
    "BatchMode=yes", "StrictHostKeyChecking=yes", "IdentitiesOnly=yes",
    "ForwardAgent=no", "ConnectTimeout=12", "ServerAliveInterval=60",
    "ServerAliveCountMax=3", "ClearAllForwardings=yes", "PermitLocalCommand=no",
]
PROBE = r"""
export LC_ALL=C
node=$(hostname -f) && account=$(id -un) || exit 1
printf 'NODE %s\nUSER %s\n' "$node" "$account"
if rows=$(who 2>/dev/null); then
    printf '%s\n' "$rows" | awk -v u="$account" '$1==u && NF>=2 {print "TTY", $2}' || exit 1
else
    echo UNKNOWN
fi
echo END
"""


@dataclass(frozen=True)
class Node:
    target: str
    options: tuple = ()
    queue: str = 'account=$(id -un) && squeue -u "$account"'
    setup: str = ""
    screen: bool = True
    socket_dir: str = ""
    shell_env: tuple = ()


class Failure(Exception):
    pass


def note(message):
    print(message, file=sys.stderr, flush=True)


def opts(values):
    return [item for value in values for item in ("-o", value)]


def capture(args, timeout=20):
    # Do not copy command lines or unfiltered SSH diagnostics into public logs.
    return sp.run(args, stdin=sp.DEVNULL, capture_output=True, text=True,
                  errors="replace", timeout=timeout, env=dict(os.environ, LC_ALL="C"))


def diagnose(text):
    error = text.lower()
    if "operation not permitted" in error or "permission denied" in error and "socket" in error:
        return "Local socket or sandbox permission denied. Check scoped access."
    if "host key" in error or "identification has changed" in error:
        return "Host key verification failed. Verify the server with the administrator."
    if "permission denied" in error or "authentication failed" in error:
        return "SSH authentication failed. Check the configured identity and local agent."
    if "could not resolve" in error:
        return "Host resolution failed. Check local DNS, network access and SSH config."
    if "too many logins" in error or "session open refused" in error:
        return "Server refused the login or session. Check the site's limits."
    if "timed out" in error or "network is unreachable" in error:
        return "SSH network timeout or unreachable network."
    return "SSH operation failed. Check the socket, network and SSH configuration."


def private_directory(path, create=False):
    if create:
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Failure("ControlPath must be inside a private directory owned by you (0700).")


@contextlib.contextmanager
def locked(path, shared=False, wait=True):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise Failure("Unsafe connection lock file.")
        until = time.monotonic() + 25
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        while True:
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait:
                    raise Failure("Other tasks are active. Master left running.")
                if time.monotonic() >= until:
                    raise Failure("Connection lock busy. No new connection was opened.")
                time.sleep(0.1)
        yield
    finally:
        os.close(fd)


class Connection:
    def __init__(self, node):
        self.node = node
        self.target = node.target
        base = list(node.options) + OPTIONS
        config = capture(["ssh", "-G", "-T", *opts(base), self.target])
        if config.returncode:
            raise Failure(diagnose(config.stderr))
        fields = {}
        for line in config.stdout.splitlines():
            name, _, value = line.partition(" ")
            fields.setdefault(name.lower(), value.strip())
        self.host = fields.get("hostname", "").lower().rstrip(".")
        self.user = fields.get("user", "")
        socket = fields.get("controlpath", "")
        if (not self.host or self.host == self.target or self.host.endswith(".invalid")
                or not self.user or "YOUR_" in config.stdout or not socket
                or not os.path.isabs(socket) or re.search(r"[\s%]", socket)):
            raise Failure("Incomplete SSH alias. Check HostName, User, IdentityFile and ControlPath.")
        self.socket = Path(socket)
        if node.socket_dir and self.socket != Path(node.socket_dir) / "control":
            raise Failure("Unexpected control socket for this node.")
        # Freeze the resolved path even if ProxyCommand changes SSH token expansion.
        self.base = opts(["ControlPath=" + socket] + base)
        # A dead mux must never silently fall back to another login.
        self.client = opts(["ControlMaster=no", "ProxyCommand=false"]) + self.base

    def control(self, action):
        return capture(["ssh", *self.base, "-O", action, self.target], timeout=8)

    def active(self):
        try:
            info = self.socket.lstat()
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                raise Failure("Unexpected socket type or owner. Refusing to replace it.")
        check = self.control("check")
        if not check.returncode:
            return True
        if "no such file" in check.stderr.lower() and not self.socket.exists():
            return False
        raise Failure(diagnose(check.stderr) + " No master was created or removed.")

    def start(self):
        # Recheck inside the lock. Existing masters keep their original idle policy.
        with locked(str(self.socket) + ".lock"):
            if self.active():
                note("SSH master reused.")
                return
            # A background master may retain its stderr. A pipe would wait for EOF
            # until the master exits instead of returning after authentication.
            with tempfile.TemporaryFile() as log:
                result = sp.run(["ssh", "-fN", "-o", "ControlMaster=yes", "-o",
                                 "ControlPersist=15m", *self.base, self.target],
                                stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=log,
                                timeout=20, env=dict(os.environ, LC_ALL="C"))
                log.seek(0)
                error = log.read().decode(errors="replace")
            if result.returncode or "multiplexing disabled" in error.lower():
                raise Failure(diagnose(error))
            if not self.active():
                raise Failure("Could not verify the new SSH master.")
            note("SSH master created (15m idle timeout).")

    def snapshot(self):
        result = capture(["ssh", "-T", *self.client, self.target, PROBE])
        if result.returncode:
            raise Failure(diagnose(result.stderr))
        match = re.search(r"^NODE (\S+)\nUSER (\S+)\n((?:TTY \S+\n|UNKNOWN\n)*)END$",
                          result.stdout, re.MULTILINE)
        if not match or match[1].lower().rstrip(".") != self.host or match[2] != self.user:
            raise Failure("Remote hostname or user mismatch. Verify the SSH profile.")
        if "UNKNOWN" in match[3]:
            return None
        return sorted(match[3].splitlines())

    def transfer(self, action, source, dest):
        tool, direction = action.split("-")
        local, remote = (source, dest) if direction == "put" else (dest, source)
        if not re.fullmatch(r"/[A-Za-z0-9_./+-]+", remote) or ".." in remote.split("/"):
            raise Failure("Use a simple absolute remote path without spaces, wildcards or '..'.")
        local = os.path.expanduser(local)
        if not local:
            raise Failure("Missing local path.")
        if not os.path.isabs(local):
            local = "./" + local
        remote = self.target + ":" + remote
        paths = [local, remote] if direction == "put" else [remote, local]
        if tool == "scp":
            return ["scp", *self.client, "--", *paths]
        return ["rsync", "-a", "-e", shlex.join(["ssh", "-T", *self.client]), "--", *paths]

    def command(self, args):
        action = args.action
        if action.startswith(("scp-", "rsync-")):
            return self.transfer(action, args.source, args.dest)
        tty = False
        if action.startswith("screen-"):
            if not self.node.screen:
                raise Failure("Screen is not enabled on this node.")
            cmd = "screen -ls"
            if action != "screen-list":
                tty = True
                if not sys.stdin.isatty():
                    raise Failure("Start an interactive terminal for screen.")
                resume = action == "screen-resume"
                pattern = (r"[1-9]\d*\." if resume else "") + r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"
                if not re.fullmatch(pattern, args.name):
                    raise Failure("Use a simple task name or exact PID.NAME when resuming.")
                listing = capture(["ssh", "-T", *self.client, self.target, "LC_ALL=C screen -ls"])
                entries = re.findall(r"^\s*(\d+\.\S+)\s+.*?\((Attached|Detached)\)",
                                     listing.stdout, re.MULTILINE)
                if resume:
                    if (args.name, "Detached") not in entries:
                        raise Failure("No matching detached screen session.")
                    cmd = "screen -r " + args.name
                else:
                    if listing.returncode and "No Sockets found" not in listing.stdout + listing.stderr:
                        raise Failure("Could not inspect screen sessions.")
                    if any(key.partition(".")[2] == args.name for key, _ in entries):
                        raise Failure("This screen name is already in use.")
                    cmd = "screen -S " + args.name
        else:
            cmd = self.node.queue if action == "queue" else args.command
            cmd = "bash -lc " + shlex.quote(self.node.setup + cmd)
        return ["ssh", "-tt" if tty else "-T", *self.client, self.target, cmd]

    def execute(self, args):
        if args.action == "status" and not self.socket.parent.exists():
            note("No SSH master.")
            return 1
        private_directory(self.socket.parent, create=bool(self.node.socket_dir))
        if args.action == "status":
            active = self.active()
            note("SSH master running." if active else "No SSH master.")
            return 0 if active else 1

        closing = args.action == "disconnect"
        # Hold a shared lease for the full job. Only disconnect needs exclusive access.
        with locked(str(self.socket) + ".busy", shared=not closing, wait=not closing):
            if closing:
                if self.active():
                    result = self.control("exit")
                    if result.returncode:
                        raise Failure(diagnose(result.stderr))
                    for _ in range(20):
                        if not self.socket.exists():
                            break
                        time.sleep(0.1)
                    if self.active():
                        raise Failure("Master is still running.")
                note("No SSH master.")
                return 0

            self.start()
            before = self.snapshot()
            try:
                if args.action == "check":
                    note("Remote host and user verified.")
                    return 0
                env = os.environ.copy()
                if args.action in ("queue", "run"):
                    env.update(self.node.shell_env)
                code = sp.run(self.command(args), env=env).returncode
                if code == 255:
                    note("SSH or remote command returned 255. Task not retried.")
                return code if code >= 0 else 128 - code
            finally:
                try:
                    after = self.snapshot()
                    if before is None or after is None:
                        note("Warning: login records unavailable. Cleanup unverified.")
                    else:
                        note(f"Login records (who): {len(before)} -> {len(after)}.")
                        if before != after:
                            note("Warning: login entries changed. Review this task's terminals only.")
                except (Failure, OSError, sp.TimeoutExpired) as exc:
                    note("Warning: final login check unavailable. " + safe_error(exc))


def safe_error(exc):
    if isinstance(exc, Failure):
        return str(exc)
    if isinstance(exc, sp.TimeoutExpired):
        return "SSH check timed out."
    if isinstance(exc, PermissionError):
        return "Local access denied. Check socket directory and sandbox permissions."
    return f"Local operation failed ({exc.strerror}). Check paths and required tools."


def main(nodes, default):
    parser = argparse.ArgumentParser(description="Manage a shared SSH connection.")
    parser.add_argument("--node", choices=sorted(nodes), default=default)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("status", "check", "queue", "screen-list"):
        actions.add_parser(name)
    actions.add_parser("run").add_argument("command")
    for name in ("screen-new", "screen-resume"):
        actions.add_parser(name).add_argument("name")
    for name in ("scp-put", "scp-get", "rsync-put", "rsync-get"):
        transfer = actions.add_parser(name)
        transfer.add_argument("source")
        transfer.add_argument("dest")
    actions.add_parser("disconnect").add_argument("--confirm-unused", action="store_true",
                                                 required=True)
    args = parser.parse_args()
    try:
        return Connection(nodes[args.node]).execute(args)
    except (Failure, OSError, sp.TimeoutExpired) as exc:
        note("Error: " + safe_error(exc))
        return 2
    except KeyboardInterrupt:
        note("Interrupted. Check the task state before retrying.")
        return 130
