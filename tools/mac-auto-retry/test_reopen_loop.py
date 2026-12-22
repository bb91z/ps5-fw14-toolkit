"""Offline checks for the reopen route and the hands-free retry loop.

Nothing here touches the console, Chiaki or sudo: the bridge is mocked and
the server log is a scripted list of lines.
"""

import argparse
from pathlib import Path
import queue
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import run_mac_hen
from retry_core import RetryState


IP = "192.168.1.50"
GET = "[LOG] GET /document/en/ps5/ 200\n"
FAST_ROUTE = (("circle", 180, 0.02), ("cross", 180, 0.0))


def miss(pid):
    return [
        GET,
        f"[15:15:00] beacon {IP} P756A pid={pid}|gc=7\n",
        f"[15:16:00] beacon {IP} P756$ leak=none|ready=0|hit=-1|rootOk=0|pid={pid}|"
        "verifyOk=0|rootFinal=0|entryOk=0|cleanup=8234|rangeEnd=8233|phase=cleanup|err=0\n",
        f"[15:16:00] exploit missed on {IP} (pid={pid}, hit=-1) — close/reopen User's Guide to retry\n",
        f"[15:16:01] beacon {IP} POC_DONE round=143|rounds=144\n",
        f"[15:16:01] beacon {IP} VERDICT {pid}\n",
        f"[15:16:01] verdict {pid} from {IP}\n",
    ]


def hit(pid):
    return [
        GET,
        f"[15:17:00] beacon {IP} P756A pid={pid}|gc=7\n",
        f"[15:18:00] beacon {IP} P756$ leak=c2:p255|ready=1|hit=14|rootOk=1|pid={pid}|"
        "verifyOk=1|rootFinal=1|entryOk=1|cleanup=8234|rangeEnd=8233\n",
        f"[15:18:00] EXPLOIT OK on {IP} (pid={pid}) — sending bootstrapper...\n",
        f"[15:18:01] beacon {IP} VERDICT {pid}\n",
        f"[15:18:10] HEN READY on {IP} (9048 open)\n",
        "[15:18:10] log saved to /tmp/hen.log\n",
    ]


class ScriptedLines:
    """Server log double: the next attempt appears only after the last press."""

    def __init__(self, attempts):
        self.items = queue.Queue()
        self.attempts = list(attempts)
        self.next_attempt()

    def next_attempt(self):
        if self.attempts:
            for line in self.attempts.pop(0):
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


def run_watch(attempts, trial=False, max_misses=20, ready=True, total_minutes=1,
              leak=False, kraken=None):
    """Run watch() over scripted attempts; return (result, presses, messages)."""
    lines = ScriptedLines(attempts)
    presses, messages = [], []

    def press(button, hold_ms):
        presses.append(button)
        if button == FAST_ROUTE[-1][0]:
            lines.next_attempt()

    with tempfile.TemporaryDirectory() as tmp:
        args = argparse.Namespace(
            ps5=IP, stop_file=Path(tmp) / "STOP", max_misses=max_misses,
            navigation_trial=trial, attempt_seconds=1, total_minutes=total_minutes,
            retry_leak_miss=leak, kraken=kraken)
        sudo_ok = subprocess.CompletedProcess([], 0, "", "")
        with patch.object(run_mac_hen, "REOPEN_ROUTE", FAST_ROUTE), \
             patch.object(run_mac_hen, "POST_VERDICT_QUIET", 0.02), \
             patch.object(run_mac_hen, "NAVIGATION_READY", ready), \
             patch.object(run_mac_hen.subprocess, "run", return_value=sudo_ok), \
             patch.object(run_mac_hen, "check_focus"), \
             patch.object(run_mac_hen, "press", side_effect=press), \
             patch.object(run_mac_hen, "say", side_effect=messages.append):
            try:
                result = run_mac_hen.watch(lines, FakeProcess(), args)
            except RuntimeError as exc:
                result = str(exc)
    return result, presses, messages


class RouteTests(unittest.TestCase):
    def test_route_checks_focus_before_every_press(self):
        actions = []
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "ensure_quiet"), \
             patch.object(run_mac_hen, "wait_quiet"), \
             patch.object(run_mac_hen, "check_focus",
                          side_effect=lambda: actions.append("focus")), \
             patch.object(run_mac_hen, "press",
                          side_effect=lambda b, ms: actions.append((b, ms))), \
             patch.object(run_mac_hen, "say"):
            run_mac_hen.retry_guide(object(), object(), Path(tmp) / "STOP")
        expected = []
        for button, hold_ms, _ in run_mac_hen.REOPEN_ROUTE:
            expected += ["focus", (button, hold_ms)]
        self.assertEqual(actions, expected)

    def test_route_uses_only_bridge_buttons_and_never_waits_after_launch(self):
        from ps5_bridge import KEY_CODES
        for button, hold_ms, settle in run_mac_hen.REOPEN_ROUTE:
            self.assertIn(button, KEY_CODES)
            self.assertTrue(50 <= hold_ms <= 500)
        self.assertEqual(run_mac_hen.REOPEN_ROUTE[-1][2], 0.0)

    def test_route_is_the_owners_backspace_then_enter(self):
        from ps5_bridge import KEY_CODES
        keys = [KEY_CODES[button] for button, _, _ in run_mac_hen.REOPEN_ROUTE]
        self.assertEqual(keys, [51, 36])   # macOS Backspace, Return

    def test_route_only_sends_the_route_once_with_focus_checks(self):
        actions = []
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "STATUS_LOG", None), \
             patch.object(run_mac_hen, "HERE", Path(tmp)), \
             patch.object(run_mac_hen.time, "sleep"), \
             patch.object(run_mac_hen, "set_console_ip"), \
             patch.object(run_mac_hen, "check_focus",
                          side_effect=lambda: actions.append("focus")), \
             patch.object(run_mac_hen, "press",
                          side_effect=lambda b, ms: actions.append((b, ms))):
            args = argparse.Namespace(ps5=IP, log=Path(tmp) / "host-live.log")
            self.assertEqual(run_mac_hen.route_only(args), 0)
        self.assertEqual(actions, ["focus", ("circle", 180), "focus", ("cross", 180)])

    def test_route_only_sends_nothing_without_a_chiaki_stream(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "STATUS_LOG", None), \
             patch.object(run_mac_hen, "HERE", Path(tmp)), \
             patch.object(run_mac_hen.time, "sleep"), \
             patch.object(run_mac_hen, "set_console_ip"), \
             patch.object(run_mac_hen, "check_focus",
                          side_effect=RuntimeError("no established stream")), \
             patch.object(run_mac_hen, "press") as press:
            args = argparse.Namespace(ps5=IP, log=Path(tmp) / "host-live.log")
            with self.assertRaisesRegex(RuntimeError, "no established"):
                run_mac_hen.route_only(args)
            press.assert_not_called()

    def test_log_activity_after_first_press_blocks_later_presses(self):
        state = RetryState(IP)
        for line in miss(80)[1:]:
            state.feed(line)
        lines = ScriptedLines([[]])
        presses = []

        def press(button, hold_ms):
            presses.append(button)
            lines.items.put(GET)   # the Guide reopened earlier than expected

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "REOPEN_ROUTE", FAST_ROUTE), \
             patch.object(run_mac_hen, "POST_VERDICT_QUIET", 0.02), \
             patch.object(run_mac_hen, "check_focus"), \
             patch.object(run_mac_hen, "press", side_effect=press), \
             patch.object(run_mac_hen, "say"):
            with self.assertRaisesRegex(RuntimeError, "Log changed"):
                run_mac_hen.retry_guide(lines, state, Path(tmp) / "STOP")
        self.assertEqual(presses, ["circle"])


class LoopTests(unittest.TestCase):
    def test_loop_recovers_misses_until_hen_ready_then_stops_pressing(self):
        result, presses, messages = run_watch([miss(80), miss(81), hit(82)])
        self.assertEqual(result, 0)
        self.assertEqual(presses, ["circle", "cross"] * 2)
        text = "\n".join(messages)
        self.assertIn("ATTEMPT 1 pid=80 result=MISS", text)
        self.assertIn("ATTEMPT 2 pid=81 result=MISS", text)
        self.assertIn("ATTEMPT 3 pid=82 result=EXPLOIT PROGRESSED", text)
        self.assertIn("HEN READY after 2 miss(es)", text)

    def test_first_attempt_success_sends_no_key(self):
        result, presses, _ = run_watch([hit(80)])
        self.assertEqual(result, 0)
        self.assertEqual(presses, [])

    def test_cap_stops_pressing(self):
        result, presses, _ = run_watch([miss(80 + i) for i in range(5)], max_misses=3)
        self.assertIn("Retry cap reached", result)
        self.assertEqual(presses, ["circle", "cross"] * 2)

    def test_cap_of_twenty_misses(self):
        result, presses, messages = run_watch([miss(80 + i) for i in range(25)])
        self.assertIn("Retry cap reached (20 misses)", result)
        self.assertEqual(len(presses), 2 * 19)
        self.assertIn("miss 20/20, ", "\n".join(messages))

    def test_late_beacon_of_finished_attempt_does_not_halt(self):
        late = miss(80) + [
            f"[15:16:01] beacon {IP} LOG [+] pid = 80\n",
            f"[15:16:01] beacon {IP} PC_PRE mode=capture|label=round142|stage=0x10003dc000\n",
        ]
        result, presses, _ = run_watch([late, hit(81)])
        self.assertEqual(result, 0)
        self.assertEqual(presses, ["circle", "cross"])

    def test_log_that_never_goes_quiet_halts_without_keys(self):
        state = RetryState(IP)
        for line in miss(80)[1:]:
            state.feed(line)

        class Chatty:
            def take(self, timeout=0.2):
                return f"[15:16:02] beacon {IP} LOG still talking\n"

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "QUIET_LIMIT", 0.05), \
             patch.object(run_mac_hen, "check_focus"), \
             patch.object(run_mac_hen, "press") as press, \
             patch.object(run_mac_hen, "say"):
            with self.assertRaisesRegex(RuntimeError, "did not go quiet"):
                run_mac_hen.retry_guide(Chatty(), state, Path(tmp) / "STOP")
            press.assert_not_called()

    def test_chiaki_focus_is_retried_then_the_route_continues(self):
        state = RetryState(IP)
        for line in miss(80)[1:]:
            state.feed(line)
        failures = [RuntimeError("Chiaki has no visible stream window"),
                    RuntimeError("Chiaki has no visible stream window"), None, None]
        presses = []
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "REOPEN_ROUTE", FAST_ROUTE), \
             patch.object(run_mac_hen, "POST_VERDICT_QUIET", 0.02), \
             patch.object(run_mac_hen, "FOCUS_RETRY_WAIT", 0.01), \
             patch.object(run_mac_hen, "check_focus", side_effect=failures), \
             patch.object(run_mac_hen, "press",
                          side_effect=lambda b, ms: presses.append(b)), \
             patch.object(run_mac_hen, "say"):
            run_mac_hen.retry_guide(ScriptedLines([[]]), state, Path(tmp) / "STOP")
        self.assertEqual(presses, ["circle", "cross"])

    def test_new_page_while_waiting_for_chiaki_blocks_all_keys(self):
        state = RetryState(IP)
        for line in miss(80)[1:]:
            state.feed(line)
        lines = ScriptedLines([[]])

        def focus():
            lines.items.put(GET)   # the owner reopened the Guide by hand
            raise RuntimeError("Chiaki has no visible stream window")

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "POST_VERDICT_QUIET", 0.02), \
             patch.object(run_mac_hen, "FOCUS_RETRY_WAIT", 0.05), \
             patch.object(run_mac_hen, "check_focus", side_effect=focus), \
             patch.object(run_mac_hen, "press") as press, \
             patch.object(run_mac_hen, "say"):
            with self.assertRaisesRegex(RuntimeError, "Log changed"):
                run_mac_hen.retry_guide(lines, state, Path(tmp) / "STOP")
            press.assert_not_called()

    def test_unvalidated_route_sends_no_key(self):
        result, presses, _ = run_watch([miss(80), hit(81)], ready=False)
        self.assertIn("not validated", result)
        self.assertEqual(presses, [])

    def test_trial_mode_reopens_exactly_once(self):
        result, presses, _ = run_watch([miss(80), miss(81), hit(82)],
                                       trial=True, ready=False)
        self.assertIn("One navigation trial already used", result)
        self.assertEqual(presses, ["circle", "cross"])

    def test_unclear_miss_stops_without_keys(self):
        partial = miss(80)
        partial[2] = partial[2].replace("ready=0", "ready=1")
        result, presses, _ = run_watch([partial, hit(81)])
        self.assertIn("partial or uncertain miss", result)
        self.assertEqual(presses, [])

    def test_leak_miss_is_retried_only_when_the_owner_opts_in(self):
        leaked = miss(80)
        leaked[2] = leaked[2].replace("leak=none|ready=0", "leak=c2:p249:z2046|ready=1")
        result, presses, _ = run_watch([leaked, hit(81)])
        self.assertIn("partial or uncertain miss: leak=c2:p249:z2046,ready=1", result)
        self.assertEqual(presses, [])
        result, presses, messages = run_watch([leaked, hit(81)], leak=True)
        self.assertEqual(result, 0)
        self.assertEqual(presses, ["circle", "cross"])
        self.assertIn("result=MISS (leak c2:p249:z2046, hit=-1)", "\n".join(messages))

    def test_opt_in_never_covers_root_or_unfinished_cleanup(self):
        for change in (("rootOk=0", "rootOk=1"), ("cleanup=8234", "cleanup=100"),
                       ("err=0", "err=5"), ("hit=-1", "hit=14")):
            odd = miss(80)
            odd[2] = odd[2].replace("leak=none|ready=0", "leak=c2:p249|ready=1").replace(*change)
            result, presses, _ = run_watch([odd, hit(81)], leak=True)
            self.assertIn("partial or uncertain miss", result, change)
            self.assertEqual(presses, [], change)

    def test_same_pid_after_reopen_stops(self):
        result, presses, _ = run_watch([miss(80), miss(80)])
        self.assertIn("did not advance", result)
        self.assertEqual(presses, ["circle", "cross"])

    def test_guide_not_reopening_stops(self):
        with patch.object(run_mac_hen.time, "monotonic",
                          side_effect=iter(range(100000)).__next__):
            result, presses, _ = run_watch([miss(80)], total_minutes=10)
        self.assertIn("did not reopen", result)
        self.assertEqual(presses, ["circle", "cross"])

    def test_status_is_appended_to_own_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / "status-live.log"
            status.write_text("earlier run\n", encoding="utf-8")
            with patch.object(run_mac_hen, "STATUS_LOG", status):
                run_mac_hen.say("ATTEMPT 1 pid=80 started")
            text = status.read_text()
            self.assertTrue(text.startswith("earlier run\n"))
            self.assertIn("ATTEMPT 1 pid=80 started", text)


if __name__ == "__main__":
    unittest.main()
