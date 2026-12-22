"""Mac keyboard bridge for a live chiaki-ng Remote Play stream.

The owner verifies Chiaki's keyboard mapping before starting unattended retries.
Only fixed menu keys are available to the retry controller.
"""

from __future__ import annotations

import argparse
import ctypes
import subprocess
from ipaddress import IPv4Address
import time


KEY_CODES = {
    "cross": 36,   # Return in chiaki-ng's default keyboard mapping
    "circle": 51,  # Backspace
    "left": 123,   # Left Arrow
    "up": 126,     # Up Arrow
}
PS5_IP = ""    # set by set_console_ip()


def set_console_ip(value: str) -> None:
    global PS5_IP
    PS5_IP = str(IPv4Address(value))


def _script(expected_pid: int) -> str:
    lines = [
        'tell application "System Events"',
        f'set targetApp to first application process whose unix id is {expected_pid}',
        'set targetName to name of targetApp',
        'if targetName is not "chiaki-ng" and targetName is not "chiaki" then',
        'error "Remote Play process is not Chiaki"',
        'end if',
        # Activate first: a full-screen Chiaki on another Space reports no
        # windows until macOS has switched to that Space.
        'repeat with activationAttempt from 1 to 20',
        'set frontmost of targetApp to true',
        'delay 0.25',
        'set frontApp to first application process whose frontmost is true',
        f'if (unix id of frontApp) is {expected_pid} and '
        '(count of windows of targetApp) is greater than 0 then exit repeat',
        'end repeat',
        'set frontApp to first application process whose frontmost is true',
        f'if (unix id of frontApp) is not {expected_pid} then',
        'error "Chiaki did not become the frontmost application"',
        'end if',
        'if (count of windows of targetApp) is less than 1 then',
        'error "Chiaki has no visible stream window"',
        'end if',
    ]
    lines.append('return (unix id of frontApp) as string')
    lines.append("end tell")
    return "\n".join(lines)


def _run(script: str) -> str:
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=12,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Chiaki keyboard bridge unavailable: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"Chiaki keyboard bridge refused input: {detail}")
    return result.stdout.strip()


def _stream_pid() -> int:
    try:
        result = subprocess.run(
            ["lsof", "-nP", f"-iTCP@{PS5_IP}:9295", "-sTCP:ESTABLISHED"],
            check=False, capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Cannot verify Chiaki stream: {exc}") from exc
    expected = f"->{PS5_IP}:9295 (ESTABLISHED)"
    pids = set()
    if result.returncode == 0:
        for line in result.stdout.splitlines()[1:]:
            parts = line.split()
            if (len(parts) >= 3 and parts[0].lower() in {"chiaki", "chiaki-ng"}
                    and parts[1].isdecimal() and expected in line):
                pids.add(int(parts[1]))
    if len(pids) != 1:
        raise RuntimeError("Chiaki has no established Remote Play stream to this PS5")
    return pids.pop()


def check_focus() -> int:
    """Bring the verified live Chiaki stream to the front, or fail closed."""
    pid = _stream_pid()
    output = _run(_script(pid))
    if output != str(pid):
        raise RuntimeError("Chiaki focus changed unexpectedly")
    return pid


def _load_graphics():
    """Resolve native event functions before any key is posted."""
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        cg.CGEventCreateKeyboardEvent.argtypes = (ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool)
        cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
        cg.CGEventPost.argtypes = (ctypes.c_uint32, ctypes.c_void_p)
        cg.CGEventPost.restype = None
        cf.CFRelease.argtypes = (ctypes.c_void_p,)
        cf.CFRelease.restype = None
        ax.AXIsProcessTrusted.argtypes = ()
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
    except (OSError, AttributeError) as exc:
        raise RuntimeError(f"CoreGraphics key events unavailable: {exc}") from exc
    return cg, cf, ax


def _post_held_key(key_code: int, duration_ms: int) -> None:
    cg, cf, ax = _load_graphics()
    if not ax.AXIsProcessTrusted():
        raise RuntimeError("Accessibility permission is required for held key events")
    down = cg.CGEventCreateKeyboardEvent(None, key_code, True)
    if not down:
        raise RuntimeError("Could not create key-down event")
    up = cg.CGEventCreateKeyboardEvent(None, key_code, False)
    if not up:
        cf.CFRelease(down)
        raise RuntimeError("Could not create key-up event")
    try:
        cg.CGEventPost(0, down)  # kCGHIDEventTap
        try:
            time.sleep(duration_ms / 1000)
        finally:
            cg.CGEventPost(0, up)
    finally:
        cf.CFRelease(down)
        cf.CFRelease(up)


def press(button: str, duration_ms: int = 100) -> None:
    """Send one bounded, held menu key to the verified Chiaki stream."""
    if button not in KEY_CODES:
        raise ValueError(f"Unsupported PS5 menu button: {button!r}")
    if not 50 <= duration_ms <= 500:
        raise ValueError("Button tap duration must be between 50 and 500 ms")
    pid = _stream_pid()
    output = _run(_script(pid))
    if output != str(pid):
        raise RuntimeError("Chiaki process changed during key press")
    if _stream_pid() != pid:
        raise RuntimeError("Chiaki Remote Play stream changed during key press")
    _post_held_key(KEY_CODES[button], duration_ms)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the Mac Chiaki keyboard bridge")
    parser.add_argument("--ps5", required=True)
    parser.add_argument("--delay", type=int, default=5)
    key_test = parser.add_mutually_exclusive_group()
    key_test.add_argument("--test-circle", action="store_true",
                          help="after the delay, send exactly one Circle tap")
    key_test.add_argument("--test-up", action="store_true",
                          help="after the delay, send exactly one Up tap")
    key_test.add_argument("--test-cross", action="store_true",
                          help="after the delay, send exactly one 180 ms Cross tap")
    args = parser.parse_args()
    set_console_ip(args.ps5)
    if not 1 <= args.delay <= 15:
        parser.error("--delay must be 1..15 seconds")
    print(f"Keep the Chiaki stream open; checking it in {args.delay} seconds", flush=True)
    time.sleep(args.delay)
    try:
        if args.test_circle:
            press("circle", duration_ms=180)
            print("Sent one 180 ms Circle tap to the live Chiaki stream", flush=True)
        elif args.test_up:
            press("up", duration_ms=180)
            print("Sent one 180 ms Up tap to the live Chiaki stream", flush=True)
        elif args.test_cross:
            press("cross", duration_ms=180)
            print("Sent one 180 ms Cross tap to the live Chiaki stream", flush=True)
        else:
            check_focus()
            print("Chiaki focus and Remote Play stream verified", flush=True)
    except RuntimeError as exc:
        print(f"Bridge check failed: {exc}", flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
