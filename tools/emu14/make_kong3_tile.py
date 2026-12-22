#!/usr/bin/env python3
"""Kong3 tiles, version 1: give ONE PS3 game its own tile on the PS5 home
screen, over the FTP server that nexHEN runs on port 2121.

A tile is a folder /data/homebrew/PPSA996nn/ that holds a copy of the official
Kong3 app, the game's name and picture, the game itself, the PS3 system
software file, and the one-line file rpcs3-boot.txt that makes Kong3 start
that game directly. ShadowMountPlus then registers it like any other title.

The game comes from one of two places:
  --game FOLDER           a game folder on this Mac (the one that holds PS3_GAME)
  --console-game NAME     a game that is already in Kong3's own games folder on
                          the console; it is MOVED into the tile (not copied)

  --pup FILE              Sony's PS3UPDAT.PUP (each tile installs its own copy);
                          without it, the copy that is already in Kong3's own
                          folder on the console is fetched and used
  --list                  show the tiles made so far

It deletes nothing. Finished files are skipped, so the same command can be
run again after a cut. eboot.bin goes last, so that ShadowMountPlus does not
pick up a half-made tile.
"""
import argparse
import ftplib
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(os.path.dirname(HERE), "upstream-emu", "kong3-1.0.0-beta3", "unzipped", "PPSA99200")
PINS = {
    "eboot.bin": "cb4b53b2b1f8b92941b3c7799dd80e76cb70284320677e17d18bb11fab5fe167",
    "rpcs3-code.bin": "47cc01608e02777260806e88a26cfdc4c3a12bf04c32558790ae4db0b0719905",
}
HOMEBREW = "/data/homebrew"
KONG_GAMES = HOMEBREW + "/PPSA99200/rpcs3/games"
KONG_PUP = HOMEBREW + "/PPSA99200/PS3UPDAT.PUP"
SLOTS = 100                     # PPSA99600 .. PPSA99699, a block of our own
MARKER = "kong3-tile.txt"
OWN = ("sce_sys/param.json", "sce_sys/icon0.png", "eboot.bin")    # made or sent at the end
MB = 1 << 20


def say(text):
    print(time.strftime("[%H:%M:%S] ") + text, flush=True)


class Refused(Exception):
    pass


# ---------------------------------------------------------------- local helpers

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(MB), b""):
            h.update(block)
    return h.hexdigest()


def tree(top):
    out = []
    for base, dirs, names in os.walk(top):
        dirs.sort()
        for n in sorted(names):
            full = os.path.join(base, n)
            if n == ".DS_Store":
                continue
            if os.path.islink(full) or not os.path.isfile(full):
                raise Refused("not a plain file: " + full)
            out.append(os.path.relpath(full, top).replace(os.sep, "/"))
    return out


def parse_sfo(data):
    """The text fields of a PS3 PARAM.SFO."""
    if data[:4] != b"\0PSF" or len(data) < 20:
        raise Refused("the game's PARAM.SFO is not a PS3 one")
    out = {}
    try:
        keys, vals, count = struct.unpack_from("<III", data, 8)
        for i in range(min(count, 256)):
            koff, fmt, length, _, doff = struct.unpack_from("<HHIII", data, 20 + 16 * i)
            end = data.index(b"\0", keys + koff)
            if fmt in (0x0004, 0x0204):
                out[data[keys + koff:end].decode("ascii", "replace")] = \
                    data[vals + doff:vals + doff + length].split(b"\0")[0].decode("utf-8", "replace")
    except (struct.error, ValueError):
        raise Refused("the game's PARAM.SFO is damaged")
    return out


def clean_title(text):
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return text[:96] or "PS3 game"


def png_shape(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">IIBB", data[16:26])      # width, height, depth, colour type


def make_icon(icon_png, work):
    """A 512x512 picture without transparency from the game's own ICON0.PNG,
    made with the Mac's built-in sips. None when it cannot be made."""
    if not icon_png or png_shape(icon_png) is None or not os.path.exists("/usr/bin/sips"):
        return None
    src, a, b, out = (os.path.join(work, n) for n in ("in.png", "a.jpg", "b.jpg", "icon0.png"))
    with open(src, "wb") as f:
        f.write(icon_png)
    steps = (["-s", "format", "jpeg", "-s", "formatOptions", "best", "-Z", "512", src, "--out", a],
             ["-p", "512", "512", "--padColor", "000000", a, "--out", b],
             ["-s", "format", "png", b, "--out", out])
    try:
        for step in steps:
            subprocess.run(["/usr/bin/sips"] + step, check=True, capture_output=True, timeout=60)
        with open(out, "rb") as f:
            data = f.read()
    except (OSError, subprocess.SubprocessError):
        return None
    return data if png_shape(data) == (512, 512, 8, 2) else None


def make_param(tid, title):
    with open(os.path.join(APP, "sce_sys", "param.json"), encoding="utf-8") as f:
        p = json.load(f)
    p["titleId"] = tid
    p["conceptId"] = tid[4:]
    p["contentId"] = "UP9000-%s_00-KONG3TILE00%s" % (tid, tid[4:])
    p["localizedParameters"] = {"defaultLanguage": "en-US", "en-US": {"titleName": title}}
    assert len(p["contentId"]) == 36
    return (json.dumps(p, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def make_marker(sfo_id, title, source):
    return ("v1\nps3_title_id=%s\ntitle=%s\nsource=%s\n" % (sfo_id, title, source)).encode("utf-8")


def read_marker(text):
    lines = text.splitlines()
    if not lines or lines[0] != "v1":
        return None
    return dict(l.split("=", 1) for l in lines[1:] if "=" in l)


# ------------------------------------------------------------------ FTP helpers

def size(ftp, path):
    try:
        return ftp.size(path)
    except ftplib.all_errors:
        return None


def fetch(ftp, path, limit=4 * MB):
    buf = io.BytesIO()

    def take(block):
        if buf.tell() < limit:
            buf.write(block)
    try:
        ftp.retrbinary("RETR " + path, take)
    except ftplib.all_errors:
        return None
    return buf.getvalue()[:limit]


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


def put_bytes(ftp, data, dst, made):
    make_dirs(ftp, dst.rsplit("/", 1)[0], made)
    ftp.storbinary("STOR " + dst, io.BytesIO(data))
    got = size(ftp, dst)
    if got is not None and got != len(data):
        raise Refused("%s is %d bytes on the console, %d here" % (dst, got, len(data)))


def tiles(ftp):
    """(slot id, marker dict or None for a folder that is not ours) for every used slot, and the first free id."""
    used, free = [], None
    for n in range(SLOTS):
        tid = "PPSA996%02d" % n
        base = HOMEBREW + "/" + tid
        if size(ftp, base + "/" + MARKER) is not None:
            text = fetch(ftp, base + "/" + MARKER, 4096)
            used.append((tid, read_marker(text.decode("utf-8", "replace")) if text else None))
        elif size(ftp, base + "/eboot.bin") is not None or size(ftp, base + "/sce_sys/param.json") is not None:
            used.append((tid, None))
        elif free is None:
            free = tid
    return used, free


# ------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", help="a game folder on this Mac (the one that holds PS3_GAME)")
    ap.add_argument("--console-game", help="the name of a game folder that is already in Kong3's games folder on the console")
    ap.add_argument("--pup", help="Sony's PS3UPDAT.PUP")
    ap.add_argument("--list", action="store_true", help="show the tiles made so far")
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=2121, help="the console's FTP server (nexHEN)")
    a = ap.parse_args()
    work = None
    try:
        # ---- everything that can be checked before the console is contacted
        if not a.list:
            if bool(a.game) == bool(a.console_game):
                raise Refused("give exactly one of --game FOLDER and --console-game NAME")
            if a.pup:
                with open(a.pup, "rb") as f:
                    if f.read(8) != b"SCEUF\0\0\0":
                        raise Refused("%s is not a PS3 system software file" % os.path.basename(a.pup))
            for name, want in PINS.items():
                if sha256(os.path.join(APP, name)) != want:
                    raise Refused("Kong3's %s here is not the pinned official file" % name)
            app_files = [r for r in tree(APP) if r not in OWN]
            if len(app_files) != 141:
                raise Refused("%d Kong3 files found, expected 141" % len(app_files))
            if a.console_game and ("/" in a.console_game or a.console_game in (".", "..")):
                raise Refused("--console-game takes the folder's name only, without slashes")
            if a.game:
                game = a.game.rstrip("/")
                if not os.path.isfile(os.path.join(game, "PS3_GAME", "PARAM.SFO")):
                    raise Refused("there is no PS3_GAME/PARAM.SFO in %s (give the folder that holds PS3_GAME)" % os.path.basename(game))
                game_files = tree(game)
                with open(os.path.join(game, "PS3_GAME", "PARAM.SFO"), "rb") as f:
                    sfo = f.read()
                icon_path = os.path.join(game, "PS3_GAME", "ICON0.PNG")
                icon_src = open(icon_path, "rb").read() if os.path.isfile(icon_path) else None

        try:
            ftp = ftplib.FTP()
            ftp.connect(a.host, a.port, timeout=60)
            ftp.login()
            ftp.voidcmd("TYPE I")
        except ftplib.all_errors as e:
            raise Refused("no FTP server answers on %s:%d (%s). Load kstuff and nexHEN first" % (a.host, a.port, e))

        used, free = tiles(ftp)
        if a.list:
            if not used:
                say("no Kong3 tiles on the console")
            for tid, m in used:
                say("  %s | %s" % (tid, "%s (%s)" % (clean_title(m.get("title", "?")), clean_title(m.get("ps3_title_id", "?"))) if m else "a folder that this tool did not make"))
            ftp.quit()
            return 0

        # ---- which game, and which tile
        source = a.console_game or os.path.basename(game)
        mine = [(tid, m) for tid, m in used if m and m.get("source") == source]
        moved = False
        if a.console_game:
            src_dir = KONG_GAMES + "/" + source
            sfo = fetch(ftp, src_dir + "/PS3_GAME/PARAM.SFO")
            if sfo is None and mine:        # an earlier run already moved it into its tile
                moved = True
                src_dir = "%s/%s/rpcs3/games/%s" % (HOMEBREW, mine[0][0], mine[0][1].get("ps3_title_id", ""))
                sfo = fetch(ftp, src_dir + "/PS3_GAME/PARAM.SFO")
            if sfo is None:
                raise Refused("no game folder named '%s' with PS3_GAME/PARAM.SFO in %s on the console" % (source, KONG_GAMES))
            icon_src = fetch(ftp, src_dir + "/PS3_GAME/ICON0.PNG")
        fields = parse_sfo(sfo)
        sfo_id = "".join(c for c in fields.get("TITLE_ID", "") if c.isalnum())[:16]
        if not sfo_id:
            raise Refused("the game's PARAM.SFO names no TITLE_ID")
        title = clean_title(fields.get("TITLE", ""))
        tid = mine[0][0] if mine else free
        if tid is None:
            raise Refused("all %d tile ids are in use" % SLOTS)
        base = HOMEBREW + "/" + tid
        game_dst = "%s/rpcs3/games/%s" % (base, sfo_id)
        say("%s (%s) gets the tile %s%s" % (title, sfo_id, tid, ", continuing an earlier run" if mine else ""))

        work = tempfile.mkdtemp(prefix="kong3tile-")
        icon = make_icon(icon_src, work)
        if icon is None:
            say("the game's own picture could not be used: the tile gets Kong3's picture")
            with open(os.path.join(APP, "sce_sys", "icon0.png"), "rb") as f:
                icon = f.read()

        # ---- the PS3 system software: the file named, or the one Kong3 itself was given
        pup = a.pup
        if not pup:
            there = size(ftp, KONG_PUP)
            if there is None:
                raise Refused("no --pup was given and Kong3's own folder on the console holds no PS3UPDAT.PUP; "
                              "give --pup with the path of your PS3UPDAT.PUP")
            if size(ftp, base + "/PS3UPDAT.PUP") != there:
                say("no --pup given: fetching the PS3 system software (%d MB) from Kong3's own folder on the console ..." % (there // MB))
                pup = os.path.join(work, "PS3UPDAT.PUP")
                with open(pup, "wb") as f:
                    ftp.retrbinary("RETR " + KONG_PUP, f.write, blocksize=1 << 18)
                with open(pup, "rb") as f:
                    head = f.read(8)
                if head != b"SCEUF\0\0\0" or os.path.getsize(pup) != there:
                    raise Refused("the file fetched from the console is not a whole PS3 system software file")

        made = set()
        put_bytes(ftp, make_marker(sfo_id, title, source), base + "/" + MARKER, made)

        # ---- the big copies: Kong3, the PS3 system software, the game
        jobs = [(os.path.join(APP, r), base + "/" + r) for r in app_files]
        if pup:
            jobs.append((pup, base + "/PS3UPDAT.PUP"))
        if a.game:
            jobs += [(os.path.join(game, r), game_dst + "/" + r) for r in game_files]
        jobs.append((os.path.join(APP, "eboot.bin"), None))         # counted here, sent last
        total = sum(os.path.getsize(s) for s, _ in jobs)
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

        def put_file(src, dst):
            want = os.path.getsize(src)
            if size(ftp, dst) == want:
                st["done"] += want
                return 0
            make_dirs(ftp, dst.rsplit("/", 1)[0], made)
            with open(src, "rb") as f:
                ftp.storbinary("STOR " + dst, f, blocksize=1 << 18, callback=progress)
            got = size(ftp, dst)
            if got is not None and got != want:
                raise Refused("%s is %d bytes on the console, %d here; run this again" % (dst, got, want))
            return 1

        say("copying up to %d files (%d MB) ..." % (len(jobs), total // MB))
        sent = sum(put_file(s, d) for s, d in jobs if d)

        if a.console_game and not moved:
            make_dirs(ftp, game_dst.rsplit("/", 1)[0], made)
            try:
                ftp.rename(KONG_GAMES + "/" + source, game_dst)
            except ftplib.all_errors as e:
                raise Refused("the console's FTP server could not move the game folder (%s). The tile is not finished and "
                              "the game is still in Kong3's games folder; copy it from the Mac with --game instead" % e)
            say("the game was moved from Kong3's games folder into the tile")
        if size(ftp, game_dst + "/PS3_GAME/PARAM.SFO") is None:
            raise Refused("the game is not in the tile (%s); the tile is not finished" % game_dst)

        # ---- what makes it a tile, in this order
        put_bytes(ftp, ("/app0/rpcs3/games/%s\n" % sfo_id).encode("ascii"), base + "/rpcs3-boot.txt", made)
        put_bytes(ftp, icon, base + "/sce_sys/icon0.png", made)
        put_bytes(ftp, make_param(tid, title), base + "/sce_sys/param.json", made)
        sent += put_file(os.path.join(APP, "eboot.bin"), base + "/eboot.bin")
        ftp.quit()
        say("DONE: the tile %s for %s is complete (%d files copied in this run)." % (tid, title, sent))
        say("ShadowMountPlus should show it on the home screen within about half a minute.")
        return 0
    except Refused as e:
        say("REFUSED: %s." % e)
        return 2
    except OSError as e:
        say("STOPPED: %s. Run this again; finished files are skipped." % e)
        return 4
    except ftplib.all_errors as e:
        say("THE COPY WAS CUT (%s). Run this again; finished files are skipped." % e)
        return 4
    finally:
        if work:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped by Ctrl-C. Run it again; finished files are skipped.")
        sys.exit(130)
