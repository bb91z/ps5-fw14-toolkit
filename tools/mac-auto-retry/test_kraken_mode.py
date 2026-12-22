"""Offline checks for --kraken (Kraken host.py, jailbreak only).

Nothing here touches the console, Chiaki, sudo or the network.  The log lines
are built from the beacon templates in PS5-Kraken-Jailbreak 71c5977
(payload.probe757.js p756EmitFinal, native/boot.js, host.py); no real Kraken
host log existed when these were written.
"""

import argparse
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import run_mac_hen
from retry_core import KrakenState
from test_mac_runner import FakeLines, FakeProcess
from test_reopen_loop import run_watch


DIR = Path("/tmp/kraken-run")
CLONE = (Path(__file__).resolve().parent.parent
         / "upstream-kraken" / "PS5-Kraken-Jailbreak-71c5977")
PAGE = "[LOG] GET /document/en/ps5/ 200\n"
POLL = "[LOG] GET /inkjet/status?t=1766400000000 200\n"
# Field order of the real P756$ record.
KEYS = ("leak|slide|ready|hit|rootOk|pid|dmap|alias|pageOk|aliasOk|verifyOk|rootFinal|"
        "cleanup|rangeEnd|testOk|copyOk|gpuDirect|liveCred|jitBits|jxOk|elfOk|elfSrc|"
        "elfErr|elfLoads|elfRela|elfSym|elfUnres|chunksOk|imageOk|rxWr|bssEndOk|stubOk|"
        "dlOk|dlOut|entryOut|entryOk|kpM|kpV|kpP|kpipe|kdata|jxOff|res|resOk|resCnt|"
        "jxRet|jxRetOk|jxPidOk|jxNotifyOk|jxSumOk|jxRelocOk|jxMallocOk|jxStrlenOk|"
        "jxMem|phase|err").split("|")
B_OK = ("[LOG] beacon P756B mmP=0x5000000|mmD=0x10000|mmC=0x0|mmS=0x1a00000|"
        "zero=12582912,16384,16384|ml=0|wAll=9437184|wc=16128|rc=16128|sub=0|slp=0|"
        "pat=1179648|ctl=1|firstDup=17|err=0\n")
B_WEDGE = B_OK.replace("|sub=0|", "|sub=-1|").replace("|pat=1179648|ctl=1|", "|pat=0|ctl=0|") \
              .replace("|err=0\n", "|err=35\n")


def dollar(pid, **over):
    values = {key: "0" for key in KEYS}
    values.update(leak="none", hit="-1", pid=str(pid), cleanup="1618", rangeEnd="1617",
                  slide="0x4c90000", kpP="-1,-1", phase="cleanup")
    values.update({key: str(value) for key, value in over.items()})
    return "[LOG] beacon P756$ " + "|".join(f"{key}={values[key]}" for key in KEYS) + "\n"


def attempt(pid, final, b=B_OK, done="round=31|rounds=32"):
    return [
        PAGE,
        "[LOG] GET /document/en/ps5/src/main.js?v=1766400000001 200\n",
        POLL,
        "[LOG] beacon CONSOLE_PRE smartClose=0|close=|reg=|prof=cccs..........\n",
        f"[LOG] beacon P756A pid={pid}|gc=7|shm=8|xfer=9|shm2=10|drain=-1/-1|sv=11,12|"
        "zero=13|rtmFd=14|err=0\n",
        b,
        "[LOG] beacon POC_RESULT round=2|idx=3|tag=submitR2|rax=54|ret=0x0000000000000000\n",
        final,
        f"[LOG] beacon POC_DONE {done}\n",
        f"[LOG] beacon VERDICT {pid}\n",
        "[LOG] beacon LOG [info] pid = %d\n" % pid,
    ]


def miss(pid, **over):
    return attempt(pid, dollar(pid, **over))


def leak_miss(pid):
    return miss(pid, leak="c2:p255:0xffffa14b19c33000:z12", ready=1)


def hit(pid):
    return attempt(pid, dollar(pid, leak="c1:p40:0xffffa14b19c33000:z3", ready=1, hit=6144,
                               rootOk=1, verifyOk=1, rootFinal=1, jxOk=1, entryOk=1),
                   done="round=74|rounds=75")


def feed(lines, **kwargs):
    state = KrakenState(**kwargs)
    events = [state.feed(line) for line in lines]
    return state, [event for event in events if event]


class KrakenStateTests(unittest.TestCase):
    def test_early_exit_miss_is_a_clean_miss(self):
        state, events = feed(miss(95))
        self.assertEqual(events, ["clean_miss"])
        self.assertEqual((state.pid, state.miss_kind), (95, "clean"))

    def test_status_polls_after_the_verdict_do_not_stop_but_a_new_page_does(self):
        state, _ = feed(miss(95))
        self.assertIsNone(state.feed(POLL))
        self.assertIsNone(state.feed("[LOG] beacon PC_PRE mode=capture|label=round31|stage=0x1\n"))
        self.assertEqual(state.feed(PAGE), "stop")
        self.assertIn("new Guide request", state.reason)

    def test_new_attempt_beacon_after_the_verdict_stops(self):
        state, _ = feed(miss(95))
        self.assertEqual(state.feed("[LOG] beacon P756A pid=96|gc=7\n"), "stop")

    def test_leak_miss_halts_by_default_and_retries_with_the_flag(self):
        state, events = feed(leak_miss(95))
        self.assertEqual(events, ["stop"])
        self.assertIn("partial or uncertain miss: leak=c2:p255", state.reason)
        self.assertIn("ready=1", state.reason)
        state, events = feed(leak_miss(95), allow_leak_miss=True)
        self.assertEqual(events, ["clean_miss"])
        self.assertTrue(state.miss_kind.startswith("leak c2:p255"))

    def test_flag_never_covers_progress_or_unfinished_cleanup(self):
        for over in ({"hit": 6144, "ready": 1}, {"rootOk": 1}, {"verifyOk": 1},
                     {"entryOk": 1}, {"phase": "restore"}, {"cleanup": 1600},
                     {"rangeEnd": -1}, {"leak": "n/a"}):
            state, events = feed(miss(95, **over), allow_leak_miss=True)
            self.assertEqual(events, ["stop"], over)

    def test_gpu_submit_wedge_stops_at_once_with_the_power_cycle_reason(self):
        state = KrakenState(allow_leak_miss=True)
        events = [state.feed(line) for line in attempt(95, dollar(95), b=B_WEDGE)[:6]]
        self.assertEqual(events[-1], "stop")
        self.assertIn("POWER-CYCLE NEEDED", state.reason)
        self.assertIn("sub=-1, errno=35", state.reason)

    def test_probe_that_stopped_itself_stops(self):
        state, events = feed(attempt(95, dollar(95), b="[LOG] beacon P756B stopped\n"))
        self.assertEqual(events, ["stop"])
        self.assertIn("stopped itself at P756B", state.reason)

    def test_full_success_is_reported_at_the_result_record(self):
        state = KrakenState()
        lines = hit(97)
        events = [state.feed(line) for line in lines[:8]]
        self.assertEqual(events[-1], "handoff")
        self.assertEqual([state.feed(line) for line in lines[8:]], [None, None, None])

    def test_root_without_loader_is_not_success_and_not_a_miss(self):
        partial = attempt(97, dollar(97, ready=1, hit=6144, rootOk=1, verifyOk=1, rootFinal=1))
        state, events = feed(partial, allow_leak_miss=True)
        self.assertEqual(events, ["stop"])
        self.assertIn("exploit progressed but did not finish", state.reason)

    def test_verdict_without_a_finished_probe_stops(self):
        state, events = feed([PAGE, "[LOG] beacon VERDICT STAGE_FAIL\n"])
        self.assertEqual(events, ["stop"])
        lines = miss(95)
        state, events = feed(lines[:7] + lines[9:])
        self.assertEqual(events, ["stop"])

    def test_pid_must_advance_after_a_reopen(self):
        state, _ = feed(miss(95))
        state.reset_for_next_attempt()
        self.assertEqual(state.feed("[LOG] beacon P756A pid=95|gc=7\n"), "stop")


class KrakenLoopTests(unittest.TestCase):
    def test_loop_reopens_after_misses_then_reports_jailbreak_ok_once(self):
        result, presses, messages = run_watch([miss(95), miss(96), hit(97)], kraken=DIR)
        self.assertEqual(result, 0)
        self.assertEqual(presses, ["circle", "cross"] * 2)
        ok = [m for m in messages if "JAILBREAK OK" in m]
        self.assertEqual(len(ok), 1)
        self.assertIn("pid=97 after 2 miss(es)", ok[0])
        self.assertEqual(messages[-1], ok[0])
        self.assertEqual(sum("result=MISS (clean, hit=-1); miss" in m for m in messages), 2)
        self.assertFalse(any("HEN READY" in m for m in messages))

    def test_first_try_success_sends_no_key(self):
        result, presses, messages = run_watch([hit(97)], kraken=DIR)
        self.assertEqual((result, presses), (0, []))
        self.assertTrue(any("JAILBREAK OK" in m for m in messages))

    def test_success_is_reported_even_if_the_verdict_beacon_is_lost(self):
        with patch.object(run_mac_hen, "KRAKEN_VERDICT_WAIT", 0.05):
            result, presses, messages = run_watch([hit(97)[:8]], kraken=DIR)
        self.assertEqual((result, presses), (0, []))
        self.assertIn("VERDICT beacon not seen", messages[-1])

    def test_wedge_halts_the_loop_without_keys(self):
        result, presses, _ = run_watch(
            [miss(95), attempt(96, dollar(96), b=B_WEDGE)], kraken=DIR, leak=True)
        self.assertEqual(presses, ["circle", "cross"])
        self.assertIn("POWER-CYCLE NEEDED", result)

    def test_leak_miss_halts_unless_the_flag_is_given(self):
        result, presses, _ = run_watch([leak_miss(95), hit(96)], kraken=DIR)
        self.assertEqual(presses, [])
        self.assertIn("partial or uncertain miss", result)
        result, presses, messages = run_watch([leak_miss(95), hit(96)], kraken=DIR, leak=True)
        self.assertEqual((result, presses), (0, ["circle", "cross"]))
        self.assertTrue(any("result=MISS (leak c2:p255" in m for m in messages))

    def test_monitor_mode_reports_the_owners_own_success_once(self):
        lines = FakeLines(hit(98) + [dollar(98, ready=1, verifyOk=1, rootFinal=1, jxOk=1)])
        messages = []

        class Ends(FakeProcess):
            def poll(self):
                return None if not lines.items.empty() else 0

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "press") as press, \
             patch.object(run_mac_hen, "say", side_effect=messages.append):
            run_mac_hen.monitor_only(lines, Ends(), "192.168.1.50", Path(tmp) / "STOP", True)
            press.assert_not_called()
        self.assertEqual(sum("JAILBREAK OK" in m for m in messages), 1)

    def monitor(self, items):
        lines = FakeLines(items)
        messages = []

        class Ends(FakeProcess):
            def poll(self):
                return None if not lines.items.empty() else 0

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(run_mac_hen, "press") as press, \
             patch.object(run_mac_hen, "say", side_effect=messages.append):
            run_mac_hen.monitor_only(lines, Ends(), "192.168.1.50", Path(tmp) / "STOP", True)
            press.assert_not_called()
        return messages

    def test_monitor_mode_reports_the_stuck_gpu_of_a_manual_attempt(self):
        messages = self.monitor(miss(97) + attempt(98, dollar(98), b=B_WEDGE))
        wedge = [m for m in messages if "POWER-CYCLE NEEDED" in m]
        self.assertEqual(len(wedge), 1)
        self.assertTrue(wedge[0].startswith("AUTOMATION HALTED: POWER-CYCLE NEEDED: "))
        self.assertIn("sub=-1, errno=35", wedge[0])

    def test_monitor_mode_is_quiet_about_a_normal_gpu_submit(self):
        messages = self.monitor(miss(97) + ["[LOG] beacon P756B stopped\n",
                                            "[LOG] beacon P756B mmP=0x1|err=0\n"])
        self.assertFalse(any("POWER-CYCLE" in m for m in messages))

    def test_a_p756b_without_the_sub_field_stops_but_is_not_called_a_wedge(self):
        state = KrakenState()
        events = [state.feed(line) for line in
                  attempt(95, dollar(95), b="[LOG] beacon P756B mmP=0x1|err=0\n")[:6]]
        self.assertEqual(events[-1], "stop")
        self.assertEqual(state.reason, "invalid P756B record: no sub field")


class KrakenServerTests(unittest.TestCase):
    def ports(self, results):
        """report_port_occupancy with canned lsof answers (UDP 53, then TCP 443)."""
        calls, messages = [], []

        def fake_run(command, **_):
            calls.append(command)
            code, out, err = results[(len(calls) - 1) % 2]
            return subprocess.CompletedProcess(command, code, out, err)

        with patch.object(run_mac_hen.subprocess, "run", side_effect=fake_run), \
             patch.object(run_mac_hen, "PORT_SETTLE", 0), \
             patch.object(run_mac_hen, "say", side_effect=messages.append):
            run_mac_hen.report_port_occupancy()
        return calls, messages

    def test_ports_are_checked_as_root_because_the_server_ran_as_root(self):
        calls, messages = self.ports([(1, "", ""), (1, "", "")])
        self.assertEqual(calls, [
            ["sudo", "-n", "/usr/sbin/lsof", "-t", "-nP", "-iUDP:53"],
            ["sudo", "-n", "/usr/sbin/lsof", "-t", "-nP", "-iTCP:443", "-sTCP:LISTEN"]])
        self.assertEqual(messages, [])

    def test_a_leftover_root_listener_is_reported_with_its_pid(self):
        _, messages = self.ports([(0, "86235\n", ""), (1, "", "")])
        self.assertEqual(messages, ["UDP 53 remains occupied after shutdown (PID 86235); "
                                    "inspect before another run"])

    def test_an_expired_sudo_is_said_instead_of_reporting_free_ports(self):
        _, messages = self.ports([(1, "", "sudo: a password is required\n")] * 2)
        self.assertEqual(len(messages), 2)
        self.assertTrue(all(m.startswith("Could not check ") for m in messages))

    def test_orphan_dns_of_an_earlier_easy_server_run_is_cleared_too(self):
        old = run_mac_hen.DEFAULT_REPO / "scripts/fakedns.py"
        owner = f"1 root /usr/bin/python3 -u {old} -c /tmp/galberik_dns.conf -p 53\n"
        done = subprocess.CompletedProcess([], 0, owner, "")
        with patch.object(run_mac_hen, "dns_listener_pids", side_effect=[[86235], []]), \
             patch.object(run_mac_hen, "say"), \
             patch.object(run_mac_hen.subprocess, "run", return_value=done) as command:
            run_mac_hen.clear_own_orphan_dns(DIR, (run_mac_hen.DEFAULT_REPO,))
        self.assertEqual([call.args[0][2] for call in command.call_args_list],
                         ["/bin/ps", "/bin/kill"])
        with patch.object(run_mac_hen, "dns_listener_pids", return_value=[86235]), \
             patch.object(run_mac_hen.subprocess, "run", return_value=done):
            with self.assertRaisesRegex(RuntimeError, "unrelated process"):
                run_mac_hen.clear_own_orphan_dns(DIR)

    def test_server_is_started_jailbreak_only(self):
        args = argparse.Namespace(kraken=DIR, host_ip="192.168.1.10", ps5="192.168.1.50")
        command = run_mac_hen.server_command(args, DIR)
        self.assertEqual(command[-7:], [str(DIR / "host.py"), "--ip", "192.168.1.10",
                                        "--ps5", "192.168.1.50", "--auto-jailbreak", "--no-auto-hen"])
        self.assertNotIn("--auto-hen-on-success", command)
        self.assertNotIn("--auto-hen", command)

    def test_the_tool_itself_has_no_network_code(self):
        here = Path(__file__).resolve().parent
        for name in ("run_mac_hen.py", "retry_core.py", "ps5_bridge.py"):
            source = (here / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(
                r"^\s*(?:import|from)\s+(?:socket|ssl|http|urllib|requests|ftplib|telnetlib)\b",
                source, re.MULTILINE), name)
            self.assertNotIn("create_connection", source, name)

    def test_pin_matches_the_downloaded_clone(self):
        if not (CLONE / "host.py").is_file():
            self.skipTest("Kraken clone not present")
        self.assertEqual(run_mac_hen.kraken_tree_digest(CLONE), run_mac_hen.KRAKEN_TREE_SHA256)
        with self.assertRaisesRegex(RuntimeError, "working copy"):
            run_mac_hen.verify_kraken_tree(CLONE)

    def test_changed_or_added_page_files_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("host.py", "scripts/fakedns.py", "certs/localhost.pem",
                         "document/en/ps5/index.html", "document/en/ps5/src/main.js"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(name)
            with patch.object(run_mac_hen, "KRAKEN_TREE_SHA256", run_mac_hen.kraken_tree_digest(root)):
                run_mac_hen.verify_kraken_tree(root)
                (root / "document/.DS_Store").write_text("finder")
                (root / "dump").mkdir()
                (root / "dump/a.bin").write_text("host output")
                run_mac_hen.verify_kraken_tree(root)
                (root / "document/en/ps5/src/extra.js").write_text("x")
                with self.assertRaisesRegex(RuntimeError, "differ from the pinned"):
                    run_mac_hen.verify_kraken_tree(root)
                (root / "document/en/ps5/src/extra.js").unlink()
                (root / "host.py").write_text("changed")
                with self.assertRaisesRegex(RuntimeError, "differ from the pinned"):
                    run_mac_hen.verify_kraken_tree(root)


if __name__ == "__main__":
    unittest.main()
