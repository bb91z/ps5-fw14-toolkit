import hashlib, json, os, shutil, socket, struct, subprocess, sys, tempfile, threading
script, app = sys.argv[1:3]
root = tempfile.mkdtemp(prefix="ftpstand-"); src = tempfile.mkdtemp(prefix="ps3src-")
order = []; renames = []; flags = {"refuse_rename": False}
def free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
def local(path):
    full = os.path.normpath(os.path.join(root, path.lstrip("/")))
    assert full == root or full.startswith(root + os.sep), path
    return full
def session(c):
    f = c.makefile("rb"); data = None; rnfr = None
    def send(t): c.sendall((t + "\r\n").encode())
    send("220 stand-in")
    while True:
        line = f.readline()
        if not line: break
        cmd, _, arg = line.decode().rstrip("\r\n").partition(" "); cmd = cmd.upper()
        if cmd in ("USER", "PASS"): send("230 ok")
        elif cmd == "TYPE": send("200 ok")
        elif cmd == "PASV":
            data = socket.socket(); data.bind(("127.0.0.1", 0)); data.listen(1); p = data.getsockname()[1]
            send("227 Entering Passive Mode (127,0,0,1,%d,%d)" % (p >> 8, p & 255))
        elif cmd == "MKD":
            try: os.mkdir(local(arg)); send('257 "%s"' % arg)
            except OSError: send("550 exists")
        elif cmd == "SIZE":
            if os.path.isfile(local(arg)): send("213 %d" % os.path.getsize(local(arg)))
            else: send("550 no")
        elif cmd == "RETR":
            if not os.path.isfile(local(arg)): send("550 no"); continue
            send("150 go"); d, _ = data.accept(); d.sendall(open(local(arg), "rb").read()); d.close(); data.close(); send("226 done")
        elif cmd == "RNFR":
            if flags["refuse_rename"]: send("502 not implemented"); continue
            if os.path.exists(local(arg)): rnfr = arg; send("350 ready")
            else: send("550 no")
        elif cmd == "RNTO":
            assert rnfr and arg.startswith("/data/homebrew/PPSA996"), arg
            os.rename(local(rnfr), local(arg)); renames.append((rnfr, arg)); send("250 ok")
        elif cmd == "STOR":
            assert arg.startswith("/data/homebrew/PPSA996"), arg
            order.append(arg); send("150 go"); d, _ = data.accept()
            with open(local(arg), "wb") as out:
                while True:
                    b = d.recv(1 << 16)
                    if not b: break
                    out.write(b)
            d.close(); data.close(); send("226 done")
        elif cmd == "QUIT": send("221 bye"); break
        else: send("502 no")
    c.close()
port = free()
srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); srv.bind(("127.0.0.1", port)); srv.listen(4)
def serve():
    while True:
        c, _ = srv.accept(); threading.Thread(target=session, args=(c,), daemon=True).start()
threading.Thread(target=serve, daemon=True).start()
def run(args, p=port):
    r = subprocess.run([sys.executable, "-I", "-B", script, "--host", "127.0.0.1", "--port", str(p)] + args, capture_output=True, text=True, timeout=600)
    return r.returncode, r.stdout + r.stderr
def digest(path): return hashlib.sha256(open(path, "rb").read()).hexdigest()
def sfo(title, tid):
    keys = b"TITLE\0TITLE_ID\0"; v1 = title.encode() + b"\0"; v2 = tid.encode() + b"\0"
    kt = 20 + 32; dt = kt + len(keys)
    return b"\0PSF" + struct.pack("<IIII", 0x101, kt, dt, 2) + struct.pack("<HHIII", 0, 0x204, len(v1), len(v1), 0) + struct.pack("<HHIII", 6, 0x204, len(v2), len(v2), len(v1)) + keys + v1 + v2
def png(w, h):
    import zlib
    raw = b"".join(b"\0" + bytes([40, 90, 200, 255]) * w for _ in range(h))
    ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")
def game(folder, title, tid, icon=True):
    files = {"PS3_DISC.SFB": b"sfb", "PS3_GAME/PARAM.SFO": sfo(title, tid), "PS3_GAME/USRDIR/EBOOT.BIN": os.urandom(300000), "PS3_GAME/USRDIR/data/a b.dat": os.urandom(2 * 1048576)}
    if icon: files["PS3_GAME/ICON0.PNG"] = png(320, 176)
    for rel, data in files.items():
        os.makedirs(os.path.dirname(os.path.join(folder, rel)), exist_ok=True); open(os.path.join(folder, rel), "wb").write(data)
    return files
H = "/data/homebrew/"
pup = os.path.join(src, "PS3UPDAT.PUP"); open(pup, "wb").write(b"SCEUF\0\0\0" + os.urandom(1048576))
badpup = os.path.join(src, "bad.pup"); open(badpup, "wb").write(b"x" * 5000)
g1 = os.path.join(src, "Made Up Game (USA) (En,Fr,Es,It)"); f1 = game(g1, "Made Up\nGame: One", "BLUS99991")
g2 = os.path.join(src, "Second"); f2 = game(g2, "Second Game", "BLES99992", icon=False)
for label, args in (("no game named", ["--pup", pup]), ("both sources", ["--pup", pup, "--game", g1, "--console-game", "x"]), ("no pup", ["--game", g1]),
                    ("bad pup", ["--game", g1, "--pup", badpup]), ("outer folder", ["--game", src, "--pup", pup]), ("slash in name", ["--console-game", "a/b", "--pup", pup])):
    rc, out = run(args); print("%-22s-> exit %d" % (label, rc)); assert rc == 2 and "REFUSED" in out and not order, out
rc, out = run(["--game", g1, "--pup", pup], free()); print("%-22s-> exit %d" % ("no server", rc)); assert rc == 2 and "no FTP server" in out
rc, out = run(["--list"]); print("%-22s-> exit %d" % ("list, empty", rc)); assert rc == 0 and "no Kong3 tiles" in out
rc, out = run(["--console-game", "Nope", "--pup", pup]); print("%-22s-> exit %d" % ("console game missing", rc)); assert rc == 2 and "no game folder named" in out and not order, out
rc, out = run(["--game", g1, "--pup", pup]); print("%-22s-> exit %d | %s" % ("first tile, from Mac", rc, out.strip().splitlines()[-2][11:])); assert rc == 0, out
T = H + "PPSA99600/"
assert order[0] == T + "kong3-tile.txt" and order[-1] == T + "eboot.bin" and order[-2] == T + "sce_sys/param.json" and order[-3] == T + "sce_sys/icon0.png" and order[-4] == T + "rpcs3-boot.txt", order[-5:]
n = 0
for base, _, names in os.walk(app):
    for name in names:
        rel = os.path.relpath(os.path.join(base, name), app)
        if rel in ("sce_sys/param.json", "sce_sys/icon0.png"): continue
        assert os.path.getsize(os.path.join(base, name)) == os.path.getsize(local(T + rel)), rel; n += 1
assert n == 142 and digest(local(T + "eboot.bin")) == digest(os.path.join(app, "eboot.bin")) and digest(local(T + "rpcs3-code.bin")) == digest(os.path.join(app, "rpcs3-code.bin"))
p = json.load(open(local(T + "sce_sys/param.json"), encoding="utf-8")); o = json.load(open(os.path.join(app, "sce_sys/param.json"), encoding="utf-8"))
assert p["titleId"] == "PPSA99600" and p["conceptId"] == "99600" and p["contentId"] == "UP9000-PPSA99600_00-KONG3TILE0099600" and p["localizedParameters"] == {"defaultLanguage": "en-US", "en-US": {"titleName": "Made Up Game: One"}}
assert {k: v for k, v in p.items() if k not in ("titleId", "conceptId", "contentId", "localizedParameters")} == {k: v for k, v in o.items() if k not in ("titleId", "conceptId", "contentId", "localizedParameters")}
ic = open(local(T + "sce_sys/icon0.png"), "rb").read(); assert struct.unpack(">IIBB", ic[16:26]) == (512, 512, 8, 2) and ic != open(os.path.join(app, "sce_sys/icon0.png"), "rb").read()
assert open(local(T + "rpcs3-boot.txt")).read() == "/app0/rpcs3/games/BLUS99991\n" and digest(local(T + "PS3UPDAT.PUP")) == digest(pup)
for rel, data in f1.items(): assert open(local(T + "rpcs3/games/BLUS99991/" + rel), "rb").read() == data, rel
print("%-22s-> %d Kong3 files same size, pinned files identical, param.json/icon/boot file/game/PUP as designed, eboot.bin last" % ("checked", n))
before = len(order); rc, out = run(["--game", g1, "--pup", pup]); again = order[before:]
print("%-22s-> exit %d | re-sent: %s" % ("same command again", rc, [x.rsplit("/", 1)[1] for x in again])); assert rc == 0 and "continuing" in out and sorted(x[len(T):] for x in again) == ["kong3-tile.txt", "rpcs3-boot.txt", "sce_sys/icon0.png", "sce_sys/param.json"]
os.remove(local(T + "rpcs3-code.bin")); before = len(order); rc, out = run(["--game", g1, "--pup", pup]); print("%-22s-> exit %d | new big copies: %d" % ("after a cut", rc, len(order) - before - 4)); assert rc == 0 and T + "rpcs3-code.bin" in order[before:]
rc, out = run(["--game", g2, "--pup", pup]); print("%-22s-> exit %d" % ("second game", rc)); assert rc == 0 and "PPSA99601" in out and "gets Kong3's picture" in out
assert open(local(H + "PPSA99601/sce_sys/icon0.png"), "rb").read() == open(os.path.join(app, "sce_sys/icon0.png"), "rb").read()
cg = local(H + "PPSA99200/rpcs3/games/On Console (USA)"); os.makedirs(os.path.dirname(cg), exist_ok=True); f3 = game(cg, "Console Game", "BLUS99993")
flags["refuse_rename"] = True; rc, out = run(["--console-game", "On Console (USA)", "--pup", pup]); flags["refuse_rename"] = False
print("%-22s-> exit %d" % ("server cannot move", rc)); assert rc == 2 and "could not move" in out and os.path.isdir(cg) and not os.path.exists(local(H + "PPSA99602/eboot.bin")) and not os.path.exists(local(H + "PPSA99602/sce_sys/param.json"))
rc, out = run(["--console-game", "On Console (USA)", "--pup", pup]); print("%-22s-> exit %d | moved: %s" % ("game from the console", rc, len(renames) == 1)); assert rc == 0 and "PPSA99602" in out and "continuing" in out, out
assert renames == [("/data/homebrew/PPSA99200/rpcs3/games/On Console (USA)", "/data/homebrew/PPSA99602/rpcs3/games/BLUS99993")] and not os.path.exists(cg)
for rel, data in f3.items(): assert open(local(H + "PPSA99602/rpcs3/games/BLUS99993/" + rel), "rb").read() == data, rel
assert json.load(open(local(H + "PPSA99602/sce_sys/param.json")))["localizedParameters"]["en-US"]["titleName"] == "Console Game" and open(local(H + "PPSA99602/rpcs3-boot.txt")).read() == "/app0/rpcs3/games/BLUS99993\n"
rc, out = run(["--console-game", "On Console (USA)", "--pup", pup]); print("%-22s-> exit %d" % ("same again, after move", rc)); assert rc == 0 and len(renames) == 1 and "DONE" in out, out
rc, out = run(["--list"]); rows = [l[11:].strip() for l in out.splitlines() if "PPSA996" in l]; print("%-22s-> %s" % ("list", rows)); assert rc == 0 and len(rows) == 3 and "Made Up Game: One (BLUS99991)" in rows[0]
g4 = os.path.join(src, "Fourth"); game(g4, "Fourth Game", "BLUS99994")
rc, out = run(["--game", g4]); print("%-22s-> exit %d" % ("no --pup, none on console", rc)); assert rc == 2 and "holds no PS3UPDAT.PUP" in out and not os.path.exists(local(H + "PPSA99603"))
shutil.copy(pup, local(H + "PPSA99200/PS3UPDAT.PUP"))
rc, out = run(["--game", g4]); print("%-22s-> exit %d" % ("no --pup, from console", rc)); assert rc == 0 and "fetching the PS3 system software" in out and digest(local(H + "PPSA99603/PS3UPDAT.PUP")) == digest(pup), out
rc, out = run(["--game", g4]); print("%-22s-> exit %d" % ("same again", rc)); assert rc == 0 and "fetching" not in out
assert all(a.startswith("/data/homebrew/PPSA996") for a in order)
shutil.rmtree(root); shutil.rmtree(src); print("ALL OK")
