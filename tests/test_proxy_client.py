import json, os, socket, subprocess, sys, threading

def serve_once(listener, handler):
    conn, _ = listener.accept()
    handler(conn)
    conn.close()

# Fake bridge: reads one JSON line, replies ok
bridge = socket.socket(); bridge.bind(("127.0.0.1", 0)); bridge.listen(1)
bridge_port = bridge.getsockname()[1]
def bridge_handler(conn):
    data = b""
    while b"\n" not in data:
        data += conn.recv(4096)
    req = json.loads(data)
    assert req["command"] == "ping" and req.get("signature") and req.get("nonce") and "token" not in req, req
    conn.sendall(b'{"ok": true, "result": {"via": "proxy"}}\n')
threading.Thread(target=serve_once, args=(bridge, bridge_handler), daemon=True).start()

# Minimal HTTP CONNECT proxy
proxy = socket.socket(); proxy.bind(("127.0.0.1", 0)); proxy.listen(1)
proxy_port = proxy.getsockname()[1]
def proxy_handler(conn):
    data = b""
    while b"\r\n\r\n" not in data:
        data += conn.recv(4096)
    line = data.split(b"\r\n")[0].decode()
    assert line.startswith(f"CONNECT 127.0.0.1:{bridge_port}"), line
    upstream = socket.create_connection(("127.0.0.1", bridge_port))
    conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    def pump(a, b):
        try:
            while True:
                chunk = a.recv(4096)
                if not chunk: break
                b.sendall(chunk)
        except OSError: pass
        finally:
            try: b.shutdown(socket.SHUT_WR)
            except OSError: pass
    t = threading.Thread(target=pump, args=(conn, upstream), daemon=True); t.start()
    pump(upstream, conn)
threading.Thread(target=serve_once, args=(proxy, proxy_handler), daemon=True).start()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
output_dir = os.path.join(ROOT, "tests", "output")
os.makedirs(output_dir, exist_ok=True)
key_path = os.path.join(output_dir, "test-signing-key.pem")
if not os.path.isfile(key_path):
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA",
                    "-pkeyopt", "rsa_keygen_bits:2048", "-out", key_path],
                   check=True, capture_output=True, timeout=60)
proc = subprocess.run(
    [sys.executable, os.path.join(ROOT, "connector", "muse_blender_client.py"),
     "--host", "127.0.0.1", "--port", str(bridge_port), "--key", key_path,
     "--proxy", f"http://127.0.0.1:{proxy_port}", "ping"],
    capture_output=True, text=True, timeout=30)
print(proc.stdout, proc.stderr, "exit=", proc.returncode)
assert proc.returncode == 0 and '"via": "proxy"' in proc.stdout
print("PROXY-TEST-PASS")
