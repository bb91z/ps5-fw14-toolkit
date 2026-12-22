#!/usr/bin/env python3
"""Copy a PS3 game of yours to the console for Kong3 (the PS3 emulator), over
the FTP server that nexHEN runs on port 2121.

  --game PATH   a game folder (the one that holds PS3_GAME and PS3_DISC.SFB)
                or an .iso file; can be given several times

Each game goes to /data/homebrew/PPSA99200/rpcs3/games/<its own name>.
It deletes nothing. Files that are already on the console with the same size
are skipped, so the command can be run again after a cut. PARAM.SFO goes
last, so that a half-copied game does not show up in the game list.
"""
import argparse
import ftplib
import os
import sys
import time

GAMES_DIR = "/data/homebrew/PPSA99200/rpcs3/games"
LAST = "PS3_GAME/PARAM.SFO"
MB = 1 << 20


def say(text):
    print(time.strftime("[%H:%M:%S] ") + text, flush=True)


def plan_game(path):
    """Return (list of (local file, remote path, size), None) or (None, reason)."""
    path = path.rstrip("/")
    name = os.path.basename(path)
    if os.path.islink(path):
        return None, "it is a link"
    if os.path.isfile(path):
        if not name.lower().endswith(".iso"):
            return None, "a single file must be an .iso"
        if os.path.getsize(path) < MB:
            return None, "it is smaller than 1 MB"
        return [(path, GAMES_DIR + "/" + name, os.path.getsize(path))], None
    if not os.path.isdir(path):
        return None, "it is not there"
    sfo = os.path.join(path, "PS3_GAME", "PARAM.SFO")
    if not os.path.isfile(sfo):
        return None, "there is no PS3_GAME/PARAM.SFO inside it (give the folder that holds PS3_GAME)"
    with open(sfo, "rb") as f:
        if f.read(4) != b"\0PSF":
            return None, "its PARAM.SFO is not a PS3 one"
    jobs = []
    for base, dirs, names in os.walk(path):
        dirs.sort()
        for n in sorted(names):
            full = os.path.join(base, n)
            if n == ".DS_Store":
                continue        # the Mac's own folder note
            if os.path.islink(full) or not os.path.isfile(full):
                return None, "not a plain file: " + full
            rel = os.path.relpath(full, path).replace(os.sep, "/")
            jobs.append((full, GAMES_DIR + "/" + name + "/" + rel, os.path.getsize(full)))
    jobs.sort(key=lambda j: j[1].endswith("/" + LAST))      # PARAM.SFO last
    return jobs, None


def remote_size(ftp, path):
    try:
        return ftp.size(path)
    except ftplib.all_errors:
        return None


def make_dirs(ftp, path, made):
    parts = [p for p in path.split("/") if p]
    for i in range(1, len(parts) + 1):
        d = "/" + "/".join(parts[:i])
        if d in made:
            continue
        try:
            ftp.mkd(d)
        except ftplib.all_errors:
            pass                # it is already there
        made.add(d)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", action="append", default=[], help="a game folder or an .iso; can be repeated")
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=2121, help="the console's FTP server (nexHEN)")
    a = ap.parse_args()

    if not a.game:
        say("REFUSED: give --game PATH. Nothing was copied.")
        return 2
    jobs = []
    for g in a.game:
        try:
            part, why = plan_game(g)
        except OSError as e:
            part, why = None, "it cannot be read (%s)" % e
        if why:
            say("REFUSED: %s: %s. Nothing was copied." % (os.path.basename(g.rstrip("/")), why))
            return 2
        jobs += part

    try:
        ftp = ftplib.FTP()
        ftp.connect(a.host, a.port, timeout=60)
        ftp.login()
        ftp.voidcmd("TYPE I")
    except ftplib.all_errors as e:
        say("REFUSED: no FTP server answers on %s:%d (%s). Nothing was copied." % (a.host, a.port, e))
        say("Load kstuff and nexHEN first, then run this again.")
        return 2

    total = sum(size for _, _, size in jobs)
    say("copying up to %d files (%d MB) to %s:%d ..." % (len(jobs), total // MB, a.host, a.port))
    st = {"done": 0, "fresh": 0, "shown": time.monotonic(), "t0": time.monotonic()}

    def progress(block):
        st["done"] += len(block)
        st["fresh"] += len(block)
        now = time.monotonic()
        if now - st["shown"] >= 10:
            st["shown"] = now
            rate = st["fresh"] / max(now - st["t0"], 0.001)
            say("  %d%% (%d of %d MB, %.0f MB/s, about %d min left)" % (
                100 * st["done"] // max(total, 1), st["done"] // MB, total // MB, rate / MB,
                (total - st["done"]) / max(rate, 1) // 60 + 1))

    made, sent, skipped, unsure = set(), 0, 0, 0
    try:
        for src, dst, size in jobs:
            if remote_size(ftp, dst) == size:
                skipped += 1
                st["done"] += size
                continue
            make_dirs(ftp, dst.rsplit("/", 1)[0], made)
            with open(src, "rb") as f:
                ftp.storbinary("STOR " + dst, f, blocksize=1 << 18, callback=progress)
            got = remote_size(ftp, dst)
            if got is None:
                unsure += 1
            elif got != size:
                say("THE COPY IS WRONG: %s is %d bytes on the console, %d here. Run this again." % (dst, got, size))
                return 4
            sent += 1
        ftp.quit()
    except ftplib.all_errors as e:
        say("THE COPY WAS CUT (%s) after %d MB. Run this again; finished files are skipped." % (e, st["done"] // MB))
        return 4

    say("DONE: %d files copied, %d were already there." % (sent, skipped))
    if unsure:
        say("The server did not report sizes for %d files, so those were not checked." % unsure)
    say("Close Kong3 and open it again so that it sees the game.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped by Ctrl-C. Run it again; finished files are skipped.")
        sys.exit(130)
