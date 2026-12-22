import hashlib, os, shutil, socket, subprocess, sys, tempfile, threading
script, zipdir, helper = sys.argv[1:4]
root = tempfile.mkdtemp(prefix="ftpstand-")
order = []
OK = ("/data/PCSX2/", "/data/PS5SX2-Installer/", "/data/homebrew/PPSA99203/")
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
            assert arg.startswith(OK), arg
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
def run(p=port):
    r = subprocess.run([sys.executable, "-I", "-B", script, "--host", "127.0.0.1", "--port", str(p)], capture_output=True, text=True, timeout=300)
    return r.returncode, r.stdout
def digest(path): return hashlib.sha256(open(path, "rb").read()).hexdigest()
rc, out = run(free()); print("no server       -> exit", rc); assert rc == 2 and "Nothing was copied" in out
# the owner's own settings file and BIOS are already there
os.makedirs(local("/data/PCSX2/bios")); open(local("/data/PCSX2/bios/mine.bin"), "wb").write(b"my bios")
open(local("/data/PCSX2/gs.ini"), "wb").write(b"my settings")
rc, out = run(); print("first copy      -> exit", rc, "|", out.strip().splitlines()[-2][11:])
assert rc == 0 and len(order) == 74, len(order)
assert order[-1] == "/data/homebrew/PPSA99203/eboot.bin" and order[-2].endswith("/sce_sys/param.json")
assert open(local("/data/PCSX2/gs.ini"), "rb").read() == b"my settings" and open(local("/data/PCSX2/bios/mine.bin"), "rb").read() == b"my bios"
A = "/data/homebrew/PPSA99203/"
assert digest(local(A + "PS5SXHelper.elf")) == digest(helper) != digest(os.path.join(zipdir, "PPSA99203/PS5SXHelper.elf"))
assert not os.path.exists(local(A + "PS5SX2Installer.elf"))
assert digest(local(A + "eboot.bin")) == digest(os.path.join(zipdir, "PPSA99203/eboot.bin"))
flags = sorted(os.listdir(local("/data/PCSX2/flags")))
assert len(flags) == 25 and all(os.path.getsize(local("/data/PCSX2/flags/" + f)) == 0 for f in flags), flags
for f in ("kp_nodrive", "kp_nowatcher", "gametile_off", "disctile_nowarm", "disctile_smnotify", "disctile_nobadge", "disctile_nohide", "disctile_nopurge", "logger_noautoload", "noupdatecheck", "jitdirect", "fastmem"): assert f in flags, f
assert os.path.getsize(local("/data/PS5SX2-Installer/no-log-upload")) == 0
for d in ("bios", "games", "logs", "memcards", "savestates"): assert os.path.isdir(local("/data/PCSX2/" + d)), d
n = 0
for base, _, names in os.walk(os.path.join(zipdir, "PCSX2/resources")):
    for name in names:
        a = os.path.join(base, name); b = local("/data/PCSX2/resources/" + os.path.relpath(a, os.path.join(zipdir, "PCSX2/resources")))
        assert digest(a) == digest(b); n += 1
print("checked         -> helper is the rebuilt one, installer absent, 25 switches, %d resource files identical, owner's files untouched" % n)
before = len(order); rc, out = run(); print("second run      -> exit", rc, "|", out.strip().splitlines()[-2][11:]); assert rc == 0 and len(order) == before
os.remove(local(A + "eboot.bin")); rc, out = run(); print("after a cut     -> exit", rc, "| new files:", len(order) - before); assert rc == 0 and len(order) == before + 1
shutil.rmtree(root); print("ALL OK")
