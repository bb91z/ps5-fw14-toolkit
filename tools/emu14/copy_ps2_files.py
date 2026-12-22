#!/usr/bin/env python3
"""Copy your own PS2 BIOS file and PS2 game images to the console for PS5SX2,
over the FTP server that nexHEN runs on port 2121.

  --bios FILE   goes to /data/PCSX2/bios/
  --game FILE   goes to /data/PCSX2/games/   (can be given several times)

It deletes nothing. A file that is already on the console with the same size
is skipped, so the command can be run again after a cut (a file that was cut
in the middle is copied again from its start).
"""
import argparse
import ftplib
import os
import sys
import time

BIOS_DIR = "/data/PCSX2/bios"
GAMES_DIR = "/data/PCSX2/games"
GAME_EXT = (".iso", ".chd", ".cso", ".zso")     # what PS5SX2's README lists
MB = 1 << 20


def say(text):
    print(time.strftime("[%H:%M:%S] ") + text, flush=True)


def plain_file(path):
    return os.path.isfile(path) and not os.path.islink(path)


def check_bios(path):
    """Return a reason for refusing the file, or None."""
    if not plain_file(path):
        return "it is not a file"
    size = os.path.getsize(path)
    if not 4 * MB <= size <= 8 * MB:
        return "a PS2 BIOS is 4 to 8 MB and this file is %d bytes" % size
    with open(path, "rb") as f:
        data = f.read()
    if b"RESET" not in data or b"ROMVER" not in data:
        return "it does not look like a PS2 BIOS (no ROM directory inside)"
    return None


def check_game(path):
    if not plain_file(path):
        return "it is not a file"
    if not path.lower().endswith(GAME_EXT):
        return "PS5SX2 plays %s files only" % ", ".join(GAME_EXT)
    if os.path.getsize(path) < MB:
        return "it is smaller than 1 MB"
    return None


def remote_size(ftp, path):
    try:
        return ftp.size(path)
    except ftplib.all_errors:
        return None


def make_dirs(ftp, path):
    parts = [p for p in path.split("/") if p]
    for i in range(1, len(parts) + 1):
        try:
            ftp.mkd("/" + "/".join(parts[:i]))
        except ftplib.all_errors:
            pass                # it is already there


def upload(ftp, src, dst):
    size = os.path.getsize(src)
    state = {"done": 0, "shown": time.monotonic(), "t0": time.monotonic()}

    def progress(block):
        state["done"] += len(block)
        now = time.monotonic()
        if now - state["shown"] >= 10:
            state["shown"] = now
            rate = state["done"] / max(now - state["t0"], 0.001)
            left = (size - state["done"]) / max(rate, 1)
            say("    %d%% (%d of %d MB, %.0f MB/s, about %d min left)" % (
                100 * state["done"] // max(size, 1), state["done"] // MB, size // MB, rate / MB, left // 60 + 1))

    with open(src, "rb") as f:
        ftp.storbinary("STOR " + dst, f, blocksize=1 << 18, callback=progress)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bios", help="your PS2 BIOS file (4 MB)")
    ap.add_argument("--game", action="append", default=[], help="a PS2 game image; can be repeated")
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=2121, help="the console's FTP server (nexHEN)")
    a = ap.parse_args()

    jobs = []                   # (local path, remote folder)
    if a.bios:
        jobs.append((a.bios, BIOS_DIR, check_bios))
    jobs += [(g, GAMES_DIR, check_game) for g in a.game]
    if not jobs:
        say("REFUSED: give --bios FILE and/or --game FILE. Nothing was copied.")
        return 2
    for src, _, check in jobs:
        try:
            why = check(src)
        except OSError as e:
            why = "it cannot be read (%s)" % e
        if why:
            say("REFUSED: %s: %s. Nothing was copied." % (os.path.basename(src), why))
            return 2

    try:
        ftp = ftplib.FTP()
        ftp.connect(a.host, a.port, timeout=60)
        ftp.login()
        ftp.voidcmd("TYPE I")
    except ftplib.all_errors as e:
        say("REFUSED: no FTP server answers on %s:%d (%s). Nothing was copied." % (a.host, a.port, e))
        say("Load kstuff and nexHEN first, then run this again.")
        return 2

    sent = skipped = 0
    try:
        for src, folder, _ in jobs:
            name = os.path.basename(src)
            dst = folder + "/" + name
            size = os.path.getsize(src)
            if remote_size(ftp, dst) == size:
                say("already there: %s" % dst)
                skipped += 1
                continue
            make_dirs(ftp, folder)
            say("copying %s (%d MB) to %s ..." % (name, size // MB, folder))
            upload(ftp, src, dst)
            got = remote_size(ftp, dst)
            if got is not None and got != size:
                say("THE COPY IS WRONG: %s is %d bytes on the console, %d here. Run this again." % (dst, got, size))
                return 4
            sent += 1
        ftp.quit()
    except ftplib.all_errors as e:
        say("THE COPY WAS CUT (%s). Run this again; finished files are skipped." % e)
        return 4

    say("DONE: %d copied, %d were already there." % (sent, skipped))
    say("Close PS5SX2 and open it again so that it sees the new files.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped by Ctrl-C. Run it again; finished files are skipped.")
        sys.exit(130)
