#!/usr/bin/env python3
"""run_kstuff.py: one command from a cold console to "kstuff is up", then the fixed HEN on request.

The order is the one the Kraken project verified on a retail 14.00: kstuff BEFORE any HEN.
  1. checks the files against the sha256 values pinned in run_kstuff.json (next to this file);
  2. checks that no HEN is up in this boot (ports 5055 / 9048 closed), otherwise it refuses;
  3. starts the exploit retry tool in its Kraken mode (jailbreak only: the tool sends nothing to
     the console's loader and loads no HEN) and waits for its "JAILBREAK OK" line;
  4. sends the kstuff ELF ONCE to the exploit's loader (TCP 9021) and keeps that connection open;
  5. prints what kstuff reports and waits for "FPKG patch installed successfully";
  6. --hen ask (default): the typed word  hen  + Enter sends the fixed HEN loader ONCE, on a second
     connection; --hen auto: sends it without asking; --hen no: never sends it;
  7. stays open until the kstuff connection ends (the console is turned off) or Ctrl-C.

Nothing is sent twice: each file has one connection and nothing is repeated after its first byte.
The HEN loader is sent only while kstuff is READY: it said Welcome, its FPKG install ended well, it
reported no failure and its connection is alive; this is checked again right before the first byte.
Every ending says what went to the console. With --skip-exploit it starts at step 4.
Python 3 standard library only. It talks to one host: the --host address.
"""
import argparse
import errno
import hashlib
import ipaddress
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN_FILE = HERE / "run_kstuff.json"
TOOL = HERE.parent / "mac-auto-retry" / "run_mac_hen.py"
STATUS_LOG = HERE.parent / "mac-auto-retry" / "status-live.log"
LOG_DIR = HERE / "logs"


def local_address_for(ip):
    """this computer's address on the network that reaches the console (no packet is sent)"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((str(ip), 9))
        return s.getsockname()[0]
    finally:
        s.close()


def my_address(a, ip):
    given = getattr(a, "my_ip", None)
    return str(ipaddress.IPv4Address(given)) if given else local_address_for(ip)

# the retry tool's status lines. Success only at the start of a line: its halt lines repeat text
# that comes from the console's page.
JB_LINE = re.compile(r"^\[\d\d:\d\d:\d\d\] JAILBREAK OK ")
HALT_MARK = "AUTOMATION HALTED"
POWER_MARK = "POWER-CYCLE NEEDED"
STOP_MARK = "STOPPED:"

# what the kstuff build prints on its connection (the same text is the notification on the TV)
K_WELCOME = "Welcome To Kstuff NG"
K_FPKG_OK = "FPKG patch installed successfully"
K_FPKG_BAD = ("FPKG patch installation failed", "FPKG readiness could not be closed",
              "FPKG power monitor failed", "Worker check failed", "CRITICAL FPKG")
# the reasons of a failed ShellCore patch step. kstuff prints one of them BEFORE Welcome and, on
# 14.00, goes on all the same (core_main.c 2220-2229): Welcome and the FPKG line can still follow.
K_SHELLCORE = ("failed to patch shellcore", "kit ShellCore patch failed", "fpkg scope:",
               "FPKG resume:", "FPKG suspend:", "FPKG power:")
K_DEAD = ("problem encountered on core_main.c line", "your firmware is not supported",
          "ps5-kstuff is already loaded")
K_APPDB = ("app.db patch failed",)
K_MARKS = {"welcome": (K_WELCOME,), "ok": (K_FPKG_OK,), "bad": K_FPKG_BAD, "shellcore": K_SHELLCORE,
           "dead": K_DEAD, "appdb": K_APPDB}
# "boot step: done" only means the HEN loader ran to its end; it prints it after failed starts too.
H_MARKS = {"done": ("boot step: done",), "toolbox_late": ("Toolbox not ready after",)}
DEFAULT_HEN_PORTS = (5055, 9048)    # the HEN of the default pin; another pin names its own ("hen": {"ports": [...]})
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
KLOG_PRI = re.compile(r"^<\d{1,3}>")
KLOG_FILE_MAX = 32 * 1024 * 1024    # bytes: the kernel log file of one run stops growing here
KLOG_SHOWN_MAX = 400                # lines of that log that reach the screen and the run log in one run


class Log:
    def __init__(self, path):
        self.f = open(path, "x", encoding="utf-8")
        self.path = path
        self.lock = threading.Lock()
        self.screen = True

    def no_screen(self):
        """once, when printing failed: keep Python's last flush from turning the exit code into 120,
        and say on the other channel where the rest of the lines are"""
        if not self.screen:
            return
        self.screen = False
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
            os.write(2, ("the output of this script is gone; the rest, with the SUMMARY, is in %s\n" % self.path).encode())
        except OSError:
            pass

    def __call__(self, text, src=None):
        """src=None: a line of this script. Otherwise the name of what sent the line."""
        stamp = time.strftime("%H:%M:%S")
        line = "[%s] %s%s" % (stamp, "== " if src is None else "%s | " % src, text)
        with self.lock:
            try:
                print(line, flush=True)
            except UnicodeError:
                pass                      # the screen cannot show this one line; the file still gets it
            except (OSError, ValueError):
                self.no_screen()          # the terminal or the pipe is gone; the file still gets the line
            try:
                self.f.write(line + "\n")
                self.f.flush()
            except (OSError, ValueError):
                pass


class Sent:
    """what went to the console in this run, per file: "no", "part" (a send began and was not seen
    to finish) or "sent". Set to "part" BEFORE the first byte, so that no ending can say less."""

    def __init__(self):
        self.kstuff = "no"
        self.hen = "no"

    def cut(self):
        return "part" in (self.kstuff, self.hen)


def plain(t, most):
    """a text of the pin that may be printed: 1..most characters, printable ASCII only"""
    return isinstance(t, str) and 1 <= len(t) <= most and all(" " <= c <= "~" for c in t)


def hen_extras(pin, path):
    """the optional parts of the pin's "hen" entry:
    ports: the TCP ports that show that THIS HEN is up (asked before anything is sent, and after the send);
    after_send: the lines printed after the send in place of the built-in ones;
    done_marks: what its loader prints on the send connection when it has done its part;
    klog: {"port": N, "show": [...], "notes": [{"when": ..., "say": ...}]}: the port of its log server
    (the console's kernel log). After the send every line of it goes to a file of its own, the lines
    that contain one of "show" also go to the screen, and "say" is printed once when a line has "when"."""
    hen = pin.get("hen")
    out = {"ports": None, "after_send": None, "done_marks": None, "klog": None}
    if not isinstance(hen, dict):
        return out
    marks = hen.get("done_marks")
    if marks is not None:
        if not isinstance(marks, list) or not 1 <= len(marks) <= 4 or any(not plain(t, 80) for t in marks):
            raise ValueError("bad hen done_marks in %s" % path)
        out["done_marks"] = tuple(marks)
    klog = hen.get("klog")
    if klog is not None:
        show, notes = (klog.get("show"), klog.get("notes", [])) if isinstance(klog, dict) else (None, None)
        if (not isinstance(klog, dict) or type(klog.get("port")) is not int or not 1 <= klog["port"] <= 65535
                or not isinstance(show, list) or not 1 <= len(show) <= 32 or any(not plain(t, 60) for t in show)
                or not isinstance(notes, list) or len(notes) > 12
                or any(not isinstance(n, dict) or not plain(n.get("when"), 80) or not plain(n.get("say"), 160)
                       for n in notes)):
            raise ValueError("bad hen klog entry in %s" % path)
        out["klog"] = {"port": klog["port"], "show": tuple(show),
                       "notes": tuple((n["when"], n["say"]) for n in notes)}
    ports = hen.get("ports")
    if ports is not None:
        if (not isinstance(ports, list) or not 1 <= len(ports) <= 12
                or any(type(q) is not int or not 1 <= q <= 65535 for q in ports)):
            raise ValueError("bad hen ports in %s" % path)
        out["ports"] = list(ports)
    lines = hen.get("after_send")
    if lines is not None:
        if not isinstance(lines, list) or not 1 <= len(lines) <= 8 or any(not plain(t, 160) for t in lines):
            raise ValueError("bad hen after_send lines in %s" % path)
        out["after_send"] = list(lines)
    return out


def load_pins(path, need_hen):
    """{name: (path, sha256)} for "kstuff" and, when needed, "hen"; plus the Kraken folder and the
    optional parts of the "hen" entry (see hen_extras)"""
    with open(path, encoding="utf-8") as f:
        pin = json.load(f)
    if not isinstance(pin, dict):
        raise ValueError("%s is not a pin file" % path)
    extras = hen_extras(pin, path)
    out = {}
    for name in ("kstuff", "hen") if need_hen else ("kstuff",):
        elf = Path(pin[name]["elf"])
        if not elf.is_absolute():
            elf = (path.parent / elf).resolve()
        sha = str(pin[name]["sha256"]).strip().lower()
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise ValueError("bad sha256 for %s in %s" % (name, path))
        out[name] = (elf, sha)
    kraken = Path(pin.get("kraken_dir", "kraken-run"))
    if not kraken.is_absolute():
        kraken = (path.parent / kraken).resolve()
    return out, kraken, extras


def read_elf(elf, sha):
    data = elf.read_bytes()
    got = hashlib.sha256(data).hexdigest()
    if got != sha:
        raise ValueError("sha256 mismatch: %s has %s, pinned %s" % (elf, got, sha))
    if data[:4] != b"\x7fELF":
        raise ValueError("%s is not an ELF file" % elf)
    return data


def probe(ip, port, timeout=0.6):
    """"open", "closed" (the console refused: nothing listens there) or "silent" (no answer)"""
    family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
    s = socket.socket(family, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((str(ip), port))
        return "open"
    except ConnectionRefusedError:
        return "closed"
    except OSError:
        return "silent"
    finally:
        s.close()


def port_open(ip, port, timeout=0.6):
    return probe(ip, port, timeout) == "open"


def hen_ports_state(ip, ports, tries=3):
    """(ports that answer, ports that gave no answer at all). A silent port is asked again, so
    that one lost packet is not read as "no HEN"; the console refuses a closed port at once."""
    up, silent = [], []
    for p in ports:
        r = "silent"
        for _ in range(tries):
            r = probe(ip, p, 1.0)
            if r != "silent":
                break
        if r == "open":
            up.append(p)
        elif r == "silent":
            silent.append(p)
    return up, silent


def keepalive(sock):
    """Let the Mac's TCP check a connection on which nothing is said: a console that died or was
    restarted then ends the connection (about 35 s), where it would otherwise look alive for ever."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPALIVE, 15)   # seconds of silence before the first check
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 4)
        return True
    except (OSError, AttributeError):
        return False


class StatusTail:
    """new complete lines of the retry tool's status log, from the size it had at start"""

    def __init__(self, path):
        self.path = path
        try:
            self.pos = path.stat().st_size
        except OSError:
            self.pos = 0
        self.buf = b""
        self.shrunk = False

    def lines(self):
        try:
            with open(self.path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size < self.pos:         # replaced or cut: follow from its new end, never read old lines
                    self.pos, self.buf, self.shrunk = size, b"", True
                f.seek(self.pos)
                chunk = f.read()
        except OSError:
            return []
        self.pos += len(chunk)
        self.buf += chunk
        out = []
        while b"\n" in self.buf:
            raw, self.buf = self.buf.split(b"\n", 1)
            out.append(raw.decode("utf-8", "replace"))
        return out


def halt_advice(log, line):
    if "Stop file found" in line or "Official server exited" in line:
        return                              # the tool is ending by itself; its next line says so
    if "Retry cap reached" in line or "Total time limit reached" in line:
        log("    %s" % ("Many misses in one boot. The project's notes say: power-cycle, then try again."
                        if "Retry cap reached" in line else "The retry tool's time limit was reached."))
        log("    Press Ctrl-C here, Turn Off PS5 from the menu, turn it on, and start this script again.")
        return
    log("    You can go on by hand in Chiaki: Backspace closes User's Guide, Enter opens it again.")
    log("    I keep waiting for JAILBREAK OK. If the tool reports a stuck GPU (POWER-CYCLE NEEDED), this script")
    log("    ends by itself. Stop also by yourself if attempts fail at once or the TV says")
    log("    \"probe setup failed (early stage / GPU submit)\": Ctrl-C here, Turn Off PS5 from the menu,")
    log("    turn it on, start this script again.")


def wait_jailbreak(log, child, tail, ip, port, ctx, quiet_after=250.0, probe_every=30.0, note_wait=20.0, poll=0.5):
    """0 when the tool reported JAILBREAK OK; 3 when it ended without it; 6 when the tool says
    the console needs a power-cycle (a stuck GPU: opening User's Guide again does not clear it).

    The tool's reading of the new host's log was never run against a real console, so there is a
    fallback: the console's loader port. It is asked only after the tool stopped pressing (a HALTED
    line) or after the tool said nothing for a long time, never after the tool's ATTEMPT line of a
    running attempt (a quiet probe can still fall into the page-load seconds before that line): the
    project's own page makes no such connections while the exploit runs. Nothing is sent on that
    signal alone; ctx["loader"] remembers that the port answered. The port answers a few seconds
    before the tool can write its success line, so the note about it waits note_wait for that line."""
    w = {"halted": False, "hinted": False, "next_probe": None,     # next_probe None: the port is not asked now
         "note_at": None, "noted": False}                           # when to print the note; None: not due
    last_line = time.monotonic()
    told_shrunk = False

    def hint(now):
        w["hinted"] = True
        ctx["loader"] = True
        w["note_at"] = now + note_wait

    def note():
        w["note_at"], w["noted"] = None, True
        log("NOTE: the console's loader port %d answers, so the console IS jailbroken, but the retry" % port)
        log("    tool has not reported it. Do NOT press Load HEN and do NOT open User's Guide again.")
        log("    Press Ctrl-C here, then run this script again with --skip-exploit added.")

    def take(line, now):
        """the code this line ends the wait with, or None"""
        text = line.strip()
        if HALT_MARK in line and POWER_MARK in line:
            log("the retry tool stopped: %s" % text)
            log("THE CONSOLE NEEDS A POWER-CYCLE. Nothing was sent.")
            log("    Turn Off PS5 from the menu, turn it on again, and start this script again.")
            log("    Opening User's Guide again does not clear this state.")
            return 6
        if HALT_MARK in line:
            w["halted"] = True
            log("the retry tool stopped pressing: %s" % text)
            if not w["hinted"]:
                if port_open(ip, port):
                    hint(now)
                else:
                    halt_advice(log, line)
                    w["next_probe"] = now + probe_every
        elif STOP_MARK in line:
            log("the retry tool stopped: %s" % text)
        elif JB_LINE.match(line):
            log("the retry tool reports: %s" % text)
            if w["noted"]:
                log("    The NOTE above no longer applies: do NOT press Ctrl-C now. This script goes on by itself.")
            return 0
        elif not w["halted"]:
            w["next_probe"] = None      # the tool is at work again: no connections during an attempt
        return None

    while True:
        now = time.monotonic()
        ended = child.poll() is not None    # looked at BEFORE the read: no line of a tool that has ended is missed
        for line in tail.lines():
            last_line = now
            code = take(line, now)
            if code is not None:
                return code
        if tail.shrunk and not told_shrunk:
            told_shrunk = True
            log("NOTE: the retry tool's status file got shorter (it was replaced). I follow it from its new end.")
        if w["note_at"] is not None and (ended or now >= w["note_at"]):
            note()
        if ended:
            log("the retry tool ended (exit %s) without JAILBREAK OK. Nothing was sent." % child.returncode)
            return 3
        if not w["hinted"]:
            if w["next_probe"] is None and not w["halted"] and now - last_line >= quiet_after:
                w["next_probe"] = now
            if w["next_probe"] is not None and now >= w["next_probe"]:
                w["next_probe"] = now + probe_every
                if port_open(ip, port):
                    hint(now)
        time.sleep(poll)


def connect_once(log, ip, port, wait_s):
    """a connected socket, or None. A failed connect sends nothing, so it may be tried again."""
    deadline = time.monotonic() + wait_s
    family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
    last = None
    tries = 0
    while True:
        tries += 1
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(5.0)
        try:
            sock.connect((str(ip), port))
            return sock
        except OSError as e:
            sock.close()
            last = e
        if time.monotonic() >= deadline:
            log("the loader did not accept a connection on %s port %d within %.0f s (%d tries, last: %s)."
                % (ip, port, wait_s, tries, last))
            return None
        time.sleep(2.0)


class Reader(threading.Thread):
    """prints every line one connection sends and remembers which known lines were seen"""

    def __init__(self, log, sock, name, marks):
        super().__init__(daemon=True)
        self.log, self.sock, self.name_, self.marks = log, sock, name, marks
        self.seen = {}          # mark name -> the first line that had it
        self.closed = threading.Event()
        self.stop = threading.Event()
        self.lost = None        # why the connection ended, when the console did not simply close it

    def feed(self, text):
        self.log(text, src=self.name_)
        for key, needles in self.marks.items():
            if key not in self.seen and any(n in text for n in needles):
                self.seen[key] = text

    def run(self):
        buf = b""
        try:
            while not self.stop.is_set():
                self.sock.settimeout(0.5)
                try:
                    chunk = self.sock.recv(65536)
                except socket.timeout as e:
                    if e.errno == errno.ETIMEDOUT:      # the Mac's TCP gave up on the console; not our 0.5 s wait
                        self.lost = "no answer from the console any more"
                        break
                    continue
                except OSError as e:
                    self.lost = str(e)
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    self.feed(raw.decode("utf-8", "replace").rstrip("\r"))
            if buf:
                self.feed(buf.decode("utf-8", "replace"))
        finally:
            self.closed.set()


class Klog(threading.Thread):
    """the console's kernel log, as the log server of the HEN gives it, from the moment the HEN loader
    was sent. It keeps asking until the port answers, and again after the connection ends. Every line
    goes to a file of its own; a line that contains one of `show` also goes to the screen; `say` of a
    note is printed once, when a line contains its `when`."""

    def __init__(self, log, ip, port, path, show, notes):
        super().__init__(daemon=True)
        self.log, self.ip, self.port, self.path = log, ip, port, path
        self.show, self.notes = tuple(show), tuple(notes)
        self.told = set()       # the notes already printed
        self.stop = threading.Event()
        self.answered = False   # the port answered at least once
        self.last_live = None   # the last moment at which a connection to the port was open
        self.f = None
        self.size = 0           # bytes written to the file
        self.lines = 0          # lines written to the file
        self.shown = 0          # lines that went to the screen

    def wanted(self, now, sent_at, first_wait, gone_after):
        """after the kstuff connection ended: is this log still worth staying for? Yes in the first
        moments after the HEN loader was sent (its log server starts late), and while the port had a
        connection a moment ago."""
        if sent_at is not None and now - sent_at < first_wait:
            return True
        return self.last_live is not None and now - self.last_live < gone_after

    def feed(self, text):
        text = KLOG_PRI.sub("", ANSI.sub("", text).rstrip("\r"))
        # only printable characters and the plain blank may reach the terminal and the files: no control
        # character, and none of Unicode's line, direction or zero-width marks
        text = "".join(c if c.isprintable() else " " for c in text)
        if self.f is not None and self.size < KLOG_FILE_MAX:
            row = "[%s] %s\n" % (time.strftime("%H:%M:%S"), text)
            try:
                self.f.write(row)
                self.f.flush()
                self.size += len(row.encode("utf-8", "replace"))
                self.lines += 1
            except (OSError, ValueError):
                pass
        # the copy for the screen and the run log: single blanks and plain ASCII, so that no character that
        # is drawn as an empty cell can make one line of the console look like two lines of this script
        flat = "".join(c if " " <= c <= "~" else "?" for c in " ".join(text.split()))
        hits = [i for i, (when, _) in enumerate(self.notes) if i not in self.told and when in flat]
        last = False
        if self.shown < KLOG_SHOWN_MAX and any(t in flat for t in self.show):
            self.shown += 1
            self.log(flat[:400], src="klog")
            last = self.shown == KLOG_SHOWN_MAX
        elif hits:                          # the line that a note is about is always shown with it
            self.log(flat[:400], src="klog")
        for i in hits:
            self.told.add(i)
            self.log(self.notes[i][1])
        if last:
            self.log("%d lines of the HEN's log were shown: further ones are not shown here%s."
                     % (KLOG_SHOWN_MAX, " (its file keeps them)" if self.f is not None else ""))

    def connect(self):
        family = socket.AF_INET6 if self.ip.version == 6 else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(1.5)
        try:
            sock.connect((str(self.ip), self.port))
        except OSError:
            sock.close()
            return None
        keepalive(sock)         # a console that lost power must not look connected for ever
        return sock

    def run(self):
        try:
            while not self.stop.is_set():
                sock = self.connect()
                if sock is None:
                    self.stop.wait(2.0)
                    continue
                if not self.answered:
                    self.answered = True
                    try:
                        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                        self.f = os.fdopen(fd, "w", encoding="utf-8", errors="replace")
                    except OSError as e:
                        self.log("cannot create the kernel log file %s: %s" % (self.path, e))
                    if self.f is not None:
                        self.log("the HEN's log port %d answers. Its own lines follow as  klog | ...  ; the whole kernel"
                                 % self.port)
                        self.log("    log from here on goes to %s" % self.path)
                        self.log("    (that file can hold details of the console: keep it on this Mac).")
                    else:
                        self.log("the HEN's log port %d answers. Its own lines follow as  klog | ...  ; the rest of the"
                                 % self.port)
                        self.log("    kernel log is NOT kept in this run.")
                buf = b""
                try:
                    while not self.stop.is_set():
                        self.last_live = time.monotonic()
                        sock.settimeout(0.5)
                        try:
                            chunk = sock.recv(65536)
                        except socket.timeout as e:
                            if e.errno == errno.ETIMEDOUT:
                                break
                            continue
                        except OSError:
                            break
                        if not chunk:
                            break
                        buf += chunk
                        while b"\n" in buf:
                            raw, buf = buf.split(b"\n", 1)
                            self.feed(raw.decode("utf-8", "replace"))
                        if len(buf) > 65536:        # no line end in sight: do not let it grow
                            self.feed(buf.decode("utf-8", "replace"))
                            buf = b""
                    if buf:
                        self.feed(buf.decode("utf-8", "replace"))
                finally:
                    sock.close()
                self.stop.wait(2.0)
        finally:
            if self.f is not None:
                try:
                    self.f.close()
                except (OSError, ValueError):
                    pass


def kstuff_ready(rd):
    """kstuff said Welcome, its FPKG install ended well, it reported no failure, and its connection is alive"""
    s = rd.seen
    return ("welcome" in s and "ok" in s and "bad" not in s and "dead" not in s
            and "shellcore" not in s and not rd.closed.is_set())


class Keys:
    """whole lines typed in this window. select() and os.read(), so that nothing waits in a buffer."""

    def __init__(self):
        self.buf = b""
        try:
            self.fd = sys.stdin.fileno() if sys.stdin is not None else None
        except (OSError, ValueError):
            self.fd = None

    def lines(self, wait_s):
        """the typed lines (maybe none); None when there is no keyboard input (any more)"""
        if self.fd is None:
            return None
        try:
            got, _, _ = select.select([self.fd], [], [], wait_s)
            if not got:
                return []
            chunk = os.read(self.fd, 4096)
        except (OSError, ValueError):
            chunk = b""
        if not chunk:
            self.fd = None
            return None
        self.buf += chunk
        out = []
        while b"\n" in self.buf:
            raw, self.buf = self.buf.split(b"\n", 1)
            out.append(raw.decode("utf-8", "replace").strip())
        if len(self.buf) > 4096:
            self.buf = b""
        return out


def send_kstuff(log, ip, port, data, connect_wait, st):
    """(code, socket). code: 1 = sent; 2 = nothing sent; 4 = send broke part way"""
    log("connecting to the loader on %s port %d" % (ip, port))
    sock = connect_once(log, ip, port, connect_wait)
    if sock is None:
        log("NOTHING WAS SENT.")
        return 2, None
    if not keepalive(sock):
        log("NOTE: the connection check could not be switched on; a console that stops answering may go unnoticed.")
    try:
        sock.settimeout(60.0)
        st.kstuff = "part"
        sock.sendall(data)
        sock.shutdown(socket.SHUT_WR)
        st.kstuff = "sent"
    except OSError as e:
        sock.close()
        log("send failed part way: %s. The loader may hold part of the file. Do NOT send again in this boot." % e)
        return 4, None
    except BaseException:       # Ctrl-C in the middle: the ending reports the cut-off send
        sock.close()
        raise
    log("KSTUFF SENT: %d bytes, once. No second send will be made." % len(data))
    log("Wait. Do not open anything on the console yet. On the TV you should get, in this order:")
    log("    \"Welcome To Kstuff NG 1.05\", \"Installing FPKG patch. Please wait...\",")
    log("    \"FPKG patch installed successfully\". The same lines appear below.")
    return 1, sock


def send_hen(log, ip, port, data, hen_ports, st, still_ready, connect_wait=20.0, extras=None):
    """("sent", reader), ("retry", None): nothing was written and it may be tried again, or
    ("final", None): not sent, or cut off, and not to be tried again in this run"""
    up, silent = hen_ports_state(ip, hen_ports)
    if up:
        log("a HEN already answers on port(s) %s. The HEN loader was NOT sent." % up)
        return "final", None
    if silent:
        log("NOTE: the console gave no answer on port(s) %s; it normally refuses a closed port at once." % silent)
    sock = connect_once(log, ip, port, connect_wait)
    if sock is None:
        log("THE HEN LOADER WAS NOT SENT.")
        return "retry", None
    keepalive(sock)
    if not still_ready():       # the connect may have taken a while: look at kstuff once more
        sock.close()            # nothing was written on it
        log("kstuff is no longer ready (a failure line, or its connection ended). THE HEN LOADER WAS NOT SENT.")
        return "final", None
    try:
        sock.settimeout(120.0)
        st.hen = "part"
        sock.sendall(data)      # no half-close: the same way the project's own host sends it
        st.hen = "sent"
    except OSError as e:
        sock.close()
        log("the HEN send failed part way: %s. Do NOT send it again in this boot." % e)
        return "final", None
    except BaseException:
        sock.close()
        raise
    log("HEN LOADER SENT: %d bytes, once." % len(data))
    extras = extras or {}
    if extras.get("after_send"):
        log("NOW on the console: the Home screen with nothing open (no app, no User's Guide).")
        for line in extras["after_send"]:
            log("    " + line)
    else:
        log("NOW on the console: the Home screen with nothing open (no app, no User's Guide). The HEN loads")
        log("    its Toolbox only when nothing is running. (In the project's own test with this kstuff the")
        log("    HEN came up but its Toolbox stayed off.)")
    rd = Reader(log, sock, "hen", {"done": extras["done_marks"]} if extras.get("done_marks") else H_MARKS)
    rd.start()
    return "sent", rd


def flow(a, log, st, ctx, ip, hen_ports, kraken, kdata, hdata, extras=None):
    """everything from the exploit to the end of the session; returns the exit code"""
    if not a.skip_exploit:
        log("Before you start: the console was turned off from the menu and is on again,")
        log("    Chiaki-ng shows the stream, and no HEN was loaded in this boot.")
        tail = StatusTail(a.status_log)
        cmd = [sys.executable, "-u", str(a.tool), "--ps5", str(ip), "--max-misses", str(a.max_misses),
               "--kraken", str(kraken), "--host-ip", my_address(a, ip)]
        if not a.no_leak_retry:
            cmd.append("--retry-leak-miss")
        log("starting the exploit retry tool (new exploit page, jailbreak only%s)"
            % ("" if a.no_leak_retry else ", it also retries after a leak miss"))
        log("    it asks for the Mac password once (sudo), then says READY: open User's Guide once, then hands off.")
        log("    If the TV says \"Jailbreak complete\" or \"Jailbreak already active\" and no JAILBREAK OK line")
        log("    appears here within a minute: do NOT press Load HEN and do NOT open User's Guide again;")
        log("    press Ctrl-C here and run this script again with --skip-exploit added.")
        ctx["armed"] = False            # a stop signal during the fork must not lose the child
        ctx["child"] = child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
        ctx["armed"] = True
        if ctx["interrupted"]:
            ctx["armed"] = False
            raise KeyboardInterrupt
        log("    The retry tool runs as pid %d. If this script itself is ever killed, stop the tool with:" % child.pid)
        log("    kill -INT %d   (it then stops its server)." % child.pid)
        code = wait_jailbreak(log, child, tail, ip, a.port, ctx, a.quiet_probe_after, a.probe_every, a.note_wait)
        if code:
            return code
        ctx["jb"] = True
        log("The console is jailbroken. Leave User's Guide open and do not touch the controller.")
        log("    The TV asks for Load HEN: do NOT press it. From here on ignore the retry tool's own lines")
        log("    about Ctrl-C: press Ctrl-C only when a line of THIS script (it starts with ==) says so.")
        log("    Waiting %.0f s before the send." % a.settle)
        time.sleep(a.settle)
        up, silent = hen_ports_state(ip, hen_ports)
        if up:
            log("a HEN answers on port(s) %s although none should be loaded. NOTHING WAS SENT." % up)
            return 5
        if silent:
            log("NOTE: the console gave no answer on port(s) %s; it normally refuses a closed port at once." % silent)
    else:
        log("--skip-exploit: this assumes that the console is jailbroken in THIS boot and that neither")
        log("    kstuff nor a HEN was loaded in this boot.")

    rc, ksock = send_kstuff(log, ip, a.port, kdata, a.connect_wait, st)
    if rc != 1:
        if rc == 2 and ctx["jb"]:
            ctx["jb"] = False
            log("    The loader did not answer although the jailbreak was reported. If the console still")
            log("    responds you may try once more with --skip-exploit; if it looks frozen, turn it off.")
        return rc
    krd = Reader(log, ksock, "kstuff", K_MARKS)
    krd.start()
    ctx["readers"].append(krd)

    end = time.monotonic() + a.listen if a.listen else None
    told = set()
    keys = Keys() if a.hen == "ask" else None
    hen = "off" if a.hen == "no" else "open"    # "open": may still be sent; "sent"; "closed": not in this run
    hen_rd = None
    hen_sent_at = hen_fin_at = None
    hen_next = 0.0
    hen_verdict = None
    ready_since = None

    def say_once(key, *lines):
        if key not in told:
            told.add(key)
            for line in lines:
                log(line)

    def ready():
        return kstuff_ready(krd)

    def no_keys():
        nonlocal hen
        if hen == "open":
            hen = "closed"
            log("keyboard input is not available: the HEN loader will not be sent in this run")
            log("    (use --hen auto to send it without a question).")

    if keys is not None and keys.fd is None:
        no_keys()

    def try_hen(why):
        nonlocal hen, hen_rd, hen_sent_at, hen_next
        log(why)
        res, rd = send_hen(log, ip, a.port, hdata, hen_ports, st, ready, a.hen_connect_wait, extras)
        if res == "sent":
            hen, hen_rd = "sent", rd
            ctx["readers"].append(rd)
            if extras and extras.get("klog") and extras.get("klog_path"):
                k = extras["klog"]
                ctx["klog"] = Klog(log, ip, k["port"], extras["klog_path"], k["show"], k["notes"])
                ctx["klog"].start()
            hen_sent_at = time.monotonic()
            hen_next = hen_sent_at + 5.0
        elif res == "retry" and a.hen == "ask":
            log("    Nothing was written. To try again type  hen  and press Enter.")
        else:
            hen = "closed"
            if res == "retry":
                log("    Nothing was written. --hen auto makes one try only: the HEN loader will not be sent")
                log("    in this run.")

    end_line = ("    To end: Turn Off PS5 from the menu (not Rest Mode). This script then ends by itself within"
                + (" two minutes;" if extras and extras.get("klog") else " a minute;"))   # it stays for a HEN's log
    while True:
        now = time.monotonic()
        if end is not None and now >= end:
            log("the listening time is over: closing the connection and ending this run. (The project's own")
            log("    recipe closes this connection right after the send, and kstuff stays loaded.)")
            break
        s = krd.seen
        rdy = ready()
        ready_since = (ready_since if ready_since is not None else now) if rdy else None
        if "dead" in s:
            say_once("dead", "kstuff did NOT come up: %s" % s["dead"],
                     "    Nothing more will be sent. Turn the console off from the menu before the next try.")
        elif "shellcore" in s:
            say_once("shellcore", "kstuff reported a ShellCore patch FAILURE: %s" % s["shellcore"],
                     "    kstuff goes on after this line, but this run will not call it ready and will not send",
                     "    the HEN loader. Do not judge Native Hello by this boot.",
                     "    Turn the console off from the menu before the next try.")
        elif "bad" in s:
            say_once("bad", "kstuff reported an FPKG FAILURE: %s" % s["bad"],
                     "    This run sends nothing more. If a success line follows, kstuff tried again by itself;",
                     "    treat packages as unreliable in this boot.",
                     "    Turn the console off from the menu before the next try.")
        elif rdy and a.hen == "auto":
            say_once("ready", "KSTUFF IS READY. --hen auto: the fixed HEN loader is sent now.",
                     "    On the console: Circle (Backspace in Chiaki) leaves User's Guide. The TV asks for",
                     "    Load HEN: do NOT press it. Stay on the Home screen with nothing open until a line below",
                     "    says when to open Native Hello 14. Then write down what you see:",
                     "    it opens / an error text and code / the padlock.",
                     "    Do not open User's Guide again in this boot.",
                     end_line, "    if it does not, press Ctrl-C here. Ignore the retry tool's lines about Ctrl-C.")
        elif rdy:
            say_once("ready", "KSTUFF IS READY.",
                     "    On the console: Circle (Backspace in Chiaki) leaves User's Guide. The TV asks for",
                     "    Load HEN: do NOT press it (%s)."
                     % ("if the host that served this page is still running, it can load a HEN"
                        if a.skip_exploit else "it does nothing in this mode"),
                     "    Then open Native Hello 14 and write down what you see:",
                     "    it opens / an error text and code / the padlock.",
                     "    Do not open User's Guide again in this boot.",
                     end_line, "    if it does not, press Ctrl-C here. Ignore the retry tool's lines about Ctrl-C.")
            if hen == "open" and keys is not None and keys.fd is not None:
                say_once("ask", "OPTIONAL, only AFTER the Native Hello test: the fixed HEN. First close Native Hello",
                         "    (Options button on its tile, then Close) so that the Home screen shows with nothing",
                         "    open. Then click THIS window, type the word  hen  and press Enter.",
                         "    Enter alone does nothing.")
        elif "welcome" in s:
            say_once("welcome", "kstuff says Welcome. Waiting for the FPKG patch line (it can take a minute).")
        if "appdb" in s:
            say_once("appdb", "NOTE: kstuff reported that its app.db step failed (the line above).",
                     "    Keep it in mind when you read the Native Hello result, and report the line.")

        if krd.closed.is_set():
            how = "was lost (%s)" % krd.lost if krd.lost else "was closed by the console"
            no_more = " READY no longer holds." if "ready" in told else ""
            if "welcome" not in s and "dead" not in s:
                say_once("closed", "the kstuff connection %s before kstuff said Welcome." % how,
                         "    Either a kstuff was already active in this boot (then it is untouched, but this run",
                         "    cannot tell whether its FPKG part is fine), or the payload stopped.",
                         "    Nothing more will be sent. Turn the console off from the menu before the next try.")
            elif "dead" in s and not krd.lost:
                say_once("closed", "the kstuff connection was closed by the console after that line: the payload sent in",
                         "    this run ended by itself.")
            else:
                say_once("closed", "the kstuff connection %s. That is normal when the console is turned off;" % how,
                         "    otherwise the %s.%s" % ("console stopped answering" if krd.lost else "kstuff process ended",
                                                      no_more))
            if hen == "open":
                hen = "closed"
                log("    The HEN loader will not be sent in this run.")
            if hen_rd is None or hen_verdict is not None or hen_rd.closed.is_set():
                # a HEN with a log port says everything about its start there and nothing here: the run
                # stays for those lines while that port can still answer
                klog = ctx.get("klog")
                if klog is None or not klog.wanted(now, hen_sent_at, a.log_first_wait, a.log_gone_after):
                    log("this run ends now.")
                    break
                say_once("log_only", "the run stays open for the HEN's log lines only. It ends by itself once the HEN's log",
                         "    port has given no answer for %d seconds (the console is off) and %d seconds have passed"
                         % (a.log_gone_after, a.log_first_wait),
                         "    since the HEN loader was sent; or with Ctrl-C.")

        # auto mode: only after READY has held for a moment, so that a failure line that follows the
        # success line at once is seen first
        if hen == "open" and a.hen == "auto" and rdy and now - ready_since >= 2.0:
            try_hen("kstuff is ready: sending the fixed HEN loader now (--hen auto).")

        # is the HEN up? Only its ports say so.
        if hen_rd is not None:
            if "toolbox_late" in hen_rd.seen:
                say_once("toolbox_late", "NOTE: the HEN says its Toolbox did not load in 45 s. A known cause: an app or",
                         "    User's Guide was open. Close it and stay on Home; the HEN loads the Toolbox once",
                         "    nothing is running.")
            if hen_verdict is None and now >= hen_next:
                hen_next = now + 5.0
                up = [p for p in hen_ports if port_open(ip, p)]
                if up:
                    hen_verdict = "up"
                    log("the HEN answers on port(s) %s: it is up. Stay on Home with nothing open for one more" % up)
                    log("    minute (the HEN may still be loading its Toolbox); after that you can open Native Hello 14.")
                else:
                    if hen_fin_at is None and ("done" in hen_rd.seen or hen_rd.closed.is_set()):
                        hen_fin_at = now
                        log("the HEN loader finished its steps; no HEN port answers yet." if "done" in hen_rd.seen else
                            "the HEN loader's connection ended without its \"%s\" line; no HEN port answers."
                            % hen_rd.marks["done"][0])
                    if (hen_fin_at is not None and now - hen_fin_at >= a.hen_up_wait) or now - hen_sent_at >= 300.0:
                        hen_verdict = "down"
                        log("no HEN port %s answered: treat the HEN as NOT up in this boot." % hen_ports)

        if a.hen == "auto" and (hen == "closed" or hen_verdict == "down"):
            say_once("auto_end", "--hen auto: this run will not tell you to open Native Hello 14 (the reason is above).",
                     "    To end: Turn Off PS5 from the menu (not Rest Mode).")

        if keys is not None and keys.fd is not None:
            typed = keys.lines(0.4)
            if typed is None:
                no_keys()
            for word in typed or ():
                if st.hen == "part":
                    log("the HEN loader send was cut off earlier in this run; it is not sent again.")
                elif hen == "sent":
                    log("the HEN loader was already sent in this run; nothing more is sent.")
                elif hen != "open":
                    log("the HEN loader will not be sent in this run.")
                elif word.lower() != "hen":
                    log("nothing sent%s. To load the fixed HEN type the word  hen  and press Enter"
                        % (" (%d characters ignored)" % len(word) if word else ""))
                    log("    (only after KSTUFF IS READY).")
                elif not ready():
                    log("hen ignored: the HEN loader is sent only while kstuff is READY.")
                else:
                    try_hen("hen typed: sending the fixed HEN loader.")
        else:
            time.sleep(0.4)
    return 0


def wait_child(child, seconds):
    """True when the child has ended within the time"""
    end = time.monotonic() + seconds
    while child.poll() is None and time.monotonic() < end:
        try:
            child.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass
    return child.poll() is not None


def finish(log, st, ctx, code, a):
    """the ending of every run: stop what was started, then say what went to the console"""
    if ctx.get("error"):
        log("INTERNAL ERROR in this script; the lines below are for the developer:")
        for line in ctx["error"].splitlines():
            log("    " + line)
        code = 4 if st.cut() else 70
    elif code is None:          # the flow was interrupted: Ctrl-C, kill, or the window was closed
        log("Ctrl-C (or a stop signal): stopping.")
        code = 4 if st.cut() else (0 if st.kstuff == "sent" else 130)
    if code == 0 and st.cut():
        code = 4

    klog = ctx.get("klog")
    if klog is not None:
        klog.stop.set()
    for r in ctx["readers"]:
        r.stop.set()
    for r in ctx["readers"]:
        r.join(timeout=3)
        try:
            r.sock.close()
        except OSError:
            pass
    if klog is not None:
        if klog.ident is not None:      # a stop signal can fall between making the reader and starting it
            klog.join(timeout=4)
        if klog.f is not None:
            log("the kernel log of this run: %s (%d lines)." % (klog.path, klog.lines))
        elif klog.answered:
            log("the kernel log of this run was not kept: its file could not be created.")
        else:
            log("the HEN's log port %d never answered in this run." % klog.port)

    child = ctx["child"]
    if child is not None and child.poll() is None:
        alive = True
        if ctx["interrupted"]:
            # a Ctrl-C in the terminal reached the tool too: let it stop its server in its own order
            log("waiting for the retry tool to stop its server...")
            alive = not wait_child(child, a.tool_grace)
        else:
            log("stopping the retry tool and its server...")
        if alive:
            try:
                child.send_signal(signal.SIGINT)
            except OSError:
                pass
            alive = not wait_child(child, a.tool_stop_wait)
        if alive:
            log("THE RETRY TOOL (pid %d) IS STILL RUNNING, and Ctrl-C in this window no longer reaches it." % child.pid)
            log("    Stop it from any Terminal window with:  kill -TERM %d" % child.pid)
            log("    Its server runs as root and may be left behind. Check with:  sudo lsof -nP -iTCP:443 -sTCP:LISTEN -iUDP:53")
            log("    and stop a leftover with:  sudo kill -INT <pid>")
    if child is not None and child.returncode is not None and child.returncode < 0:
        log("the retry tool was killed (signal %d): its server may still be running as root." % -child.returncode)
        log("    Check with:  sudo lsof -nP -iTCP:443 -sTCP:LISTEN -iUDP:53   and stop a leftover with:  sudo kill -INT <pid>")

    if st.kstuff == "no" and st.hen == "no":
        log("SUMMARY: nothing was sent to the console.")
    if st.kstuff == "sent":
        log("SUMMARY: kstuff was sent once.")
    elif st.kstuff == "part":
        log("SUMMARY: the kstuff send was CUT OFF: part or all of the file went out.")
        log("    Do NOT send it again in this boot (no --skip-exploit). Turn the console off from the menu first.")
    if st.hen == "sent":
        log("SUMMARY: the HEN loader was sent once.")
    elif st.hen == "part":
        log("SUMMARY: the HEN loader send was CUT OFF: part or all of the file went out.")
        log("    Do NOT send it again in this boot. Turn the console off from the menu before the next try.")
    elif st.kstuff != "no" and a.hen != "no":
        log("SUMMARY: the HEN loader was not sent.")

    if st.kstuff != "no" or st.hen != "no" or code in (5, 6):
        log("If the console is still on: Turn Off PS5 from the menu (not Rest Mode).")
    elif ctx["jb"] or ctx["loader"]:
        log("The console is still jailbroken and nothing was sent: to go on, run this script again with")
        log("    --skip-exploit added. Do not open User's Guide again and do not press Load HEN.")
    log("done.")
    try:
        log.f.close()
    except OSError:
        pass
    return code


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", required=True, help="the console's IP address (a literal; no DNS lookup)")
    ap.add_argument("--my-ip", default=None,
                    help="this computer's address on the same network (default: found from the route to the console)")
    ap.add_argument("--port", type=int, default=9021)
    ap.add_argument("--hen", choices=("ask", "auto", "no"), default="ask",
                    help="ask (default): the typed word hen loads the fixed HEN after kstuff is ready; "
                         "auto: no question; no: never")
    ap.add_argument("--skip-exploit", action="store_true",
                    help="the console is already jailbroken in this boot (no HEN, no kstuff yet): only send")
    ap.add_argument("--settle", type=float, default=5.0,
                    help="seconds between JAILBREAK OK and the kstuff send (default 5)")
    ap.add_argument("--connect-wait", type=float, default=60.0,
                    help="how long to keep trying to reach the loader before giving up, nothing sent (default 60)")
    ap.add_argument("--listen", type=int, default=0,
                    help="end this many seconds after the kstuff send instead of waiting for the console to go off")
    ap.add_argument("--max-misses", type=int, default=50, help="passed to the retry tool")
    ap.add_argument("--no-leak-retry", action="store_true",
                    help="do not pass --retry-leak-miss to the retry tool (it then stops after a miss that got a leak)")
    ap.add_argument("--pin", type=Path, default=PIN_FILE, help=argparse.SUPPRESS)
    ap.add_argument("--tool", type=Path, default=TOOL, help=argparse.SUPPRESS)
    ap.add_argument("--status-log", type=Path, default=STATUS_LOG, help=argparse.SUPPRESS)
    ap.add_argument("--hen-ports", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--log-dir", type=Path, default=LOG_DIR, help=argparse.SUPPRESS)
    ap.add_argument("--quiet-probe-after", type=float, default=250.0, help=argparse.SUPPRESS)
    ap.add_argument("--probe-every", type=float, default=30.0, help=argparse.SUPPRESS)
    ap.add_argument("--hen-up-wait", type=float, default=60.0, help=argparse.SUPPRESS)
    ap.add_argument("--log-first-wait", type=float, default=90.0, help=argparse.SUPPRESS)
    ap.add_argument("--log-gone-after", type=float, default=30.0, help=argparse.SUPPRESS)
    ap.add_argument("--hen-connect-wait", type=float, default=20.0, help=argparse.SUPPRESS)
    ap.add_argument("--tool-grace", type=float, default=15.0, help=argparse.SUPPRESS)
    ap.add_argument("--tool-stop-wait", type=float, default=30.0, help=argparse.SUPPRESS)
    ap.add_argument("--note-wait", type=float, default=20.0, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.my_ip:
        try:
            ipaddress.IPv4Address(a.my_ip)
        except ValueError:
            ap.error("--my-ip must be an IPv4 address like 192.168.1.20")
    for sig in (signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM)):     # until the flow sets its own handlers: end like Ctrl-C
        signal.signal(sig, signal.default_int_handler)

    def refuse(msg, code=2):
        print("REFUSED, nothing started, nothing sent: " + msg, file=sys.stderr)
        return code

    try:
        ip = ipaddress.ip_address(a.host)
    except ValueError:
        return refuse("--host must be an IP address literal, got %r" % a.host)
    try:
        hen_ports = None if a.hen_ports is None else [int(p) for p in a.hen_ports.split(",") if p]
    except ValueError:
        return refuse("bad --hen-ports")
    if not 1 <= a.port <= 65535 or any(not 1 <= p <= 65535 for p in hen_ports or ()):
        return refuse("bad port")
    if (a.settle < 0 or a.connect_wait <= 0 or a.listen < 0 or not 1 <= a.max_misses <= 200
            or a.log_first_wait < 0 or a.log_gone_after <= 0):
        return refuse("bad number in the arguments")
    try:
        pins, kraken, extras = load_pins(a.pin, a.hen != "no")
        kdata = read_elf(*pins["kstuff"])
        hdata = read_elf(*pins["hen"]) if a.hen != "no" else None
    except (OSError, ValueError, KeyError, TypeError) as e:
        return refuse(str(e))
    ports_of_pin = hen_ports is None and bool(extras["ports"])
    if hen_ports is None:               # not given on the command line: the pin's own, else the old two
        hen_ports = extras["ports"] or list(DEFAULT_HEN_PORTS)
    if not a.skip_exploit:
        if not a.tool.is_file():
            return refuse("retry tool not found: %s" % a.tool)
        if not (kraken / "host.py").is_file():
            return refuse("the Kraken host folder is missing: %s" % kraken)

    # the state of this boot, before anything is started
    up, silent = hen_ports_state(ip, hen_ports)
    if up:
        return refuse("a HEN is already loaded in this boot (port %s answers). This kstuff must be loaded "
                      "BEFORE any HEN. Turn the console off from the menu, turn it on, and start again." % up, 5)
    if not a.skip_exploit and port_open(ip, a.port):
        return refuse("the console is already jailbroken in this boot (port %d answers). If kstuff was NOT "
                      "sent in this boot, run again with --skip-exploit. If it was, turn the console off "
                      "from the menu first." % a.port)

    try:
        a.log_dir.mkdir(exist_ok=True)
        log = Log(a.log_dir / ("run-%s-%d.log" % (time.strftime("%Y%m%d-%H%M%S"), os.getpid())))
    except OSError as e:
        return refuse("cannot create the log file: %s" % e)
    log("kstuff ELF: %s" % pins["kstuff"][0])
    log("    size %d bytes, sha256 %s (matches the pin)" % (len(kdata), pins["kstuff"][1]))
    if hdata is not None:
        log("HEN loader: %s" % pins["hen"][0])
        log("    size %d bytes, sha256 %s (matches the pin)" % (len(hdata), pins["hen"][1]))
    log("HEN mode: %s. Log of this run: %s" % (a.hen, log.path))
    if ports_of_pin:
        log("A HEN counts as up when one of the ports %s answers (the ports this pin names for its HEN)." % hen_ports)
    if silent:
        log("NOTE: the console gave no answer on port(s) %s (it normally refuses a closed port at once)." % silent)
        log("    Is it on and on the network?")

    st = Sent()
    ctx = {"child": None, "readers": [], "jb": False, "loader": False, "interrupted": False, "armed": True,
           "error": None}

    def on_signal(signum, frame):
        """Ctrl-C, kill or a closed window: the first one ends the flow; later ones cannot cut the ending short"""
        ctx["interrupted"] = True
        if ctx["armed"]:
            ctx["armed"] = False
            raise KeyboardInterrupt

    code, started = None, False
    while True:
        try:
            for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM)):
                signal.signal(sig, on_signal)
            if not started:
                started = True
                try:
                    extras["klog_path"] = log.path.with_name("klog-" + log.path.name.removeprefix("run-"))
                    code = flow(a, log, st, ctx, ip, hen_ports, kraken, kdata, hdata, extras)
                except Exception:
                    ctx["error"] = traceback.format_exc()
            ctx["armed"] = False
            return finish(log, st, ctx, code, a)
        except KeyboardInterrupt:       # a stop request: the flow is over (or never starts); the ending runs
            started = True
            ctx["interrupted"] = True


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:       # can only get here before the flow began
        try:        # unbuffered: a line left in sys.stderr's buffer would turn the exit code into 120
            os.write(2, b"REFUSED, nothing started, nothing sent: stopped during the first checks.\n")
        except OSError:
            pass
        sys.exit(130)
