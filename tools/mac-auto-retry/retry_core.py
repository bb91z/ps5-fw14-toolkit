"""Fail-closed decisions for the official PS5 14.00 server logs.

This module has no console, network, or UI access.  ``RetryState`` consumes
the text printed by ``easy_hen_server.py --verbose`` for one PS5 address;
``KrakenState`` (end of file) does the same for Kraken's ``host.py``.  The caller
owns button input and must call ``reset_for_next_attempt`` only after it has
finished a verified Circle/Cross retry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


_BEACON = re.compile(
    r"^\[(?P<time>(?:[0-2]\d):[0-5]\d:[0-5]\d)\] beacon "
    r"(?P<ip>\d{1,3}(?:\.\d{1,3}){3}) "
    r"(?P<tag>[A-Za-z][A-Za-z0-9_$]*)"
    r"(?: (?P<data>.*))?$"
)
_ALT_JX = re.compile(
    r"^\[(?:[0-2]\d):[0-5]\d:[0-5]\d\] beacon P756JX "
    r"(?P<ip>\d{1,3}(?:\.\d{1,3}){3}) "
)
_GET = re.compile(r"^\[LOG\] GET /document/en/ps5/")
_BEACON_PREFIX = re.compile(r"^\[(?:[0-2]\d):[0-5]\d:[0-5]\d\] beacon ")
_DECIMAL = re.compile(r"^[0-9]+$")


def _seconds_after(first: str, second: str) -> int:
    """Forward wall-clock seconds, including a verdict just before midnight."""
    if not first or not second:
        return 24 * 60 * 60
    def total(value: str) -> int:
        hour, minute, sec = (int(part) for part in value.split(":"))
        return hour * 3600 + minute * 60 + sec
    return (total(second) - total(first)) % (24 * 60 * 60)


class InvalidRecord(ValueError):
    """A record could not safely be used to authorize controller input."""


def _fields(data: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for part in data.split("|"):
        if "=" not in part:
            raise InvalidRecord("field without '='")
        key, value = part.split("=", 1)
        if not key or key in result:
            raise InvalidRecord("empty or repeated field key")
        result[key] = value
    return result


def _pid(data: str) -> int:
    fields = _fields(data)
    value = fields.get("pid", "")
    if not _DECIMAL.fullmatch(value):
        raise InvalidRecord("missing or nonnumeric pid")
    return int(value)


_CLEAN_MISS = {
    "leak": "none",
    "ready": "0",
    "hit": "-1",
    "rootOk": "0",
    "verifyOk": "0",
    "rootFinal": "0",
    "entryOk": "0",
    "cleanup": "8234",
    "rangeEnd": "8233",
    "phase": "cleanup",
    "err": "0",
}


_LATE_TAIL_TAGS = frozenset({"PC_PRE", "SETTER_RETURN", "POC_RESULT", "POC_ERRNO"})


@dataclass
class _Attempt:
    pid: int
    dollar: dict[str, str] | None = None
    done: bool = False


class RetryState:
    """Read easy-server lines and return ``clean_miss``, ``handoff`` or ``stop``.

    ``handoff`` and ``stop`` are permanent.  ``clean_miss`` remains latched
    until ``reset_for_next_attempt``.  Any page GET or non-LOG beacon received
    while latched produces ``stop`` so the caller cannot press on a new run.
    """

    def __init__(self, ps5_ip: str, allow_leak_miss: bool = False):
        self.ps5_ip = ps5_ip
        # Owner opt-in: a miss that got a leak (leak/ready set) but is clean in
        # every other field (hit=-1, no root, cleanup finished, err=0).
        self.allow_leak_miss = allow_leak_miss
        self.reason = ""
        self.miss_kind = "clean"
        self.pid: int | None = None
        self.saw_get = False
        self._attempt: _Attempt | None = None
        self._mode = "idle"
        self._previous_pid: int | None = None
        self._verdict_time = ""
        self._late_count = 0

    @property
    def mode(self) -> str:
        return self._mode

    def _stop(self, reason: str) -> str:
        self.reason = reason
        self._mode = "stop"
        return "stop"

    def _handoff(self, reason: str) -> str:
        self.reason = reason
        self._mode = "handoff"
        return "handoff"

    def reset_for_next_attempt(self) -> None:
        if self._mode != "clean_miss":
            raise RuntimeError("retry reset requires a completed clean miss")
        self._previous_pid = self.pid
        self._attempt = None
        self.pid = None
        self.saw_get = False
        self.reason = ""
        self._mode = "idle"
        self._verdict_time = ""
        self._late_count = 0

    def feed(self, line: str) -> str | None:
        line = line.rstrip("\r\n")
        if self._mode in ("stop", "handoff"):
            return None

        if _GET.match(line):
            if self._mode == "clean_miss":
                return self._stop("new Guide request after verdict, before retry")
            self.saw_get = True
            return None

        # The easy server prints a second diagnostic P756JX line with the tag
        # before the IP.  It is known, but it means execution progressed.
        alt = _ALT_JX.match(line)
        if alt:
            if alt.group("ip") != self.ps5_ip:
                return self._stop("foreign PS5 beacon")
            return self._handoff("P756JX progressed; waiting for server outcome")

        match = _BEACON.match(line)
        if match is None:
            if _BEACON_PREFIX.match(line):
                return self._stop("unrecognized beacon format")
            if "exploit missed on " in line and self.saw_get and (self._attempt is None or not self._attempt.dollar):
                return self._stop("easy server lacks verbose P756$ beacon")
            if "verdict " in line and " from " in line and self.saw_get and self._attempt is None:
                return self._stop("easy server lacks verbose VERDICT beacon")
            if "EXPLOIT OK on " in line or "sending bootstrapper" in line:
                return self._handoff("server reported exploit success")
            return None

        if match.group("ip") != self.ps5_ip:
            return self._stop("foreign PS5 beacon")
        tag = match.group("tag")
        data = match.group("data") or ""
        if self._mode == "clean_miss":
            if tag == "LOG":
                return None
            # Per-round beacons are separate HTTP requests and a few arrive
            # after VERDICT (seen live: PC_PRE mode=capture, SETTER_RETURN).
            # They belong to the finished attempt: a new one needs a page GET
            # first, and that still stops.  The caller waits for a quiet log.
            if (tag in _LATE_TAIL_TAGS and self._late_count < 20
                    and _seconds_after(self._verdict_time, match.group("time")) <= 10):
                self._late_count += 1
                return None
            return self._stop("beacon after verdict, before retry: " + tag)

        try:
            return self._handle_beacon(tag, data, match.group("time"))
        except InvalidRecord as exc:
            return self._stop(f"invalid {tag} record: {exc}")

    def _handle_beacon(self, tag: str, data: str, time: str) -> str | None:
        if tag == "LOG":
            return None
        if tag == "P756JX":
            return self._handoff("P756JX progressed; waiting for server outcome")
        if tag == "P756A":
            if self._attempt is not None:
                return self._stop("concurrent or duplicate P756A")
            pid = _pid(data)
            if self._previous_pid is not None and pid <= self._previous_pid:
                return self._stop("new WebContent pid did not advance")
            self._attempt = _Attempt(pid=pid)
            self.pid = pid
            self._mode = "active"
            return None
        if tag == "P756$":
            fields = _fields(data)
            if any(fields.get(k) == "1" for k in ("entryOk", "verifyOk", "rootFinal")):
                return self._handoff("P756$ reported success or entry")
            if self._attempt is None:
                return self._stop("P756$ without P756A")
            value = fields.get("pid", "")
            if not _DECIMAL.fullmatch(value) or int(value) != self._attempt.pid:
                return self._stop("P756$ pid differs from P756A")
            if self._attempt.dollar is not None:
                return self._stop("duplicate P756$")
            self._attempt.dollar = fields
            return None
        if tag == "POC_DONE":
            if self._attempt is None or self._attempt.dollar is None:
                return self._stop("POC_DONE before P756$")
            fields = _fields(data)
            if fields.get("round") != "143" or fields.get("rounds") != "144":
                return self._stop("unexpected POC_DONE round count")
            if self._attempt.done:
                return self._stop("duplicate POC_DONE")
            self._attempt.done = True
            return None
        if tag == "VERDICT":
            if self._attempt is None or self._attempt.dollar is None or not self._attempt.done:
                return self._stop("VERDICT before completed attempt")
            if not _DECIMAL.fullmatch(data) or int(data) != self._attempt.pid:
                return self._stop("VERDICT pid differs from P756A/P756$")
            fields = self._attempt.dollar
            missing = [k for k, v in _CLEAN_MISS.items() if fields.get(k) != v]
            if missing and self.allow_leak_miss and set(missing) <= {"leak", "ready"}:
                missing = []
            if missing:
                return self._stop("partial or uncertain miss: " + ",".join(
                    f"{key}={fields.get(key, '?')}" for key in missing))
            self.reason = "clean tail miss with completed verdict"
            self.miss_kind = "clean" if fields.get("leak") == "none" else "leak " + fields.get("leak", "?")
            self._mode = "clean_miss"
            self._verdict_time = time
            return "clean_miss"
        return None


# ---------------------------------------------------------------------------
# Kraken host.py log ("[LOG] beacon <tag> <data>", no time and no IP).
# Read from PS5-Kraken-Jailbreak 71c5977: host.py, src/main.js, src/native/
# boot.js and src/poc/payload.probe757.js.
# ---------------------------------------------------------------------------

_K_BEACON = re.compile(r"^\[LOG\] beacon (?P<tag>[A-Za-z][A-Za-z0-9_$#]*)(?: (?P<data>.*))?$")
# The Guide page itself; scripts, assets and /inkjet/status polls are not it.
_K_PAGE = re.compile(r"^\[LOG\] GET /document/en/ps5/(?:index\.html)?(?:\?\S*)? ")
_K_NO_PROGRESS = {
    "hit": "-1",
    "rootOk": "0",
    "verifyOk": "0",
    "rootFinal": "0",
    "entryOk": "0",
    "jxOk": "0",
    "phase": "cleanup",
}
_K_LATE_TAIL_TAGS = _LATE_TAIL_TAGS | {"POC_OUT"}


def kraken_success(data: str) -> bool:
    """The page's own success rule (payload.probe757.js okAll) on a P756$ record."""
    try:
        fields = _fields(data)
    except InvalidRecord:
        return False
    return all(fields.get(key) == "1" for key in ("ready", "verifyOk", "rootFinal", "jxOk"))


def _one(data: str, key: str) -> str:
    match = re.search(r"(?:^|\|)" + re.escape(key) + r"=([^|]*)", data)
    return match.group(1) if match else "?"


def kraken_wedge(data: str) -> str | None:
    """P756B data -> the power-cycle reason when the GPU submit failed, else None.

    README F.A.Q.: the GPU submit wedge after several attempts in one boot.
    Reopening the Guide does not clear it.
    """
    sub = _one(data, "sub")
    if data == "stopped" or sub in ("0", "?"):
        return None
    return (f"POWER-CYCLE NEEDED: GPU submit failed (sub={sub}, errno={_one(data, 'err')}); "
            "reopening the Guide does not clear it. "
            "Power the PS5 off and on from the PS menu, then start again")


class KrakenState:
    """RetryState's contract for Kraken's host.py; ``handoff`` means jailbroken.

    A miss is retried only when the finished P756$ shows no exploit progress
    and a completed fd cleanup.  The early-exit probe ends at a variable round,
    so POC_DONE round numbers and the cleanup fd numbers are not pinned.
    """

    def __init__(self, allow_leak_miss: bool = False):
        self.allow_leak_miss = allow_leak_miss
        self.reason = ""
        self.miss_kind = "clean"
        self.pid: int | None = None
        self.saw_get = False
        self._attempt: _Attempt | None = None
        self._mode = "idle"
        self._previous_pid: int | None = None
        self._late_count = 0

    @property
    def mode(self) -> str:
        return self._mode

    def _stop(self, reason: str) -> str:
        self.reason = reason
        self._mode = "stop"
        return "stop"

    def reset_for_next_attempt(self) -> None:
        if self._mode != "clean_miss":
            raise RuntimeError("retry reset requires a completed clean miss")
        self._previous_pid = self.pid
        self._attempt = None
        self.pid = None
        self.saw_get = False
        self.reason = ""
        self._mode = "idle"
        self._late_count = 0

    def feed(self, line: str) -> str | None:
        line = line.rstrip("\r\n")
        if self._mode in ("stop", "handoff"):
            return None
        if _K_PAGE.match(line):
            if self._mode == "clean_miss":
                return self._stop("new Guide request after verdict, before retry")
            self.saw_get = True
            return None
        match = _K_BEACON.match(line)
        if match is None:
            if line.startswith("[LOG] beacon "):
                return self._stop("unrecognized beacon format")
            return None
        tag = match.group("tag")
        data = match.group("data") or ""
        if tag == "LOG":
            return None
        if self._mode == "clean_miss":
            # Async per-round beacons of the finished attempt; the caller
            # still waits for a quiet log before any key.
            if tag in _K_LATE_TAIL_TAGS and self._late_count < 20:
                self._late_count += 1
                return None
            return self._stop("beacon after verdict, before retry: " + tag)
        try:
            return self._handle_beacon(tag, data)
        except InvalidRecord as exc:
            return self._stop(f"invalid {tag} record: {exc}")

    def _handle_beacon(self, tag: str, data: str) -> str | None:
        if tag == "P756A":
            if self._attempt is not None:
                return self._stop("concurrent or duplicate P756A")
            pid = _pid(data)
            if self._previous_pid is not None and pid <= self._previous_pid:
                return self._stop("new WebContent pid did not advance")
            self._attempt = _Attempt(pid=pid)
            self.pid = pid
            self._mode = "active"
            return None
        if tag == "P756B" and data != "stopped":
            if _one(data, "sub") == "?":
                return self._stop("invalid P756B record: no sub field")
            wedge = kraken_wedge(data)
            if wedge:
                return self._stop(wedge)
        if tag.startswith("P756") and data == "stopped":
            return self._stop(f"probe setup failed (it stopped itself at {tag})")
        if tag == "P756$":
            if self._attempt is None:
                return self._stop("P756$ without P756A")
            fields = _fields(data)
            value = fields.get("pid", "")
            if not _DECIMAL.fullmatch(value) or int(value) != self._attempt.pid:
                return self._stop("P756$ pid differs from P756A")
            if self._attempt.dollar is not None:
                return self._stop("duplicate P756$")
            self._attempt.dollar = fields
            if kraken_success(data):
                self.reason = "jailbreak complete: ready=1 verifyOk=1 rootFinal=1 jxOk=1"
                self._mode = "handoff"
                return "handoff"
            return None
        if tag == "POC_DONE":
            if self._attempt is None or self._attempt.dollar is None:
                return self._stop("POC_DONE before P756$")
            fields = _fields(data)
            if not all(_DECIMAL.fullmatch(fields.get(k, "")) for k in ("round", "rounds")):
                return self._stop("unexpected POC_DONE record")
            if self._attempt.done:
                return self._stop("duplicate POC_DONE")
            self._attempt.done = True
            return None
        if tag == "VERDICT":
            if self._attempt is None:
                return self._stop(f"page ended before the kernel probe started (VERDICT {data[:40]})")
            if self._attempt.dollar is None or not self._attempt.done:
                return self._stop("VERDICT before completed attempt")
            if not _DECIMAL.fullmatch(data) or int(data) != self._attempt.pid:
                return self._stop("VERDICT pid differs from P756A/P756$")
            fields = self._attempt.dollar
            progressed = [k for k, v in _K_NO_PROGRESS.items() if fields.get(k) != v]
            if progressed:
                return self._stop("exploit progressed but did not finish: " + ",".join(
                    f"{key}={fields.get(key, '?')}" for key in progressed))
            cleanup, end = fields.get("cleanup", ""), fields.get("rangeEnd", "")
            if not (_DECIMAL.fullmatch(cleanup) and _DECIMAL.fullmatch(end)
                    and int(end) > 0 and int(cleanup) == int(end) + 1):
                return self._stop(f"fd cleanup not finished: cleanup={cleanup or '?'},rangeEnd={end or '?'}")
            leak, ready = fields.get("leak", "?"), fields.get("ready", "?")
            if (leak, ready) != ("none", "0"):
                if not self.allow_leak_miss or leak in ("?", "", "n/a") or ready not in ("0", "1"):
                    return self._stop(f"partial or uncertain miss: leak={leak},ready={ready}")
            self.reason = "miss with completed verdict and cleanup"
            self.miss_kind = "clean" if (leak, ready) == ("none", "0") else "leak " + leak
            self._mode = "clean_miss"
            return "clean_miss"
        return None
