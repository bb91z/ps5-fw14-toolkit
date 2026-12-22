#!/usr/bin/env python3
"""Copy the PS2 emulator PS5SX2 2.62 to the console over the FTP server that
nexHEN runs on port 2121, set up for playing disc images only.

What goes where:
  /data/homebrew/PPSA99203/   the app (official files), with the helper that was
                              rebuilt here for firmware 14.00 in place of the
                              official PS5SXHelper.elf, and without the official
                              PS5SX2Installer.elf (so no session logs are sent out)
  /data/PCSX2/resources/      the app's data files (official)
  /data/PCSX2/flags/          the 15 official switches, plus switches that turn
                              off the helper's physical-disc and tile features
  /data/PCSX2/                the official default settings, only where missing
  /data/PCSX2/bios, games ... empty folders for your own BIOS and disc images

It deletes nothing and never replaces your settings, BIOS, games or saves.
Files that are already there with the right size are skipped, so it can be
run again after a cut. eboot.bin goes last, so that a half-copied folder is
not picked up by ShadowMountPlus.
"""
import argparse
import ftplib
import hashlib
import io
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
ZIP = os.path.join(BASE, "upstream-emu", "ps5sx2-2.62", "unzipped", "PS5SX2-vk-285-355")
HELPER = os.path.join(BASE, "emu14-build", "ps5sx2", "out", "PS5SXHelper-no-data-mount-fw14.elf")
PINS = {
    os.path.join(ZIP, "PPSA99203", "eboot.bin"):
        "681cfb88b982933c2a33ec842dacfc338bea364357eec972c9bd54be977e352f",
    HELPER: "d44eb36388d1ccf2fc512b35858934aa15f5f38559b4f0fe592fc3325873b138",
}
APP = "/data/homebrew/PPSA99203"
DATA = "/data/PCSX2"
NOT_COPIED = ("PS5SX2Installer.elf",)
LAST = ("sce_sys/param.json", "eboot.bin")
# Switches (empty files) that keep the helper to the one job needed here,
# giving the app access to /data: no drive polling, no disc watcher, no game
# or disc tiles, no staged copies of the app, no change to ShadowMountPlus's
# settings, no writes to the console's app database; and in the app: no log
# sender, no update check.
OFF_SWITCHES = ("kp_nodrive", "kp_nowatcher", "gametile_off", "disctile_nowarm",
                "disctile_smnotify", "disctile_nobadge", "disctile_nohide",
                "disctile_nopurge", "logger_noautoload", "noupdatecheck")
FOLDERS = ("bios", "games", "logs", "memcards", "savestates")


def say(text):
    print(time.strftime("[%H:%M:%S] ") + text, flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def tree(top):
    out = []
    for base, dirs, names in os.walk(top):
        dirs.sort()
        for name in sorted(names):
            full = os.path.join(base, name)
            if os.path.islink(full) or not os.path.isfile(full):
                raise ValueError("not a plain file: " + full)
            out.append(os.path.relpath(full, top).replace(os.sep, "/"))
    return out


def plan():
    """Return a list of (local path or None for an empty file, remote path, rule).
    rule: 'same' = copy unless the same size is there; 'new' = copy only if missing."""
    jobs = []
    for rel in tree(os.path.join(ZIP, "PCSX2")):
        local = os.path.join(ZIP, "PCSX2", rel)
        top = rel.split("/", 1)[0]
        rule = "same" if top in ("resources", "flags") else "new"
        jobs.append((local, DATA + "/" + rel, rule))
    for name in OFF_SWITCHES:
        jobs.append((None, DATA + "/flags/" + name, "new"))
    jobs.append((None, "/data/PS5SX2-Installer/no-log-upload", "new"))
    app = [rel for rel in tree(os.path.join(ZIP, "PPSA99203")) if rel not in NOT_COPIED]
    app.sort(key=lambda rel: (LAST.index(rel) if rel in LAST else -1, rel))
    for rel in app:
        local = HELPER if rel == "PS5SXHelper.elf" else os.path.join(ZIP, "PPSA99203", rel)
        jobs.append((local, APP + "/" + rel, "same"))
    return jobs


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
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=2121, help="the console's FTP server (nexHEN)")
    a = ap.parse_args()

    try:
        jobs = plan()
        for path, want in PINS.items():
            if sha256(path) != want:
                say("REFUSED: %s is not the pinned file. Nothing was copied." % os.path.basename(path))
                return 2
    except (OSError, ValueError) as e:
        say("REFUSED: cannot read the PS5SX2 files (%s). Nothing was copied." % e)
        return 2
    if len(jobs) != 75:
        say("REFUSED: %d files to copy, expected 75. Nothing was copied." % len(jobs))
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

    total = sum(os.path.getsize(src) for src, _, _ in jobs if src)
    say("copying up to %d files (%d MB) to %s:%d ..." % (len(jobs), total >> 20, a.host, a.port))
    made, sent, skipped, kept, unsure, done = set(), 0, 0, 0, 0, 0
    try:
        for name in FOLDERS:
            make_dirs(ftp, DATA + "/" + name, made)
        for src, dst, rule in jobs:
            size = os.path.getsize(src) if src else 0
            there = remote_size(ftp, dst)
            if there == size:
                skipped += 1
            elif rule == "new" and there is not None:
                kept += 1       # yours: a settings file that is already there
            else:
                make_dirs(ftp, dst.rsplit("/", 1)[0], made)
                if size >= 20 << 20:
                    say("  %s (%d MB) ..." % (dst.rsplit("/", 1)[1], size >> 20))
                with (open(src, "rb") if src else io.BytesIO(b"")) as f:
                    ftp.storbinary("STOR " + dst, f, blocksize=1 << 16)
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

    say("DONE: %d files copied, %d were already there, %d of your own settings files were left as they are." % (sent, skipped, kept))
    if unsure:
        say("The server did not report sizes for %d files, so those were not checked." % unsure)
    say("Your PS2 BIOS goes in %s/bios and your disc images in %s/games." % (DATA, DATA))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped by Ctrl-C. Run it again; finished files are skipped.")
        sys.exit(130)
