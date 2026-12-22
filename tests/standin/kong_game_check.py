import hashlib, os, shutil, socket, subprocess, sys, tempfile, threading
script = sys.argv[1]
root = tempfile.mkdtemp(prefix="ftpstand-"); src = tempfile.mkdtemp(prefix="ps2src-")
order = []
def free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
def local(path):
    full = os.path.normpath(os.path.join(root, path.lstrip("/")))
    assert full == root or full.startswith(root + os.sep), path
    return full
def session(c):
    f = c.makefile("rb"); data = None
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
            try:
                assert os.path.isfile(local(arg)); send("213 %d" % os.path.getsize(local(arg)))
            except (OSError, AssertionError): send("550 no")
        elif cmd == "STOR":
            assert arg.startswith("/data/homebrew/PPSA99200/rpcs3/games/"), arg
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
    r = subprocess.run([sys.executable, "-I", "-B", script, "--host", "127.0.0.1", "--port", str(p)] + args, capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout
def digest(path): return hashlib.sha256(open(path, "rb").read()).hexdigest()
# a made-up game folder with the same kind of name (spaces, brackets, commas)
G = "/data/homebrew/PPSA99200/rpcs3/games/"
name = "Made Up Game (USA) (En,Fr,Es,It)"
game = os.path.join(src, name, name)
files = {"PS3_DISC.SFB": b"sfb", "PS3_GAME/PARAM.SFO": b"\0PSF" + os.urandom(900), "PS3_GAME/ICON0.PNG": os.urandom(5000),
         "PS3_GAME/USRDIR/EBOOT.BIN": os.urandom(700000), "PS3_GAME/USRDIR/game/worlds/sp/a b.vid": os.urandom(3 * 1048576), "PS3_GAME/USRDIR/empty.dat": b""}
for rel, data in files.items():
    os.makedirs(os.path.dirname(os.path.join(game, rel)), exist_ok=True); open(os.path.join(game, rel), "wb").write(data)
open(os.path.join(game, ".DS_Store"), "wb").write(b"mac"); open(os.path.join(src, name, "note.txt"), "w").write("not part of the game")
nosfo = os.path.join(src, "outer"); os.makedirs(os.path.join(nosfo, "x"))
rar = os.path.join(src, "game.rar"); open(rar, "wb").write(b"x" * (2 * 1048576))
iso = os.path.join(src, "Other Game.iso"); open(iso, "wb").write(os.urandom(2 * 1048576 + 5))
for label, args, want in (("nothing given", [], 2), ("outer folder", ["--game", os.path.join(src, name)], 2), ("no PARAM.SFO", ["--game", nosfo], 2),
                          ("a .rar file", ["--game", rar], 2), ("missing", ["--game", game + "x"], 2)):
    rc, out = run(args); print("%-18s-> exit %d" % (label, rc)); assert rc == want and "Nothing was copied" in out and not order, out
rc, out = run(["--game", game], free()); print("%-18s-> exit %d" % ("no server", rc)); assert rc == 2
rc, out = run(["--game", game + "/"]); print("%-18s-> exit %d | %s" % ("first copy", rc, out.strip().splitlines()[-2][11:]))
assert rc == 0 and len(order) == 6 and order[-1] == G + name + "/PS3_GAME/PARAM.SFO", order
for rel, data in files.items(): assert open(local(G + name + "/" + rel), "rb").read() == data, rel
assert not os.path.exists(local(G + name + "/.DS_Store")) and not os.path.exists(local(G + name + "/note.txt")) and not os.path.exists(local(G + "note.txt"))
rc, out = run(["--game", game]); print("%-18s-> exit %d | %s" % ("second run", rc, out.strip().splitlines()[-2][11:])); assert rc == 0 and len(order) == 6
os.remove(local(G + name + "/PS3_GAME/USRDIR/EBOOT.BIN")); rc, out = run(["--game", game]); print("%-18s-> exit %d | new copies: %d" % ("after a cut", rc, len(order) - 6)); assert rc == 0 and len(order) == 7
rc, out = run(["--game", iso]); print("%-18s-> exit %d" % ("an .iso file", rc)); assert rc == 0 and order[-1] == G + "Other Game.iso" and digest(local(order[-1])) == digest(iso)
shutil.rmtree(root); shutil.rmtree(src); print("ALL OK")
