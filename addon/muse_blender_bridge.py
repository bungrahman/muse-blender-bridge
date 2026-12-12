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
    "version": (1, 2, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar (N) > Muse Bridge",
    "description": "Jembatan perintah JSON bertanda tangan kunci publik Muse",
    "category": "Interface",
}

BRIDGE_VERSION = "1.2.0"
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


def _round_vec(values):
    return [round(float(v), 4) for v in values]


def _cmd_get_object_info(params):
    name = params.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("parameter 'name' (string) wajib diisi")
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise ValueError(f"objek tidak ditemukan: {name!r}")
    info = {
        "name": obj.name,
        "type": obj.type,
        "location": _round_vec(obj.location),
        "rotation_euler": _round_vec(obj.rotation_euler),
        "scale": _round_vec(obj.scale),
        "dimensions": _round_vec(obj.dimensions),
        "parent": obj.parent.name if obj.parent else None,
        "children": [child.name for child in obj.children],
        "materials": [
            slot.material.name if slot.material else None
            for slot in obj.material_slots
        ],
        "modifiers": [
            {"name": mod.name, "type": mod.type} for mod in obj.modifiers
        ],
        "constraints": [
            {"name": con.name, "type": con.type} for con in obj.constraints
        ],
        "visible": not obj.hide_get(),
        "hide_render": bool(obj.hide_render),
        "selected": bool(obj.select_get()),
    }
    if obj.type == "MESH" and obj.data is not None:
        info["mesh"] = {
            "vertices": len(obj.data.vertices),
            "edges": len(obj.data.edges),
            "polygons": len(obj.data.polygons),
        }
    action = None
    if obj.animation_data is not None and obj.animation_data.action is not None:
        action = obj.animation_data.action.name
    info["animation_action"] = action
    return info


def _find_view3d_area():
    window = bpy.context.window
    if window is None or window.screen is None:
        return None, None, None
    for area in window.screen.areas:
        if area.type == "VIEW_3D":
            region = next(
                (r for r in area.regions if r.type == "WINDOW"), None
            )
            return window, area, region
    return window, None, None


def _cmd_viewport_screenshot(params):
    if bpy.app.background:
        raise RuntimeError(
            "viewport_screenshot hanya bisa di Blender GUI; "
            "mode background/headless tidak punya viewport. "
            "Pakai render_still untuk verifikasi visual headless."
        )
    filepath = params.get("filepath")
    if not isinstance(filepath, str) or not filepath:
        raise ValueError("parameter 'filepath' wajib diisi")
    filepath = os.path.abspath(os.path.expanduser(filepath))
    if not filepath.lower().endswith(".png"):
        filepath += ".png"
    os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
    window, area, region = _find_view3d_area()
    if area is None or region is None:
        raise RuntimeError(
            "tidak ada area 3D Viewport aktif untuk di-screenshot"
        )
    scene = bpy.context.scene
    render = scene.render
    saved = {
        "filepath": render.filepath,
        "resolution_x": render.resolution_x,
        "resolution_y": render.resolution_y,
        "resolution_percentage": render.resolution_percentage,
        "file_format": render.image_settings.file_format,
    }
    try:
        if params.get("resolution_x"):
            render.resolution_x = int(params["resolution_x"])
        if params.get("resolution_y"):
            render.resolution_y = int(params["resolution_y"])
        render.resolution_percentage = 100
        render.image_settings.file_format = "PNG"
        render.filepath = filepath
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.render.opengl(write_still=True, view_context=True)
    finally:
        render.filepath = saved["filepath"]
        render.resolution_x = saved["resolution_x"]
        render.resolution_y = saved["resolution_y"]
        render.resolution_percentage = saved["resolution_percentage"]
        render.image_settings.file_format = saved["file_format"]
    if not os.path.isfile(filepath):
        raise RuntimeError(f"screenshot selesai tapi file tidak ditemukan: {filepath}")
    return {"filepath": filepath, "size_bytes": os.path.getsize(filepath)}


def _cmd_open_blend(params):
    filepath = params.get("filepath")
    if not isinstance(filepath, str) or not filepath:
        raise ValueError("parameter 'filepath' wajib diisi")
    filepath = os.path.abspath(os.path.expanduser(filepath))
    if not filepath.lower().endswith(".blend"):
        raise ValueError(f"bukan file .blend: {filepath}")
    if not os.path.isfile(filepath):
        raise ValueError(f"file tidak ditemukan: {filepath}")
    if _active_render_job() is not None:
        raise RuntimeError(
            "render_animation sedang jalan; cancel dulu sebelum open_blend"
        )
    force = bool(params.get("force", False))
    backup_first = params.get("backup_first", True)
    if bpy.data.is_dirty and not force:
        raise RuntimeError(
            "file saat ini punya perubahan belum tersimpan (dirty); "
            "open_blend ditolak. Kirim force=true kalau memang mau "
            "membuang/menimpa sesi ini (backup_first tetap jalan)."
        )
    backup_path = None
    if backup_first and bpy.data.filepath:
        backup = _cmd_save_copy({})
        backup_path = backup["filepath"]
    bpy.ops.wm.open_mainfile(filepath=filepath, load_ui=False)
    return {
        "filepath": bpy.data.filepath or filepath,
        "backup_filepath": backup_path,
    }


_EXPORT_FORMATS = {
    "glb": ".glb",
    "gltf": ".gltf",
    "fbx": ".fbx",
    "obj": ".obj",
    "stl": ".stl",
    "usd": ".usd",
}
_EXPORT_EXT_TO_FORMAT = {
    ".glb": "glb",
    ".gltf": "gltf",
    ".fbx": "fbx",
    ".obj": "obj",
    ".stl": "stl",
    ".usd": "usd",
    ".usdc": "usd",
    ".usda": "usd",
    ".usdz": "usd",
}


def _cmd_export_model(params):
    filepath = params.get("filepath")
    if not isinstance(filepath, str) or not filepath:
        raise ValueError("parameter 'filepath' wajib diisi")
    filepath = os.path.abspath(os.path.expanduser(filepath))
    fmt = params.get("format")
    if fmt is not None:
        fmt = str(fmt).lower().lstrip(".")
        if fmt not in _EXPORT_FORMATS:
            raise ValueError(
                f"format tidak didukung: {fmt!r} "
                f"(pilih: {', '.join(sorted(_EXPORT_FORMATS))})"
            )
    ext = os.path.splitext(filepath)[1].lower()
    ext_format = _EXPORT_EXT_TO_FORMAT.get(ext)
    if fmt is None:
        if ext_format is None:
            raise ValueError(
                "format tidak bisa ditebak dari ekstensi "
                f"{ext or '(tanpa ekstensi)'}; isi parameter 'format'"
            )
        fmt = ext_format
    elif ext_format is not None and ext_format != fmt:
        raise ValueError(
            f"format {fmt!r} tidak cocok dengan ekstensi {ext!r} "
            f"(ekstensi itu untuk {ext_format!r})"
        )
    elif ext_format is None:
        filepath += _EXPORT_FORMATS[fmt]
    selected_only = bool(params.get("selected_only", False))
    if selected_only and not bpy.context.selected_objects:
        raise ValueError("selected_only=true tapi tidak ada objek terseleksi")
    os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
    if fmt == "glb":
        bpy.ops.export_scene.gltf(
            filepath=filepath, export_format="GLB", use_selection=selected_only
        )
    elif fmt == "gltf":
        bpy.ops.export_scene.gltf(
            filepath=filepath,
            export_format="GLTF_EMBEDDED",
            use_selection=selected_only,
        )
    elif fmt == "fbx":
        bpy.ops.export_scene.fbx(filepath=filepath, use_selection=selected_only)
    elif fmt == "obj":
        bpy.ops.wm.obj_export(
            filepath=filepath, export_selected_objects=selected_only
        )
    elif fmt == "stl":
        bpy.ops.wm.stl_export(
            filepath=filepath, export_selected_objects=selected_only
        )
    elif fmt == "usd":
        bpy.ops.wm.usd_export(
            filepath=filepath, selected_objects_only=selected_only
        )
    if not os.path.isfile(filepath):
        raise RuntimeError(f"export selesai tapi file tidak ditemukan: {filepath}")
    return {
        "filepath": filepath,
        "size_bytes": os.path.getsize(filepath),
        "format": fmt,
    }


def _cmd_undo(params):
    steps = params.get("steps", 1)
    try:
        steps = int(steps)
    except (TypeError, ValueError):
        raise ValueError("parameter 'steps' harus bilangan bulat") from None
    if not 1 <= steps <= 50:
        raise ValueError("parameter 'steps' harus antara 1 dan 50")
    if bpy.app.background:
        raise RuntimeError(
            "undo tidak tersedia di mode background/headless "
            "(sistem undo Blender mati di mode itu); "
            "undo hanya bisa di Blender GUI"
        )
    window = bpy.context.window
    done = 0
    for _ in range(steps):
        try:
            if window is not None:
                with bpy.context.temp_override(window=window):
                    result = bpy.ops.ed.undo()
            else:
                result = bpy.ops.ed.undo()
        except RuntimeError as exc:
            raise RuntimeError(
                f"undo gagal di langkah {done + 1}/{steps}: {exc}"
            ) from None
        if "FINISHED" not in result:
            raise RuntimeError(
                f"undo tidak bisa dilanjutkan di langkah {done + 1}/{steps} "
                f"(hasil operator: {sorted(result)})"
            )
        done += 1
    return {"undone_steps": done}


# ---------------------------------------------------------------------------
# Render animasi async (PNG sequence, satu frame per tick timer)
# ---------------------------------------------------------------------------

_RENDER_JOBS = {}
_RENDER_JOB_COUNTER = [0]
_MAX_RENDER_FRAMES = 10000


def _active_render_job():
    for job in _RENDER_JOBS.values():
        if job["status"] in ("running", "cancelling"):
            return job
    return None


def _job_public(job):
    total = job["total"]
    done = job["frames_done"]
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "frame_start": job["frame_start"],
        "frame_end": job["frame_end"],
        "current_frame": job["current_frame"],
        "frames_done": done,
        "total": total,
        "percent": round(100.0 * done / total, 1) if total else 100.0,
        "output_pattern": job["output_pattern"],
        "outputs": list(job["outputs"]),
        "error": job["error"],
    }


def _finish_render_job(job, status, error=None):
    job["status"] = status
    job["error"] = error
    saved = job.pop("_saved", None)
    scene = bpy.data.scenes.get(job["scene_name"])
    if saved is not None and scene is not None:
        render = scene.render
        render.filepath = saved["filepath"]
        render.resolution_x = saved["resolution_x"]
        render.resolution_y = saved["resolution_y"]
        render.resolution_percentage = saved["resolution_percentage"]
        render.image_settings.file_format = saved["file_format"]
        cycles = getattr(scene, "cycles", None)
        if cycles is not None and saved["samples"] is not None:
            cycles.samples = saved["samples"]
        scene.frame_set(saved["frame_current"])


def _step_render_job():
    """Render satu frame job aktif. Main thread saja.

    Dipanggil dari timer GUI dan dari process_queue() headless, jadi
    di antara frame perintah lain (render_status/render_cancel/dll)
    tetap bisa diproses. Cancel berlaku di antara frame.
    """
    job = _active_render_job()
    if job is None:
        return False
    if job["cancel_requested"]:
        _finish_render_job(job, "cancelled")
        return True
    scene = bpy.data.scenes.get(job["scene_name"])
    if scene is None:
        _finish_render_job(
            job, "error", f"scene {job['scene_name']!r} sudah tidak ada"
        )
        return True
    frame = job["next_frame"]
    output = job["output_pattern"].replace("####", f"{frame:04d}")
    try:
        scene.frame_set(frame)
        scene.render.filepath = output
        bpy.ops.render.render(write_still=True)
    except Exception:
        _finish_render_job(job, "error", traceback.format_exc())
        return True
    if not os.path.isfile(output):
        _finish_render_job(
            job, "error", f"frame {frame} selesai tapi file tidak ada: {output}"
        )
        return True
    job["outputs"].append(output)
    job["frames_done"] += 1
    job["current_frame"] = frame
    job["next_frame"] = frame + 1
    if job["next_frame"] > job["frame_end"]:
        _finish_render_job(job, "done")
    return True


def _cmd_render_animation(params):
    filepath = params.get("filepath")
    if not isinstance(filepath, str) or not filepath:
        raise ValueError("parameter 'filepath' wajib diisi")
    filepath = os.path.abspath(os.path.expanduser(filepath))
    if _active_render_job() is not None:
        raise RuntimeError(
            "sudah ada render_animation yang jalan; "
            "tunggu selesai atau render_cancel dulu"
        )
    scene = bpy.context.scene
    frame_start = params.get("frame_start", scene.frame_start)
    frame_end = params.get("frame_end", scene.frame_end)
    try:
        frame_start = int(frame_start)
        frame_end = int(frame_end)
    except (TypeError, ValueError):
        raise ValueError("frame_start/frame_end harus bilangan bulat") from None
    if frame_end < frame_start:
        raise ValueError(
            f"frame_end ({frame_end}) lebih kecil dari frame_start ({frame_start})"
        )
    total = frame_end - frame_start + 1
    if total > _MAX_RENDER_FRAMES:
        raise ValueError(
            f"rentang {total} frame melebihi batas {_MAX_RENDER_FRAMES} frame per job"
        )
    # Pola output PNG sequence: pakai #### dari user kalau ada, kalau
    # tidak sisipkan _#### sebelum ekstensi (ekstensi dipaksa .png).
    if "####" in filepath:
        pattern = filepath
        if not pattern.lower().endswith(".png"):
            pattern = os.path.splitext(pattern)[0] + ".png"
    else:
        pattern = os.path.splitext(filepath)[0] + "_####.png"
    os.makedirs(os.path.dirname(pattern) or ".", exist_ok=True)

    render = scene.render
    cycles = getattr(scene, "cycles", None)
    saved = {
        "filepath": render.filepath,
        "resolution_x": render.resolution_x,
        "resolution_y": render.resolution_y,
        "resolution_percentage": render.resolution_percentage,
        "file_format": render.image_settings.file_format,
        "samples": cycles.samples if cycles is not None else None,
        "frame_current": scene.frame_current,
    }
    if params.get("resolution_x"):
        render.resolution_x = int(params["resolution_x"])
    if params.get("resolution_y"):
        render.resolution_y = int(params["resolution_y"])
    render.resolution_percentage = 100
    render.image_settings.file_format = "PNG"
    if params.get("samples") and cycles is not None and render.engine == "CYCLES":
        cycles.samples = int(params["samples"])

    _RENDER_JOB_COUNTER[0] += 1
    job_id = f"render-{_RENDER_JOB_COUNTER[0]}-{int(time.time())}"
    job = {
        "job_id": job_id,
        "status": "running",
        "scene_name": scene.name,
        "frame_start": frame_start,
        "frame_end": frame_end,
        "next_frame": frame_start,
        "current_frame": None,
        "frames_done": 0,
        "total": total,
        "output_pattern": pattern,
        "outputs": [],
        "error": None,
        "cancel_requested": False,
        "_saved": saved,
    }
    _RENDER_JOBS[job_id] = job
    # Jaga memori: buang job selesai tertua kalau sudah banyak.
    finished = [j for j in _RENDER_JOBS.values() if j["status"] not in ("running", "cancelling")]
    for old in finished[:-20]:
        _RENDER_JOBS.pop(old["job_id"], None)
    return _job_public(job)


def _get_render_job(params):
    job_id = params.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        raise ValueError("parameter 'job_id' wajib diisi")
    job = _RENDER_JOBS.get(job_id)
    if job is None:
        raise ValueError(f"job tidak ditemukan: {job_id!r}")
    return job


def _cmd_render_status(params):
    return _job_public(_get_render_job(params))


def _cmd_render_cancel(params):
    job = _get_render_job(params)
    if job["status"] == "running":
        job["cancel_requested"] = True
        job["status"] = "cancelling"
    return _job_public(job)


COMMANDS = {
    "ping": _cmd_ping,
    "get_scene_info": _cmd_get_scene_info,
    "execute_bpy": _cmd_execute_bpy,
    "render_still": _cmd_render_still,
    "save_copy": _cmd_save_copy,
    "get_object_info": _cmd_get_object_info,
    "viewport_screenshot": _cmd_viewport_screenshot,
    "open_blend": _cmd_open_blend,
    "export_model": _cmd_export_model,
    "undo": _cmd_undo,
    "render_animation": _cmd_render_animation,
    "render_status": _cmd_render_status,
    "render_cancel": _cmd_render_cancel,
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
    job = _active_render_job()
    if job is not None:
        _finish_render_job(job, "cancelled", "bridge dihentikan")
    if bpy.app.timers.is_registered(_timer_process):
        bpy.app.timers.unregister(_timer_process)
    if _server is not None:
        _server.stop()
        _server = None


def server_running():
    return _server is not None and _server.running


def process_queue():
    """Pompa antrean manual (untuk mode background/headless tanpa event loop).

    Sekalian melangkah satu frame render_animation aktif, karena di
    mode background bpy.app.timers tidak berputar sendiri.
    """
    processed = 0
    if _server is not None:
        processed = _server.process_queue()
    _step_render_job()
    return processed


def _timer_process():
    if _server is None or not _server.running:
        return None
    _server.process_queue()
    stepped = _step_render_job()
    # Job render aktif: tick lebih rapat supaya frame berikutnya
    # langsung jalan; perintah lain tetap diproses di antara frame.
    return 0.01 if stepped else 0.1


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
