#!/usr/bin/env python3
"""Checks of ps5.py that need no console, no network and no downloaded file.

    python3 tests/test_launcher.py
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PS5 = os.path.join(ROOT, "ps5.py")


class Launcher(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = os.path.join(self.tmp.name, "config.json")

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, *args, platform="darwin", cfg=True, stdin=""):
        env = dict(os.environ, PS5_TOOLKIT_CONFIG=self.cfg, PS5_TOOLKIT_DRYRUN="1", PS5_TOOLKIT_PLATFORM=platform)
        if cfg:
            with open(self.cfg, "w") as f:
                json.dump({"ps5_ip": "192.168.1.50", "my_ip": "192.168.1.10"}, f)
        r = subprocess.run([sys.executable, "-I", "-B", PS5] + list(args), env=env, input=stdin,
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def test_help_and_unknown(self):
        rc, out = self.go("--help")
        self.assertEqual(rc, 0)
        self.assertIn("ps5.py boot", out)
        rc, out = self.go("nonsense")
        self.assertEqual(rc, 2)
        self.assertIn("unknown command", out)

    def test_no_settings_refuses(self):
        for name in ("boot", "exploit", "tailscale", "ps2-tiles"):
            rc, out = self.go(name, cfg=False)
            self.assertEqual(rc, 2, name)
            self.assertIn("ps5.py setup", out)

    def test_setup_writes_and_checks(self):
        rc, out = self.go("setup", "--ps5-ip", "192.168.7.20", "--my-ip", "192.168.7.3", "--no-fetch", cfg=False)
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.load(open(self.cfg)), {"ps5_ip": "192.168.7.20", "my_ip": "192.168.7.3"})
        for bad in (("ps5.local", "192.168.7.3"), ("192.168.7.20", "192.168.7.20"), ("999.1.1.1", "192.168.7.3")):
            if os.path.exists(self.cfg):
                os.remove(self.cfg)
            rc, out = self.go("setup", "--ps5-ip", bad[0], "--my-ip", bad[1], "--no-fetch", cfg=False)
            self.assertEqual(rc, 2, bad)
            self.assertFalse(os.path.exists(self.cfg))

    def test_setup_asks(self):
        rc, out = self.go("setup", "--no-fetch", cfg=False, stdin="192.168.7.20\n192.168.7.3\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.load(open(self.cfg))["ps5_ip"], "192.168.7.20")

    def test_scripts_get_the_console_address(self):
        for name, script in (("tailscale", "send_tailscale.py"), ("ps2-files", "copy_ps2_files.py"),
                             ("ps2-tiles", "ps5sx2_tiles.py"), ("kong3-game", "copy_kong3_game.py")):
            rc, out = self.go(name, "extra-arg")
            self.assertEqual(rc, 0, out)
            self.assertIn(script + " --host 192.168.1.50 extra-arg", out)

    def test_help_of_a_script_needs_nothing(self):
        rc, out = self.go("kong3-tile", "--help", cfg=False)
        self.assertEqual(rc, 0, out)
        self.assertIn("make_kong3_tile.py --help", out)
        self.assertNotIn("--host", out)

    def test_boot_modes(self):
        import ps5
        if not os.path.isfile(ps5.NEXHEN):
            self.skipTest("the official files were not fetched")
        rc, out = self.go("boot", "--manual")
        self.assertEqual(rc, 0, out)
        self.assertIn("--skip-exploit --connect-wait 1800", out)
        self.assertNotIn("--my-ip", out)
        rc, out = self.go("boot", platform="linux")
        self.assertIn("--skip-exploit", out)
        rc, out = self.go("boot", platform="win32")
        self.assertIn("--skip-exploit", out)
        if os.path.isfile(os.path.join(ps5.KRAKEN, "host.py")):
            rc, out = self.go("boot", "--max-misses", "9")
            self.assertEqual(rc, 0, out)
            self.assertIn("--hen auto --host 192.168.1.50 --my-ip 192.168.1.10 --max-misses 9", out)
            rc, out = self.go("exploit", platform="win32")
            self.assertIn("host.py --ip 192.168.1.10 --ps5 192.168.1.50 --auto-jailbreak --no-auto-hen", out)
            self.assertNotIn("WOULD RUN: sudo", out)

    def test_unsafe_archive_paths(self):
        import ps5
        for name in ("../evil.txt", "top/../../evil.txt", "/abs.txt", "C:/x.txt", "a//b.txt"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr(name, b"x")
            with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as z:
                with self.assertRaises(ps5.Refused, msg=name):
                    ps5.safe_members(z)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("top/a/b.txt", b"x")
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as z:
            self.assertEqual(ps5.safe_members(z, strip=1), [("top/a/b.txt", os.path.join("a", "b.txt"))])

    def test_every_script_is_there(self):
        import ps5
        for name, (script, _, _) in ps5.SCRIPTS.items():
            self.assertTrue(os.path.isfile(os.path.join(ps5.TOOLS, *script.split("/"))), name)
        self.assertTrue(os.path.isfile(ps5.PIN))
        self.assertTrue(os.path.isfile(ps5.KRAKEN_PINS))


if __name__ == "__main__":
    sys.path.insert(0, ROOT)
    unittest.main()
