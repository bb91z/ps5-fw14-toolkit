import hashlib, os, shutil, socket, subprocess, sys, tempfile, threading
script = sys.argv[1]
root = tempfile.mkdtemp(prefix="ftpstand-"); src = tempfile.mkdtemp(prefix="ps2src-")
order = []; deleted = []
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
            assert arg == "/data/PCSX2/flags/gametile_off", arg
            order.append(arg); send("150 go"); d, _ = data.accept()
            with open(local(arg), "wb") as out:
                while True:
                    b = d.recv(1 << 16)
                    if not b: break
                    out.write(b)
            d.close(); data.close(); send("226 done")
        elif cmd == "DELE":
            assert arg == "/data/PCSX2/flags/gametile_off", arg
            deleted.append(arg)
            try: os.remove(local(arg)); send("250 ok")
            except OSError: send("550 no")
        elif cmd == "RETR":
            assert arg.startswith("/data/PCSX2/tiles/"), arg
            if not os.path.isfile(local(arg)): send("550 no"); continue
            send("150 go"); d, _ = data.accept(); d.sendall(open(local(arg), "rb").read()); d.close(); data.close(); send("226 done")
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
import time
os.makedirs(local("/data/PCSX2/flags")); os.makedirs(local("/data/PCSX2/tiles"))
flag = local("/data/PCSX2/flags/gametile_off"); other = local("/data/PCSX2/flags/kp_nodrive")
open(flag, "wb").close(); open(other, "wb").close()
def run2(action, p=port):
    r = subprocess.run([sys.executable, "-I", "-B", script, action, "--host", "127.0.0.1", "--port", str(p)], capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout
rc, out = run2("on", free()); print("no server   -> exit", rc); assert rc == 2 and "Nothing was changed" in out
rc, out = run2("status"); print("status      -> exit", rc); assert rc == 0 and "tiles are off" in out and "no alive.txt" in out and os.path.exists(flag) and not deleted and not order
rc, out = run2("on"); print("on          -> exit", rc); assert rc == 0 and "TILES ARE ON" in out and not os.path.exists(flag) and '"No helper"' in out and "Power the console off fully" in out and os.path.exists(other) and deleted == ["/data/PCSX2/flags/gametile_off"]
rc, out = run2("on"); print("on again    -> exit", rc); assert rc == 0 and "was not there" in out and len(deleted) == 1
open(local("/data/PCSX2/tiles/alive.txt"), "w").write("%d 77 gametile 1\n" % int(time.time()))
open(local("/data/PCSX2/tiles/state.txt"), "w").write("PPSA99251\t/data/PCSX2/games/x.iso\tSLUS-00000\tMade Up \x1b[31mGame\tok\nshort\tline\n")
rc, out = run2("status"); print("status, on  -> exit", rc, "|", [l[11:] for l in out.splitlines() if "tile PPSA" in l])
assert rc == 0 and "tiles are on" in out and "seconds ago" in out and "No helper" not in out and "tile PPSA99251 | Made Up ?[31mGame | ok" in out and "\x1b" not in out
rc, out = run2("off"); print("off         -> exit", rc); assert rc == 0 and "TILES ARE OFF" in out and os.path.getsize(flag) == 0 and order == ["/data/PCSX2/flags/gametile_off"]
rc, out = run2("off"); print("off again   -> exit", rc); assert rc == 0 and len(order) == 1
shutil.rmtree(root); shutil.rmtree(src); print("ALL OK")
