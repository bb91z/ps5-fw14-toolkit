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
            assert arg.startswith(("/data/PCSX2/bios/", "/data/PCSX2/games/")), arg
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
# made-up stand-in files with the same kind of names (spaces, brackets, commas)
os.makedirs(os.path.join(src, "ps2 bios usa", "X_(NTSC)"))
bios = os.path.join(src, "ps2 bios usa", "X_(NTSC)", "FAKE-70012_BIOS_V12_USA_200.BIN")
open(bios, "wb").write(b"RESET\0" + b"ROMVER\0" + os.urandom(4 * 1048576 - 13))
game = os.path.join(src, "Made Up Game (USA) (En,Fr,De,Es,It).iso")
open(game, "wb").write(os.urandom(3 * 1048576 + 17))
small = os.path.join(src, "ps1.bin"); open(small, "wb").write(b"x" * 524288)
notbios = os.path.join(src, "random.bin"); open(notbios, "wb").write(b"\0" * (4 * 1048576))
rar = os.path.join(src, "game.rar"); open(rar, "wb").write(b"x" * (2 * 1048576))
for label, args, want in (("nothing given", [], 2), ("512 KB bios", ["--bios", small], 2), ("4 MB, not a bios", ["--bios", notbios], 2),
                          ("game as .rar", ["--game", rar], 2), ("missing file", ["--game", game + "x.iso"], 2)):
    rc, out = run(args); print("%-18s-> exit %d" % (label, rc)); assert rc == want and "Nothing was copied" in out and not order, out
rc, out = run(["--bios", bios, "--game", game], free()); print("%-18s-> exit %d" % ("no server", rc)); assert rc == 2 and "Nothing was copied" in out
rc, out = run(["--bios", bios, "--game", game]); print("%-18s-> exit %d | %s" % ("first copy", rc, out.strip().splitlines()[-2][11:]))
assert rc == 0 and order == ["/data/PCSX2/bios/" + os.path.basename(bios), "/data/PCSX2/games/" + os.path.basename(game)], order
assert digest(local(order[0])) == digest(bios) and digest(local(order[1])) == digest(game)
rc, out = run(["--bios", bios, "--game", game]); print("%-18s-> exit %d | %s" % ("second run", rc, out.strip().splitlines()[-2][11:])); assert rc == 0 and len(order) == 2
with open(local(order[1]), "r+b") as f: f.truncate(1000)   # a game that was cut in the middle
rc, out = run(["--bios", bios, "--game", game]); print("%-18s-> exit %d | new copies: %d" % ("after a cut", rc, len(order) - 2))
assert rc == 0 and len(order) == 3 and digest(local(order[2])) == digest(game)
shutil.rmtree(root); shutil.rmtree(src); print("ALL OK")
