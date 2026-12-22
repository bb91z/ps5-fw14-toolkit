"""Offline checks for guarded Mac button input."""

from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import patch
import subprocess

import ps5_bridge
import run_mac_hen
from retry_core import RetryState


def completed_clean_miss() -> RetryState:
    state = RetryState("192.168.1.50")
    records = [
        "[15:15:00] beacon 192.168.1.50 P756A pid=80|gc=7",
        "[15:16:00] beacon 192.168.1.50 P756$ "
        "leak=none|ready=0|hit=-1|rootOk=0|pid=80|verifyOk=0|"
        "rootFinal=0|entryOk=0|cleanup=8234|rangeEnd=8233|phase=cleanup|err=0",
        "[15:16:01] beacon 192.168.1.50 POC_DONE round=143|rounds=144",
        "[15:16:01] beacon 192.168.1.50 VERDICT 80",
    ]
    assert [state.feed(line) for line in records][-1] == "clean_miss"
    return state


class FakeLines:
    def __init__(self, pending=()):
        self.items = queue.Queue()
        for line in pending:
            self.items.put(line)

    def take(self, timeout=0.2):
        try:
            return self.items.get_nowait()
        except queue.Empty:
            return None

    def drain(self):
        items = []
        while True:
            try:
                items.append(self.items.get_nowait())
            except queue.Empty:
                return items


class FakeProcess:
    def poll(self):
        return None


class ButtonGateTests(unittest.TestCase):
    def test_new_page_before_press_blocks_all_buttons(self):
        state = completed_clean_miss()
        lines = FakeLines(["[LOG] GET /document/en/ps5/ 200\n"])
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "check_focus") as focus, \
             patch.object(run_mac_hen, "press") as press:
            with self.assertRaisesRegex(RuntimeError, "Log changed"):
                run_mac_hen.retry_guide(lines, state, Path(tmp) / "STOP")
            focus.assert_not_called()
            press.assert_not_called()

    def test_focus_failure_blocks_input(self):
        state = completed_clean_miss()
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "FOCUS_RETRY_WAIT", 0.01), \
             patch.object(run_mac_hen, "check_focus",
                          side_effect=RuntimeError("not frontmost")) as focus, \
             patch.object(run_mac_hen, "press") as press:
            with self.assertRaisesRegex(RuntimeError, "not frontmost"):
                run_mac_hen.retry_guide(FakeLines(), state, Path(tmp) / "STOP")
            press.assert_not_called()
            self.assertEqual(focus.call_count, run_mac_hen.FOCUS_TRIES)

    def test_stop_file_blocks_input(self):
        state = completed_clean_miss()
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "press") as press:
            stop_file = Path(tmp) / "STOP"
            stop_file.touch()
            with self.assertRaisesRegex(RuntimeError, "Stop file"):
                run_mac_hen.retry_guide(FakeLines(), state, stop_file)
            press.assert_not_called()

    def test_progress_during_quiet_window_never_presses(self):
        state = completed_clean_miss()
        lines = FakeLines(["[15:16:02] EXPLOIT OK on 192.168.1.50 (pid=80) — sending bootstrapper...\n"])
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "press") as press:
            with self.assertRaises(run_mac_hen.HandoffDuringRetry):
                run_mac_hen.retry_guide(lines, state, Path(tmp) / "STOP")
            press.assert_not_called()

    def test_hen_waits_for_server_log_close(self):
        lines = FakeLines([
            "[15:20:00] HEN READY on 192.168.1.50 (9048 open)\n",
            "[15:20:00] log saved to /tmp/hen.log\n",
        ])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run_mac_hen.wait_hen(
                lines, FakeProcess(), "192.168.1.50", Path(tmp) / "STOP"), 0)

    def test_monitor_only_reaches_hen_without_buttons(self):
        lines = FakeLines([
            "[15:20:00] beacon 192.168.1.50 VERDICT 81\n",
            "[15:22:00] HEN READY on 192.168.1.50 (9048 open)\n",
            "[15:22:00] log saved to /tmp/hen.log\n",
        ])
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "press") as press:
            self.assertEqual(run_mac_hen.monitor_only(
                lines, FakeProcess(), "192.168.1.50", Path(tmp) / "STOP"), 0)
            press.assert_not_called()

    def test_bridge_uses_only_fixed_keys_and_checks_focus(self):
        scripts = []
        def record(script):
            scripts.append(script)
            return "27597"
        with patch.object(ps5_bridge, "_run", side_effect=record), \
             patch.object(ps5_bridge, "_stream_pid", return_value=27597) as stream, \
             patch.object(ps5_bridge, "_post_held_key") as held:
            ps5_bridge.press("circle")
            ps5_bridge.press("cross")
            ps5_bridge.press("left")
            ps5_bridge.press("up")
            with self.assertRaises(ValueError):
                ps5_bridge.press("triangle")
        self.assertEqual(len(scripts), 4)
        self.assertEqual(stream.call_count, 8)
        self.assertIn("frontmost is true", scripts[0])
        self.assertIn("set frontmost of targetApp to true", scripts[0])
        self.assertIn("unix id of frontApp", scripts[1])
        self.assertEqual([call.args for call in held.call_args_list],
                         [(51, 100), (36, 100), (123, 100), (126, 100)])

    def test_bridge_requires_exact_chiaki_stream_process(self):
        ps5_bridge.set_console_ip("192.168.1.50")
        output = ("COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
                  "chiaki 27597 user 50u IPv4 x 0t0 TCP "
                  "192.168.1.10:63427->192.168.1.50:9295 (ESTABLISHED)\n")
        result = subprocess.CompletedProcess([], 0, output, "")
        with patch.object(ps5_bridge.subprocess, "run", return_value=result):
            self.assertEqual(ps5_bridge._stream_pid(), 27597)
        wrong = subprocess.CompletedProcess([], 0, output.replace("chiaki", "other"), "")
        with patch.object(ps5_bridge.subprocess, "run", return_value=wrong):
            with self.assertRaisesRegex(RuntimeError, "no established"):
                ps5_bridge._stream_pid()


class DnsCleanupTests(unittest.TestCase):
    def test_only_exact_orphan_from_pinned_checkout_is_stopped(self):
        repo = run_mac_hen.DEFAULT_REPO
        owner = ("1 root /opt/homebrew/bin/python3 -u "
                 f"{repo / 'scripts/fakedns.py'} -c /tmp/galberik_dns.conf -p 53\n")
        calls = []
        def fake_run(command, **kwargs):
            calls.append(command)
            if command[2] == "/bin/ps":
                return subprocess.CompletedProcess(command, 0, owner, "")
            if command[2] == "/bin/kill":
                return subprocess.CompletedProcess(command, 0, "", "")
            raise AssertionError(command)
        with patch.object(run_mac_hen, "dns_listener_pids", side_effect=[[51906], []]), \
             patch.object(run_mac_hen.subprocess, "run", side_effect=fake_run):
            run_mac_hen.clear_own_orphan_dns(repo)
        self.assertEqual([command[2] for command in calls], ["/bin/ps", "/bin/kill"])

    def test_unrelated_dns_listener_is_never_killed(self):
        repo = run_mac_hen.DEFAULT_REPO
        owner = "1 root /usr/sbin/other-dns -p 53\n"
        with patch.object(run_mac_hen, "dns_listener_pids", return_value=[42]), \
             patch.object(run_mac_hen.subprocess, "run", return_value=
                          subprocess.CompletedProcess([], 0, owner, "")) as command:
            with self.assertRaisesRegex(RuntimeError, "unrelated process"):
                run_mac_hen.clear_own_orphan_dns(repo)
            self.assertEqual(command.call_count, 1)


if __name__ == "__main__":
    unittest.main()
