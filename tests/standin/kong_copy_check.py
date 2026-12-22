import hashlib, os, socket, subprocess, sys, tempfile, threading
script, source = sys.argv[1], sys.argv[2]
root = tempfile.mkdtemp(prefix="ftpstand-")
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
            try: send("213 %d" % os.path.getsize(local(arg)))
            except OSError: send("550 no")
        elif cmd == "STOR":
            assert arg.startswith("/data/homebrew/PPSA99200/"), arg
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
def run(*extra, p=port):
    r = subprocess.run([sys.executable, "-I", "-B", script, "--host", "127.0.0.1", "--port", str(p), *extra], capture_output=True, text=True, timeout=300)
    return r.returncode, r.stdout
rc, out = run(p=free()); print("no server   -> exit", rc); assert rc == 2 and "Nothing was copied" in out
bad = os.path.join(root, "bad.PUP"); open(bad, "wb").write(b"not a pup")
rc, out = run("--pup", bad); print("bad pup     -> exit", rc); assert rc == 2 and not order
pup = os.path.join(root, "PS3UPDAT.PUP"); open(pup, "wb").write(b"SCEUF\x00\x00\x00" + b"x" * 1000)
rc, out = run("--pup", pup); print("first copy  -> exit", rc); print("   ", out.strip().splitlines()[-1][11:])
assert rc == 0 and len(order) == 145, len(order)
assert order[-1].endswith("/eboot.bin") and order[-2].endswith("/sce_sys/param.json") and order[-3].endswith("/PS3UPDAT.PUP")
n = 0
for base, _, names in os.walk(source):
    for name in names:
        a = os.path.join(base, name); b = local("/data/homebrew/PPSA99200/" + os.path.relpath(a, source))
        assert hashlib.sha256(open(a, "rb").read()).digest() == hashlib.sha256(open(b, "rb").read()).digest(), a; n += 1
print("same bytes  ->", n, "files")
before = len(order); rc, out = run("--pup", pup); print("second run  -> exit", rc, "|", out.strip().splitlines()[-1][11:]); assert rc == 0 and len(order) == before
os.remove(local("/data/homebrew/PPSA99200/rpcs3-code.bin"))
rc, out = run(); print("after a cut -> exit", rc, "| new files:", len(order) - before); assert rc == 0 and len(order) == before + 1 and "PS3UPDAT.PUP was not copied" in out
print("ALL OK  (stand-in folder:", root, ")")
