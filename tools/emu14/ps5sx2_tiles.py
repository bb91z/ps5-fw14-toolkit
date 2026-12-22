#!/usr/bin/env python3
"""Switch PS5SX2's own "Home screen tile" feature on or off, over the FTP
server that nexHEN runs on port 2121.

  on      removes the switch /data/PCSX2/flags/gametile_off that our install
          put there, so a game can get its own tile on the PS5 home screen
  off     puts that switch back (tiles that exist stay until you take them
          off from inside PS5SX2)
  status  shows the switch, whether the helper answers, and the tiles it knows

Nothing else on the console is touched.

The helper of PS5SX2 reads the switch only once, when it starts (gametile.c,
gt_init), and it stays in memory until the console is powered off. So after
"on" in a boot in which PS5SX2 was already opened, the row "Home screen tile"
says "No helper" until the console was powered off fully, started and loaded
again, and PS5SX2 was opened (it starts its helper by itself). Then: a game's
options, Game options, Home screen tile. The tile shows up about half a
minute after you close PS5SX2.
"""
import argparse
import ftplib
import io
import sys
import time

FLAG = "/data/PCSX2/flags/gametile_off"
RESTART = ("The helper reads the switch only once, when it starts, and it started in this boot while tiles were off "
           "(or it is not running at all). Power the console off fully, start it and load everything again, "
           "then open PS5SX2: it starts its helper by itself, this time with tiles on.")
TILES = "/data/PCSX2/tiles"


def say(text):
    print(time.strftime("[%H:%M:%S] ") + text, flush=True)


def exists(ftp, path):
    try:
        ftp.size(path)
        return True
    except ftplib.all_errors:
        return False


def read(ftp, path, limit=65536):
    buf = io.BytesIO()
    try:
        ftp.retrbinary("RETR " + path, buf.write)
    except ftplib.all_errors:
        return None
    return buf.getvalue()[:limit].decode("utf-8", "replace")


def clean(text):
    return "".join(c if c == "\t" or 32 <= ord(c) < 127 or ord(c) > 159 else "?" for c in text)


def status(ftp):
    off = exists(ftp, FLAG)
    say("the off switch is %s" % ("THERE: tiles are off" if off else "not there: tiles are on"))
    alive = read(ftp, TILES + "/alive.txt")
    age = None
    if alive is None:
        say("the helper has written no alive.txt: its tile part is not running")
    else:
        parts = alive.split()
        age = int(time.time()) - int(parts[0]) if parts and parts[0].isdigit() else None
        if age is None:
            say("alive.txt is there but cannot be read")
        else:
            say("the helper last answered %d seconds ago%s" % (age, "" if -120 < age < 60 else " (over a minute, or the clocks differ: it may not be running)"))
    if not off and not (age is not None and -120 < age < 60):
        say('PS5SX2 shows "No helper" on the row Home screen tile. ' + RESTART)
    state = read(ftp, TILES + "/state.txt")
    rows = [r.split("\t") for r in (state or "").splitlines() if r.count("\t") >= 4]
    if not rows:
        say("no game tiles are listed")
    for r in rows:
        say("  tile %s | %s | %s" % (clean(r[0]), clean(r[3]), clean(r[4])))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("action", choices=("on", "off", "status"))
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=2121, help="the console's FTP server (nexHEN)")
    a = ap.parse_args()

    try:
        ftp = ftplib.FTP()
        ftp.connect(a.host, a.port, timeout=15)
        ftp.login()
        ftp.voidcmd("TYPE I")
    except ftplib.all_errors as e:
        say("REFUSED: no FTP server answers on %s:%d (%s). Nothing was changed." % (a.host, a.port, e))
        return 2

    try:
        if a.action == "on":
            if exists(ftp, FLAG):
                ftp.delete(FLAG)
                if exists(ftp, FLAG):
                    say("FAILED: the switch is still there. Nothing else was changed.")
                    return 4
                say("TILES ARE ON: the off switch was removed.")
            else:
                say("TILES ARE ON: the off switch was not there.")
            say("In PS5SX2: a game's options, Game options, Home screen tile (when that row does not say No helper).")
        elif a.action == "off":
            if not exists(ftp, FLAG):
                ftp.storbinary("STOR " + FLAG, io.BytesIO(b""))
            if not exists(ftp, FLAG):
                say("FAILED: the switch could not be written. Nothing else was changed.")
                return 4
            say("TILES ARE OFF: the off switch is in place.")
        status(ftp)
        ftp.quit()
    except ftplib.all_errors as e:
        say("THE CONNECTION WAS CUT (%s). Run it again." % e)
        return 4
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
