#!/usr/bin/env python3
"""Send ShadowMountPlus 1.7beta13 (the official file with one byte changed, see
make_retail14_patch.py: its 14.00 row is used although this console reports
itself as a TestKit) to the ELF
loader of a PS5 that already runs kstuff and nexHEN, then wait for its web
interface on port 10101.

It sends one file, once, to one port. It refuses when the file is not the
pinned one, when no ELF loader answers, or when ShadowMountPlus already answers
(unless --replace is given: the new copy then asks the running one to stop).
"""
import argparse
import hashlib
import os
import socket
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PAYLOAD = os.path.join(HERE, "shadowmountplus-1.7beta13-kit14.elf")
SHA256 = "80d44beb6cd5b4d9082a9aa5c62e594091d8a029b3082936025e338843f5f0bd"


def say(text):
    print(time.strftime("[%H:%M:%S] ") + text, flush=True)


def clean(text, limit=300):
    return "".join(c if " " <= c <= "~" else "?" for c in text)[:limit]


def api_up(host, port):
    """Return (answered, text). Any HTTP answer on the port counts as answered."""
    req = urllib.request.Request(
        "http://%s:%d/api/v1/version" % (host, port), data=b"{}",
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=4) as r:
            return True, clean(r.read(600).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return True, "HTTP %d" % e.code
    except (OSError, ValueError):
        return False, ""


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=9021, help="the console's ELF loader")
    ap.add_argument("--api-port", type=int, default=10101, help="ShadowMountPlus web interface")
    ap.add_argument("--wait", type=int, default=90, help="seconds to wait for the web interface")
    ap.add_argument("--replace", action="store_true",
                    help="send although ShadowMountPlus already answers; the new copy replaces the running one")
    ap.add_argument("--listen", type=int, default=25, help="seconds to keep reading its output after it is up")
    a = ap.parse_args()

    try:
        data = open(PAYLOAD, "rb").read()
    except OSError as e:
        say("REFUSED: cannot read %s (%s). Nothing was sent." % (PAYLOAD, e))
        return 2
    if hashlib.sha256(data).hexdigest() != SHA256:
        say("REFUSED: %s is not the pinned file. Nothing was sent." % PAYLOAD)
        return 2
    up, text = api_up(a.host, a.api_port)
    if up and not a.replace:
        say("ShadowMountPlus already answers at http://%s:%d/ : nothing was sent." % (a.host, a.api_port))
        if text:
            say("it says: " + text)
        return 0
    try:
        sock = socket.create_connection((a.host, a.port), timeout=5)
    except OSError as e:
        say("REFUSED: no ELF loader answers on %s:%d (%s). Nothing was sent." % (a.host, a.port, e))
        say("Load kstuff and nexHEN first, then run this again.")
        return 2

    say("sending %s (%d bytes) to %s:%d, once ..." % (os.path.basename(PAYLOAD), len(data), a.host, a.port))
    try:
        sock.sendall(data)
        sock.shutdown(socket.SHUT_WR)
    except OSError as e:
        say("THE SEND WAS CUT (%s). Do not send again in this boot before looking at the console." % e)
        return 4
    say("sent. Waiting up to %d seconds for the web interface ..." % a.wait)

    sock.settimeout(1.0)
    end = time.time() + a.wait
    open_, started, up_at, seen = True, False, 0.0, []
    while time.time() < end:
        if open_:
            try:
                got = sock.recv(4096)
                if got:
                    for line in got.decode("utf-8", "replace").splitlines():
                        if line.strip():
                            line = clean(line)
                            say("payload: " + line)
                            seen.append(line)
                            if "ShadowMount+ v" in line:
                                started = True
                else:
                    open_ = False
            except socket.timeout:
                pass
            except OSError:
                open_ = False
        else:
            time.sleep(1.0)
        if up_at:
            if time.time() >= up_at + a.listen or not open_:
                break
            continue
        if a.replace and not started and open_:
            continue            # the old copy may still be the one that answers
        up, text = api_up(a.host, a.api_port)
        if up:
            up_at = time.time()
            end = max(end, up_at + a.listen + 1)
            say("its web interface answers; reading its output for %d more seconds ..." % a.listen)
    sock.close()
    if not up_at:
        say("NO WEB INTERFACE after %d seconds. Do not send it again in this boot." % a.wait)
        say("A console notification 'kstuff not found; waiting' means it does not see this kstuff.")
        say("Its own log on the console: /data/shadowmount/debug.log (FTP, port 2121).")
        return 3

    say("SHADOWMOUNTPLUS IS UP. Its page: http://%s:%d/" % (a.host, a.api_port))
    text = "\n".join(seen)
    if "no offsets for kit" in text or "failed to install ShellCore hooks" in text or "hooks not installed" in text:
        say("RESULT: it runs, but its ShellCore hooks were NOT installed, so it cannot register titles.")
        return 5
    if "Register failed" in text or "bridge unavailable" in text:
        say("RESULT: it runs, but a title failed to register (see the lines above).")
        return 5
    say("RESULT: no hook or registration failure in its output. Look for the new tile on the home screen.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped by Ctrl-C.")
        sys.exit(130)
