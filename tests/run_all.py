#!/usr/bin/env python3
"""Run the checks that need no console: stand-in servers on 127.0.0.1 and made-up files.

    python3 tests/run_all.py          the quick ones
    python3 tests/run_all.py --all    also the 92 checks of the boot script (several minutes)
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = os.path.join(ROOT, "tools")
E = os.path.join(T, "emu14")
KONG = os.path.join(T, "upstream-emu", "kong3-1.0.0-beta3", "unzipped", "PPSA99200")
SX2 = os.path.join(T, "upstream-emu", "ps5sx2-2.62", "unzipped", "PS5SX2-vk-285-355")
HELPER = os.path.join(T, "emu14-build", "ps5sx2", "out", "PS5SXHelper-no-data-mount-fw14.elf")
KIT14 = os.path.join(E, "shadowmountplus-1.7beta13-kit14.elf")
S = os.path.join(ROOT, "tests", "standin")

# (what, command, cwd, files it needs, only on macOS)
CHECKS = [
    ("launcher", [os.path.join(ROOT, "tests", "test_launcher.py")], ROOT, [], False),
    ("PS5SX2 tile switch", [os.path.join(S, "sx2_tiles_check.py"), os.path.join(E, "ps5sx2_tiles.py")], ROOT, [], False),
    ("PS2 BIOS and game copy", [os.path.join(S, "ps2_files_check.py"), os.path.join(E, "copy_ps2_files.py")], ROOT, [], False),
    ("PS3 game copy", [os.path.join(S, "kong_game_check.py"), os.path.join(E, "copy_kong3_game.py")], ROOT, [], False),
    ("Tailscale send", [os.path.join(S, "ts_send_check.py"), os.path.join(T, "tailscale14", "send_tailscale.py")], ROOT, [], False),
    ("ShadowMountPlus send", [os.path.join(S, "smp_send_check.py"), os.path.join(E, "send_shadowmount.py")], ROOT, [KIT14], False),
    ("Kong3 copy", [os.path.join(S, "kong_copy_check.py"), os.path.join(E, "copy_kong3.py"), KONG], ROOT, [KONG], False),
    ("PS5SX2 copy", [os.path.join(S, "sx2_copy_check.py"), os.path.join(E, "copy_ps5sx2.py"), SX2, HELPER], ROOT, [SX2], False),
    ("Kong3 game tile", [os.path.join(S, "kong_tile_check.py"), os.path.join(E, "make_kong3_tile.py"), KONG], ROOT, [KONG], False),
]
for name in ("test_retry_core.py", "test_kraken_mode.py", "test_reopen_loop.py", "test_bridge_hold.py", "test_mac_runner.py"):
    CHECKS.append(("retry tool: " + name, [os.path.join(T, "mac-auto-retry", name)], os.path.join(T, "mac-auto-retry"), [], True))
SLOW = ("boot script (92 checks)", [os.path.join(T, "kstuff14-up", "test", "test_run_kstuff.py")], T, [], False)


def main():
    checks = CHECKS + ([SLOW] if "--all" in sys.argv[1:] else [])
    failed = 0
    for what, cmd, cwd, needs, mac_only in checks:
        if mac_only and sys.platform != "darwin":
            print("%-36s skipped (macOS only)" % what, flush=True)
            continue
        if any(not os.path.exists(p) for p in needs):
            print("%-36s skipped (run: python3 ps5.py fetch all)" % what, flush=True)
            continue
        r = subprocess.run([sys.executable, "-B"] + cmd, cwd=cwd, capture_output=True, text=True)
        tail = ((r.stdout + r.stderr).strip().splitlines() or [""])[-1][:60]
        print("%-36s %s  %s" % (what, "ok" if r.returncode == 0 else "FAILED", tail), flush=True)
        if r.returncode != 0:
            failed += 1
            print((r.stdout + r.stderr)[-3000:])
    print("ALL OK" if not failed else "%d FAILED" % failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
