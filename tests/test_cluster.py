"""Offline CLI tests. Run with python3 -B -m unittest discover -s tests."""

from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import pty
import shlex
import socket
import subprocess
import sys
import tempfile
import unittest


CLUSTER = Path(__file__).resolve().parents[1] / "scripts" / "cluster.py"
STUB = r"""
import json
import os
from pathlib import Path
import socket
import sys
import time


program, *args = sys.argv[1:]
control = Path(os.environ["STUB_CONTROL"])
log = os.open(os.environ["STUB_LOG"], os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
try:
    os.write(log, (json.dumps([program, *args]) + "\n").encode())
finally:
    os.close(log)

if program != "ssh":
    sys.exit(0)

if "-G" in args:
    print("hostname", os.environ.get("STUB_HOST", "login.example.org"))
    print("user tester")
    print("port 22")
    print("identityfile ~/.ssh/test_key")
    print("identitiesonly yes")
    print("stricthostkeychecking true")
    print("batchmode yes")
    print("controlpath", control)
    print("controlmaster false")
    print("forwardagent no")
    sys.exit(0)

if "-O" in args:
    operation = args[args.index("-O") + 1]
    if os.environ.get("STUB_CONTROL_DENIED"):
        print(f"Control socket connect({control}): Permission denied", file=sys.stderr)
        sys.exit(255)
    if not control.is_socket():
        print(f"Control socket connect({control}): No such file or directory", file=sys.stderr)
        sys.exit(255)
    if operation == "check":
        print("Master running (pid=4321)", file=sys.stderr)
        sys.exit(0)
    if operation == "exit":
        control.unlink()
        print("Exit request sent.", file=sys.stderr)
        sys.exit(0)
    sys.exit(255)

if "-fN" in args:
    time.sleep(float(os.environ.get("STUB_CONNECT_DELAY", "0")))
    with socket.socket(socket.AF_UNIX) as master:
        master.bind(str(control))
    sys.exit(0)

if "who" in args[-1]:
    print("NODE login.example.org")
    print("USER", os.environ.get("STUB_REMOTE_USER", "tester"))
    if os.environ.get("STUB_WHO_UNAVAILABLE"):
        print("UNKNOWN\nEND")
        sys.exit(0)
    print("TTY pts/2")
    if os.environ.get("STUB_INCREASE_TTYS"):
        probe_marker = control.with_name("first-probe")
        if probe_marker.exists():
            print("TTY pts/3")
        probe_marker.touch()
    print("END")
    sys.exit(0)

if "squeue" in args[-1]:
    print("JOBID PARTITION NAME USER ST TIME NODES NODELIST(REASON)")
    print("123 batch example tester R 1:00 1 worker")
if "screen -ls" in args[-1]:
    print("    42.alpha    (Attached)")
    print("    43.beta     (Detached)")

sys.exit(int(os.environ.get("STUB_REMOTE_EXIT", "0")))
"""


class ClusterTests(unittest.TestCase):
    def setUp(self):
        # Keep the Unix socket path short on macOS and Linux.
        tmp = tempfile.TemporaryDirectory(prefix="cluster-test-", dir="/tmp")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.control = root / "control"
        self.log = root / "calls.jsonl"
        self.home = root / "home"
        ssh_home = self.home / ".ssh"
        ssh_home.mkdir(mode=0o700, parents=True)
        (ssh_home / "test_key").touch(mode=0o600)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        stub = root / "stub.py"
        stub.write_text(STUB, encoding="utf-8")
        python = shlex.quote(sys.executable)
        for name in ("ssh", "scp", "rsync"):
            executable = bin_dir / name
            executable.write_text(
                f'#!/bin/sh\nexec {python} -B {shlex.quote(str(stub))} {name} "$@"\n',
                encoding="utf-8",
            )
            executable.chmod(0o700)
        self.env = {
            "HOME": str(self.home),
            "PATH": str(bin_dir),
            "LC_ALL": "C",
            "STUB_CONTROL": str(self.control),
            "STUB_LOG": str(self.log),
        }

    def cluster(self, *args, stdin=subprocess.DEVNULL, **settings):
        return subprocess.run(
            [sys.executable, "-B", str(CLUSTER), *args],
            env={**self.env, **settings},
            cwd=self.home,
            stdin=stdin,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def after(self, start):
        return self.calls()[start:]

    def create_master(self):
        with socket.socket(socket.AF_UNIX) as master:
            master.bind(str(self.control))

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)

    def assert_subsequence(self, expected, actual):
        length = len(expected)
        self.assertIn(expected, [actual[i : i + length] for i in range(len(actual))])

    def test_status_only_reads_connection_state(self):
        self.assertEqual(self.cluster("--node", "submit3", "status").returncode, 1)
        self.create_master()
        self.assert_success(self.cluster("status"))

        calls = self.calls()
        self.assertTrue(any("-G" in call for call in calls))
        self.assertTrue(any("-O" in call for call in calls))
        for call in calls:
            self.assertEqual(call[0], "ssh")
            if "-G" not in call:
                self.assert_subsequence(["-O", "check"], call)

    def test_placeholder_config_is_refused_before_contact(self):
        result = self.cluster("check", STUB_HOST="submit3.example.invalid")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.calls())
        self.assertTrue(all(call[0] == "ssh" and "-G" in call for call in self.calls()))

    def test_permission_denial_does_not_retry_or_connect(self):
        self.create_master()
        result = self.cluster("check", STUB_CONTROL_DENIED="1")
        self.assertNotEqual(result.returncode, 0)
        calls = self.calls()
        checks = [call for call in calls if "-O" in call]
        self.assertEqual(len(checks), 1, calls)
        self.assert_subsequence(["-O", "check"], checks[0])
        self.assertTrue(all(call[0] == "ssh" and ("-G" in call or "-O" in call) for call in calls))

    def test_parallel_checks_create_one_master(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(self.cluster, "check", STUB_CONNECT_DELAY="0.3")
                for _ in range(2)
            ]
            for future in futures:
                self.assert_success(future.result())
        starts = [call for call in self.calls() if "-fN" in call]
        self.assertEqual(len(starts), 1, self.calls())
        self.assert_subsequence(["-o", "ControlMaster=yes"], starts[0])
        self.assert_subsequence(["-o", "ControlPersist=15m"], starts[0])

    def test_wrong_remote_identity_blocks_requested_command(self):
        self.create_master()
        result = self.cluster("run", "printf approval-check", STUB_REMOTE_USER="other-user")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(any("who" in call[-1] for call in self.calls()))
        self.assertFalse(any("approval-check" in call[-1] for call in self.calls()))

    def test_tty_count_growing_warns_without_failing(self):
        self.create_master()
        result = self.cluster("run", "true", STUB_INCREASE_TTYS="1")
        self.assert_success(result)
        self.assertIn("warning", result.stderr.lower())

    def test_missing_who_does_not_report_zero_or_replay(self):
        self.create_master()
        result = self.cluster("run", "exit 21", STUB_REMOTE_EXIT="21", STUB_WHO_UNAVAILABLE="1")
        self.assertEqual(result.returncode, 21)
        self.assertIn("unverified", result.stderr.lower())
        self.assertNotIn("0 -> 0", result.stderr)
        self.assertEqual(sum("exit 21" in call[-1] for call in self.calls()), 1)

    def test_active_task_blocks_disconnect_even_if_confirmed(self):
        self.create_master()
        with self.control.with_suffix(".busy").open("w") as lease:
            fcntl.flock(lease, fcntl.LOCK_SH)
            result = self.cluster("disconnect", "--confirm-unused")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.control.is_socket())
        self.assertFalse(any("exit" in call for call in self.calls()))

    def test_refuse_foreign_socket_and_unsafe_paths(self):
        self.control.write_text("not a socket")
        self.assertNotEqual(self.cluster("check").returncode, 0)
        self.assertEqual(self.control.read_text(), "not a socket")
        self.control.unlink()
        self.create_master()
        for path in ("relative", "/data/../file", "/data/*", "/a;date"):
            self.assertNotEqual(self.cluster("scp-get", path, "out").returncode, 0)
        self.assertFalse(any(call[0] == "scp" or "-fN" in call for call in self.calls()))

    def test_run_propagates_exit_and_prevents_transport_fallback(self):
        self.create_master()
        result = self.cluster("run", "exit 23", STUB_REMOTE_EXIT="23")
        self.assertEqual(result.returncode, 23, result.stderr)
        commands = [call for call in self.calls() if "exit 23" in call[-1]]
        self.assertEqual(len(commands), 1, self.calls())
        self.assertEqual(commands[0][0], "ssh")
        self.assertEqual(commands[0][-2], "submit3")
        self.assert_subsequence(["-o", "ProxyCommand=false"], commands[0])

    def test_queue_runs_squeue_on_verified_node(self):
        self.create_master()
        result = self.cluster("queue")
        self.assert_success(result)
        self.assertIn("123 batch", result.stdout)
        calls = self.calls()
        probe_index = next(i for i, call in enumerate(calls) if "who" in call[-1])
        queue_index = next(i for i, call in enumerate(calls) if "squeue" in call[-1])
        self.assertLess(probe_index, queue_index)
        command = calls[queue_index]
        self.assertEqual(command[-2], "submit3")
        self.assert_subsequence(["-o", "ProxyCommand=false"], command)
        self.assertRegex(command[-1], r"squeue\b.*(?:-u\b|--user\b)")

    def test_screen_only_resumes_exact_detached_target(self):
        self.create_master()
        master, terminal = pty.openpty()
        try:
            for action, name in (("screen-new", "alpha"), ("screen-resume", "42.alpha"),
                                 ("screen-resume", "beta"), ("screen-new", "bad;name")):
                self.assertNotEqual(self.cluster(action, name, stdin=terminal).returncode, 0)
            self.assert_success(self.cluster("screen-resume", "43.beta", stdin=terminal))
        finally:
            os.close(terminal)
            os.close(master)
        opened = [call[-1] for call in self.calls() if "-tt" in call]
        self.assertEqual(opened, ["screen -r 43.beta"])

    def test_file_transfers_preserve_direction_and_prevent_fallback(self):
        self.create_master()
        local_file = self.home / "input.txt"
        local_file.touch()
        remote_path = "/data/input.txt"
        remote_operand = f"submit3:{remote_path}"
        for program in ("scp", "rsync"):
            for direction in ("put", "get"):
                with self.subTest(program=program, direction=direction):
                    start = len(self.calls())
                    paths = [str(local_file), remote_path]
                    operands = [str(local_file), remote_operand]
                    if direction == "get":
                        paths.reverse()
                        operands.reverse()
                    self.assert_success(self.cluster(f"{program}-{direction}", *paths))
                    calls = [call for call in self.after(start) if call[0] == program]
                    self.assertEqual(len(calls), 1, self.after(start))
                    command = calls[0]
                    self.assertEqual(command[-2:], operands)
                    if program == "scp":
                        self.assert_subsequence(["-o", "ProxyCommand=false"], command)
                    else:
                        self.assert_subsequence(
                            ["-o", "ProxyCommand=false"],
                            shlex.split(command[command.index("-e") + 1]),
                        )

    def test_disconnect_requires_explicit_confirmation(self):
        self.create_master()
        self.assertNotEqual(self.cluster("disconnect").returncode, 0)
        self.assertTrue(self.control.is_socket())
        self.assertFalse(any("exit" in call for call in self.calls()))

        start = len(self.calls())
        self.assert_success(self.cluster("disconnect", "--confirm-unused"))
        self.assertFalse(self.control.exists())
        calls = self.after(start)
        exit_index = next(i for i, call in enumerate(calls) if "exit" in call)
        self.assert_subsequence(["-O", "exit"], calls[exit_index])
        self.assertTrue(any("-O" in call and "check" in call for call in calls[exit_index + 1 :]))


if __name__ == "__main__":
    unittest.main()
