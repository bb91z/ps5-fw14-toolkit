#!/usr/bin/env python3
"""One launcher for the PS5 firmware 14.00 toolkit (Windows, macOS, Linux).

First time:
    python3 ps5.py setup            ask for the two addresses, then fetch the official files
    python3 ps5.py fetch ps2|ps3    fetch an emulator too (optional, bigger downloads)

Every boot of the console, in this order:
    python3 ps5.py boot             jailbreak + kstuff + nexHEN
    python3 ps5.py shadowmount      ShadowMountPlus (needed for homebrew tiles and the emulators)
    python3 ps5.py tailscale        Tailscale (optional)

Once, to put things on the console (they stay after power-off):
    python3 ps5.py ps2-install      PS5SX2, the PS2 emulator
    python3 ps5.py ps2-files        your own BIOS file and PS2 games
    python3 ps5.py ps2-tiles        PS5SX2's home-screen game tiles: on, off, status
    python3 ps5.py kong3-install    Kong3, the PS3 emulator
    python3 ps5.py kong3-game       one of your own PS3 games
    python3 ps5.py kong3-tile       a home-screen tile that starts one PS3 game

Other:
    python3 ps5.py exploit          only the jailbreak page server (manual retries, any system)
    python3 ps5.py status           what is in place here, which services answer on the console

Every command accepts the options of the script it starts; add --help after
the command to see them. Standard library only, Python 3.8 or newer.
"""
import hashlib
import ipaddress
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(ROOT, "tools")
DOWNLOADS = os.path.join(ROOT, "downloads")
CONFIG = os.environ.get("PS5_TOOLKIT_CONFIG") or os.path.join(ROOT, "config.json")
MIRROR = os.environ.get("PS5_TOOLKIT_MIRROR") or "https://github.com/"
DRYRUN = bool(os.environ.get("PS5_TOOLKIT_DRYRUN"))
PLATFORM = os.environ.get("PS5_TOOLKIT_PLATFORM") or sys.platform

PIN = os.path.join(TOOLS, "kstuff14-up", "run_kstuff-ng643-nexhen.json")
KRAKEN = os.path.join(TOOLS, "kstuff14-up", "kraken-run")
KRAKEN_COMMIT = "71c59773905e209908323aa860603ddaeb72dee0"
KRAKEN_PINS = os.path.join(TOOLS, "pins", "kraken-71c5977.sha256")
SMP_ELF = os.path.join(TOOLS, "emu14", "shadowmountplus-1.7beta13.elf")
SMP_ELF_SHA = "726728b27aa1954e6bc1bf5a7559da0c5c7981abc890cb517c219700ceab37cb"
SMP_KIT14 = os.path.join(TOOLS, "emu14", "shadowmountplus-1.7beta13-kit14.elf")
SMP_KIT14_SHA = "80d44beb6cd5b4d9082a9aa5c62e594091d8a029b3082936025e338843f5f0bd"
NEXHEN = os.path.join(TOOLS, "kstuff14-up", "payloads", "nexHEN-PS5-v1.10-7ca88ac3.elf")
PS2_APP = os.path.join(TOOLS, "upstream-emu", "ps5sx2-2.62", "unzipped", "PS5SX2-vk-285-355", "PPSA99203", "eboot.bin")
PS3_APP = os.path.join(TOOLS, "upstream-emu", "kong3-1.0.0-beta3", "unzipped", "PPSA99200", "eboot.bin")

# What "fetch" downloads: only official files, from their own projects, each
# checked against the checksum of the file this toolkit was tested with.
FETCH = {
    "core": [
        {"what": "Kraken jailbreak host, commit 71c5977 (MotoSquid/PS5-Kraken-Jailbreak, MIT)",
         "url": "MotoSquid/PS5-Kraken-Jailbreak/archive/%s.zip" % KRAKEN_COMMIT,
         "save": "kraken-71c5977.zip", "kind": "kraken", "have": os.path.join(KRAKEN, "host.py")},
        {"what": "nexHEN v1.10 (ItsJokerZz/nexHEN, GPL-3.0)",
         "url": "ItsJokerZz/nexHEN/releases/download/v1.10/nexHEN-PS5.elf",
         "save": "nexHEN-PS5-v1.10.elf", "kind": "file", "size": 2108872,
         "sha256": "7ca88ac3bb30e45476188df820c33b652bb245baf06f8c910ea5a714c26e131b", "have": NEXHEN},
        {"what": "ShadowMountPlus 1.7beta13 (drakmor/ShadowMountPlus, GPL-3.0)",
         "url": "drakmor/ShadowMountPlus/releases/download/1.7beta13/ShadowMountPlus_1.7beta13.zip",
         "save": "ShadowMountPlus_1.7beta13.zip", "kind": "smp", "size": 1907337,
         "sha256": "14091b0d8b5cf50b25fe150f6f2735636f769dd9d2513408829121692fa9a14c", "have": SMP_KIT14},
    ],
    "ps2": [
        {"what": "PS5SX2 2.62, the PS2 emulator (Swordpdf/PS5SX2, GPL-3.0)",
         "url": "Swordpdf/PS5SX2/releases/download/vk-285-355/PS5SX2-vk-285-355.zip",
         "save": "PS5SX2-vk-285-355.zip", "kind": "zip", "size": 32199065,
         "sha256": "ebd1eec529c7ea2fe846c880e7f2edcd189efc22d8b1318f226a4cc047d8eab5",
         "to": os.path.join(TOOLS, "upstream-emu", "ps5sx2-2.62", "unzipped"), "have": PS2_APP},
    ],
    "ps3": [
        {"what": "Kong3 1.0.0-beta3, the PS3 emulator (KongaTime/Kong3)",
         "url": "KongaTime/Kong3/releases/download/v1.0.0-beta3/PS5_RPCS3Title-v1.0.0-beta3.zip",
         "save": "PS5_RPCS3Title-v1.0.0-beta3.zip", "kind": "zip", "size": 96849487,
         "sha256": "8081b9128ca24760ba16be315476f5e9300f26a765f063f2b7ff5335f07cb2a4",
         "to": os.path.join(TOOLS, "upstream-emu", "kong3-1.0.0-beta3", "unzipped"), "have": PS3_APP},
    ],
}

# command -> (script under tools/, file it needs, the fetch group that brings that file)
SCRIPTS = {
    "shadowmount": ("emu14/send_shadowmount.py", SMP_KIT14, "core"),
    "tailscale": ("tailscale14/send_tailscale.py", None, None),
    "ps2-install": ("emu14/copy_ps5sx2.py", PS2_APP, "ps2"),
    "ps2-files": ("emu14/copy_ps2_files.py", None, None),
    "ps2-tiles": ("emu14/ps5sx2_tiles.py", None, None),
    "kong3-install": ("emu14/copy_kong3.py", PS3_APP, "ps3"),
    "kong3-game": ("emu14/copy_kong3_game.py", None, None),
    "kong3-tile": ("emu14/make_kong3_tile.py", PS3_APP, "ps3"),
}
PORTS = ((9021, "payload loader (open after the jailbreak)"), (2121, "nexHEN file server (FTP)"),
         (10101, "ShadowMountPlus"), (8090, "Tailscale status page"))


class Refused(Exception):
    pass


def say(text=""):
    print(text, flush=True)


def ipv4(text, name):
    try:
        return str(ipaddress.IPv4Address(text.strip()))
    except (ValueError, AttributeError):
        raise Refused("%s must be an IPv4 address like 192.168.1.50, not %r" % (name, text))


def local_address_for(ip):
    """this computer's address on the network that reaches ip (no packet is sent)"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((ip, 9))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def load_config():
    if not os.path.isfile(CONFIG):
        raise Refused("no settings yet. Run first:  python3 ps5.py setup")
    try:
        with open(CONFIG, encoding="utf-8") as f:
            data = json.load(f)
        return {"ps5_ip": ipv4(data["ps5_ip"], "ps5_ip"), "my_ip": ipv4(data["my_ip"], "my_ip")}
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refused("%s cannot be used (%s). Run:  python3 ps5.py setup" % (CONFIG, e))


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run(cmd, cwd=None):
    """start one of the toolkit's scripts in this window and wait for it"""
    if DRYRUN:
        say("WOULD RUN: " + " ".join(cmd) + ("   (in %s)" % cwd if cwd else ""))
        return 0
    try:
        child = subprocess.Popen(cmd, cwd=cwd)
    except OSError as e:
        raise Refused("could not start %s (%s)" % (cmd[0], e))
    while True:
        try:
            return child.wait()
        except KeyboardInterrupt:        # Ctrl-C reaches the script too: let it finish its own way
            continue


# ---------------------------------------------------------------- setup

def cmd_setup(args):
    ps5 = my = None
    fetch = True
    it = iter(args)
    for a in it:
        if a == "--ps5-ip":
            ps5 = next(it, "")
        elif a == "--my-ip":
            my = next(it, "")
        elif a == "--no-fetch":
            fetch = False
        else:
            raise Refused("setup takes only --ps5-ip ADDRESS, --my-ip ADDRESS and --no-fetch")
    old = {}
    if os.path.isfile(CONFIG):
        try:
            old = load_config()
        except Refused:
            old = {}
    if ps5 is None:
        say("The console's address is on the PS5 under Settings > Network > View Connection Status.")
        hint = " [%s]" % old["ps5_ip"] if old.get("ps5_ip") else ""
        ps5 = input("PS5 address%s: " % hint).strip() or old.get("ps5_ip", "")
    ps5 = ipv4(ps5, "the PS5 address")
    if my is None:
        guess = old.get("my_ip") or local_address_for(ps5)
        my = input("This computer's address on the same network%s: " % (" [%s]" % guess if guess else "")).strip() or guess
    my = ipv4(my, "this computer's address")
    if ps5 == my:
        raise Refused("the two addresses are the same; one is the console, the other this computer")
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump({"ps5_ip": ps5, "my_ip": my}, f, indent=2)
        f.write("\n")
    say("Saved %s (PS5 %s, this computer %s). The file stays on this computer." % (CONFIG, ps5, my))
    if fetch:
        return cmd_fetch(["core"])
    return 0


# ---------------------------------------------------------------- fetch

def download(item):
    """the official file, in downloads/, with the pinned size and checksum (when it has them)"""
    os.makedirs(DOWNLOADS, exist_ok=True)
    dst = os.path.join(DOWNLOADS, item["save"])
    want = item.get("sha256")
    if want is not None and os.path.isfile(dst) and sha256_of(dst) == want:
        say("  already downloaded: %s" % item["save"])
        return dst
    url = MIRROR + item["url"]
    say("  downloading %s" % url)
    part = dst + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "ps5-fw14-toolkit"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            total, shown = 0, time.time()
            for block in iter(lambda: r.read(1 << 18), b""):
                f.write(block)
                total += len(block)
                if time.time() - shown >= 10:
                    shown = time.time()
                    say("    %d MB so far" % (total >> 20))
    except (urllib.error.URLError, OSError) as e:
        raise Refused("the download failed (%s). Nothing was changed; run it again." % e)
    if item.get("size") is not None and os.path.getsize(part) != item["size"]:
        os.remove(part)
        raise Refused("%s has the wrong size: the download was cut, or the official file changed" % item["save"])
    if want is not None and sha256_of(part) != want:
        os.remove(part)
        raise Refused("%s is not the file this toolkit was tested with (checksum differs). It was not kept." % item["save"])
    os.replace(part, dst)
    return dst


def safe_members(z, strip=0):
    """(name inside the archive, relative path to write) for every file, or Refused for a path that leaves the folder"""
    out = []
    for name in z.namelist():
        if name.endswith("/"):
            continue
        parts = name.replace("\\", "/").split("/")[strip:]
        if not parts or any(p in ("", ".", "..") or ":" in p for p in parts):
            raise Refused("the archive holds an unsafe path (%r); nothing was unpacked" % name)
        out.append((name, os.path.join(*parts)))
    return out


def unpack(z, members, to):
    for name, rel in members:
        dst = os.path.join(to, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with z.open(name) as src, open(dst, "wb") as f:
            for block in iter(lambda: src.read(1 << 20), b""):
                f.write(block)


def fetch_kraken(path):
    pins = {}
    with open(KRAKEN_PINS, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                digest, rel = line.split(None, 1)
                pins[rel.strip()] = digest
    with zipfile.ZipFile(path) as z:
        members = dict((rel.replace(os.sep, "/"), name) for name, rel in safe_members(z, strip=1))
        for rel, digest in sorted(pins.items()):
            if rel not in members:
                raise Refused("the Kraken archive lacks %s; nothing was unpacked" % rel)
            if hashlib.sha256(z.read(members[rel])).hexdigest() != digest:
                raise Refused("the Kraken archive's %s is not the tested file; nothing was unpacked" % rel)
        unpack(z, [(members[rel], rel.replace("/", os.sep)) for rel in sorted(pins)], KRAKEN)
    say("  unpacked %d checked files into %s" % (len(pins), KRAKEN))


def fetch_smp(path):
    with zipfile.ZipFile(path) as z:
        data = z.read("shadowmountplus.elf")
    if hashlib.sha256(data).hexdigest() != SMP_ELF_SHA:
        raise Refused("shadowmountplus.elf inside the archive is not the tested file")
    with open(SMP_ELF, "wb") as f:
        f.write(data)
    # this toolkit's one-byte change (see UPSTREAM.md); the script checks the input itself
    done = subprocess.run([sys.executable, "-I", "-B", os.path.join(TOOLS, "emu14", "make_retail14_patch.py")],
                          capture_output=True, text=True)
    if done.returncode != 0 or not os.path.isfile(SMP_KIT14) or sha256_of(SMP_KIT14) != SMP_KIT14_SHA:
        raise Refused("the 14.00 file of ShadowMountPlus could not be made (%s)" % (done.stderr or done.stdout).strip())
    say("  made %s" % os.path.basename(SMP_KIT14))


def cmd_fetch(args):
    groups = args or ["core"]
    if groups == ["all"]:
        groups = ["core", "ps2", "ps3"]
    for g in groups:
        if g not in FETCH:
            raise Refused("fetch takes: core, ps2, ps3 or all (not %r)" % g)
    for g in groups:
        for item in FETCH[g]:
            say(item["what"])
            if os.path.isfile(item["have"]) and not (item["kind"] == "file" and sha256_of(item["have"]) != item["sha256"]):
                say("  already in place")
                continue
            path = download(item)
            if item["kind"] == "file":
                os.makedirs(os.path.dirname(item["have"]), exist_ok=True)
                with open(path, "rb") as src, open(item["have"], "wb") as dst:
                    dst.write(src.read())
                say("  in place: %s" % os.path.relpath(item["have"], ROOT))
            elif item["kind"] == "kraken":
                fetch_kraken(path)
            elif item["kind"] == "smp":
                fetch_smp(path)
            else:
                with zipfile.ZipFile(path) as z:
                    unpack(z, safe_members(z), item["to"])
                say("  unpacked into %s" % os.path.relpath(item["to"], ROOT))
    say("DONE: the files are in place.")
    return 0


# ---------------------------------------------------------------- status

def port_open(ip, port, wait=1.5):
    try:
        socket.create_connection((ip, port), timeout=wait).close()
        return True
    except OSError:
        return False


def cmd_status(args):
    say("Files on this computer:")
    for g in ("core", "ps2", "ps3"):
        for item in FETCH[g]:
            say("  [%s] %s" % ("x" if os.path.isfile(item["have"]) else " ", item["what"]))
            if not os.path.isfile(item["have"]):
                say("        missing; get it with:  python3 ps5.py fetch %s" % g)
    try:
        cfg = load_config()
    except Refused as e:
        say("Settings: %s" % e)
        return 0
    say("Settings: PS5 %s, this computer %s" % (cfg["ps5_ip"], cfg["my_ip"]))
    say("Services on the console right now:")
    for port, what in PORTS:
        say("  [%s] %-5d %s" % ("x" if port_open(cfg["ps5_ip"], port) else " ", port, what))
    return 0


# ---------------------------------------------------------------- the console commands

def need(path, group):
    if path and not os.path.isfile(path):
        raise Refused("a file is missing: %s\n  Get it with:  python3 ps5.py fetch %s" % (os.path.relpath(path, ROOT), group))


def elevate(cmd):
    """ports 53 and 443 need administrator rights: sudo on macOS and Linux, an Administrator window on Windows"""
    if PLATFORM.startswith("win") or not hasattr(os, "geteuid") or os.geteuid() == 0:
        return cmd
    say("The page server needs ports 53 and 443, so it runs under sudo: type this computer's password when asked.")
    return ["sudo"] + cmd


def cmd_exploit(args):
    cfg = load_config()
    need(os.path.join(KRAKEN, "host.py"), "core")
    say("Starting the jailbreak page server. On the PS5: set the primary DNS to %s, then open" % cfg["my_ip"])
    say("Settings > Guide & Tips, Health & Safety, and Other Information > User's Guide.")
    say("A miss is normal: close User's Guide (Circle) and open it again. Stop this server with Ctrl-C.")
    if PLATFORM.startswith("win"):
        say("On Windows, start this from a terminal opened as Administrator if the ports are refused.")
    cmd = elevate([sys.executable, "host.py", "--ip", cfg["my_ip"], "--ps5", cfg["ps5_ip"],
                   "--auto-jailbreak", "--no-auto-hen"] + args)
    return run(cmd, cwd=KRAKEN)


def cmd_boot(args):
    cfg = load_config()
    manual = "--manual" in args or PLATFORM != "darwin"
    args = [a for a in args if a != "--manual"]
    need(NEXHEN, "core")
    base = [sys.executable, "-u", os.path.join(TOOLS, "kstuff14-up", "run_kstuff.py"),
            "--pin", PIN, "--hen", "auto", "--host", cfg["ps5_ip"]]
    if manual:
        say("Manual jailbreak: in another window run  python3 ps5.py exploit  and jailbreak the console.")
        say("This window waits up to 30 minutes for the console's payload loader, then sends kstuff and nexHEN.")
        return run(base + ["--skip-exploit", "--connect-wait", "1800"] + args)
    need(os.path.join(KRAKEN, "host.py"), "core")
    return run(base + ["--my-ip", cfg["my_ip"]] + args)


def cmd_script(name, args):
    script, needs, group = SCRIPTS[name]
    if not any(a in ("-h", "--help") for a in args):
        need(needs, group)
        cfg = load_config()
        args = ["--host", cfg["ps5_ip"]] + args
    return run([sys.executable, "-u", os.path.join(TOOLS, *script.split("/"))] + args)


def main(argv):
    if sys.version_info < (3, 8):
        say("Python 3.8 or newer is needed.")
        return 2
    if not argv or argv[0] in ("-h", "--help", "help"):
        say(__doc__)
        return 0
    name, args = argv[0], argv[1:]
    try:
        if name == "setup":
            return cmd_setup(args)
        if name == "fetch":
            return cmd_fetch(args)
        if name == "status":
            return cmd_status(args)
        if name == "exploit":
            return cmd_exploit(args)
        if name == "boot":
            return cmd_boot(args)
        if name in SCRIPTS:
            return cmd_script(name, args)
        raise Refused("unknown command %r. See:  python3 ps5.py --help" % name)
    except Refused as e:
        say("REFUSED: %s" % e)
        return 2
    except (KeyboardInterrupt, EOFError):
        say("\nStopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
