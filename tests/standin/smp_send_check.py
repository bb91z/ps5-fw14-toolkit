import hashlib, http.server, socket, subprocess, sys, threading, time
script = sys.argv[1]
def free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
def run(*extra):
    r = subprocess.run([sys.executable, "-I", "-B", script, "--host", "127.0.0.1", *extra], capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout
# 1. no loader
lp, pp = free(), free()
rc, out = run("--port", str(lp), "--api-port", str(pp), "--wait", "3")
print("no loader      -> exit", rc, "|", out.strip().splitlines()[0][11:70]); assert rc == 2 and "Nothing was sent" in out
# 2. loader takes the file, page comes up after it
got = {}
def loader():
    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); srv.bind(("127.0.0.1", lp)); srv.listen(1)
    c, _ = srv.accept(); h = hashlib.sha256(); n = 0
    while True:
        b = c.recv(65536)
        if not b: break
        h.update(b); n += len(b)
    got["sha"], got["n"] = h.hexdigest(), n
    c.sendall(b"launcher: starting, firmware 14.00, pid 99\n\x1b[31mother\x07\n")
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0)); got["body"] = self.rfile.read(n); got["path"] = self.path
            self.send_response(200); self.end_headers(); self.wfile.write(b'{"ok":true,"version":"1.7beta13\x1b[2J"}')
        def log_message(self, *a): pass
    web = http.server.HTTPServer(("127.0.0.1", pp), H); got["web"] = web
    threading.Thread(target=web.serve_forever, daemon=True).start()
    time.sleep(3); c.close(); srv.close()
t = threading.Thread(target=loader, daemon=True); t.start(); time.sleep(0.3)
rc, out = run("--port", str(lp), "--api-port", str(pp), "--wait", "20")
print("loader + page  -> exit", rc, "| bytes", got.get("n"), "| sha matches pin:", got.get("sha") == "726728b27aa1954e6bc1bf5a7559da0c5c7981abc890cb517c219700ceab37cb")
for l in out.strip().splitlines(): print("    ", l)
assert rc == 0 and "SHADOWMOUNTPLUS IS UP" in out and "\x1b" not in out and "\x07" not in out
# 3. already running: nothing sent
rc, out = run("--port", str(lp), "--api-port", str(pp), "--wait", "3")
print("already up     -> exit", rc, "|", out.strip().splitlines()[0][11:80]); assert rc == 0 and "nothing was sent" in out
got["web"].shutdown()
# 4. loader takes the file, no page
lp2, pp2 = free(), free()
def loader2():
    srv = socket.socket(); srv.bind(("127.0.0.1", lp2)); srv.listen(1); c, _ = srv.accept()
    while c.recv(65536): pass
    c.close(); srv.close()
threading.Thread(target=loader2, daemon=True).start(); time.sleep(0.3)
rc, out = run("--port", str(lp2), "--api-port", str(pp2), "--wait", "4")
print("no page        -> exit", rc, "|", out.strip().splitlines()[-3][11:80]); assert rc == 3 and "Do not send it again" in out
assert got["path"] == "/api/v1/version" and got["body"] == b"{}"
print("ALL OK")
