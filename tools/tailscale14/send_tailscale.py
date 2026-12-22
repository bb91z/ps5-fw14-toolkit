#!/usr/bin/env python3
"""Send the Tailscale payload (ps5-tailscale 0.7.6, rebuilt here with
ps5-payload-sdk 0.50 so that it knows firmware 14.00) to the ELF loader of a
PS5 that already runs kstuff and nexHEN, then wait for its status page.

It sends one file, once, to one port. It refuses when the file is not the
pinned one, when no ELF loader answers, or when Tailscale already answers.
"""
import argparse
import hashlib
import os
import socket
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PAYLOAD = os.path.join(HERE, "tailscale-0.7.6-fw14.elf")
SHA256 = "4a54576c9817edd4ce57de4995c59a959da4a8258474b41ffe9b3e516306b97d"


def say(text):
    print(time.strftime("[%H:%M:%S] ") + text, flush=True)


def answers(host, port, timeout=3.0):
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except OSError:
        return False


def page_up(host, port):
    try:
        with urllib.request.urlopen("http://%s:%d/" % (host, port), timeout=4) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code          # the page answered (for example asks for a password)
    except (OSError, ValueError):
        return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=9021, help="the console's ELF loader")
    ap.add_argument("--page-port", type=int, default=8090, help="Tailscale's status page")
    ap.add_argument("--wait", type=int, default=90, help="seconds to wait for the status page")
    ap.add_argument("--again", action="store_true",
                    help="send even though Tailscale already answers (it replaces the running copy)")
    a = ap.parse_args()

    try:
        data = open(PAYLOAD, "rb").read()
    except OSError as e:
        say("REFUSED: cannot read %s (%s). Nothing was sent." % (PAYLOAD, e))
        return 2
    if hashlib.sha256(data).hexdigest() != SHA256:
        say("REFUSED: %s is not the pinned file. Nothing was sent." % PAYLOAD)
        return 2
    if page_up(a.host, a.page_port) and not a.again:
        say("Tailscale already answers at http://%s:%d/ : nothing was sent." % (a.host, a.page_port))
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
    say("sent. Waiting up to %d seconds for the status page ..." % a.wait)

    sock.settimeout(1.0)
    end = time.time() + a.wait
    open_ = True
    while time.time() < end:
        if open_:
            try:
                got = sock.recv(4096)
                if got:
                    for line in got.decode("utf-8", "replace").splitlines():
                        text = "".join(c if " " <= c <= "~" else "?" for c in line)[:300]
                        if text.strip():
                            say("payload: " + text)
                else:
                    open_ = False
            except socket.timeout:
                pass
            except OSError:
                open_ = False
        else:
            time.sleep(1.0)
        if page_up(a.host, a.page_port):
            sock.close()
            say("TAILSCALE IS UP. Open http://%s:%d/ on this Mac or on a phone, and log in." % (a.host, a.page_port))
            say("Then, under Settings on that page: set a password, and set who may connect to your own devices only.")
            return 0
    sock.close()
    say("NO STATUS PAGE after %d seconds. Do not send it again in this boot." % a.wait)
    say("If the console showed a 'Tailscale did not start' notification, its text is the reason.")
    say("The payload's own log on the console: /data/tailscale/launcher.log (FTP, port 2121).")
    return 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped by Ctrl-C.")
        sys.exit(130)
