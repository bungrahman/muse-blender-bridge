"""Muse Blender Bridge — add-on Blender khusus untuk Muse AI.

Menjalankan server TCP kecil di dalam Blender yang menerima perintah
JSON (satu baris per koneksi) dari Muse. Setiap perintah wajib membawa
tanda tangan RSA (PKCS#1 v1.5 + SHA-256) dari kunci privat Muse;
addon hanya memegang kunci PUBLIK Muse, jadi tidak ada rahasia bersama
yang perlu dikirim atau disimpan di laptop. Tanda tangan tidak valid,
timestamp kedaluwarsa, atau nonce yang pernah dipakai → ditolak,
tidak ada apa pun yang dieksekusi.

Kode orisinal, ditulis untuk proyek Habibi + Muse. Tanpa telemetri,
tanpa panggilan jaringan keluar.
"""

import base64
import contextlib
import datetime
import hashlib
import hmac
import io
import json
import os
import queue
import socket
import threading
import time
import traceback

import bpy

bl_info = {
    "name": "Muse Blender Bridge",
    "author": "Habibi + Muse",
    "version": (1, 1, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar (N) > Muse Bridge",
    "description": "Jembatan perintah JSON bertanda tangan kunci publik Muse",
    "category": "Interface",
}

BRIDGE_VERSION = "1.1.0"
DEFAULT_PORT = 9927
MAX_REQUEST_BYTES = 1_000_000  # 1 MB per permintaan
READ_TIMEOUT_SECONDS = 15
EXECUTE_TIMEOUT_SECONDS = 900  # render animasi bisa lama
MAX_TIMESTAMP_SKEW_SECONDS = 300
NONCE_CACHE_SECONDS = 600
DEFAULT_EXPONENT = 65537
# DigestInfo prefix untuk SHA-256 (DER): SEQUENCE { SEQUENCE { OID sha256,
# NULL }, OCTET STRING } — bagian tetap sebelum hash 32 byte.
_SHA256_DIGESTINFO_PREFIX = bytes.fromhex(
    "3031300d060960864801650304020105000420"
)


# ---------------------------------------------------------------------------
# Eksekusi perintah (selalu di main thread Blender)
# ---------------------------------------------------------------------------

def _cmd_ping(params):
    return {
        "bridge_version": BRIDGE_VERSION,
        "blender_version": bpy.app.version_string,
        "blend_file": bpy.data.filepath or None,
    }


def _cmd_get_scene_info(params):
    scene = bpy.context.scene
    objects = [
        {
            "name": obj.name,
            "type": obj.type,
            "location": [round(float(v), 4) for v in obj.location],
        }
        for obj in scene.objects
    ]
    render = scene.render
    return {
        "scene_name": scene.name,
        "objects": objects,
        "object_count": len(objects),
        "camera": scene.camera.name if scene.camera else None,
        "render": {
            "engine": render.engine,
            "resolution_x": render.resolution_x,
            "resolution_y": render.resolution_y,
            "resolution_percentage": render.resolution_percentage,
            "fps": render.fps,
            "frame_start": scene.frame_start,
            "frame_end": scene.frame_end,
            "frame_current": scene.frame_current,
        },
    }


def _cmd_execute_bpy(params):
    code = params.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("parameter 'code' (string) wajib diisi")
    namespace = {"bpy": bpy, "__name__": "__muse_bridge_exec__"}
    stdout_buffer = io.StringIO()
    with contextlib.redirect_stdout(stdout_buffer):
        exec(compile(code, "<muse-bridge>", "exec"), namespace)
    result = namespace.get("result")
    try:
        json.dumps(result)
    except (TypeError, ValueError):
        result = repr(result)
    return {"stdout": stdout_buffer.getvalue(), "result": result}


def _cmd_render_still(params):
    filepath = params.get("filepath")
    if not isinstance(filepath, str) or not filepath:
        raise ValueError("parameter 'filepath' wajib diisi")
    filepath = os.path.abspath(os.path.expanduser(filepath))
    os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)

    scene = bpy.context.scene
    render = scene.render
    saved = {
        "filepath": render.filepath,
        "resolution_x": render.resolution_x,
        "resolution_y": render.resolution_y,
        "resolution_percentage": render.resolution_percentage,
        "file_format": render.image_settings.file_format,
    }
    cycles = getattr(scene, "cycles", None)
    saved_samples = cycles.samples if cycles is not None else None
    try:
        if params.get("resolution_x"):
            render.resolution_x = int(params["resolution_x"])
        if params.get("resolution_y"):
            render.resolution_y = int(params["resolution_y"])
        render.resolution_percentage = 100
        render.image_settings.file_format = "PNG"
        render.filepath = filepath
        if params.get("samples") and cycles is not None and render.engine == "CYCLES":
            cycles.samples = int(params["samples"])
        bpy.ops.render.render(write_still=True)
    finally:
        render.filepath = saved["filepath"]
        render.resolution_x = saved["resolution_x"]
        render.resolution_y = saved["resolution_y"]
        render.resolution_percentage = saved["resolution_percentage"]
        render.image_settings.file_format = saved["file_format"]
        if cycles is not None and saved_samples is not None:
            cycles.samples = saved_samples

    if not os.path.isfile(filepath):
        raise RuntimeError(f"render selesai tapi file tidak ditemukan: {filepath}")
    return {"filepath": filepath, "size_bytes": os.path.getsize(filepath)}


def _cmd_save_copy(params):
    filepath = params.get("filepath")
    if filepath:
        filepath = os.path.abspath(os.path.expanduser(str(filepath)))
    elif bpy.data.filepath:
        base, ext = os.path.splitext(bpy.data.filepath)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        filepath = f"{base}_backup-{stamp}{ext or '.blend'}"
    else:
        raise ValueError(
            "scene belum pernah disimpan; berikan parameter 'filepath' untuk save_copy"
        )
    os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=filepath, copy=True)
    return {"filepath": filepath, "size_bytes": os.path.getsize(filepath)}


COMMANDS = {
    "ping": _cmd_ping,
    "get_scene_info": _cmd_get_scene_info,
    "execute_bpy": _cmd_execute_bpy,
    "render_still": _cmd_render_still,
    "save_copy": _cmd_save_copy,
}


def _execute_command(command, params):
    handler = COMMANDS.get(command)
    if handler is None:
        return {"ok": False, "error": f"perintah tidak dikenal: {command!r}"}
    try:
        return {"ok": True, "result": handler(params or {})}
    except Exception:
        return {"ok": False, "error": traceback.format_exc()}


# ---------------------------------------------------------------------------
# Autentikasi tanda tangan RSA (pure Python, tanpa dependensi)
# ---------------------------------------------------------------------------

def parse_public_key(text):
    """Parse kunci publik Muse dari teks preference.

    Format yang diterima:
      - "<modulus_hex>"                 (eksponen default 65537)
      - "<modulus_hex>:<exponent>"
    Spasi/baris baru diabaikan, awalan 0x boleh. Mengembalikan (n, e).
    Melempar ValueError kalau kosong/tidak valid.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError(
            "kunci publik Muse kosong; paste modulus hex kunci publik "
            "Muse dulu sebelum Start"
        )
    cleaned = "".join(text.split())
    if ":" in cleaned:
        modulus_hex, _, exponent_text = cleaned.partition(":")
        try:
            exponent = int(exponent_text, 10)
        except ValueError:
            raise ValueError("eksponen kunci publik tidak valid") from None
    else:
        modulus_hex, exponent = cleaned, DEFAULT_EXPONENT
    if modulus_hex.lower().startswith("0x"):
        modulus_hex = modulus_hex[2:]
    try:
        modulus = int(modulus_hex, 16)
    except ValueError:
        raise ValueError("modulus kunci publik bukan hex yang valid") from None
    if modulus.bit_length() < 2048:
        raise ValueError("modulus kunci publik terlalu pendek (minimal RSA 2048)")
    if exponent < 3 or exponent % 2 == 0:
        raise ValueError("eksponen kunci publik tidak valid")
    return modulus, exponent


def canonical_request_bytes(command, params, timestamp, nonce):
    """Representasi kanonis yang ditandatangani Muse dan diverifikasi di sini.

    Harus identik byte-per-byte dengan sisi klien.
    """
    payload = {
        "command": command,
        "params": params or {},
        "timestamp": timestamp,
        "nonce": nonce,
    }
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def verify_signature(modulus, exponent, message, signature_b64):
    """Verifikasi RSA PKCS#1 v1.5 + SHA-256 secara ketat. True/False."""
    try:
        signature = base64.b64decode(signature_b64, validate=True)
    except (ValueError, TypeError):
        return False
    key_bytes = (modulus.bit_length() + 7) // 8
    if len(signature) != key_bytes:
        return False
    sig_int = int.from_bytes(signature, "big")
    if sig_int >= modulus:
        return False
    encoded = pow(sig_int, exponent, modulus).to_bytes(key_bytes, "big")
    digest = hashlib.sha256(message).digest()
    tail = _SHA256_DIGESTINFO_PREFIX + digest
    if key_bytes < len(tail) + 11:
        return False
    expected = (
        b"\x00\x01"
        + b"\xff" * (key_bytes - len(tail) - 3)
        + b"\x00"
        + tail
    )
    return hmac.compare_digest(encoded, expected)


# ---------------------------------------------------------------------------
# Server TCP (thread socket tidak pernah menyentuh bpy)
# ---------------------------------------------------------------------------

class _PendingRequest:
    __slots__ = ("command", "params", "done", "response")

    def __init__(self, command, params):
        self.command = command
        self.params = params
        self.done = threading.Event()
        self.response = None


class BridgeServer:
    def __init__(self, bind_address, port, public_key_text):
        self.bind_address = bind_address
        self.port = int(port)
        # Parse sekarang juga: kunci kosong/tidak valid = server tidak
        # boleh jalan sama sekali (semua permintaan pasti ditolak).
        self._modulus, self._exponent = parse_public_key(public_key_text)
        self._queue = queue.Queue()
        self._socket = None
        self._thread = None
        self._stopping = threading.Event()
        self._seen_nonces = {}
        self._nonce_lock = threading.Lock()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.bind_address, self.port))
        sock.listen(4)
        sock.settimeout(0.5)
        self._socket = sock
        self._stopping.clear()
        self._thread = threading.Thread(
            target=self._accept_loop, name="muse-bridge-server", daemon=True
        )
        self._thread.start()

    def stop(self):
        self._stopping.set()
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def _accept_loop(self):
        while not self._stopping.is_set():
            try:
                conn, _addr = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(
                target=self._handle_connection, args=(conn,), daemon=True
            ).start()

    def _handle_connection(self, conn):
        try:
            conn.settimeout(READ_TIMEOUT_SECONDS)
            raw = b""
            while b"\n" not in raw:
                if len(raw) > MAX_REQUEST_BYTES:
                    self._send(conn, {"ok": False, "error": "permintaan terlalu besar"})
                    return
                chunk = conn.recv(65536)
                if not chunk:
                    break
                raw += chunk
            line = raw.split(b"\n", 1)[0].strip()
            if not line:
                self._send(conn, {"ok": False, "error": "permintaan kosong"})
                return
            try:
                request = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._send(conn, {"ok": False, "error": "JSON tidak valid"})
                return

            auth_error = self._authenticate(request)
            if auth_error is not None:
                # Tanda tangan/timestamp/nonce tidak lolos: tolak tanpa
                # mengeksekusi apa pun.
                self._send(conn, {"ok": False, "error": auth_error})
                return

            pending = _PendingRequest(request.get("command"), request.get("params"))
            self._queue.put(pending)
            if not pending.done.wait(timeout=EXECUTE_TIMEOUT_SECONDS):
                self._send(conn, {"ok": False, "error": "timeout menunggu Blender"})
                return
            self._send(conn, pending.response)
        except (OSError, socket.timeout):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _authenticate(self, request):
        """None kalau lolos; string kode error kalau ditolak."""
        if not isinstance(request, dict):
            return "auth_failed"
        command = request.get("command")
        params = request.get("params") or {}
        timestamp = request.get("timestamp")
        nonce = request.get("nonce")
        signature = request.get("signature")
        if not isinstance(command, str) or not command:
            return "auth_failed"
        if not isinstance(params, dict):
            return "auth_failed"
        if not isinstance(timestamp, (int, float)) or isinstance(timestamp, bool):
            return "auth_failed"
        if not isinstance(nonce, str) or not (16 <= len(nonce) <= 128):
            return "auth_failed"
        if not isinstance(signature, str) or not signature:
            return "auth_failed"
        now = time.time()
        if abs(now - float(timestamp)) > MAX_TIMESTAMP_SKEW_SECONDS:
            return "timestamp_expired"
        message = canonical_request_bytes(command, params, timestamp, nonce)
        if not verify_signature(
            self._modulus, self._exponent, message, signature
        ):
            return "auth_failed"
        # Nonce dicatat hanya setelah tanda tangan terbukti valid, dan
        # cek+catat dilakukan atomik supaya replay bersamaan tetap ketolak.
        with self._nonce_lock:
            expired = [
                seen for seen, expiry in self._seen_nonces.items() if expiry < now
            ]
            for seen in expired:
                del self._seen_nonces[seen]
            if nonce in self._seen_nonces:
                return "nonce_replay"
            self._seen_nonces[nonce] = now + NONCE_CACHE_SECONDS
        return None

    @staticmethod
    def _send(conn, payload):
        try:
            conn.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        except OSError:
            pass

    def process_queue(self):
        """Jalankan antrean perintah. HARUS dipanggil dari main thread."""
        processed = 0
        while True:
            try:
                pending = self._queue.get_nowait()
            except queue.Empty:
                break
            pending.response = _execute_command(pending.command, pending.params)
            pending.done.set()
            processed += 1
        return processed


_server = None


def start_server(bind_address, port, public_key_text):
    """Mulai server (dipakai operator UI dan test harness)."""
    global _server
    if _server is not None and _server.running:
        raise RuntimeError("Muse Blender Bridge sudah berjalan")
    _server = BridgeServer(bind_address, port, public_key_text)
    _server.start()
    if not bpy.app.timers.is_registered(_timer_process):
        bpy.app.timers.register(_timer_process, first_interval=0.1, persistent=True)
    return _server


def stop_server():
    global _server
    if bpy.app.timers.is_registered(_timer_process):
        bpy.app.timers.unregister(_timer_process)
    if _server is not None:
        _server.stop()
        _server = None


def server_running():
    return _server is not None and _server.running


def process_queue():
    """Pompa antrean manual (untuk mode background/headless tanpa event loop)."""
    if _server is not None:
        return _server.process_queue()
    return 0


def _timer_process():
    if _server is None or not _server.running:
        return None
    _server.process_queue()
    return 0.1


# ---------------------------------------------------------------------------
# UI Blender: preferences, operator, panel
# ---------------------------------------------------------------------------

class MuseBridgePreferences(bpy.types.AddonPreferences):
    bl_idname = __name__

    bind_address: bpy.props.StringProperty(
        name="Bind Address",
        description=(
            "Alamat dengar server. Pakai IP Tailscale laptop ini saja; "
            "JANGAN 0.0.0.0 dan jangan alamat publik"
        ),
        default="127.0.0.1",
    )
    port: bpy.props.IntProperty(
        name="Port", default=DEFAULT_PORT, min=1024, max=65535
    )
    public_key: bpy.props.StringProperty(
        name="Muse Public Key",
        description=(
            "Kunci publik Muse (modulus hex, eksponen default 65537; "
            "format modulus:eksponen juga diterima). Ini kunci publik, "
            "bukan rahasia — hanya Muse pemegang kunci privatnya yang "
            "bisa memberi perintah"
        ),
        default="",
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "bind_address")
        layout.prop(self, "port")
        layout.prop(self, "public_key")
        layout.label(
            text="Bind hanya ke IP Tailscale. Jangan 0.0.0.0 / publik.",
            icon="ERROR",
        )
        layout.label(
            text="Kunci publik bukan rahasia; perintah wajib bertanda tangan Muse.",
            icon="INFO",
        )


def _prefs(context):
    return context.preferences.addons[__name__].preferences


class MUSEBRIDGE_OT_start(bpy.types.Operator):
    bl_idname = "muse_bridge.start"
    bl_label = "Start Muse Bridge"
    bl_description = "Mulai server Muse Blender Bridge"

    def execute(self, context):
        prefs = _prefs(context)
        try:
            start_server(prefs.bind_address, prefs.port, prefs.public_key)
        except Exception as exc:
            self.report({"ERROR"}, f"Gagal start: {exc}")
            return {"CANCELLED"}
        self.report(
            {"INFO"}, f"Muse Bridge jalan di {prefs.bind_address}:{prefs.port}"
        )
        return {"FINISHED"}


class MUSEBRIDGE_OT_stop(bpy.types.Operator):
    bl_idname = "muse_bridge.stop"
    bl_label = "Stop Muse Bridge"
    bl_description = "Hentikan server Muse Blender Bridge"

    def execute(self, context):
        stop_server()
        self.report({"INFO"}, "Muse Bridge berhenti")
        return {"FINISHED"}


class MUSEBRIDGE_PT_panel(bpy.types.Panel):
    bl_label = "Muse Bridge"
    bl_idname = "MUSEBRIDGE_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Muse Bridge"

    def draw(self, context):
        layout = self.layout
        prefs = _prefs(context)
        if server_running():
            layout.label(text="Status: BERJALAN", icon="CHECKMARK")
            layout.label(text=f"{prefs.bind_address}:{prefs.port}")
            layout.operator("muse_bridge.stop", icon="PAUSE")
        else:
            layout.label(text="Status: berhenti", icon="X")
            layout.prop(prefs, "bind_address")
            layout.prop(prefs, "port")
            layout.prop(prefs, "public_key")
            layout.operator("muse_bridge.start", icon="PLAY")
        layout.label(text="Matikan kalau lagi tidak dipakai.", icon="INFO")


_CLASSES = (
    MuseBridgePreferences,
    MUSEBRIDGE_OT_start,
    MUSEBRIDGE_OT_stop,
    MUSEBRIDGE_PT_panel,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    stop_server()
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
