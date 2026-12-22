"""No-console regression checks for the Mac easy-server retry decision gate."""

import unittest

from retry_core import RetryState


IP = "192.168.1.50"


def beacon(tag, data="", ip=IP):
    return f"[15:59:11] beacon {ip} {tag} {data}".rstrip()


def dollar(pid=86, **changes):
    fields = {
        "leak": "none", "ready": "0", "hit": "-1", "rootOk": "0",
        "pid": str(pid), "verifyOk": "0", "rootFinal": "0",
        "entryOk": "0", "cleanup": "8234", "rangeEnd": "8233",
        "phase": "cleanup", "err": "0", "kpM": "-1", "jxMem": "0x0",
    }
    fields.update({key: str(value) for key, value in changes.items()})
    return beacon("P756$", "|".join(f"{k}={v}" for k, v in fields.items()))


def attempt_start(pid=86):
    return beacon("P756A", f"pid={pid}|gc=5|shm=8|err=0")


def complete(state, dollar_line=None, pid=86):
    assert state.feed("[LOG] GET /document/en/ps5/ 200") is None
    assert state.feed(attempt_start(pid)) is None
    assert state.feed(dollar_line or dollar(pid)) is None
    assert state.feed(beacon("POC_DONE", "round=143|rounds=144")) is None
    return state.feed(beacon("VERDICT", str(pid)))


class RetryStateTests(unittest.TestCase):
    def test_realistic_clean_miss_then_reset_and_second_attempt(self):
        state = RetryState(IP)
        self.assertEqual(complete(state), "clean_miss")
        self.assertEqual(state.pid, 86)
        self.assertEqual(state.mode, "clean_miss")
        self.assertIsNone(state.feed(beacon("LOG", "[+] pid = 86")))
        state.reset_for_next_attempt()
        self.assertEqual(complete(state, pid=87), "clean_miss")

    def test_retry_requires_a_fresh_webcontent_pid(self):
        state = RetryState(IP)
        self.assertEqual(complete(state), "clean_miss")
        state.reset_for_next_attempt()
        self.assertIsNone(state.feed("[LOG] GET /document/en/ps5/ 200"))
        self.assertEqual(state.feed(attempt_start(pid=86)), "stop")
        self.assertIn("did not advance", state.reason)

    def test_post_verdict_activity_blocks_button(self):
        state = RetryState(IP)
        self.assertEqual(complete(state), "clean_miss")
        self.assertIsNone(state.feed(beacon("PC_PRE", "pass=145|mode=pivot|round=143")))
        # Seen live on 2026-12-22 right after VERDICT 85; it must not halt.
        self.assertIsNone(state.feed(beacon(
            "PC_PRE", "mode=capture|label=round142|stage=0x00000010003dc000")))
        self.assertIsNone(state.feed("[15:59:14] beacon 192.168.1.50 PC_PRE pass=145|mode=pivot|round=143"))
        self.assertEqual(state.feed("[15:59:25] beacon 192.168.1.50 PC_PRE pass=145|mode=pivot|round=143"), "stop")
        self.assertIn("after verdict", state.reason)
        self.assertEqual(state.feed("[LOG] GET /document/en/ps5/ 200"), None)

    def test_late_tail_is_bounded_and_attempt_beacons_still_stop(self):
        state = RetryState(IP)
        self.assertEqual(complete(state), "clean_miss")
        for _ in range(20):
            self.assertIsNone(state.feed(beacon("SETTER_RETURN", "pass=145|round=143|returned=1")))
        self.assertEqual(state.feed(beacon("SETTER_RETURN", "pass=145|round=143|returned=1")), "stop")
        for tag in ("P756B", "SETUP", "STAGE_READY", "POC_DONE", "VERDICT"):
            state = RetryState(IP)
            self.assertEqual(complete(state), "clean_miss")
            self.assertEqual(state.feed(beacon(tag, "x=1")), "stop", tag)

    def test_new_page_get_after_miss_blocks_button(self):
        state = RetryState(IP)
        self.assertEqual(complete(state), "clean_miss")
        self.assertEqual(state.feed("[LOG] GET /document/en/ps5/ 200"), "stop")

    def test_partial_reclaim_never_retries(self):
        state = RetryState(IP)
        self.assertEqual(complete(state, dollar(ready=1, leak="c2:p249:z2046")), "stop")
        self.assertIn("partial", state.reason)

    def test_success_handoff_even_before_verdict(self):
        state = RetryState(IP)
        self.assertIsNone(state.feed(attempt_start()))
        self.assertEqual(state.feed(dollar(entryOk=1, verifyOk=1, rootFinal=1)), "handoff")
        self.assertEqual(state.mode, "handoff")
        with self.assertRaises(RuntimeError):
            state.reset_for_next_attempt()

    def test_entry_alone_locks_input(self):
        state = RetryState(IP)
        self.assertEqual(state.feed(dollar(entryOk=1)), "handoff")

    def test_foreign_ip_is_rejected(self):
        state = RetryState(IP)
        self.assertEqual(state.feed(beacon("P756A", "pid=86", "192.168.1.51")), "stop")
        self.assertIn("foreign", state.reason)

    def test_duplicate_field_is_rejected(self):
        state = RetryState(IP)
        self.assertIsNone(state.feed(attempt_start()))
        self.assertEqual(state.feed(dollar() + "|pid=86"), "stop")
        self.assertIn("repeated", state.reason)

    def test_pid_mismatch_and_non_numeric_verdict_stop(self):
        state = RetryState(IP)
        self.assertIsNone(state.feed(attempt_start()))
        self.assertEqual(state.feed(dollar(pid=85)), "stop")
        state = RetryState(IP)
        self.assertIsNone(state.feed(attempt_start()))
        self.assertIsNone(state.feed(dollar()))
        self.assertIsNone(state.feed(beacon("POC_DONE", "round=143|rounds=144")))
        self.assertEqual(state.feed(beacon("VERDICT", "STAGE_STOP")), "stop")

    def test_no_verbose_summary_cannot_authorize_retry(self):
        state = RetryState(IP)
        self.assertIsNone(state.feed("[LOG] GET /document/en/ps5/ 200"))
        self.assertEqual(state.feed("[15:59:11] exploit missed on 192.168.1.50 (pid=86, hit=-1)"), "stop")
        self.assertIn("verbose", state.reason)

    def test_jx_alternative_order_and_progressed_path_handoff(self):
        state = RetryState(IP)
        self.assertEqual(state.feed("[15:59:11] beacon P756JX 192.168.1.50 step=unknown|err=1"), "handoff")
        self.assertIn("progressed", state.reason)
        state = RetryState(IP)
        self.assertEqual(state.feed(beacon("P756JX", "step=entry|entryOk=1")), "handoff")

    def test_real_delayed_capture_tail_is_ignored_but_new_attempt_is_not(self):
        state = RetryState(IP)
        self.assertEqual(complete(state), "clean_miss")
        self.assertIsNone(state.feed(beacon("SETTER_RETURN", "mode=capture|label=round142|returned=1")))
        self.assertIsNone(state.feed("[15:59:12] beacon 192.168.1.50 SETTER_RETURN pass=144|round=142|returned=1"))
        self.assertEqual(state.feed(attempt_start(pid=87)), "stop")

    def test_poc_done_must_follow_dollar_and_match_rounds(self):
        state = RetryState(IP)
        self.assertIsNone(state.feed(attempt_start()))
        self.assertEqual(state.feed(beacon("POC_DONE", "round=143|rounds=144")), "stop")
        state = RetryState(IP)
        self.assertIsNone(state.feed(attempt_start()))
        self.assertIsNone(state.feed(dollar()))
        self.assertEqual(state.feed(beacon("POC_DONE", "round=90|rounds=91")), "stop")


if __name__ == "__main__":
    unittest.main()
