#!/usr/bin/env python3
"""Copy the Kong3 title (RPCS3 for PS5, v1.0.0-beta3, the official files,
unchanged) to /data/homebrew/PPSA99200 on the console, over the FTP server
that nexHEN runs on port 2121. Optionally also copy your PS3UPDAT.PUP.

It only writes inside /data/homebrew/PPSA99200. It deletes nothing. Files
that are already there with the right size are skipped, so it can be run
again after a cut. eboot.bin goes last, so that a half-copied folder is not
picked up by ShadowMountPlus.
"""
import argparse
import ftplib
import hashlib
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(os.path.dirname(HERE), "upstream-emu", "kong3-1.0.0-beta3",
                      "unzipped", "PPSA99200")
TARGET = "/data/homebrew/PPSA99200"
PINS = {
    "eboot.bin": "cb4b53b2b1f8b92941b3c7799dd80e76cb70284320677e17d18bb11fab5fe167",
    "rpcs3-code.bin": "47cc01608e02777260806e88a26cfdc4c3a12bf04c32558790ae4db0b0719905",
}
FILES = 144
LAST = ("sce_sys/param.json", "eboot.bin")


def say(text):
    print(time.strftime("[%H:%M:%S] ") + text, flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def local_files():
    out = []
    for base, dirs, names in os.walk(SOURCE):
        dirs.sort()
        for name in sorted(names):
            full = os.path.join(base, name)
            if os.path.islink(full) or not os.path.isfile(full):
                raise ValueError("not a plain file: " + full)
            out.append(os.path.relpath(full, SOURCE).replace(os.sep, "/"))
    out.sort(key=lambda rel: (LAST.index(rel) if rel in LAST else -1, rel))
    return out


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


def put(ftp, local, remote):
    with open(local, "rb") as f:
        ftp.storbinary("STOR " + remote, f, blocksize=1 << 16)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=2121, help="the console's FTP server (nexHEN)")
    ap.add_argument("--pup", help="full path of your PS3UPDAT.PUP (from Sony's PS3 update page)")
    a = ap.parse_args()

    try:
        files = local_files()
    except (OSError, ValueError) as e:
        say("REFUSED: cannot read the Kong3 folder (%s). Nothing was copied." % e)
        return 2
    if len(files) != FILES:
        say("REFUSED: the Kong3 folder has %d files, expected %d. Nothing was copied." % (len(files), FILES))
        return 2
    for name, want in PINS.items():
        if sha256(os.path.join(SOURCE, name)) != want:
            say("REFUSED: %s is not the pinned file. Nothing was copied." % name)
            return 2
    if a.pup:
        if not os.path.isfile(a.pup):
            say("REFUSED: no such file: %s. Nothing was copied." % a.pup)
            return 2
        with open(a.pup, "rb") as f:
            if f.read(8) != b"SCEUF\x00\x00\x00":
                say("REFUSED: %s is not a PS3 update file. Nothing was copied." % a.pup)
                return 2

    try:
        ftp = ftplib.FTP()
        ftp.connect(a.host, a.port, timeout=15)
        ftp.login()
        ftp.voidcmd("TYPE I")
    except ftplib.all_errors as e:
        say("REFUSED: no FTP server answers on %s:%d (%s). Nothing was copied." % (a.host, a.port, e))
        say("Load kstuff and nexHEN first, then run this again.")
        return 2

    jobs = [(os.path.join(SOURCE, rel), TARGET + "/" + rel) for rel in files]
    if a.pup:
        jobs.insert(len(jobs) - len(LAST), (a.pup, TARGET + "/PS3UPDAT.PUP"))
    total = sum(os.path.getsize(src) for src, _ in jobs)
    say("copying %d files (%d MB) to %s:%d%s ..." % (len(jobs), total >> 20, a.host, a.port, TARGET))

    made, done, sent, skipped, unsure = set(), 0, 0, 0, 0
    try:
        for src, dst in jobs:
            size = os.path.getsize(src)
            if remote_size(ftp, dst) == size:
                skipped += 1
            else:
                make_dirs(ftp, dst.rsplit("/", 1)[0], made)
                if size >= 20 << 20:
                    say("  %s (%d MB) ..." % (dst.rsplit("/", 1)[1], size >> 20))
                put(ftp, src, dst)
                got = remote_size(ftp, dst)
                if got is None:
                    unsure += 1
                elif got != size:
                    say("THE COPY IS WRONG: %s is %d bytes on the console, %d here. Run this again." % (dst, got, size))
                    return 4
                sent += 1
            done += size
        ftp.quit()
    except ftplib.all_errors as e:
        say("THE COPY WAS CUT (%s) after %d MB. Run this again; finished files are skipped." % (e, done >> 20))
        return 4

    say("DONE: %d files copied, %d were already there." % (sent, skipped))
    if unsure:
        say("The server did not report sizes for %d files, so those were not checked." % unsure)
    if not a.pup:
        say("PS3UPDAT.PUP was not copied. Without it the emulator cannot install the PS3 system files.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped by Ctrl-C. Run it again; finished files are skipped.")
        sys.exit(130)
