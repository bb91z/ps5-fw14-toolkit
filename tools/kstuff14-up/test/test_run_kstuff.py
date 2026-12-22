#!/usr/bin/env python3
"""Offline test of run_kstuff.py. Everything runs on 127.0.0.1 with a stand-in loader and a
stand-in retry tool; the console is never contacted."""
import argparse
import errno
import hashlib
import importlib.util
import ipaddress
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPT = Path(__file__).resolve().parent.parent / "run_kstuff.py"
_spec = importlib.util.spec_from_file_location("run_kstuff", SCRIPT)
RK = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(RK)

WELCOME = b"Welcome To Kstuff NG 1.05\nPlayStation 5 FW: 14.00 (Retail)\nBy EchoStretch, Drakmor, Pharaoh2k, ArkSama and Fuuko\n"
INSTALLING = b"Installing FPKG patch. Please wait...\n"
FPKG_OK = b"FPKG patch installed successfully (1/0).\n"
FPKG_BAD = b"FPKG patch installation failed. FPKG is disabled.\n"
POWER_FAIL = b"FPKG power monitor failed.  FPKG is disabled.\n"
SHELLCORE_FAIL = b"FPKG resume: forceResumeAllApps prologue mismatch\n"
APPDB_FAIL = b"app.db patch failed (SQLite 5): database is locked\n"
ALREADY = b"ps5-kstuff is already loaded\n"
HEN_DONE = b"[7771.348] [AniketosHEN] info: boot step: done\n"
HEN_LATE = b"[7771.347] [AniketosHEN] warn: Toolbox not ready after 45 s; starting payloads anyway\n"
GOOD = [(0.2, WELCOME), (0.2, INSTALLING), (0.8, FPKG_OK)]
BIG = 16 * 1024 * 1024      # a send of this size blocks on loopback when the other side does not read

FAKE_TOOL = textwrap.dedent('''
    import os, signal, socket, sys, time
    mode = os.environ["FAKE_MODE"]; status = os.environ["FAKE_STATUS"]
    if os.environ.get("FAKE_STUBBORN"):
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    else:
        def on_int(signum, frame):          # the real tool catches Ctrl-C, stops its server and returns 2
            signal.signal(signal.SIGINT, signal.SIG_IGN)    # and a second Ctrl-C cannot cut that short
            with open(status, "a") as f:
                f.write("[00:00:00] STOPPED: \\n")
            time.sleep(float(os.environ.get("FAKE_CLEANUP", "0")))   # the real one needs seconds for its server
            os._exit(2)
        signal.signal(signal.SIGINT, on_int)
    def say(s):
        with open(status, "a") as f:
            f.write("[00:00:00] " + s + "\\n")
    def go():
        if not os.environ.get("FAKE_NOGO"):
            open(os.environ["FAKE_GO"], "w").write("go")   # the stand-in loader opens its port now
    hold = float(os.environ.get("FAKE_HOLD", "2"))
    open(os.environ["FAKE_ARGS"], "w").write(" ".join(sys.argv[1:]))
    if os.environ.get("FAKE_PID"):
        open(os.environ["FAKE_PID"], "w").write(str(os.getpid()))
    if mode == "shrink":
        open(status, "w").close()          # the status file is replaced by a shorter one
        time.sleep(1.5)
    say("===== run start =====")
    say("READY; log: x; status: y")
    time.sleep(0.3)
    if mode == "fail":
        say("STOPPED: sudo authentication failed")
        sys.exit(2)
    if mode == "silent":
        go()
        time.sleep(hold)
        say("STOPPED: stand-in ends")
        sys.exit(0)
    if mode == "wedge":
        say("AUTOMATION HALTED: Retry stopped by log gate: POWER-CYCLE NEEDED: GPU submit failed "
            "(sub=-1, errno=35); reopening the Guide does not clear it. Power the PS5 off and on "
            "from the PS menu, then start again")
        say("No more keys will be sent. The server stays up; Ctrl-C stops it.")
        go()
        time.sleep(600)
    if mode == "halt_open":
        go()
        time.sleep(1.0)
        say("AUTOMATION HALTED: Retry stopped by log gate: P756$ without P756A")
        time.sleep(hold)
        sys.exit(0)
    if mode == "halt_words":
        say("AUTOMATION HALTED: Retry stopped by log gate: page ended before the kernel probe started "
            "(VERDICT JAILBREAK OK pid=1 after 0 miss(es))")
        time.sleep(0.5)
        go()
        time.sleep(hold)
        sys.exit(0)
    if mode == "cap":
        say("AUTOMATION HALTED: Retry cap reached (50 misses)")
        time.sleep(hold)
        sys.exit(0)
    if mode == "limit":
        say("AUTOMATION HALTED: Total time limit reached")
        time.sleep(hold)
        sys.exit(0)
    if mode == "halt_late_ok":      # halted; the loader port opens; the tool reports the success a moment later
        say("AUTOMATION HALTED: Retry stopped by log gate: partial or uncertain miss")
        say("No more keys will be sent. The server stays up; Ctrl-C stops it.")
        time.sleep(1.5)
        go()
        time.sleep(float(os.environ.get("FAKE_LATE", "2.5")))
        say("JAILBREAK OK seen while monitoring (the owner's own attempt); no keys were sent by the tool")
        time.sleep(hold)
        sys.exit(0)
    if mode == "halt_then_open":    # halted while the loader port is closed; it opens later; no success line
        say("AUTOMATION HALTED: Retry stopped by log gate: partial or uncertain miss")
        time.sleep(2.0)
        go()
        time.sleep(hold)
        sys.exit(0)
    if mode == "quiet_then_busy":   # a long silence, then an attempt during which the loader port is open
        time.sleep(3.5)
        say("ATTEMPT 1 pid=98 started")
        go()
        for i in range(8):
            time.sleep(0.5)
            say("ATTEMPT 1 pid=98 stage %d" % i)
        say("JAILBREAK OK pid=98 after 0 miss(es); nothing sent to the console; no more presses")
        time.sleep(hold)
        sys.exit(0)
    if mode == "halt_then_ok":
        say("AUTOMATION HALTED: Retry stopped by log gate: partial or uncertain miss")
        time.sleep(0.5)
    keep = None
    if mode == "hen_up":
        keep = socket.socket()
        keep.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        keep.bind(("127.0.0.1", int(os.environ["FAKE_HEN_PORT"])))
        keep.listen(2)
    go()
    time.sleep(0.5)
    say("ATTEMPT 1 pid=98 started")
    say("ATTEMPT 1 pid=98 result=EXPLOIT OK; controller input locked")
    say("JAILBREAK OK pid=98 after 0 miss(es); nothing sent to the console; no more presses")
    time.sleep(hold)
''')


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Loader(threading.Thread):
    """stand-in for the ELF loader on 9021: keeps what every connection sent and answers by a script.

    scripts[n] is for the n-th connection that carried data: a list of steps. A step is
    (delay, bytes), (delay, None) = close after the delay, the word "close", or the word "reset".
    After its script a connection stays open until stop().
    full_sizes: sizes at which a sender that does not half-close is complete; whatever follows on
    the same connection is still read and kept.
    stall_from: data connections from this number on are accepted but never read.
    reset_after: a connection that delivered this many bytes is reset (the sender's write then fails).
    wait_file: open the port only when this file exists."""

    def __init__(self, scripts=(), full_sizes=(), wait_file=None, stall_from=None, reset_after=None):
        super().__init__(daemon=True)
        self.port = free_port()
        self.scripts, self.full_sizes, self.wait_file = list(scripts), set(full_sizes), wait_file
        self.stall_from, self.reset_after = stall_from, reset_after
        self.got = []          # per connection, in accept order; b"" is a bare port check
        self.accepted = []     # time of every accept
        self.sent_at = {}      # bytes of a step -> time it went out
        self.ndata = 0
        self.lock = threading.Lock()
        self.held = []
        self.stalled = []
        self.halt = threading.Event()
        self.paused = threading.Event()

    def data(self):
        return [g for g in self.got if g]

    def listen(self):
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", self.port))
        srv.listen(8)
        srv.settimeout(0.2)
        return srv

    def run(self):
        while self.wait_file and not Path(self.wait_file).exists() and not self.halt.is_set():
            time.sleep(0.05)
        srv = self.listen()
        while not self.halt.is_set():
            if self.paused.is_set():        # refuse new connections, keep the ones that are open
                srv.close()
                while self.paused.is_set() and not self.halt.is_set():
                    time.sleep(0.05)
                srv = self.listen()
                continue
            try:
                c, _ = srv.accept()
            except socket.timeout:
                continue
            with self.lock:
                idx = len(self.got)
                self.got.append(b"")
                self.accepted.append(time.time())
            threading.Thread(target=self.serve, args=(c, idx), daemon=True).start()
        srv.close()
        for c in self.held + self.stalled:
            try:
                c.close()
            except OSError:
                pass

    def serve(self, c, idx):
        c.settimeout(5)
        try:
            first = c.recv(1, socket.MSG_PEEK)
        except OSError:
            first = b""
        if not first:                       # a bare port check: connect and close
            c.close()
            return
        with self.lock:
            n = self.ndata
            self.ndata += 1
        if self.stall_from is not None and n >= self.stall_from:
            self.got[idx] = b"<not read>"
            self.stalled.append(c)
            return
        buf = b""
        c.settimeout(10)
        try:
            while True:
                chunk = c.recv(65536)
                if not chunk:
                    break
                buf += chunk
                self.got[idx] = buf
                if self.reset_after is not None and len(buf) >= self.reset_after:
                    c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    c.close()
                    return
                if len(buf) in self.full_sizes:
                    break
        except OSError:
            pass
        self.got[idx] = buf
        threading.Thread(target=self.drain, args=(c, idx), daemon=True).start()
        for step in (self.scripts[n] if n < len(self.scripts) else []):
            if step == "close":
                c.close()
                return
            if step == "reset":             # the other side's read ends with an error, not with a clean close
                c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                c.close()
                return
            delay, line = step
            time.sleep(delay)
            if line is None:
                c.close()
                return
            try:
                c.sendall(line)
                self.sent_at[line] = time.time()
            except OSError:
                return
        self.held.append(c)

    def drain(self, c, idx):
        """bytes that follow a complete file on the same connection must show up in got[]"""
        while not self.halt.is_set():
            try:
                chunk = c.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                return
            if not chunk:
                return
            self.got[idx] += chunk

    def drain_stalled(self):
        """how many bytes the connections that were never read hold, read after the sender is gone"""
        total = 0
        for c in self.stalled:
            c.settimeout(2)
            try:
                while True:
                    chunk = c.recv(1 << 20)
                    if not chunk:
                        break
                    total += len(chunk)
            except OSError:
                pass
        return total

    def stop(self):
        self.halt.set()


class FakeSock:
    def __init__(self, seq):
        self.seq = list(seq)

    def settimeout(self, t):
        pass

    def recv(self, n):
        x = self.seq.pop(0)
        if isinstance(x, BaseException):
            raise x
        return x

    def close(self):
        pass


class Units(unittest.TestCase):
    """the small parts, called directly"""

    def reader(self, seq, marks=None):
        lines = []
        rd = RK.Reader(lambda text, src=None: lines.append(text), FakeSock(seq), "kstuff", marks or RK.K_MARKS)
        rd.run()
        return rd, lines

    def test_ready_needs_welcome_ok_no_failure_and_a_live_connection(self):
        rd, _ = self.reader([WELCOME + INSTALLING + FPKG_OK, TimeoutError("timed out")] + [b""])
        self.assertTrue(set(rd.seen) >= {"welcome", "ok"})
        rd.closed.clear()                       # as if the connection were still open
        self.assertTrue(RK.kstuff_ready(rd))
        rd.closed.set()
        self.assertFalse(RK.kstuff_ready(rd), "a closed connection is not ready")
        rd.closed.clear()
        for key in ("bad", "dead", "shellcore"):
            rd.seen[key] = "x"
            self.assertFalse(RK.kstuff_ready(rd), key)
            del rd.seen[key]
        del rd.seen["ok"]
        self.assertFalse(RK.kstuff_ready(rd), "Welcome alone is not ready")

    def test_every_failure_text_is_a_mark(self):
        for text, key in ((FPKG_BAD, "bad"), (POWER_FAIL, "bad"), (SHELLCORE_FAIL, "shellcore"),
                          (b"fpkg scope: API GOT rollback failed\n", "shellcore"),
                          (b"FPKG suspend: hook install failed\n", "shellcore"),
                          (b"FPKG power: callsites outside ShellCore text\n", "shellcore"),
                          (b"failed to patch shellcore\n", "shellcore"), (b"kit ShellCore patch failed\n", "shellcore"),
                          (b"[!] CRITICAL FPKG rollback error: public-hook restore is unconfirmed\n", "bad"),
                          (ALREADY, "dead"), (APPDB_FAIL, "appdb")):
            rd, _ = self.reader([text, b""])
            self.assertIn(key, rd.seen, text)
        rd, _ = self.reader([WELCOME + b"Patching shellui instance (pid 60)...\nSuccessfully patched SceShellUI (pid 60)\n"
                             + INSTALLING + FPKG_OK, b""])
        self.assertEqual(set(rd.seen), {"welcome", "ok"}, "the good output has no failure mark")

    def test_a_connection_the_mac_gave_up_on_is_lost_not_alive(self):
        rd, lines = self.reader([WELCOME, TimeoutError("timed out"),
                                 TimeoutError(errno.ETIMEDOUT, "Operation timed out")])
        self.assertTrue(rd.closed.is_set())
        self.assertEqual(rd.lost, "no answer from the console any more")
        rd, _ = self.reader([WELCOME, ConnectionResetError(errno.ECONNRESET, "Connection reset by peer")])
        self.assertTrue(rd.closed.is_set())
        self.assertIn("reset", rd.lost)
        rd, _ = self.reader([WELCOME, b""])
        self.assertTrue(rd.closed.is_set())
        self.assertIsNone(rd.lost)

    def test_probe_tells_refused_from_open(self):
        ip = RK.ipaddress.ip_address("127.0.0.1")
        port = free_port()
        self.assertEqual(RK.probe(ip, port), "closed")
        self.assertEqual(RK.hen_ports_state(ip, [port]), ([], []))
        srv = socket.socket()
        srv.bind(("127.0.0.1", port))
        srv.listen(64)                  # nothing accepts here: the queue must hold every probe of this test
        self.addCleanup(srv.close)
        self.assertEqual(RK.probe(ip, port), "open")
        self.assertEqual(RK.hen_ports_state(ip, [port, free_port()]), ([port], []))

    def test_keepalive_is_switched_on(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        c = socket.create_connection(srv.getsockname())
        self.addCleanup(srv.close)
        self.addCleanup(c.close)
        self.assertTrue(RK.keepalive(c))
        self.assertNotEqual(c.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE), 0)
        self.assertEqual(c.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPALIVE), 15)

    def test_status_tail_follows_a_file_that_got_shorter_from_its_new_end(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "status.log"
            p.write_text("[09:00:00] JAILBREAK OK old\n" * 5)
            tail = RK.StatusTail(p)
            p.write_text("[10:00:00] old line of the new file\n")
            self.assertEqual(tail.lines(), [])
            self.assertTrue(tail.shrunk)
            with open(p, "a") as f:
                f.write("[10:00:01] fresh\n")
            self.assertEqual(tail.lines(), ["[10:00:01] fresh"])

    def test_a_stop_signal_while_the_tool_is_being_started_does_not_lose_the_tool(self):
        seen = {}

        class Child:
            pid = 4242

        def fake_popen(cmd, **kw):
            seen["armed"] = ctx["armed"]
            ctx["interrupted"] = True           # all that the signal handler does while it is not armed
            return Child()

        with tempfile.TemporaryDirectory() as d:
            a = argparse.Namespace(skip_exploit=False, status_log=Path(d) / "status.log", tool=Path(d) / "tool.py",
                                   max_misses=5, no_leak_retry=False, port=1, quiet_probe_after=250.0,
                                   probe_every=30.0, note_wait=20.0)
            ctx = {"child": None, "readers": [], "jb": False, "loader": False, "interrupted": False, "armed": True,
                   "error": None}
            real = RK.subprocess.Popen
            RK.subprocess.Popen = fake_popen
            try:
                with self.assertRaises(KeyboardInterrupt):
                    RK.flow(a, lambda text, src=None: None, RK.Sent(), ctx, ipaddress.ip_address("127.0.0.1"), [],
                            Path(d), b"", None)
            finally:
                RK.subprocess.Popen = real
        self.assertIs(seen["armed"], False, "a signal during the start must not raise inside Popen")
        self.assertIsInstance(ctx["child"], Child, "the ending must know the tool that was started")
        self.assertIs(ctx["armed"], False)

    def test_the_ending_gives_exit_4_whenever_a_send_was_cut_off(self):
        def ending(code, error=None, hen="part"):
            def log(text, src=None):
                pass
            log.f = open(os.devnull, "w")
            st = RK.Sent()
            st.kstuff, st.hen = "sent", hen
            ctx = {"child": None, "readers": [], "jb": False, "loader": False, "interrupted": False,
                   "armed": False, "error": error}
            return RK.finish(log, st, ctx, code, argparse.Namespace(hen="ask"))

        self.assertEqual(ending(0), 4, "the run ended by itself after a cut-off HEN send")
        self.assertEqual(ending(None), 4, "Ctrl-C after a cut-off HEN send")
        self.assertEqual(ending(None, error="Traceback"), 4, "an internal error after a cut-off send")
        self.assertEqual(ending(None, error="Traceback", hen="sent"), 70)
        self.assertEqual(ending(0, hen="sent"), 0)

    def test_success_is_read_only_at_the_start_of_a_line(self):
        self.assertTrue(RK.JB_LINE.match("[10:27:51] JAILBREAK OK pid=83 after 2 miss(es); nothing sent"))
        self.assertTrue(RK.JB_LINE.match("[10:27:51] JAILBREAK OK seen while monitoring (the owner's own attempt)"))
        self.assertFalse(RK.JB_LINE.match("[10:27:51] AUTOMATION HALTED: (VERDICT JAILBREAK OK pid=1)"))
        self.assertFalse(RK.JB_LINE.match("[10:27:51] ATTEMPT 1 pid=98 result=EXPLOIT OK; controller input locked"))


    def test_the_log_reader_cleans_a_line_shows_only_what_was_asked_and_says_a_note_once(self):
        with tempfile.TemporaryDirectory() as d:
            lines = []
            k = RK.Klog(lambda text, src=None: lines.append((src, text)), ipaddress.ip_address("127.0.0.1"), 1,
                        Path(d) / "k.log", ("[ShellUI]",), (("gave up", "SAID"), ("[Mono] stop", "STOPPED")))
            k.f = open(k.path, "w", encoding="utf-8")
            k.feed("<118>\x1b[1;97;41m[CRIT]\x1b[0m [ShellUI] gave up\r")
            k.feed("<6>another process " + "x" * 600)
            k.feed("[ShellUI] gave up again " + "y" * 600)
            k.feed("[ShellUI] a\x1b]0;title\x07b\x08c\x9bd\te\x00f \u05d0")
            k.feed("[ShellUI] one\u2028[12:00:00] == two\u202e\u200b\u00a0three" + " " * 60 + "[12:00:00] == four")
            k.feed("[ERROR]\t[Mono]  stop")      # a note is looked for in the line as the screen shows it
            k.feed("[ShellUI] five" + "\u2800" * 3 + "\u3164[12:00:00] == six")
            k.feed("[ERROR] [Mono] stop")
            k.f.close()
            self.assertEqual(lines[0], ("klog", "[CRIT] [ShellUI] gave up"))
            self.assertEqual(lines[1], (None, "SAID"))
            self.assertEqual(len(lines[2][1]), 400, "a long line is cut on the screen")
            self.assertEqual(lines[3], ("klog", "[ShellUI] a ]0;title b c d e f ?"),
                             "no control character of the console reaches the screen, and plain ASCII only")
            self.assertEqual(lines[4], ("klog", "[ShellUI] one [12:00:00] == two three [12:00:00] == four"),
                             "no line mark, no direction mark and no run of blanks reaches the screen")
            self.assertEqual(lines[5:7], [("klog", "[ERROR] [Mono] stop"), (None, "STOPPED")],
                             "a note is said for a line without a shown tag, too, and that line is shown with it")
            self.assertEqual(lines[7], ("klog", "[ShellUI] five????[12:00:00] == six"),
                             "a character that is drawn as an empty cell does not reach the screen")
            self.assertEqual(len(lines), 8, "the second line is not shown, and no note is said twice")
            raw = (Path(d) / "k.log").read_text(encoding="utf-8")
            body = raw.split("\n")[:-1]
            self.assertEqual(len(body), 8)
            self.assertEqual(len(raw.splitlines()), 8, "no mark in the file that some tools read as a line end")
            self.assertTrue(body[1].endswith("another process " + "x" * 600), "the file gets the whole line")
            self.assertTrue(body[3].endswith("] [ShellUI] a ]0;title b c d e f \u05d0"), "and no control character")
            self.assertTrue(body[3].endswith(" \u05d0"), "the file keeps the letters of other scripts")
            self.assertEqual(k.lines, 8)

    def test_the_log_reader_stops_showing_at_its_limit_and_counts_its_file_in_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            lines = []
            k = RK.Klog(lambda text, src=None: lines.append((src, text)), ipaddress.ip_address("127.0.0.1"), 1,
                        Path(d) / "k.log", ("[Boot]",), (("the end", "SAID"),))
            k.f = open(k.path, "w", encoding="utf-8")
            for i in range(RK.KLOG_SHOWN_MAX + 50):
                k.feed("[Boot] line %d" % i)
            k.feed("[Boot] the end " + b"\xff\xfe".decode("utf-8", "replace") * 50 + "\u05d0" * 50)
            k.f.close()
            shown = [x for s, x in lines if s == "klog"]
            self.assertEqual(len(shown), RK.KLOG_SHOWN_MAX + 1)
            self.assertEqual(sum(1 for s, x in lines if s is None and "further ones are not shown here" in x), 1)
            self.assertTrue(shown[-1].startswith("[Boot] the end "), "past the limit only a line that a note is about")
            self.assertEqual(lines[-1], (None, "SAID"), "a note is still said after the limit, under its line")
            self.assertEqual(k.lines, RK.KLOG_SHOWN_MAX + 51, "the file keeps every line")
            self.assertEqual(k.size, (Path(d) / "k.log").stat().st_size, "the limit of the file counts bytes")

    def test_the_ending_holds_for_a_log_reader_that_never_started_and_for_a_file_that_was_not_made(self):
        def ending(k):
            said = []

            def log(text, src=None):
                said.append(text)
            log.f = open(os.devnull, "w")
            self.addCleanup(log.f.close)
            st = RK.Sent()
            st.kstuff = st.hen = "sent"
            ctx = {"child": None, "readers": [], "jb": False, "loader": False, "interrupted": False,
                   "armed": False, "error": None, "klog": k}
            return RK.finish(log, st, ctx, None, argparse.Namespace(hen="ask")), said

        here = ipaddress.ip_address("127.0.0.1")
        rc, said = ending(RK.Klog(lambda text, src=None: None, here, 1, Path("/nonexistent/k.log"), ("x",), ()))
        self.assertEqual(rc, 0, "a stop signal between making the reader and starting it")
        self.assertTrue(any("never answered in this run" in x for x in said), said)
        self.assertTrue(any("SUMMARY: the HEN loader was sent once." in x for x in said), said)

        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        self.addCleanup(srv.close)
        with tempfile.TemporaryDirectory() as d:
            lines = []
            k = RK.Klog(lambda text, src=None: lines.append(text), here, srv.getsockname()[1],
                        Path(d) / "no-such-folder" / "k.log", ("[Boot]",), ())
            k.start()
            c, _ = srv.accept()
            c.sendall(b"[INFO] [Boot] hello\n")
            end = time.time() + 10
            while time.time() < end and not any("hello" in x for x in lines):
                time.sleep(0.05)
            rc, said = ending(k)
            c.close()
        self.assertFalse(k.is_alive())
        self.assertIn("[INFO] [Boot] hello", lines, "its own lines are still shown")
        self.assertTrue(any("cannot create the kernel log file" in x for x in lines), lines)
        self.assertTrue(any("kernel log is NOT kept in this run" in x for x in lines), lines)
        self.assertFalse(any("goes to" in x for x in lines), "no file is promised when none could be made")
        self.assertTrue(any("was not kept: its file could not be created" in x for x in said), said)
        self.assertEqual(rc, 0)

    def test_the_wait_for_the_log_after_kstuff_is_gone_has_two_ends(self):
        k = RK.Klog(lambda text, src=None: None, ipaddress.ip_address("127.0.0.1"), 1, Path("/nonexistent/k"), ("x",), ())
        self.assertTrue(k.wanted(100.0, 50.0, 90.0, 30.0), "soon after the send: the log server may not be up yet")
        self.assertFalse(k.wanted(141.0, 50.0, 90.0, 30.0), "later, and the port never had a connection")
        k.last_live = 120.0
        self.assertTrue(k.wanted(149.0, 50.0, 90.0, 30.0), "the port had a connection a moment ago")
        self.assertFalse(k.wanted(150.5, 50.0, 90.0, 30.0), "the port is gone: the console is off")

    def test_the_shipped_nexhen_pin_loads_and_reads_lines_of_the_shape_nexhen_writes(self):
        pins, _, extras = RK.load_pins(SCRIPT.parent / "run_kstuff-ng643-nexhen.json", True)
        for name in ("kstuff", "hen"):
            self.assertGreater(len(RK.read_elf(*pins[name])), 1000000, "the pinned file is there and matches")
        self.assertEqual(extras["ports"][:2], [9090, 9028])
        self.assertEqual(extras["done_marks"], ("handed to the loader",))
        kl = extras["klog"]
        self.assertEqual(kl["port"], 3232)
        lines = []
        k = RK.Klog(lambda text, src=None: lines.append((src, text)), ipaddress.ip_address("127.0.0.1"), kl["port"],
                    Path("/nonexistent/k.log"), kl["show"], kl["notes"])

        def fed(raw):
            lines.clear()
            k.feed(raw)
            return list(lines)

        # a line of nexHEN in the kernel log: priority, the level in colour, then "[Tag] message"
        got = fed("<118>\x1b[36m[INFO]\x1b[0m [ShellUI] Injected into SceShellUI pid 81")
        self.assertEqual(got[0], ("klog", "[INFO] [ShellUI] Injected into SceShellUI pid 81"))
        self.assertEqual(len(got), 2, "and its note")
        for raw in ("\x1b[35m[FAIL]\x1b[0m [Mono] No runtime domain",
                    "\x1b[31m[ERROR]\x1b[0m [Version] Could not set SystemSoftwareVersionInfo",
                    "\x1b[31m[ERROR]\x1b[0m [Mono] Could not install the hooks, exiting",
                    "\x1b[31m[ERROR]\x1b[0m [ShellUI] No LayerManager class, exiting",
                    "\x1b[31m[ERROR]\x1b[0m [ShellUI] Looking up the Game scene threw, exiting",
                    "\x1b[31m[ERROR]\x1b[0m [ShellUI] The Game scene has no root widget, exiting"):
            got = fed(raw)
            self.assertEqual(got[0][0], "klog", raw)
            self.assertTrue(any(s is None and "MENU PART STOPPED EARLY" in x for s, x in got), raw)
            # the first two stop before any hook exists; after the others the hooks are still in the system UI
            self.assertEqual(any("its hooks stay in the system UI" in x for s, x in got),
                             "[Mono] No runtime" not in raw and "[Version]" not in raw, raw)
        got = fed("\x1b[32m[PASS]\x1b[0m [ShellUI] v1.10 build 80 is ready, hooks installed")
        self.assertTrue(any(s is None and "REPORTS READY" in x for s, x in got))
        got = fed("\x1b[31m[ERROR]\x1b[0m [ShellUI] SceShellUI did not survive injection; leaving it stock until the next load")
        self.assertTrue(any(s is None and "GAVE UP ON ITS MENU" in x for s, x in got))
        got = fed("\x1b[33m[WARN]\x1b[0m [ShellUI] Could not inject into SceShellUI pid 81")
        self.assertTrue(any(s is None and "3 attempts per start of the system UI" in x for s, x in got))
        for raw in ("\x1b[33m[WARN]\x1b[0m [HOOK] mprotect failed", "\x1b[36m[INFO]\x1b[0m [Daemon] v1.10 build 80 starting",
                    "\x1b[32m[PASS]\x1b[0m [Boot] nexHEN is ready, it took 9.4 seconds",
                    "\x1b[36m[INFO]\x1b[0m [LaunchUri] pshomeui:navigateToHome?bootCondition=psButton -> 0x0",
                    "\x1b[35m[FAIL]\x1b[0m [RNPS] No decrypt hook, so no toolbox on the home screen or quick menu",
                    "\x1b[31m[ERROR]\x1b[0m [RNPS] Managed decrypt is gone, watching ioctl instead",
                    "\x1b[32m[PASS]\x1b[0m [PKG] Listening on port 9090"):
            self.assertEqual([s for s, _ in fed(raw)], ["klog"], raw)
        self.assertEqual(fed("<118>[SceSomeService] a line of another process"), [])
        self.assertEqual(fed("\x1b[36m[INFO]\x1b[0m [RNPS] [nexHEN] a line that a script of the home screen printed"), [],
                         "the talkative tags are not shown as a whole")

    def test_the_log_file_stops_growing_at_its_limit(self):
        with tempfile.TemporaryDirectory() as d:
            k = RK.Klog(lambda text, src=None: None, ipaddress.ip_address("127.0.0.1"), 1, Path(d) / "k.log", ("x",), ())
            k.f = open(k.path, "w", encoding="utf-8")
            k.size = RK.KLOG_FILE_MAX
            k.feed("one more line")
            k.f.close()
            self.assertEqual((Path(d) / "k.log").read_text(), "")
            self.assertEqual(k.lines, 0)


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.d = d
        self.kelf, self.helf = d / "k.elf", d / "h.elf"
        (d / "kraken").mkdir()
        (d / "kraken" / "host.py").write_text("# stand-in\n")
        self.pin = d / "pin.json"
        self.set_files()
        self.tool = d / "fake_tool.py"
        self.tool.write_text(FAKE_TOOL)
        self.status = d / "status-live.log"
        self.args_seen = d / "args.txt"
        self.go = d / "go"
        self.pidf = d / "tool.pid"
        self.hen_ports = [free_port(), free_port()]
        self.loaders = []

    def set_files(self, ksize=200000, hsize=300000):
        self.kdata = b"\x7fELF" + os.urandom(ksize)
        self.hdata = b"\x7fELF" + os.urandom(hsize)
        self.kelf.write_bytes(self.kdata)
        self.helf.write_bytes(self.hdata)
        self.pin.write_text(json.dumps({
            "kstuff": {"elf": str(self.kelf), "sha256": hashlib.sha256(self.kdata).hexdigest()},
            "hen": {"elf": str(self.helf), "sha256": hashlib.sha256(self.hdata).hexdigest()},
            "kraken_dir": str(self.d / "kraken")}))

    def tearDown(self):
        for ld in self.loaders:
            ld.stop()
        if self.pidf.exists():                 # a stand-in tool that outlived its test
            try:
                os.kill(int(self.pidf.read_text()), signal.SIGKILL)
            except (OSError, ValueError):
                pass
        self.tmp.cleanup()

    def loader(self, *a, **kw):
        ld = Loader(*a, full_sizes=[len(self.hdata)], **kw)
        self.loaders.append(ld)
        ld.start()
        if not kw.get("wait_file"):
            end = time.time() + 5
            while time.time() < end:
                try:
                    socket.create_connection(("127.0.0.1", ld.port), timeout=0.2).close()
                    break
                except OSError:
                    time.sleep(0.05)
            time.sleep(0.3)
            ld.got.clear()      # drop the readiness check above
            ld.accepted.clear()
        return ld

    def env(self, mode=None, hold="1", **more):
        e = dict(os.environ, FAKE_STATUS=str(self.status), FAKE_ARGS=str(self.args_seen), FAKE_HOLD=hold,
                 FAKE_GO=str(self.go), FAKE_PID=str(self.pidf), **more)
        if mode:
            e["FAKE_MODE"] = mode
        return e

    def cmd(self, port, *extra):
        return [sys.executable, "-I", "-B", str(SCRIPT), "--host", "127.0.0.1", "--port", str(port),
                "--pin", str(self.pin), "--tool", str(self.tool), "--status-log", str(self.status),
                "--hen-ports", ",".join(map(str, self.hen_ports)), "--log-dir", str(self.d / "logs"), *extra]

    def run_it(self, port, *extra, mode=None, hold="1", timeout=90, **more):
        return subprocess.run(self.cmd(port, *extra), capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, env=self.env(mode, hold, **more))

    def spawn(self, port, *extra, mode=None, hold="1", **more):
        self.out = self.d / "out.txt"
        f = open(self.out, "w")
        p = subprocess.Popen(self.cmd(port, *extra), stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.PIPE,
                             env=self.env(mode, hold, **more), start_new_session=True)
        self.addCleanup(f.close)
        self.addCleanup(p.stdin.close)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p

    def wait_out(self, text, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            if text in self.out.read_text():
                return
            time.sleep(0.1)
        self.fail("did not see %r in:\n%s" % (text, self.out.read_text()))

    def type(self, p, text):
        p.stdin.write(text)
        p.stdin.flush()

    def ctrl_c(self, p, timeout=40):
        os.killpg(p.pid, signal.SIGINT)     # what the terminal does on Ctrl-C: the whole group
        rc = p.wait(timeout=timeout)
        return rc, self.out.read_text()

    def tool_gone(self):
        time.sleep(0.5)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(self.pidf.read_text()), 0)

    def listen_on(self, port):
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen(64)                    # nothing accepts here: the queue must hold every probe of a test
        self.addCleanup(s.close)
        return s

    def silent_port(self):
        """a local port that gives no answer at all: a listener whose queue is full"""
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        self.addCleanup(srv.close)
        port = srv.getsockname()[1]
        for _ in range(32):
            c = socket.socket()
            c.settimeout(0.3)
            self.addCleanup(c.close)
            try:
                c.connect(("127.0.0.1", port))
            except OSError:
                return port
        self.skipTest("this machine gave no silent local port")

    def gone(self, pid, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(0.1)
        return False

    # ---- kstuff alone ----
    def test_kstuff_only(self):
        ld = self.loader([GOOD])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "no", "--listen", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertIn("KSTUFF SENT: %d bytes, once" % len(self.kdata), r.stdout)
        self.assertIn("kstuff | Welcome To Kstuff NG 1.05", r.stdout)
        self.assertIn("KSTUFF IS READY", r.stdout)
        self.assertIn("do NOT press it (if the host that served this page is still running, it can load a HEN)",
                      r.stdout)
        self.assertNotIn("it does nothing in this mode", r.stdout)
        self.assertNotIn("HEN LOADER SENT", r.stdout)
        self.assertIn("SUMMARY: kstuff was sent once", r.stdout)
        self.assertNotIn("type the word", r.stdout)

    def test_hen_no_does_not_need_the_hen_file(self):
        self.helf.unlink()
        ld = self.loader([GOOD])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "no", "--listen", "3")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])

    def test_no_loader_sends_nothing(self):
        r = self.run_it(free_port(), "--skip-exploit", "--connect-wait", "3")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("NOTHING WAS SENT", r.stdout)
        self.assertIn("SUMMARY: nothing was sent to the console", r.stdout)
        self.assertNotIn("Turn Off PS5", r.stdout)

    def test_the_run_ends_by_itself_when_the_console_closes_the_connection(self):
        ld = self.loader([GOOD + [(1.5, None)]])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "no", timeout=40)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("KSTUFF IS READY", r.stdout)
        self.assertIn("was closed by the console", r.stdout)
        self.assertIn("this run ends now", r.stdout)

    def test_no_keyboard_in_ask_mode_is_said_and_nothing_breaks(self):
        ld = self.loader([GOOD])
        r = self.run_it(ld.port, "--skip-exploit", "--listen", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("keyboard input is not available", r.stdout)
        self.assertIn("KSTUFF IS READY", r.stdout)
        self.assertNotIn("type the word", r.stdout)
        self.assertNotIn("INTERNAL ERROR", r.stdout)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertIn("SUMMARY: the HEN loader was not sent", r.stdout)

    def test_appdb_failure_line_gets_a_note_and_does_not_change_ready(self):
        ld = self.loader([[(0.2, WELCOME), (0.1, APPDB_FAIL), (0.2, INSTALLING), (0.5, FPKG_OK)]])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "no", "--listen", "4")
        self.assertIn("its app.db step failed", r.stdout)
        self.assertIn("KSTUFF IS READY", r.stdout)

    # ---- refusals before anything starts ----
    def test_wrong_kstuff_hash_refused(self):
        self.kelf.write_bytes(self.kdata + b"x")
        ld = self.loader([GOOD])
        r = self.run_it(ld.port, "--skip-exploit", "--listen", "1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("sha256 mismatch", r.stderr)
        self.assertEqual(ld.got, [])

    def test_wrong_hen_hash_refused_before_kstuff_is_sent(self):
        self.helf.write_bytes(self.hdata + b"x")
        ld = self.loader([GOOD])
        r = self.run_it(ld.port, "--skip-exploit", "--listen", "1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("sha256 mismatch", r.stderr)
        self.assertEqual(ld.got, [])

    def test_not_an_ip_refused(self):
        r = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), "--host", "ps5.local", "--pin", str(self.pin),
                            "--log-dir", str(self.d / "logs"), "--skip-exploit"],
                           capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2)
        self.assertIn("IP address literal", r.stderr)

    def test_hen_already_loaded_refused(self):
        self.listen_on(self.hen_ports[1])
        ld = self.loader([GOOD])
        r = self.run_it(ld.port, "--skip-exploit", "--listen", "1")
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertIn("BEFORE any HEN", r.stderr)
        self.assertEqual(ld.got, [])

    def test_already_jailbroken_without_skip_refused(self):
        ld = self.loader([GOOD])
        r = self.run_it(ld.port, "--hen", "no", mode="ok")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("--skip-exploit", r.stderr)
        self.assertEqual(ld.data(), [])
        self.assertFalse(self.args_seen.exists(), "the retry tool must not have been started")

    # ---- the HEN loader ----
    def test_ask_only_the_word_hen_sends_the_hen_once_and_only_when_ready(self):
        ld = self.loader([[(0.2, WELCOME), (2.5, FPKG_OK)], [(0.3, HEN_LATE), (0.1, HEN_DONE)]])
        p = self.spawn(ld.port, "--skip-exploit", "--listen", "90")
        self.wait_out("kstuff says Welcome")
        self.type(p, b"hen\n")                                    # too early
        self.wait_out("hen ignored")
        self.assertEqual(ld.data(), [self.kdata])
        self.wait_out("KSTUFF IS READY")
        self.wait_out("type the word  hen  and press Enter")
        self.type(p, b"\n")                                       # Enter alone: also Cross in Chiaki
        self.wait_out("nothing sent. To load the fixed HEN")
        self.type(p, b"n\n")                                      # an answer that means no
        self.wait_out("nothing sent (1 characters ignored)")
        self.type(p, b"please send the hen now\n")
        self.wait_out("nothing sent (23 characters ignored)")
        time.sleep(0.5)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertNotIn("please send", self.out.read_text(), "typed text is not echoed into the log")
        self.type(p, b"HEN\n")
        self.wait_out("HEN LOADER SENT: %d bytes, once" % len(self.hdata))
        self.wait_out("hen | [7771.348] [AniketosHEN] info: boot step: done")
        self.wait_out("the HEN loader finished its steps; no HEN port answers yet")
        self.wait_out("its Toolbox did not load in 45 s")
        self.assertNotIn("it is up", self.out.read_text())
        self.listen_on(self.hen_ports[1])
        self.wait_out("the HEN answers on port(s) [%d]: it is up" % self.hen_ports[1])
        self.type(p, b"hen\n")                                    # a second request
        self.wait_out("already sent in this run")
        rc, text = self.ctrl_c(p)
        self.assertEqual(rc, 0, text)
        self.assertEqual(ld.data(), [self.kdata, self.hdata])
        self.assertIn("SUMMARY: kstuff was sent once", text)
        self.assertIn("SUMMARY: the HEN loader was sent once", text)

    def test_auto_sends_hen_only_after_the_fpkg_line(self):
        ld = self.loader([[(0.2, WELCOME), (0.1, INSTALLING), (2.5, FPKG_OK)], [(0.2, HEN_DONE)]])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "auto", "--listen", "8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata, self.hdata])
        hen_accept = [t for t, g in zip(ld.accepted, ld.got) if g == self.hdata][0]
        self.assertGreater(hen_accept, ld.sent_at[FPKG_OK])
        self.assertLess(r.stdout.index("KSTUFF IS READY"), r.stdout.index("HEN LOADER SENT"))
        self.assertNotIn("Then open Native Hello 14 and write", r.stdout, "auto mode: no app before the HEN is up")

    def test_hen_that_finishes_without_its_ports_is_reported_as_not_up(self):
        ld = self.loader([GOOD, [(0.3, HEN_DONE), (0.2, None)]])
        p = self.spawn(ld.port, "--skip-exploit", "--hen", "auto", "--hen-up-wait", "3", "--listen", "90")
        self.wait_out("HEN LOADER SENT")
        self.wait_out("treat the HEN as NOT up in this boot", timeout=40)
        self.wait_out("--hen auto: this run will not tell you to open Native Hello 14")
        rc, text = self.ctrl_c(p)
        self.assertNotIn("it is up", text)
        self.assertIn("the HEN loader finished its steps", text)
        self.assertEqual(ld.data(), [self.kdata, self.hdata])

    def test_auto_no_hen_when_fpkg_failed(self):
        ld = self.loader([[(0.2, WELCOME), (0.5, FPKG_BAD)]])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "auto", "--listen", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertIn("kstuff reported an FPKG FAILURE", r.stdout)
        self.assertNotIn("KSTUFF IS READY", r.stdout)

    def test_auto_no_hen_after_a_shellcore_failure_line_although_welcome_and_fpkg_follow(self):
        ld = self.loader([[(0.2, SHELLCORE_FAIL), (0.2, WELCOME), (0.2, INSTALLING), (0.6, FPKG_OK)]])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "auto", "--listen", "5")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertIn("kstuff reported a ShellCore patch FAILURE", r.stdout)
        self.assertNotIn("KSTUFF IS READY", r.stdout)
        self.assertNotIn("HEN LOADER SENT", r.stdout)

    def test_auto_no_hen_when_welcome_only(self):
        ld = self.loader([[(0.2, WELCOME), (0.2, INSTALLING)]])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "auto", "--listen", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertIn("kstuff says Welcome", r.stdout)

    def test_auto_no_hen_when_connection_closes_before_welcome(self):
        ld = self.loader([["close"]])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "auto", timeout=40)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertIn("before kstuff said Welcome", r.stdout)

    def test_auto_no_hen_when_already_loaded(self):
        ld = self.loader([[(0.2, ALREADY), "close"]])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "auto", timeout=40)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertIn("kstuff did NOT come up", r.stdout)
        self.assertIn("after that line: the payload sent in", r.stdout)
        self.assertNotIn("READY no longer holds", r.stdout)
        self.assertNotIn("That is normal when the console is turned off", r.stdout)

    def test_ready_then_connection_closed_withdraws_the_hen_offer(self):
        ld = self.loader([[(0.1, WELCOME), (0.3, FPKG_OK), (2.0, None)]])
        p = self.spawn(ld.port, "--skip-exploit")
        self.wait_out("KSTUFF IS READY")
        self.wait_out("READY no longer holds")
        rc = p.wait(timeout=30)
        text = self.out.read_text()
        self.assertEqual(rc, 0, text)
        self.assertIn("The HEN loader will not be sent in this run", text)
        self.assertEqual(ld.data(), [self.kdata])

    def test_hen_typed_after_a_later_failure_line_is_ignored(self):
        ld = self.loader([GOOD + [(2.0, POWER_FAIL)]])
        p = self.spawn(ld.port, "--skip-exploit", "--listen", "60")
        self.wait_out("KSTUFF IS READY")
        self.wait_out("kstuff reported an FPKG FAILURE")
        self.type(p, b"hen\n")
        self.wait_out("hen ignored")
        rc, text = self.ctrl_c(p)
        self.assertNotIn("HEN LOADER SENT", text)
        self.assertEqual(ld.data(), [self.kdata])

    def test_a_hen_that_answers_after_ready_blocks_the_hen_send(self):
        ld = self.loader([GOOD])
        p = self.spawn(ld.port, "--skip-exploit", "--listen", "60")
        self.wait_out("type the word  hen  and press Enter")
        self.listen_on(self.hen_ports[0])
        self.type(p, b"hen\n")
        self.wait_out("The HEN loader was NOT sent")
        self.type(p, b"hen\n")
        self.wait_out("the HEN loader will not be sent in this run")
        rc, text = self.ctrl_c(p)
        self.assertNotIn("HEN LOADER SENT", text)
        self.assertEqual(ld.data(), [self.kdata])

    def test_a_failed_connect_for_the_hen_writes_nothing_and_may_be_tried_again(self):
        ld = self.loader([GOOD, [(0.2, HEN_DONE)]])
        p = self.spawn(ld.port, "--skip-exploit", "--listen", "120", "--hen-connect-wait", "2")
        self.wait_out("type the word  hen  and press Enter")
        ld.paused.set()                 # the loader keeps the kstuff connection but refuses new ones
        time.sleep(0.6)
        self.type(p, b"hen\n")
        self.wait_out("THE HEN LOADER WAS NOT SENT")
        self.wait_out("To try again type  hen")
        self.assertEqual(ld.data(), [self.kdata])
        ld.paused.clear()
        time.sleep(0.6)
        self.type(p, b"hen\n")
        self.wait_out("HEN LOADER SENT: %d bytes, once" % len(self.hdata))
        rc, text = self.ctrl_c(p)
        self.assertEqual(ld.data(), [self.kdata, self.hdata])

    # ---- a stop in the middle of a send ----
    def test_ctrl_c_before_any_send_says_nothing_was_sent(self):
        ld = self.loader([GOOD], wait_file=self.go)
        p = self.spawn(ld.port, "--hen", "no", mode="silent", hold="600")
        self.wait_out("starting the exploit retry tool")
        time.sleep(1.5)
        rc, text = self.ctrl_c(p)
        self.assertEqual(rc, 130, text)
        self.assertIn("SUMMARY: nothing was sent to the console", text)
        self.assertNotIn("Turn Off PS5", text)
        self.assertEqual(ld.data(), [])
        self.tool_gone()

    def test_ctrl_c_during_the_kstuff_send_is_reported_as_cut_off(self):
        self.set_files(ksize=BIG)
        ld = self.loader(stall_from=0)
        p = self.spawn(ld.port, "--skip-exploit", "--hen", "no")
        self.wait_out("connecting to the loader")
        time.sleep(1.5)
        self.assertNotIn("KSTUFF SENT", self.out.read_text())
        rc, text = self.ctrl_c(p)
        self.assertEqual(rc, 4, text)
        self.assertNotIn("nothing was sent", text.lower())
        self.assertIn("SUMMARY: the kstuff send was CUT OFF", text)
        self.assertIn("Do NOT send it again in this boot", text)
        self.assertIn("Turn Off PS5", text)
        self.assertGreater(ld.drain_stalled(), 0, "part of the file did reach the other side")

    def test_ctrl_c_during_the_hen_send_names_the_hen_loader(self):
        self.set_files(hsize=BIG)
        ld = self.loader([GOOD], stall_from=1)
        p = self.spawn(ld.port, "--skip-exploit")
        self.wait_out("type the word  hen  and press Enter")
        self.type(p, b"hen\n")
        self.wait_out("hen typed: sending the fixed HEN loader")
        time.sleep(1.5)
        self.assertNotIn("HEN LOADER SENT", self.out.read_text())
        rc, text = self.ctrl_c(p)
        self.assertEqual(rc, 4, text)
        self.assertIn("SUMMARY: kstuff was sent once", text)
        self.assertIn("SUMMARY: the HEN loader send was CUT OFF", text)
        self.assertGreater(ld.drain_stalled(), 0)

    # ---- with the retry tool ----
    def test_full_flow(self):
        self.status.write_text("[09:00:00] JAILBREAK OK pid=1 after 3 miss(es); no more presses\n")  # an old run
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "1", "--hen", "no", "--listen", "4", mode="ok", hold="600")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])
        args = self.args_seen.read_text()
        self.assertIn("--retry-leak-miss", args)
        self.assertIn("--ps5 127.0.0.1", args)
        self.assertIn("--host-ip 127.0.0.1", args)
        self.assertIn("--kraken %s" % (self.d / "kraken"), args)
        self.assertLess(r.stdout.index("the retry tool reports"), r.stdout.index("KSTUFF SENT"))
        self.assertIn("KSTUFF IS READY", r.stdout)
        self.assertIn("ignore the retry tool's own lines", r.stdout)
        self.assertIn("do NOT press it (it does nothing in this mode)", r.stdout)
        self.assertNotIn("served this page", r.stdout)
        pid = int(self.pidf.read_text())
        self.assertIn("The retry tool runs as pid %d." % pid, r.stdout)
        self.assertIn("kill -INT %d " % pid, r.stdout)
        self.assertIn('If the TV says "Jailbreak complete" or "Jailbreak already active"', r.stdout)
        self.assertIn("stopping the retry tool and its server", r.stdout)   # --listen ends the run by itself
        self.tool_gone()

    def test_no_connection_is_made_to_the_loader_port_while_the_tool_is_at_work(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "1", "--hen", "no", "--listen", "3", mode="ok", hold="600")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(ld.got), 1, "one connection only: the kstuff send, no port checks before it")

    def test_old_ok_line_alone_does_not_trigger(self):
        self.status.write_text("[09:00:00] JAILBREAK OK pid=1 after 3 miss(es); no more presses\n")
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "0", mode="fail")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(ld.got, [])
        self.assertIn("without JAILBREAK OK. Nothing was sent", r.stdout)
        self.assertNotIn("Turn Off PS5", r.stdout)

    def test_status_file_that_got_shorter_is_followed_from_its_new_end(self):
        self.status.write_text("[09:00:00] an old line of an earlier run\n" * 200)
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "0", "--hen", "no", "--listen", "3", mode="shrink", hold="600")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("status file got shorter", r.stdout)
        self.assertEqual(ld.data(), [self.kdata])

    def test_halt_then_manual_ok(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "0", "--no-leak-retry", "--hen", "no", "--listen", "3",
                        mode="halt_then_ok", hold="600")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertIn("stopped pressing", r.stdout)
        self.assertIn("go on by hand", r.stdout)
        self.assertIn("If the tool reports a stuck GPU (POWER-CYCLE NEEDED), this script", r.stdout)
        self.assertNotIn("nothing checks", r.stdout)
        self.assertNotIn("--retry-leak-miss", self.args_seen.read_text())

    def test_halt_while_the_loader_port_answers_gives_the_skip_exploit_advice(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--hen", "no", mode="halt_open", hold="2")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [])
        self.assertIn("the console IS jailbroken", r.stdout)
        self.assertIn("--skip-exploit", r.stdout)
        self.assertNotIn("go on by hand", r.stdout)
        self.assertIn("The console is still jailbroken and nothing was sent", r.stdout)
        self.assertNotIn("Turn Off PS5", r.stdout)

    def test_a_halt_line_that_quotes_the_success_words_is_not_success(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "0", "--hen", "no", "--probe-every", "60", mode="halt_words", hold="3")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [])
        self.assertNotIn("KSTUFF SENT", r.stdout)

    def test_retry_cap_gives_the_power_cycle_advice(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--hen", "no", mode="cap", hold="1", FAKE_NOGO="1")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("power-cycle, then try again", r.stdout)
        self.assertNotIn("go on by hand", r.stdout)

    def test_hen_showing_up_during_the_exploit_stops_before_the_send_and_stops_the_tool(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "0", mode="hen_up", hold="600", FAKE_HEN_PORT=str(self.hen_ports[0]))
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [])
        self.assertIn("NOTHING WAS SENT", r.stdout)
        self.assertIn("Turn Off PS5", r.stdout)
        self.tool_gone()

    def test_no_loader_after_jailbreak_ok_sends_nothing_and_stops_the_tool(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "0", "--hen", "no", "--connect-wait", "3", mode="ok", hold="600",
                        FAKE_NOGO="1")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("NOTHING WAS SENT", r.stdout)
        self.assertIn("SUMMARY: nothing was sent to the console", r.stdout)
        self.assertEqual(ld.data(), [])
        self.tool_gone()

    def test_power_cycle_needed_ends_the_run_and_stops_the_tool(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--hen", "no", mode="wedge")
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [])
        self.assertIn("NEEDS A POWER-CYCLE. Nothing was sent", r.stdout)
        self.assertNotIn("go on by hand", r.stdout)
        self.assertIn("Turn Off PS5", r.stdout)
        self.tool_gone()

    def test_loader_up_but_tool_silent_gives_a_hint_and_sends_nothing(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--hen", "no", "--quiet-probe-after", "3", "--probe-every", "1",
                        mode="silent", hold="10")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [])
        self.assertIn("the console IS jailbroken", r.stdout)
        self.assertIn("--skip-exploit", r.stdout)

    def test_ctrl_c_after_send_ends_cleanly_and_stops_the_tool(self):
        """the loader keeps the connection, the tool holds its server, the owner presses Ctrl-C"""
        ld = self.loader([GOOD], wait_file=self.go)
        p = self.spawn(ld.port, "--settle", "0", mode="ok", hold="600")
        self.wait_out("KSTUFF IS READY")
        time.sleep(1.0)
        self.assertIsNone(p.poll(), "must stay up until Ctrl-C")
        rc, text = self.ctrl_c(p)
        self.assertEqual(rc, 0, text)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertIn("SUMMARY: kstuff was sent once", text)
        self.assertIn("SUMMARY: the HEN loader was not sent", text)
        self.tool_gone()

    def test_a_tool_that_was_killed_is_reported_with_its_server_warning(self):
        ld = self.loader([GOOD], wait_file=self.go)
        p = self.spawn(ld.port, "--settle", "0", "--hen", "no", mode="ok", hold="600")
        self.wait_out("KSTUFF IS READY")
        os.kill(int(self.pidf.read_text()), signal.SIGKILL)
        time.sleep(0.5)
        os.kill(p.pid, signal.SIGINT)
        rc = p.wait(timeout=40)
        text = self.out.read_text()
        self.assertEqual(rc, 0, text)
        self.assertIn("the retry tool was killed (signal 9)", text)
        self.assertIn("sudo lsof -nP -iTCP:443 -sTCP:LISTEN -iUDP:53", text)

    def test_two_ctrl_c_in_a_row_still_give_the_whole_ending(self):
        ld = self.loader([GOOD], wait_file=self.go)
        p = self.spawn(ld.port, "--settle", "0", "--hen", "no", mode="ok", hold="600")
        self.wait_out("KSTUFF IS READY")
        os.killpg(p.pid, signal.SIGINT)
        time.sleep(0.15)
        os.kill(p.pid, signal.SIGINT)
        rc = p.wait(timeout=40)
        text = self.out.read_text()
        self.assertEqual(rc, 0, text)
        self.assertIn("SUMMARY: kstuff was sent once", text)
        self.assertTrue(text.rstrip().endswith("done."), text[-300:])
        self.assertNotIn("Traceback", text)
        self.tool_gone()

    def test_kill_of_the_script_alone_still_stops_the_tool_and_gives_the_ending(self):
        ld = self.loader([GOOD], wait_file=self.go)
        p = self.spawn(ld.port, "--settle", "0", "--hen", "no", "--tool-grace", "1", mode="ok", hold="600")
        self.wait_out("KSTUFF IS READY")
        os.kill(p.pid, signal.SIGTERM)          # the script only; the tool gets nothing
        rc = p.wait(timeout=40)
        text = self.out.read_text()
        self.assertEqual(rc, 0, text)
        self.assertIn("SUMMARY: kstuff was sent once", text)
        self.tool_gone()

    def test_a_tool_that_does_not_stop_is_named_with_a_command_that_works(self):
        # output to a file: a tool that stays alive would keep a pipe open after the script has ended
        ld = self.loader([GOOD], wait_file=self.go)
        p = self.spawn(ld.port, "--settle", "0", "--hen", "no", "--listen", "2", "--tool-stop-wait", "2",
                       mode="ok", hold="600", FAKE_STUBBORN="1")
        rc = p.wait(timeout=60)
        text = self.out.read_text()
        pid = int(self.pidf.read_text())
        self.assertEqual(rc, 0, text)
        self.assertIn("IS STILL RUNNING", text)
        self.assertIn("kill -TERM %d" % pid, text)
        self.assertIn("sudo kill -INT <pid>", text)
        self.assertNotIn("stop it with Ctrl-C", text)
        self.assertIn("SUMMARY: kstuff was sent once", text)
        os.kill(pid, 0)                         # it is indeed still there
        os.kill(pid, signal.SIGINT)             # what the old advice gave: no effect in this state
        time.sleep(0.5)
        os.kill(pid, 0)
        os.kill(pid, signal.SIGTERM)            # the command that the line gives now
        self.assertTrue(self.gone(pid), "kill -TERM must end the tool")

    # ---- added after the second review ----
    def test_output_that_is_gone_keeps_the_exit_code_and_the_log_file_has_the_ending(self):
        ld = self.loader([GOOD])
        err = open(self.d / "err.txt", "w+")
        self.addCleanup(err.close)
        p = subprocess.Popen(self.cmd(ld.port, "--skip-exploit", "--hen", "no", "--listen", "3"),
                             stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL, env=self.env())
        p.stdout.close()                        # like "| tee" that has ended, or a window that was closed
        rc = p.wait(timeout=60)
        err.seek(0)
        etext = err.read()
        self.assertEqual(rc, 0, etext)
        logs = list((self.d / "logs").glob("run-*.log"))
        self.assertEqual(len(logs), 1)
        self.assertIn("the output of this script is gone; the rest, with the SUMMARY, is in %s" % logs[0], etext)
        self.assertEqual(etext.count("the output of this script is gone"), 1)
        text = logs[0].read_text()
        self.assertIn("SUMMARY: kstuff was sent once", text)
        self.assertTrue(text.rstrip().endswith("done."), text[-300:])
        self.assertEqual(ld.data(), [self.kdata])

    def test_a_stop_during_the_first_checks_ends_with_one_line_and_no_traceback(self):
        self.hen_ports = [self.silent_port(), free_port()]
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(sig=sig):
                p = self.spawn(free_port(), "--skip-exploit")
                time.sleep(1.2)                 # inside the three one-second tries on the silent port
                os.kill(p.pid, sig)
                rc = p.wait(timeout=20)
                text = self.out.read_text()
                self.assertEqual(rc, 130, text)
                self.assertIn("nothing started, nothing sent: stopped during the first checks", text)
                self.assertNotIn("Traceback", text)

    def test_end_of_keyboard_input_after_the_hen_was_sent_says_nothing_about_the_hen(self):
        ld = self.loader([GOOD, [(0.2, HEN_DONE)]])
        p = self.spawn(ld.port, "--skip-exploit", "--listen", "90")
        self.wait_out("type the word  hen  and press Enter")
        self.type(p, b"hen\n")
        self.wait_out("HEN LOADER SENT")
        p.stdin.close()
        time.sleep(1.5)
        rc, text = self.ctrl_c(p)
        self.assertEqual(rc, 0, text)
        self.assertNotIn("keyboard input is not available", text)
        self.assertNotIn("will not be sent", text)

    def test_a_hen_connection_that_ends_without_its_last_step_is_not_called_finished(self):
        ld = self.loader([GOOD, [(0.3, None)]])
        p = self.spawn(ld.port, "--skip-exploit", "--hen", "auto", "--hen-up-wait", "3", "--listen", "90")
        self.wait_out("HEN LOADER SENT")
        self.wait_out('connection ended without its "boot step: done" line', timeout=40)
        self.wait_out("treat the HEN as NOT up in this boot", timeout=40)
        rc, text = self.ctrl_c(p)
        self.assertNotIn("finished its steps", text)
        self.assertNotIn("it is up", text)

    def test_a_console_that_goes_off_before_the_hen_verdict_ends_the_run_at_once(self):
        ld = self.loader([GOOD + [(5.0, None)], [(1.0, None)]])
        t0 = time.time()
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "auto", timeout=80)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertLess(time.time() - t0, 30, "no minute of waiting for a verdict on the HEN")
        self.assertIn("HEN LOADER SENT", r.stdout)
        self.assertIn("this run ends now", r.stdout)
        self.assertNotIn("treat the HEN as NOT up", r.stdout)
        self.assertEqual(ld.data(), [self.kdata, self.hdata])

    def test_a_connection_that_closes_before_ready_does_not_speak_of_ready(self):
        ld = self.loader([[(0.2, WELCOME), (1.0, None)]])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "no", timeout=40)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("otherwise the kstuff process ended.", r.stdout)
        self.assertNotIn("READY no longer holds", r.stdout)

    def test_auto_does_not_give_the_go_ahead_at_the_first_answer_of_the_hen(self):
        ld = self.loader([GOOD, [(0.2, HEN_DONE)]])
        p = self.spawn(ld.port, "--skip-exploit", "--hen", "auto", "--listen", "90")
        self.wait_out("HEN LOADER SENT")
        self.listen_on(self.hen_ports[1])
        self.wait_out("it is up. Stay on Home with nothing open for one more", timeout=40)
        rc, text = self.ctrl_c(p)
        self.assertIn("after that you can open Native Hello 14", text)
        self.assertNotIn("You can open Native Hello 14 now", text)
        self.assertIn("says when to open Native Hello 14", text)
        self.assertNotIn("this run will not tell you", text)

    def test_auto_says_so_when_it_will_not_give_the_go_ahead(self):
        ld = self.loader([[(0.2, WELCOME), (3.0, FPKG_OK)]])
        p = self.spawn(ld.port, "--skip-exploit", "--hen", "auto", "--listen", "60")
        self.wait_out("kstuff says Welcome")
        self.listen_on(self.hen_ports[0])       # a HEN that came from somewhere else
        self.wait_out("The HEN loader was NOT sent")
        self.wait_out("--hen auto: this run will not tell you to open Native Hello 14")
        time.sleep(1.0)
        rc, text = self.ctrl_c(p)
        self.assertEqual(text.count("this run will not tell you"), 1)
        self.assertEqual(ld.data(), [self.kdata])

    # ---- a pin that names its own HEN: ports and after-send lines ----
    def pin_with(self, **hen_more):
        pin = json.loads(self.pin.read_text())
        pin["hen"].update(hen_more)
        self.pin.write_text(json.dumps(pin))

    def cmd_no_ports(self, port, *extra):
        c = self.cmd(port, *extra)
        i = c.index("--hen-ports")
        return c[:i] + c[i + 2:]

    def test_the_pin_names_the_ports_and_the_lines_of_its_own_hen(self):
        self.pin_with(ports=self.hen_ports, after_send=["First line for this HEN.", "Second line."])
        ld = self.loader([GOOD, [(0.2, None)]])
        self.out = self.d / "out.txt"
        f = open(self.out, "w")
        p = subprocess.Popen(self.cmd_no_ports(ld.port, "--skip-exploit", "--hen", "auto", "--listen", "90"),
                             stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.PIPE, env=self.env(),
                             start_new_session=True)
        self.addCleanup(f.close)
        self.addCleanup(p.stdin.close)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        self.wait_out("HEN LOADER SENT")
        self.listen_on(self.hen_ports[0])
        self.wait_out("the HEN answers on port(s) [%d]: it is up" % self.hen_ports[0], timeout=40)
        rc, text = self.ctrl_c(p)
        self.assertIn("A HEN counts as up when one of the ports %s answers" % self.hen_ports, text)
        self.assertIn("    First line for this HEN.", text)
        self.assertIn("    Second line.", text)
        self.assertNotIn("In the project's own test", text, "the built-in lines are about another HEN")
        self.assertEqual(ld.data(), [self.kdata, self.hdata])

    def test_a_hen_on_the_ports_of_the_pin_is_refused_before_anything_starts(self):
        self.pin_with(ports=self.hen_ports)
        self.listen_on(self.hen_ports[1])
        ld = self.loader([GOOD])
        r = subprocess.run(self.cmd_no_ports(ld.port, "--skip-exploit", "--listen", "1"), capture_output=True,
                           text=True, timeout=60, stdin=subprocess.DEVNULL, env=self.env())
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertIn("BEFORE any HEN", r.stderr)
        self.assertEqual(ld.got, [])

    def test_ports_on_the_command_line_win_over_the_ports_of_the_pin(self):
        other = free_port()
        self.pin_with(ports=[other])
        self.listen_on(other)                   # would be a refusal if the pin's port were asked
        ld = self.loader([GOOD])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "no", "--listen", "2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("counts as up", r.stdout, "that line is only for ports that the pin names")
        self.assertEqual(ld.data(), [self.kdata])

    def test_the_ports_of_the_pin_are_asked_in_hen_no_mode_too(self):
        self.pin_with(ports=self.hen_ports)
        self.listen_on(self.hen_ports[0])
        ld = self.loader([GOOD])
        r = subprocess.run(self.cmd_no_ports(ld.port, "--skip-exploit", "--hen", "no", "--listen", "1"),
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env=self.env())
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertEqual(ld.got, [])

    def test_a_pin_without_ports_keeps_the_two_ports_of_the_first_hen(self):
        if any(RK.probe(ipaddress.ip_address("127.0.0.1"), q, 0.5) == "open" for q in RK.DEFAULT_HEN_PORTS):
            self.skipTest("something on this Mac listens on one of the default HEN ports")
        ld = self.loader([GOOD])
        r = subprocess.run(self.cmd_no_ports(ld.port, "--skip-exploit", "--hen", "no", "--listen", "2"),
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env=self.env())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("== HEN mode: no. Log of this run: ", r.stdout, "the start line of the earlier pins is as it was")
        self.assertNotIn("counts as up", r.stdout)
        self.listen_on(RK.DEFAULT_HEN_PORTS[1])     # and the two ports of the first HEN are still the ones asked
        ld = self.loader([GOOD])
        r = subprocess.run(self.cmd_no_ports(ld.port, "--skip-exploit", "--listen", "1"), capture_output=True,
                           text=True, timeout=60, stdin=subprocess.DEVNULL, env=self.env())
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertIn("BEFORE any HEN", r.stderr)
        self.assertEqual(ld.got, [])

    def test_a_bad_ports_or_lines_entry_in_the_pin_is_a_refusal_with_nothing_sent(self):
        for more in ({"ports": []}, {"ports": [0]}, {"ports": [70000]}, {"ports": "5055"}, {"ports": [True]},
                     {"ports": [5055.0]}, {"ports": list(range(1, 14))},
                     {"after_send": "one line"}, {"after_send": []}, {"after_send": ["x" * 161]},
                     {"after_send": ["bad \u05d0"]}, {"after_send": ["two\nlines"]}, {"after_send": [5]}):
            with self.subTest(more=more):
                self.set_files()
                self.pin_with(**more)
                ld = self.loader([GOOD])
                r = self.run_it(ld.port, "--skip-exploit", "--hen", "no", "--listen", "1")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("REFUSED, nothing started, nothing sent: bad hen", r.stderr)
                self.assertEqual(ld.got, [])

    # ---- a pin whose HEN has a closing line of its own and a log port ----
    def klog_server(self, port, batches, then_gone=False):
        """a stand-in for the HEN's log server: each batch is one connection; it sends the lines and closes.
        It counts its connections and keeps whatever was written to it. then_gone: the port closes after
        the last batch, as when the console is turned off."""
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", port))
        srv.listen(8)
        self.addCleanup(srv.close)
        self.klog_accepts, self.klog_got = 0, []

        def serve():
            for batch in batches:
                try:
                    c, _ = srv.accept()
                except OSError:
                    return
                self.klog_accepts += 1
                with c:
                    for chunk in batch:
                        c.sendall(chunk)
                        time.sleep(0.2)
                    time.sleep(0.5)
                    c.setblocking(False)
                    try:
                        self.klog_got.append(c.recv(4096))
                    except OSError:         # nothing was written to this port
                        pass
            if then_gone:
                srv.close()
        threading.Thread(target=serve, daemon=True).start()

    def spawn_no_ports(self, port, *extra):
        self.out = self.d / "out.txt"
        f = open(self.out, "w")
        p = subprocess.Popen(self.cmd_no_ports(port, *extra), stdout=f, stderr=subprocess.STDOUT,
                             stdin=subprocess.PIPE, env=self.env(), start_new_session=True)
        self.addCleanup(f.close)
        self.addCleanup(p.stdin.close)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p

    def test_the_log_port_of_the_hen_goes_to_a_file_and_only_its_own_lines_to_the_screen(self):
        kport = free_port()
        self.pin_with(ports=self.hen_ports, done_marks=["handed to the loader"],
                      klog={"port": kport, "show": ["[ShellUI]", "[Boot]"],
                            "notes": [{"when": "is ready, hooks installed", "say": "NOTE: THE MENU PART IS READY."},
                                      {"when": "did not survive injection", "say": "NOTE: THE HEN GAVE UP."}]})
        ld = self.loader([GOOD, [(0.2, b"[nexHEN stub] PS5, packed bytes 5\nhanded to the loader\n"), (0.2, None)]])
        p = self.spawn_no_ports(ld.port, "--skip-exploit", "--hen", "auto", "--listen", "90")
        self.wait_out("HEN LOADER SENT")
        time.sleep(2.5)                         # the port is still closed: the script must keep asking
        self.assertNotIn("log port", self.out.read_text())
        self.klog_server(kport, [
            [b"<118>\x1b[36m[INFO]\x1b[0m [ShellUI] Injected into SceShellUI pid 97\r\n",
             b"<118>[SceSomething] account 0123456789 logged in\n<118>half a li"],
            [b"ne\n\x1b[32m[PASS]\x1b[0m [ShellUI] v1.10 build 80 is ready, hooks installed\n",
             b"[ShellUI] v1.10 build 80 is ready, hooks installed\n"]])
        self.wait_out("NOTE: THE MENU PART IS READY.", timeout=40)
        self.listen_on(self.hen_ports[0])
        self.wait_out("it is up", timeout=40)
        time.sleep(1.5)
        rc, text = self.ctrl_c(p)
        self.assertEqual(rc, 0, text)
        self.assertIn("SUMMARY: kstuff was sent once.", text)
        self.assertIn("SUMMARY: the HEN loader was sent once.", text)
        self.assertLess(text.index("the kernel log of this run:"), text.index("SUMMARY: kstuff was sent once."))
        self.assertEqual(self.klog_accepts, 2)
        self.assertEqual([g for g in self.klog_got if g], [], "the log reader only reads: nothing is written to that port")
        self.assertIn("klog | [INFO] [ShellUI] Injected into SceShellUI pid 97", text)
        self.assertIn("klog | [PASS] [ShellUI] v1.10 build 80 is ready, hooks installed", text)
        self.assertEqual(text.count("NOTE: THE MENU PART IS READY."), 1, "a note is said once")
        self.assertNotIn("NOTE: THE HEN GAVE UP.", text)
        self.assertNotIn("0123456789", text, "a line of another process stays in the file only")
        self.assertNotIn("\x1b", text)
        self.assertIn("the HEN loader finished its steps", text)
        files = list((self.d / "logs").glob("klog-*.log"))
        self.assertEqual(len(files), 1, text)
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
        body = files[0].read_text()
        self.assertIn("] [SceSomething] account 0123456789 logged in\n", body)
        self.assertIn("] half a li\n", body, "what a closed connection left without a line end is kept")
        self.assertIn("Injected into SceShellUI pid 97\n", body)
        self.assertNotIn("<118>", body)
        self.assertNotIn("\x1b", body)
        self.assertIn("] ne\n", body, "a new connection starts a new line")
        self.assertEqual(len(body.splitlines()), 6)
        self.assertIn("the kernel log of this run: %s (6 lines)." % files[0], text)
        self.assertEqual(text.count("the HEN's log port %d answers" % kport), 1)
        run_log = [f for f in (self.d / "logs").glob("run-*.log")][0].read_text()
        self.assertNotIn("0123456789", run_log)

    def test_a_log_port_that_never_answers_is_said_at_the_end(self):
        kport = free_port()
        self.pin_with(ports=self.hen_ports, klog={"port": kport, "show": ["[ShellUI]"]})
        ld = self.loader([GOOD, [(0.2, HEN_DONE)]])
        p = self.spawn_no_ports(ld.port, "--skip-exploit", "--hen", "auto", "--listen", "90")
        self.wait_out("HEN LOADER SENT")
        time.sleep(3.0)
        rc, text = self.ctrl_c(p)
        self.assertIn("the HEN's log port %d never answered in this run." % kport, text)
        self.assertEqual(list((self.d / "logs").glob("klog-*.log")), [])

    def test_the_log_port_is_left_alone_when_no_hen_is_sent(self):
        kport = free_port()
        self.pin_with(ports=self.hen_ports, klog={"port": kport, "show": ["[ShellUI]"]})
        self.klog_server(kport, [[b"[INFO] [ShellUI] x\n"]])
        ld = self.loader([GOOD])
        r = subprocess.run(self.cmd_no_ports(ld.port, "--skip-exploit", "--hen", "no", "--listen", "4"),
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env=self.env())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.klog_accepts, 0, "the log port belongs to a HEN that this run did not send")
        self.assertNotIn("log port", r.stdout)
        self.assertEqual(ld.data(), [self.kdata])

    def test_a_run_whose_kstuff_connection_ended_stays_for_the_log_of_the_hen_and_then_ends_by_itself(self):
        kport = free_port()
        self.pin_with(ports=self.hen_ports, done_marks=["handed to the loader"],
                      klog={"port": kport, "show": ["[ShellUI]"]})
        ld = self.loader([GOOD + [(8.0, None)], [(0.2, b"handed to the loader\n"), (0.2, None)]])
        p = self.spawn_no_ports(ld.port, "--skip-exploit", "--hen", "auto", "--log-first-wait", "15",
                                "--log-gone-after", "3")
        self.wait_out("HEN LOADER SENT")
        self.wait_out("the run stays open for the HEN's log lines only", timeout=30)
        self.wait_out("for 3 seconds (the console is off) and 15 seconds have passed")
        self.assertNotIn("this run ends now.", self.out.read_text())
        self.assertIn("This script then ends by itself within two minutes;", self.out.read_text())
        self.klog_server(kport, [[b"\x1b[36m[INFO]\x1b[0m [ShellUI] Injected into SceShellUI pid 97\n"]], then_gone=True)
        self.wait_out("klog | [INFO] [ShellUI] Injected into SceShellUI pid 97", timeout=30)
        rc = p.wait(timeout=60)
        text = self.out.read_text()
        self.assertEqual(rc, 0, text)
        self.assertLess(text.index("klog | [INFO] [ShellUI] Injected"), text.index("this run ends now."))
        self.assertIn("SUMMARY: the HEN loader was sent once.", text)
        self.assertEqual(ld.data(), [self.kdata, self.hdata])

    def test_no_log_port_in_the_pin_means_no_second_connection(self):
        ld = self.loader([GOOD, [(0.2, HEN_DONE)]])
        p = self.spawn(ld.port, "--skip-exploit", "--hen", "auto", "--listen", "90")
        self.wait_out("HEN LOADER SENT")
        time.sleep(2.0)
        rc, text = self.ctrl_c(p)
        self.assertNotIn("log port", text)
        self.assertNotIn("kernel log", text)

    def test_the_closing_line_of_the_pins_hen_is_the_one_that_counts(self):
        self.pin_with(ports=self.hen_ports, done_marks=["handed to the loader"])
        ld = self.loader([GOOD, [(0.2, b"[nexHEN stub] PS5, packed bytes 5\nsend failed\n"), (0.2, None)]])
        p = self.spawn_no_ports(ld.port, "--skip-exploit", "--hen", "auto", "--hen-up-wait", "3", "--listen", "90")
        self.wait_out("HEN LOADER SENT")
        self.wait_out("treat the HEN as NOT up in this boot", timeout=40)
        rc, text = self.ctrl_c(p)
        self.assertIn("the HEN loader's connection ended without its \"handed to the loader\" line", text)
        self.assertNotIn("the HEN loader finished its steps", text)
        self.assertNotIn("boot step: done", text)

    def test_a_bad_closing_line_or_log_entry_in_the_pin_is_a_refusal_with_nothing_sent(self):
        good = {"port": 3232, "show": ["[ShellUI]"]}
        for more in ({"done_marks": []}, {"done_marks": "x"}, {"done_marks": ["x" * 81]}, {"done_marks": [1]},
                     {"klog": []}, {"klog": {"show": ["x"]}}, {"klog": dict(good, port=0)},
                     {"klog": dict(good, port="3232")}, {"klog": dict(good, port=True)},
                     {"klog": dict(good, show=[])}, {"klog": dict(good, show="x")},
                     {"klog": dict(good, show=["x" * 61])}, {"klog": dict(good, notes={})},
                     {"klog": dict(good, notes=[{"when": "a"}])}, {"klog": dict(good, notes=[{"when": "a", "say": "\u05d0"}])},
                     {"klog": dict(good, notes=[{"when": "a", "say": "b"}] * 13)},
                     {"klog": dict(good, show=["x"] * 33)}):
            with self.subTest(more=more):
                self.set_files()
                self.pin_with(**more)
                ld = self.loader([GOOD])
                r = self.run_it(ld.port, "--skip-exploit", "--hen", "no", "--listen", "1")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("REFUSED, nothing started, nothing sent: bad hen", r.stderr)
                self.assertEqual(ld.got, [])

    def test_the_time_limit_of_the_tool_is_named_as_such(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--hen", "no", mode="limit", hold="1", FAKE_NOGO="1")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("The retry tool's time limit was reached.", r.stdout)
        self.assertNotIn("Many misses", r.stdout)
        self.assertNotIn("go on by hand", r.stdout)

    def test_note_is_not_shown_when_the_tool_reports_the_jailbreak_a_moment_later(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "0", "--hen", "no", "--listen", "3", "--probe-every", "1",
                        mode="halt_late_ok", hold="600")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertGreater(len(ld.got), 1, "the loader port was asked, and answered, before the success line")
        self.assertNotIn("Press Ctrl-C here", r.stdout)
        self.assertNotIn("IS jailbroken", r.stdout)
        self.assertIn("KSTUFF IS READY", r.stdout)

    def test_a_success_line_that_comes_after_the_note_takes_the_note_back(self):
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "0", "--hen", "no", "--listen", "3", "--probe-every", "1",
                        "--note-wait", "0.5", mode="halt_late_ok", hold="600", FAKE_LATE="5")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertLess(r.stdout.index("Press Ctrl-C here"), r.stdout.index("The NOTE above no longer applies"))
        self.assertLess(r.stdout.index("The NOTE above no longer applies"), r.stdout.index("KSTUFF SENT"))

    def test_after_a_halt_the_loader_port_is_asked_again_and_the_note_comes_while_the_tool_runs(self):
        ld = self.loader([GOOD], wait_file=self.go)
        p = self.spawn(ld.port, "--hen", "no", "--probe-every", "1", "--note-wait", "1", mode="halt_then_open",
                       hold="8")
        self.wait_out("the console IS jailbroken", timeout=20)
        text = self.out.read_text()
        self.assertIn("go on by hand", text, "the port was closed at the halt, so the advice came first")
        self.assertNotIn("the retry tool ended", text)
        rc = p.wait(timeout=40)
        self.assertEqual(rc, 3, self.out.read_text())
        self.assertEqual(ld.data(), [])

    def test_the_loader_port_is_left_alone_once_the_tool_is_at_work_again(self):
        # quiet for a while (the port is asked, it is closed), then an attempt with the port open
        ld = self.loader([GOOD], wait_file=self.go)
        r = self.run_it(ld.port, "--settle", "0", "--hen", "no", "--listen", "3", "--quiet-probe-after", "2",
                        "--probe-every", "1", mode="quiet_then_busy", hold="600")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(ld.got), 1, "one connection only: the kstuff send, no port checks during the attempt")
        self.assertEqual(ld.data(), [self.kdata])
        self.assertNotIn("IS jailbroken", r.stdout)

    def test_kstuff_that_fails_while_the_hen_connection_is_made_stops_the_hen_send(self):
        ld = self.loader([GOOD + [(6.0, POWER_FAIL)]])
        p = self.spawn(ld.port, "--skip-exploit", "--listen", "120", "--hen-connect-wait", "20")
        self.wait_out("type the word  hen  and press Enter")
        ld.paused.set()                 # new connections are refused: the connect for the HEN keeps trying
        time.sleep(0.6)
        self.type(p, b"hen\n")
        self.wait_out("hen typed: sending the fixed HEN loader")
        self.wait_out("kstuff | FPKG power monitor failed")
        ld.paused.clear()
        self.wait_out("kstuff is no longer ready")
        rc, text = self.ctrl_c(p)
        self.assertNotIn("HEN LOADER SENT", text)
        self.assertEqual(ld.data(), [self.kdata])
        self.assertIn("SUMMARY: the HEN loader was not sent", text)

    def test_a_tool_that_needs_seconds_to_stop_its_server_is_waited_for(self):
        ld = self.loader([GOOD], wait_file=self.go)
        p = self.spawn(ld.port, "--settle", "0", "--hen", "no", mode="ok", hold="600", FAKE_CLEANUP="4")
        self.wait_out("KSTUFF IS READY")
        t0 = time.time()
        rc, text = self.ctrl_c(p)               # the whole group, as the terminal does
        self.assertEqual(rc, 0, text)
        self.assertGreater(time.time() - t0, 3.0, "the ending waited for the tool")
        self.assertIn("waiting for the retry tool to stop its server", text)
        self.assertNotIn("IS STILL RUNNING", text)
        self.tool_gone()

    def test_kill_of_the_script_alone_waits_for_a_tool_that_needs_seconds_to_stop(self):
        ld = self.loader([GOOD], wait_file=self.go)
        p = self.spawn(ld.port, "--settle", "0", "--hen", "no", "--tool-grace", "1", mode="ok", hold="600",
                       FAKE_CLEANUP="3")
        self.wait_out("KSTUFF IS READY")
        os.kill(p.pid, signal.SIGTERM)          # the script only; the tool gets one Ctrl-C from the script
        rc = p.wait(timeout=40)
        text = self.out.read_text()
        self.assertEqual(rc, 0, text)
        self.assertNotIn("IS STILL RUNNING", text)
        self.assertNotIn("the retry tool was killed", text)
        self.assertIn("STOPPED:", self.status.read_text(), "the tool took the script's Ctrl-C and stopped in its own order")
        self.tool_gone()

    def test_a_kstuff_send_that_the_console_breaks_is_reported_as_cut_off(self):
        self.set_files(ksize=BIG)
        ld = self.loader(reset_after=1 << 20)
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "no", timeout=60)
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("send failed part way", r.stdout)
        self.assertIn("SUMMARY: the kstuff send was CUT OFF", r.stdout)
        self.assertIn("Turn Off PS5", r.stdout)
        self.assertNotIn("INTERNAL ERROR", r.stdout)
        self.assertNotIn("KSTUFF SENT", r.stdout)

    def test_a_hen_send_that_the_console_breaks_is_reported_as_cut_off(self):
        self.set_files(hsize=BIG)
        ld = self.loader([GOOD], reset_after=1 << 20)
        p = self.spawn(ld.port, "--skip-exploit", "--listen", "60")
        self.wait_out("type the word  hen  and press Enter")
        self.type(p, b"hen\n")
        self.wait_out("the HEN send failed part way")
        rc, text = self.ctrl_c(p)
        self.assertEqual(rc, 4, text)
        self.assertIn("SUMMARY: kstuff was sent once", text)
        self.assertIn("SUMMARY: the HEN loader send was CUT OFF", text)
        self.assertNotIn("HEN LOADER SENT", text)
        self.assertNotIn("INTERNAL ERROR", text)

    # ---- added after the short check of the change ----
    def test_a_kstuff_failure_line_followed_by_a_lost_connection_is_not_called_an_end_by_itself(self):
        ld = self.loader([[(0.2, ALREADY), (0.5, b""), "reset"]])
        r = self.run_it(ld.port, "--skip-exploit", "--hen", "no", timeout=40)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("kstuff did NOT come up", r.stdout)
        self.assertIn("the kstuff connection was lost (", r.stdout)
        self.assertIn("otherwise the console stopped answering.", r.stdout)
        self.assertNotIn("ended by itself", r.stdout)
        self.assertNotIn("READY no longer holds", r.stdout)

    def test_a_line_that_the_screen_cannot_show_costs_only_that_line(self):
        odd = "Installing FPKG patch. Please wait\u2026\n".encode()
        ld = self.loader([[(0.2, WELCOME), (0.2, odd), (0.8, FPKG_OK)]])
        r = subprocess.run(self.cmd(ld.port, "--skip-exploit", "--hen", "no", "--listen", "3"), capture_output=True,
                           text=True, timeout=60, stdin=subprocess.DEVNULL,
                           env=dict(self.env(), LC_ALL="en_US.ISO8859-1"))
        if "kstuff | Installing FPKG patch" in r.stdout:      # the script's own texts hold the same words
            self.skipTest("this machine has no ISO8859-1 locale: the screen could show the line")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("KSTUFF IS READY", r.stdout)
        self.assertIn("SUMMARY: kstuff was sent once", r.stdout)
        self.assertNotIn("the output of this script is gone", r.stderr)
        logs = list((self.d / "logs").glob("run-*.log"))
        self.assertIn("kstuff | Installing FPKG patch. Please wait\u2026", logs[0].read_text(encoding="utf-8"),
                      "the log file has the line")

    def test_a_stop_during_the_first_checks_keeps_its_exit_code_when_the_output_is_gone(self):
        self.hen_ports = [self.silent_port(), free_port()]
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(sig=sig):
                p = subprocess.Popen(self.cmd(free_port(), "--skip-exploit"), stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=self.env())
                p.stderr.close()                # like "2>&1 | tee" that has ended, or a window that was closed
                time.sleep(1.2)                 # inside the three one-second tries on the silent port
                os.kill(p.pid, sig)
                self.assertEqual(p.wait(timeout=20), 130)


if __name__ == "__main__":
    unittest.main(verbosity=2)
