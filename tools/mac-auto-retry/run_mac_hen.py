#!/usr/bin/env python3
"""One-terminal Mac host and hands-free retry loop for the pinned tester-tools tag.

The original easy_hen_server.py, probe757 and bootstrapper remain byte-for-byte
unchanged. The owner opens User's Guide once after this command says READY;
after each confirmed clean miss the tool closes and reopens the Guide through
the Chiaki-ng window, until HEN READY or the miss cap.

``--kraken DIR`` runs Kraken's host.py from a working copy instead, jailbreak
only: no HEN is requested and this tool sends nothing to the console.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import sys
import threading
import time

from ps5_bridge import check_focus, press, set_console_ip
from retry_core import KrakenState, RetryState, kraken_success, kraken_wedge


DEFAULT_REPO = Path(__file__).resolve().parent / "not-included" / "PS5-14.00-Tester-Tools"
PINNED = {
    "easy_hen_server.py": "040f146d0b184ec879790a7185fd6023d2811b7c4784510d0dfd8ab6b28a2d89",
    "document/en/ps5/index.html": "d1e9f480275cc4f79e99dddb548f6a6e90550295e369114fe50592180c542ad6",
    "document/en/ps5/src/main.js": "3aacc92f8be89017e1e188435c01bd7c0219af6d9f8839305f905476ec6cfd0a",
    "document/en/ps5/src/poc/payload.probe757.js": "b7de0c736f5252f92e6a00e11f8b99508299a007a40a4cce6bbfcff2ac7c9b81",
    "document/en/ps5/src/firmware/calibration/14.00.js": "9b41fdad730249d0e06d0d37e9c3e99b8c5cc5505c547fa7c99fbcd70f67e520",
    "document/en/ps5/src/firmware/offsets/14.00.js": "3f59a4aa0391ebeaf9d24c70bd0b84a674dd8fc9bed47a67c1a972f6169bbbea",
    "artifacts/aniketoshen-1400/bootstrapper.elf": "d1486196b5eeaf7a92d00ab0e831f4a489cd2e4ddd7bea5d87e56ce6636befd8",
}
RELEASE_COMMIT = "1c5bc5867f446d3f444f3031262fb24b39e8c271"
# PS5-Kraken-Jailbreak 71c5977: host.py, scripts/fakedns.py, certs/localhost.pem
# and every file under document/ (21 files), see kraken_tree_digest().
KRAKEN_TREE_SHA256 = "71ad165544218a14b96ca7b6a788b22c760956affd7c1370c08b1f5d05b27be9"
KRAKEN_VERDICT_WAIT = 20.0  # seconds to wait for VERDICT after a successful P756$
PORT_SETTLE = 3.0          # seconds the ports get to free up after shutdown
# Reopen route after a clean miss: (button, hold ms, quiet seconds after).
# The log must stay silent during every wait; the last press launches the Guide.
# It is the owner's own manual route in the chiaki-ng window (2026-12-22):
# Backspace closes User's Guide, then Enter opens it again.
REOPEN_ROUTE: tuple[tuple[str, int, float], ...] = (
    ("circle", 180, 2.0),   # Backspace: close the finished Guide
    ("cross", 180, 0.0),    # Enter: reopen it in a fresh process
)
POST_VERDICT_QUIET = 1.0   # seconds of silent log before the first press
QUIET_LIMIT = 20.0         # give up if the log never goes silent
FOCUS_TRIES = 6            # bounded tries to bring Chiaki to the front
FOCUS_RETRY_WAIT = 5.0     # seconds between those tries, log still watched
MAX_MISSES_LIMIT = 200
HERE = Path(__file__).resolve().parent
NAVIGATION_READY = True    # Route validated live by the owner, 2026-12-22 09:01.
STATUS_LOG: Path | None = None


class HandoffDuringRetry(RuntimeError):
    """The server reported progress while the retry guard was draining logs."""


def say(message: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {message}"
    print(line, flush=True)
    if STATUS_LOG is not None:
        with STATUS_LOG.open("a", encoding="utf-8") as status:
            status.write(line + "\n")


def navigation_allowed(trial_mode: bool, trials_used: int) -> bool:
    """A trial may navigate once; the default remains fail-closed."""
    if trial_mode:
        return trials_used == 0
    return NAVIGATION_READY


def verify_pins(repo: Path) -> None:
    commit = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=False,
    )
    if commit.returncode or commit.stdout.strip() != RELEASE_COMMIT:
        raise RuntimeError("Tester-tools checkout is not the pinned release commit")
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True, text=True, check=False,
    )
    if status.returncode or status.stdout.strip():
        raise RuntimeError("Tester-tools tracked files are modified; refusing to run")
    for relative, expected in PINNED.items():
        path = repo / relative
        if not path.is_file():
            raise RuntimeError(f"Missing pinned release file: {path}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != expected:
            raise RuntimeError(f"Release file changed, refusing to run: {path}")


def kraken_tree_digest(root: Path) -> str:
    files = [root / "host.py", root / "scripts/fakedns.py", root / "certs/localhost.pem"]
    files += sorted(p for p in (root / "document").rglob("*")
                    if p.is_file() and not p.name.startswith("."))
    total = hashlib.sha256()
    for path in files:
        total.update(path.relative_to(root).as_posix().encode() + b"\0")
        total.update(hashlib.sha256(path.read_bytes()).digest())
    return total.hexdigest()


def verify_kraken_tree(root: Path) -> None:
    if (root / ".git").exists():
        raise RuntimeError("--kraken needs a working copy without .git, not the clone")
    if not (root / "host.py").is_file():
        raise RuntimeError(f"No host.py in {root}")
    if kraken_tree_digest(root) != KRAKEN_TREE_SHA256:
        raise RuntimeError("Kraken host or page files differ from the pinned 71c5977 tree; refusing to run")


def server_command(args: argparse.Namespace, repo: Path) -> list[str]:
    """The official server under sudo; the shell prints its PID, then execs it."""
    if args.kraken:
        # Jailbreak only.  --no-auto-hen makes host.py ignore every HEN request
        # (host.py start_auto_hen), so nothing is sent to TCP 9021.
        server = [str(repo / "host.py"), "--ip", args.host_ip, "--ps5", args.ps5,
                  "--auto-jailbreak", "--no-auto-hen"]
    else:
        server = [str(repo / "easy_hen_server.py"), "--ip", args.host_ip, "--verbose"]
    return ["sudo", "-n", "/bin/sh", "-c",
            'printf "HEN_SERVER_PID=%s\\n" "$$"; exec "$@"',
            "sh", sys.executable, "-u", *server]


def dns_listener_pids() -> list[int]:
    result = subprocess.run(
        ["sudo", "-n", "/usr/sbin/lsof", "-t", "-nP", "-iUDP:53"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"Cannot inspect UDP 53: {result.stderr.strip()}")
    values = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if any(not value.isdecimal() for value in values):
        raise RuntimeError("Unexpected UDP 53 listener identity")
    return sorted({int(value) for value in values})


def clear_own_orphan_dns(repo: Path, others: tuple[Path, ...] = ()) -> None:
    """Stop only an orphaned FakeDNS left by this tool's own server.

    ``others``: the other checkout this tool starts servers from, so a
    leftover of an easy-server run does not block a Kraken run.
    """
    pids = dns_listener_pids()
    if not pids:
        return
    expected = tuple(f" -u {root / 'scripts/fakedns.py'} -c /tmp/galberik_dns.conf -p 53"
                     for root in (repo, *others))
    for pid in pids:
        details = subprocess.run(
            ["sudo", "-n", "/bin/ps", "-p", str(pid),
             "-o", "ppid=", "-o", "user=", "-o", "command="],
            capture_output=True, text=True, check=False,
        )
        parts = details.stdout.strip().split(None, 2)
        if details.returncode or len(parts) != 3:
            raise RuntimeError(f"UDP 53 owner {pid} changed; inspect it manually")
        ppid, user, command = parts
        if ppid != "1" or user != "root" or not command.endswith(expected):
            raise RuntimeError(f"UDP 53 is held by an unrelated process {pid}; refusing to stop it")
        stopped = subprocess.run(
            ["sudo", "-n", "/bin/kill", "-TERM", str(pid)],
            capture_output=True, text=True, check=False,
        )
        if stopped.returncode:
            raise RuntimeError(f"Could not stop the confirmed orphan DNS PID {pid}")
        say(f"Stopped orphan FakeDNS PID {pid} left by an earlier run of this tool")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if not dns_listener_pids():
            return
        time.sleep(0.2)
    raise RuntimeError("UDP 53 is still occupied after stopping the orphan DNS process")


class ServerLines:
    def __init__(self, process: subprocess.Popen[str], log_path: Path):
        self.process = process
        self.items: queue.Queue[str] = queue.Queue()
        self.log_path = log_path
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self) -> None:
        assert self.process.stdout is not None
        with self.log_path.open("w", encoding="utf-8") as log:
            for line in self.process.stdout:
                log.write(line)
                log.flush()
                self.items.put(line)

    def take(self, timeout: float = 0.2) -> str | None:
        try:
            return self.items.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain(self) -> list[str]:
        lines = []
        while True:
            try:
                lines.append(self.items.get_nowait())
            except queue.Empty:
                return lines


def report_port_occupancy() -> None:
    """After shutdown: say so if the server's ports are still held.

    The server ran as root, and a plain lsof on macOS does not list root's
    sockets, so this asks through sudo (never prompts; says so if it cannot).
    """
    deadline = time.monotonic() + PORT_SETTLE   # the DNS child may need a moment to exit
    while True:
        notes = []
        for description, selector in (("UDP 53", ("-iUDP:53",)),
                                      ("TCP 443", ("-iTCP:443", "-sTCP:LISTEN"))):
            check = subprocess.run(
                ["sudo", "-n", "/usr/sbin/lsof", "-t", "-nP", *selector],
                capture_output=True, text=True, check=False,
            )
            pids = check.stdout.split()
            if pids:
                notes.append(f"{description} remains occupied after shutdown "
                             f"(PID {', '.join(pids)}); inspect before another run")
            elif check.returncode not in (0, 1) or check.stderr.strip():
                notes.append(f"Could not check {description} after shutdown (sudo expired?); "
                             "check it with sudo lsof before another run")
        if not notes or time.monotonic() >= deadline:
            break
        time.sleep(0.5)
    for note in notes:
        say(note)


def stop_server(process: subprocess.Popen[str], server_pid: int | None) -> None:
    if process.poll() is not None:
        report_port_occupancy()
        return
    # The shell prints its PID, then execs Python with the same PID.  Send the
    # interrupt as root so the official server can clean up its DNS child.
    signalled = False
    if server_pid is not None:
        result = subprocess.run(
            ["sudo", "-n", "/bin/kill", "-INT", str(server_pid)],
            capture_output=True, text=True, check=False,
        )
        signalled = result.returncode == 0
    if not signalled and process.poll() is not None:
        report_port_occupancy()
        return
    if not signalled and process.poll() is None:
        # sudo has the owner's real UID on macOS and may forward this signal.
        try:
            process.send_signal(signal.SIGINT)
            signalled = True
        except (OSError, PermissionError):
            pass
    if not signalled:
        say(f"Could not signal server PID {server_pid}; stop it manually with sudo kill -INT {server_pid}")
        return
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if server_pid is not None:
            subprocess.run(
                ["sudo", "-n", "/bin/kill", "-TERM", str(server_pid)],
                capture_output=True, text=True, check=False,
            )
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            say(f"Server did not stop; run sudo kill -TERM {server_pid} and check UDP 53/TCP 443")
            return
    report_port_occupancy()


_PAGE = re.compile(r"^\[LOG\] GET /document/en/ps5/(?:index\.html)?(?:\?\S*)? ")


def is_new_page(line: str) -> bool:
    """The Guide page itself, in either server's log (not scripts or polls)."""
    return _PAGE.match(line) is not None


def run(args: argparse.Namespace) -> int:
    global STATUS_LOG
    if args.kraken:
        repo = args.kraken.expanduser().resolve()
        verify_kraken_tree(repo)
    else:
        repo = args.repo.expanduser().resolve()
        verify_pins(repo)
    set_console_ip(args.ps5)
    if not 1 <= args.max_misses <= MAX_MISSES_LIMIT:
        raise RuntimeError(f"--max-misses must be 1..{MAX_MISSES_LIMIT}")
    if args.stop_file.exists():
        raise RuntimeError(f"Remove the existing stop file first: {args.stop_file}")
    args.log.parent.mkdir(parents=True, exist_ok=True)
    STATUS_LOG = HERE / "status-live.log"
    say("===== run start =====")
    # Keep the Mac and its display awake while this tool runs (ends with it).
    subprocess.Popen(["/usr/bin/caffeinate", "-dims", "-w", str(os.getpid())])

    say("Checking sudo for the official DNS/HTTPS server")
    if subprocess.run(["sudo", "-v"], check=False).returncode:
        raise RuntimeError("sudo authentication failed")
    if subprocess.run(["sudo", "-n", "true"], check=False).returncode:
        raise RuntimeError("sudo authentication is not reusable in this Terminal")
    clear_own_orphan_dns(repo, (DEFAULT_REPO,) if args.kraken else ())

    process = subprocess.Popen(
        server_command(args, repo), cwd=repo, text=True, bufsize=1,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    lines = ServerLines(process, args.log)
    server_pid: int | None = None
    serving = False
    try:
        serving_deadline = time.monotonic() + 30
        while time.monotonic() < serving_deadline:
            line = lines.take()
            if line and line.startswith("HEN_SERVER_PID="):
                value = line.strip().split("=", 1)[1]
                if not value.isdecimal():
                    raise RuntimeError("Official server PID preflight failed")
                server_pid = int(value)
            if line and args.kraken and line.startswith(f"[LOG] serving[{args.host_ip}]:443"):
                serving = True
            if line and not args.kraken and "HTTPS https://" in line and f"{args.host_ip}:443" in line:
                serving = True
            if serving and server_pid is not None:
                break
            if line and ("[LOG][ERR]" if args.kraken else "ERROR:") in line:
                raise RuntimeError(f"Official server failed: {line.strip()}")
            if process.poll() is not None:
                raise RuntimeError("Official server exited before serving")
        else:
            raise RuntimeError("Official server did not start within 30 seconds")

        say(f"READY; log: {args.log}; status: {STATUS_LOG}")
        if args.kraken:
            say("Kraken host, jailbreak only: no HEN; this tool sends nothing to the console")
        say("Open User's Guide once now: Enter (if it is already open: Backspace, then Enter)")
        say("Then keep the Chiaki-ng window visible and leave the keyboard alone")
        if args.navigation_trial:
            say("Navigation trial: one automatic Guide re-entry; no second retry")
        elif NAVIGATION_READY:
            say(f"Automatic retries: at most {args.max_misses} clean misses; Ctrl-C stops")
        else:
            say("Automatic Guide re-entry disabled until navigation is validated")
        try:
            code = watch(lines, process, args)
        except (RuntimeError, OSError, UnicodeError) as exc:
            say(f"AUTOMATION HALTED: {exc}")
            say("No more keys will be sent. The server stays up; Ctrl-C stops it.")
            code = monitor_only(lines, process, args.ps5, args.stop_file, bool(args.kraken))
        if code == 0:
            hold_server(process, args.stop_file)
        return code
    finally:
        # A second Ctrl-C must not cut the root server's shutdown short.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        stop_server(process, server_pid)


def watch(lines: ServerLines, process: subprocess.Popen[str],
          args: argparse.Namespace) -> int:
    """Follow the server log; reopen the Guide after each clean miss.

    Returns 0 after HEN READY.  Raises RuntimeError whenever the state is
    unclear, so the caller stops pressing and only keeps the server up.
    """
    if args.kraken:
        state = KrakenState(allow_leak_miss=args.retry_leak_miss)
    else:
        state = RetryState(args.ps5, allow_leak_miss=args.retry_leak_miss)
    total_deadline = time.monotonic() + args.total_minutes * 60
    attempt_started: float | None = None
    page_started: float | None = None
    next_page_deadline: float | None = None
    attempt = 0
    misses = 0
    navigation_trials = 0
    started = time.monotonic()
    sudo_refresh = time.monotonic() + 60
    while time.monotonic() < total_deadline:
        if args.stop_file.exists():
            raise RuntimeError("Stop file found; no further input")
        if process.poll() is not None:
            raise RuntimeError("Official server exited unexpectedly")
        if time.monotonic() >= sudo_refresh:
            check = subprocess.run(["sudo", "-n", "-v"], check=False)
            if check.returncode:
                raise RuntimeError("sudo credential expired; stopping before more controller input")
            sudo_refresh = time.monotonic() + 60
        line = lines.take()
        now = time.monotonic()
        if line is None:
            if attempt_started is not None and now - attempt_started > args.attempt_seconds:
                raise RuntimeError("Probe timed out; no controller input sent")
            if page_started is not None and state.pid is None and now - page_started > 120:
                raise RuntimeError("Page loaded without P756A; check --verbose and stop")
            if next_page_deadline is not None and now > next_page_deadline:
                raise RuntimeError("Guide did not reopen after the route; stopped")
            continue

        if is_new_page(line):
            page_started = now
            next_page_deadline = None
        event = state.feed(line)
        if state.pid is not None and attempt_started is None:
            attempt_started = now
            attempt += 1
            say(f"ATTEMPT {attempt} pid={state.pid} started")
        if event == "stop":
            raise RuntimeError(f"Retry stopped by log gate: {state.reason}")
        if event == "handoff" and args.kraken:
            say(f"ATTEMPT {attempt} pid={state.pid} result=EXPLOIT OK; controller input locked")
            seen = wait_verdict(lines)
            say(f"JAILBREAK OK pid={state.pid} after {misses} miss(es); nothing sent to the console; "
                "no more presses" + ("" if seen else " (VERDICT beacon not seen)"))
            return 0
        if event == "handoff":
            say(f"ATTEMPT {attempt} pid={state.pid} result=EXPLOIT PROGRESSED; controller input locked")
            wait_hen(lines, process, args.ps5, args.stop_file)
            say(f"HEN READY after {misses} miss(es); no more presses")
            return 0
        if event != "clean_miss":
            continue

        misses += 1
        say(f"ATTEMPT {attempt} pid={state.pid} result=MISS ({state.miss_kind}, hit=-1); "
            f"miss {misses}/{args.max_misses}, {(time.monotonic() - started) / 60:.0f} min")
        if not navigation_allowed(args.navigation_trial, navigation_trials):
            if args.navigation_trial:
                raise RuntimeError("One navigation trial already used; no second key sequence")
            raise RuntimeError("Guide re-entry navigation is not validated; no key sent")
        if misses >= args.max_misses:
            raise RuntimeError(f"Retry cap reached ({args.max_misses} misses)")
        try:
            retry_guide(lines, state, args.stop_file)
        except HandoffDuringRetry:
            say("Exploit progressed while preparing a retry; controller input locked")
            wait_hen(lines, process, args.ps5, args.stop_file)
            say(f"HEN READY after {misses} miss(es); no more presses")
            return 0
        navigation_trials += 1
        state.reset_for_next_attempt()
        attempt_started = None
        page_started = None
        next_page_deadline = time.monotonic() + 30
        say("Reopen route sent; waiting for a fresh Guide process")

    raise RuntimeError("Total time limit reached; no controller input sent")


def ensure_quiet(lines: ServerLines, state: RetryState, stop_file: Path,
                 seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if stop_file.exists():
            raise RuntimeError("Stop file found before key press")
        line = lines.take(timeout=min(0.1, max(0.01, end - time.monotonic())))
        if line is not None:
            event = state.feed(line)
            if event == "handoff":
                raise HandoffDuringRetry(state.reason)
            if event is not None:
                raise RuntimeError(f"Log changed before key press: {state.reason or event}")
    for line in lines.drain():
        event = state.feed(line)
        if event == "handoff":
            raise HandoffDuringRetry(state.reason)
        if event is not None:
            raise RuntimeError(f"Log changed before key press: {state.reason or event}")


def wait_quiet(lines: ServerLines, state: RetryState, stop_file: Path) -> None:
    """Wait until the server log has been silent for POST_VERDICT_QUIET.

    Late lines of the finished attempt restart the wait; a line that means a
    new attempt or exploit progress still stops, exactly as in ensure_quiet.
    """
    start = last = time.monotonic()
    while time.monotonic() - last < POST_VERDICT_QUIET:
        if time.monotonic() - start > QUIET_LIMIT:
            raise RuntimeError("Server log did not go quiet after the verdict")
        if stop_file.exists():
            raise RuntimeError("Stop file found before key press")
        line = lines.take(timeout=0.05)
        if line is None:
            continue
        last = time.monotonic()
        event = state.feed(line)
        if event == "handoff":
            raise HandoffDuringRetry(state.reason)
        if event is not None:
            raise RuntimeError(f"Log changed before key press: {state.reason or event}")


def focus_chiaki(lines: ServerLines, state: RetryState, stop_file: Path) -> None:
    """Bring Chiaki to the front; retry a bounded number of times, then halt."""
    for attempt in range(1, FOCUS_TRIES + 1):
        try:
            check_focus()
            return
        except RuntimeError as exc:
            if attempt == FOCUS_TRIES:
                raise
            say(f"Chiaki not ready (try {attempt}/{FOCUS_TRIES}): {exc}")
            ensure_quiet(lines, state, stop_file, FOCUS_RETRY_WAIT)


def retry_guide(lines: ServerLines, state: RetryState, stop_file: Path) -> None:
    """Send REOPEN_ROUTE; any log activity between presses stops the route."""
    wait_quiet(lines, state, stop_file)
    for button, hold_ms, settle in REOPEN_ROUTE:
        focus_chiaki(lines, state, stop_file)
        ensure_quiet(lines, state, stop_file, 0.01)
        say(f"Reopen: {button}")
        press(button, hold_ms)
        if settle:
            ensure_quiet(lines, state, stop_file, settle)


def route_only(args: argparse.Namespace) -> int:
    """Owner-approved check: send REOPEN_ROUTE once.  No server, no sudo.

    There is no log gate here, so the owner starts it only while the PS5 shows
    a finished miss in User's Guide.
    """
    global STATUS_LOG
    set_console_ip(args.ps5)
    STATUS_LOG = HERE / "status-live.log"
    say("===== route-only check: the reopen route once, in 5 seconds =====")
    time.sleep(5)
    for button, hold_ms, settle in REOPEN_ROUTE:
        check_focus()
        say(f"Reopen: {button}")
        press(button, hold_ms)
        time.sleep(settle)
    say("Route sent once; no more keys. Check that a new attempt starts.")
    return 0


def hold_server(process: subprocess.Popen[str], stop_file: Path) -> None:
    """After HEN READY: keep the official server up, send nothing, until Ctrl-C."""
    say("Done. The server stays up; Ctrl-C stops it.")
    try:
        while process.poll() is None and not stop_file.exists():
            subprocess.run(["sudo", "-n", "-v"], check=False)
            for _ in range(60):
                if process.poll() is not None or stop_file.exists():
                    break
                time.sleep(1)
    except KeyboardInterrupt:
        say("Ctrl-C: stopping the server")


def wait_verdict(lines: ServerLines) -> bool:
    """Kraken: let the finished page send VERDICT before reporting success."""
    end = time.monotonic() + KRAKEN_VERDICT_WAIT
    while time.monotonic() < end:
        line = lines.take()
        if line and line.startswith("[LOG] beacon VERDICT "):
            return True
    return False


def wait_hen(lines: ServerLines, process: subprocess.Popen[str], ps5: str,
             stop_file: Path) -> int:
    last_notice = time.monotonic()
    sudo_refresh = time.monotonic() + 60
    saw_ready = False
    while True:
        if stop_file.exists():
            raise RuntimeError("Owner stop file found during HEN handoff")
        if process.poll() is not None:
            raise RuntimeError("Server exited during bootstrapper send")
        if time.monotonic() >= sudo_refresh:
            if subprocess.run(["sudo", "-n", "-v"], check=False).returncode:
                say("sudo credential expired during handoff; server remains active")
            sudo_refresh = time.monotonic() + 60
        line = lines.take()
        if not line:
            if time.monotonic() - last_notice >= 60:
                say("Waiting for the official server's HEN result; controller input stays locked")
                last_notice = time.monotonic()
            continue
        if f"EXPLOIT OK on {ps5}" in line:
            say("EXPLOIT OK reported by the official server")
        if f"HEN READY on {ps5}" in line:
            saw_ready = True
            say("HEN READY reported by the official server; waiting for log close")
        if saw_ready and "log saved to " in line:
            return 0
        if ("FAILED: TCP 9021" in line or
                "bootstrapper finished without" in line or
                "AUTO-SEND ERROR" in line):
            raise RuntimeError(f"HEN handoff failed: {line.strip()}")


def monitor_only(lines: ServerLines, process: subprocess.Popen[str], ps5: str,
                 stop_file: Path, kraken: bool = False) -> int:
    """Keep serving an uncertain active page without any automatic key input."""
    last_notice = time.monotonic()
    sudo_refresh = time.monotonic() + 60
    saw_ready = False
    reported = False
    while True:
        if stop_file.exists():
            say("Owner stop file found; stopping the server")
            return 2
        if process.poll() is not None:
            say("Official server exited during monitor-only mode")
            return 2
        if time.monotonic() >= sudo_refresh:
            subprocess.run(["sudo", "-n", "-v"], check=False)
            sudo_refresh = time.monotonic() + 60
        line = lines.take()
        if line and kraken and not reported and line.startswith("[LOG] beacon P756$ "):
            if kraken_success(line.rstrip("\r\n").split(" ", 3)[3]):
                reported = True
                say("JAILBREAK OK seen while monitoring (the owner's own attempt); "
                    "no keys were sent by the tool")
        if line and kraken and line.startswith("[LOG] beacon P756B "):
            wedge = kraken_wedge(line.rstrip("\r\n").split(" ", 3)[3])
            if wedge:      # once per attempt: the probe sends P756B once
                say(f"AUTOMATION HALTED: {wedge} (seen while monitoring)")
        if line:
            if f"HEN READY on {ps5}" in line:
                saw_ready = True
                say("HEN READY reported while monitoring")
            if saw_ready and "log saved to " in line:
                return 0
            if "beacon " in line and " VERDICT " in line:
                say("Probe verdict received; automatic keys remain disabled")
        if time.monotonic() - last_notice >= 60:
            say("Monitor-only: waiting for owner Ctrl-C; no controller input")
            last_notice = time.monotonic()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO)
    parser.add_argument("--kraken", type=Path, default=None, metavar="DIR",
                        help="run Kraken's host.py from this working copy, jailbreak only "
                             "(--auto-jailbreak --no-auto-hen); no HEN, nothing sent to the console")
    parser.add_argument("--host-ip", required=True, help="this computer's address on the home network")
    parser.add_argument("--ps5", required=True, help="the console's address on the home network")
    parser.add_argument("--log", type=Path, default=None,
                        help="server log; default logs/host-<date>-<time>.log, one per run")
    parser.add_argument("--stop-file", type=Path, default=HERE / "STOP")
    parser.add_argument("--max-misses", type=int, default=50,
                        help=f"clean misses before the tool stops pressing (1..{MAX_MISSES_LIMIT})")
    parser.add_argument("--retry-leak-miss", action="store_true",
                        help="also reopen after a miss that got a leak but finished its cleanup")
    parser.add_argument("--navigation-trial", action="store_true",
                        help="one automatic Guide re-entry, then monitor only")
    parser.add_argument("--attempt-seconds", type=int, default=240)
    parser.add_argument("--total-minutes", type=int, default=240)
    parser.add_argument("--route-only", action="store_true",
                        help="send the reopen route once after 5 s; no server")
    args = parser.parse_args()
    if args.kraken is None and not args.route_only:
        parser.error("this copy runs with --kraken DIR only (the older server mode is not part of it)")
    if args.log is None:
        args.log = HERE / "logs" / f"host-{time.strftime('%Y%m%d-%H%M%S')}.log"
    try:
        if args.route_only:
            return route_only(args)
        return run(args)
    except (RuntimeError, OSError, UnicodeError, KeyboardInterrupt) as exc:
        say(f"STOPPED: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
