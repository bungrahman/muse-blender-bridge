#!/usr/bin/env python3
"""Tes end-to-end Muse Blender Bridge v1.2 di Blender VM.

Menjalankan Blender background + bridge di 127.0.0.1 dengan keypair
tes sekali pakai (kunci publiknya diberikan ke addon lewat
environment), lalu menguji: ping bertanda tangan valid, params yang
diubah setelah ditandatangani ditolak, kunci yang salah ditolak,
timestamp kedaluwarsa ditolak, nonce replay ditolak, execute_bpy
bikin kubus, get_scene_info, render_still PNG tidak hitam, save_copy,
get_object_info, export_model (glb+obj+stl), viewport_screenshot
(error jelas di headless), undo (error jelas di headless),
render_animation async 3 frame sampai done, render_cancel di tengah
job, dan open_blend round-trip (tolak saat dirty, lalu force).

Artefak ditinggal di tests/output/ untuk inspeksi.
Keluar dengan kode 0 hanya kalau semua asersi lolos.
"""

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT = os.path.join(ROOT, "tests", "output")
CLIENT = os.path.join(ROOT, "connector", "muse_blender_client.py")


def load_client():
    spec = importlib.util.spec_from_file_location("muse_blender_client", CLIENT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def generate_test_keypair(path):
    subprocess.run(
        ["openssl", "genpkey", "-algorithm", "RSA",
         "-pkeyopt", "rsa_keygen_bits:2048", "-out", path],
        check=True, capture_output=True, timeout=60,
    )
    os.chmod(path, 0o600)
    out = subprocess.run(
        ["openssl", "rsa", "-in", path, "-modulus", "-noout"],
        check=True, capture_output=True, text=True, timeout=30,
    ).stdout.strip()
    return out.split("=", 1)[1]
HARNESS = os.path.join(ROOT, "tests", "blender_harness.py")
# Set BLENDER_BIN to your Blender binary, or have `blender` on PATH.
BLENDER = os.environ.get("BLENDER_BIN") or shutil.which("blender") or "blender"

RESULTS = []


def check(name, condition, evidence=""):
    RESULTS.append((name, bool(condition), evidence))
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f" — {evidence}" if evidence else ""), flush=True)
    return bool(condition)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def run_client(port, key_path, *args, timeout=180):
    proc = subprocess.run(
        [sys.executable, CLIENT, "--host", "127.0.0.1", "--port", str(port),
         "--key", key_path, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    try:
        payload = json.loads(proc.stdout)
    except ValueError:
        payload = {"ok": False, "error": f"stdout bukan JSON: {proc.stdout!r} stderr={proc.stderr!r}"}
    return proc.returncode, payload


CUBE_CODE = """
import math

# Bersihkan objek bawaan factory startup.
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete()

bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
cube = bpy.context.active_object
cube.name = "MuseTestCube"

material = bpy.data.materials.new(name="MuseTestOrange")
material.use_nodes = True
bsdf = material.node_tree.nodes["Principled BSDF"]
bsdf.inputs["Base Color"].default_value = (1.0, 0.35, 0.05, 1.0)
cube.data.materials.append(material)

bpy.ops.object.camera_add(location=(5, -5, 4))
camera = bpy.context.active_object
camera.rotation_euler = (math.radians(62), 0, math.radians(45))
bpy.context.scene.camera = camera

bpy.ops.object.light_add(type="SUN", location=(4, -2, 6))
sun = bpy.context.active_object
sun.data.energy = 4.0

world = bpy.data.worlds.new(name="MuseTestWorld")
bpy.context.scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.15, 0.35, 0.6, 1.0)
world.node_tree.nodes["Background"].inputs[1].default_value = 1.0

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 8
scene.cycles.device = "CPU"

print("kubus dibuat:", cube.name)
result = {"created": cube.name}
"""


def png_stats(path):
    with open(path, "rb") as handle:
        signature = handle.read(8)
    size = os.path.getsize(path)
    stats = {"size": size, "signature_ok": signature == b"\x89PNG\r\n\x1a\n"}
    try:
        from PIL import Image

        with Image.open(path) as image:
            stats["dimensions"] = image.size
            rgb = image.convert("RGB")
            pixels = list(rgb.getdata())
            stats["mean_brightness"] = round(
                sum(sum(px) for px in pixels) / (len(pixels) * 3), 2
            )
            stats["unique_colors"] = len(set(pixels))
    except ImportError:
        stats["dimensions"] = None
    return stats


def main():
    os.makedirs(OUTPUT, exist_ok=True)
    for name in ("ready.flag", "stop.flag"):
        path = os.path.join(OUTPUT, name)
        if os.path.exists(path):
            os.remove(path)

    if not check("binary Blender ada", os.path.isfile(BLENDER), BLENDER):
        return 1

    port = free_port()
    test_key = os.path.join(OUTPUT, "test-signing-key.pem")
    wrong_key = os.path.join(OUTPUT, "wrong-signing-key.pem")
    public_key_hex = generate_test_keypair(test_key)
    generate_test_keypair(wrong_key)
    client = load_client()
    ready_file = os.path.join(OUTPUT, "ready.flag")
    stop_file = os.path.join(OUTPUT, "stop.flag")
    log_path = os.path.join(OUTPUT, "blender-harness.log")

    env = dict(os.environ, MUSE_BLENDER_PUBLIC_KEY=public_key_hex)
    with open(log_path, "w", encoding="utf-8") as log:
        blender_proc = subprocess.Popen(
            [
                BLENDER,
                "-b",
                "--factory-startup",
                "-noaudio",
                "--python",
                HARNESS,
                "--",
                str(port),
                ready_file,
                stop_file,
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
        )
        try:
            deadline = time.time() + 60
            while time.time() < deadline:
                if os.path.exists(ready_file):
                    break
                if blender_proc.poll() is not None:
                    break
                time.sleep(0.2)
            if not check(
                "Blender + bridge start",
                os.path.exists(ready_file),
                f"port={port}, log={log_path}",
            ):
                return 1

            code, payload = run_client(port, test_key, "ping")
            result = payload.get("result", {})
            check(
                "ping tanda tangan valid OK (bridge 1.2.0)",
                code == 0
                and payload.get("ok") is True
                and result.get("bridge_version") == "1.2.0",
                f"blender={result.get('blender_version')} bridge={result.get('bridge_version')}",
            )

            # Params diubah SETELAH ditandatangani -> tanda tangan tidak cocok.
            tampered = client.build_signed_request(test_key, "ping", {})
            tampered["params"] = {"disusupkan": True}
            payload = client.send_payload("127.0.0.1", port, None, 30, tampered)
            check(
                "params diubah setelah tanda tangan ditolak",
                payload.get("ok") is False and payload.get("error") == "auth_failed",
                f"error={payload.get('error')}",
            )

            code, payload = run_client(port, wrong_key, "ping")
            check(
                "kunci yang salah ditolak",
                code != 0
                and payload.get("ok") is False
                and payload.get("error") == "auth_failed",
                f"exit={code} error={payload.get('error')}",
            )

            expired = client.build_signed_request(
                test_key, "ping", {}, timestamp=int(time.time()) - 1000
            )
            payload = client.send_payload("127.0.0.1", port, None, 30, expired)
            check(
                "timestamp kedaluwarsa ditolak",
                payload.get("ok") is False
                and payload.get("error") == "timestamp_expired",
                f"error={payload.get('error')}",
            )

            replay = client.build_signed_request(test_key, "ping", {})
            first = client.send_payload("127.0.0.1", port, None, 30, replay)
            second = client.send_payload("127.0.0.1", port, None, 30, replay)
            check(
                "nonce replay ditolak",
                first.get("ok") is True
                and second.get("ok") is False
                and second.get("error") == "nonce_replay",
                f"pertama ok={first.get('ok')} kedua error={second.get('error')}",
            )

            code, payload = run_client(port, test_key, "exec", "--code", CUBE_CODE)
            result = payload.get("result", {})
            check(
                "execute_bpy bikin MuseTestCube",
                code == 0
                and payload.get("ok") is True
                and result.get("result", {}).get("created") == "MuseTestCube",
                f"stdout={result.get('stdout', '').strip()!r}",
            )

            code, payload = run_client(port, test_key, "scene-info")
            objects = payload.get("result", {}).get("objects", [])
            names = [obj["name"] for obj in objects]
            check(
                "get_scene_info memuat MuseTestCube",
                code == 0 and "MuseTestCube" in names,
                f"objects={names} camera={payload.get('result', {}).get('camera')}",
            )

            png_path = os.path.join(OUTPUT, "muse-test-cube.png")
            code, payload = run_client(
                port,
                test_key,
                "render-still",
                "--filepath",
                png_path,
                "--resolution-x",
                "320",
                "--resolution-y",
                "180",
                "--samples",
                "8",
            )
            stats = png_stats(png_path) if os.path.isfile(png_path) else {}
            check(
                "render_still PNG valid & tidak hitam",
                code == 0
                and payload.get("ok") is True
                and stats.get("signature_ok")
                and stats.get("size", 0) > 2000
                and stats.get("dimensions") == (320, 180)
                and stats.get("mean_brightness", 0) > 10
                and stats.get("unique_colors", 0) > 20,
                f"size={stats.get('size')} dims={stats.get('dimensions')} "
                f"brightness={stats.get('mean_brightness')} colors={stats.get('unique_colors')}",
            )

            blend_path = os.path.join(OUTPUT, "muse-test-scene.blend")
            code, payload = run_client(
                port, test_key, "save-copy", "--filepath", blend_path
            )
            blend_size = os.path.getsize(blend_path) if os.path.isfile(blend_path) else 0
            check(
                "save_copy menghasilkan .blend",
                code == 0 and payload.get("ok") is True and blend_size > 10000,
                f"path={blend_path} size={blend_size}",
            )

            # --- v1.2: get_object_info ---
            code, payload = run_client(
                port, test_key, "object-info", "--name", "MuseTestCube"
            )
            info = payload.get("result", {})
            check(
                "get_object_info detail kubus",
                code == 0
                and info.get("type") == "MESH"
                and info.get("materials") == ["MuseTestOrange"]
                and info.get("mesh", {}).get("vertices") == 8
                and info.get("mesh", {}).get("polygons") == 6
                and abs(info.get("dimensions", [0])[0] - 2.0) < 0.01,
                f"type={info.get('type')} materials={info.get('materials')} "
                f"mesh={info.get('mesh')} dims={info.get('dimensions')}",
            )
            code, payload = run_client(
                port, test_key, "object-info", "--name", "ObjekTidakAda"
            )
            check(
                "get_object_info objek hilang = error jelas",
                code != 0 and "tidak ditemukan" in str(payload.get("error", "")),
                f"error mengandung 'tidak ditemukan': "
                f"{'tidak ditemukan' in str(payload.get('error', ''))}",
            )

            # --- v1.2: export_model ---
            for fmt in ("glb", "obj", "stl"):
                export_path = os.path.join(OUTPUT, f"muse-test-cube.{fmt}")
                code, payload = run_client(
                    port, test_key, "export-model", "--filepath", export_path
                )
                size = os.path.getsize(export_path) if os.path.isfile(export_path) else 0
                check(
                    f"export_model {fmt}",
                    code == 0
                    and payload.get("result", {}).get("format") == fmt
                    and size > 100,
                    f"path={export_path} size={size}",
                )
            code, payload = run_client(
                port, test_key, "export-model",
                "--filepath", os.path.join(OUTPUT, "salah.glb"),
                "--format", "obj",
            )
            check(
                "export_model format vs ekstensi mismatch ditolak",
                code != 0 and "tidak cocok" in str(payload.get("error", "")),
                f"exit={code}",
            )

            # --- v1.2: viewport_screenshot & undo di headless ---
            code, payload = run_client(
                port, test_key, "viewport-screenshot",
                "--filepath", os.path.join(OUTPUT, "viewport.png"),
            )
            check(
                "viewport_screenshot headless = error jelas (bukan crash)",
                code != 0 and "GUI" in str(payload.get("error", "")),
                f"exit={code}",
            )
            code, payload = run_client(port, test_key, "undo", "--steps", "1")
            undo_error = str(payload.get("error", ""))
            check(
                "undo headless = sukses atau error jelas",
                (code == 0 and payload.get("ok") is True)
                or "background/headless" in undo_error,
                f"exit={code} ok={payload.get('ok')}",
            )

            # --- v1.2: render_animation async sampai done ---
            def poll_job(job_id, timeout=180):
                deadline = time.time() + timeout
                last = {}
                while time.time() < deadline:
                    _c, p = run_client(
                        port, test_key, "render-status", "--job-id", job_id
                    )
                    last = p.get("result", {})
                    if last.get("status") in ("done", "cancelled", "error"):
                        return last
                    time.sleep(0.3)
                return last

            anim_pattern = os.path.join(OUTPUT, "anim", "frame_####.png")
            code, payload = run_client(
                port, test_key, "render-animation",
                "--filepath", anim_pattern,
                "--frame-start", "1", "--frame-end", "3",
                "--resolution-x", "160", "--resolution-y", "90",
                "--samples", "4",
            )
            job = payload.get("result", {})
            check(
                "render_animation mulai + job_id langsung balik",
                code == 0 and job.get("status") == "running" and bool(job.get("job_id")),
                f"job_id={job.get('job_id')} total={job.get('total')}",
            )
            final = poll_job(job.get("job_id", ""))
            outputs_exist = all(
                os.path.isfile(p) for p in final.get("outputs", [])
            )
            check(
                "render_animation 3 frame done via render_status",
                final.get("status") == "done"
                and final.get("frames_done") == 3
                and final.get("percent") == 100.0
                and len(final.get("outputs", [])) == 3
                and outputs_exist,
                f"status={final.get('status')} done={final.get('frames_done')}/"
                f"{final.get('total')} outputs={len(final.get('outputs', []))}",
            )
            code, payload = run_client(port, test_key, "scene-info")
            render_info = payload.get("result", {}).get("render", {})
            check(
                "setting render pulih setelah render_animation",
                render_info.get("resolution_x") != 160,
                f"resolution_x={render_info.get('resolution_x')}",
            )

            # --- v1.2: render_cancel di tengah job ---
            code, payload = run_client(
                port, test_key, "render-animation",
                "--filepath", os.path.join(OUTPUT, "anim-cancel", "frame_####.png"),
                "--frame-start", "1", "--frame-end", "40",
                "--resolution-x", "160", "--resolution-y", "90",
                "--samples", "4",
            )
            cancel_job_id = payload.get("result", {}).get("job_id", "")
            code, payload = run_client(
                port, test_key, "render-cancel", "--job-id", cancel_job_id
            )
            final = poll_job(cancel_job_id, timeout=120)
            check(
                "render_cancel menghentikan job di antara frame",
                final.get("status") == "cancelled"
                and final.get("frames_done", 40) < 40,
                f"status={final.get('status')} done={final.get('frames_done')}/40",
            )

            # --- v1.2: open_blend round-trip ---
            code, payload = run_client(
                port, test_key, "open-blend", "--filepath", blend_path
            )
            check(
                "open_blend ditolak saat file dirty tanpa force",
                code != 0 and "dirty" in str(payload.get("error", "")),
                f"exit={code}",
            )
            code, payload = run_client(
                port, test_key, "open-blend",
                "--filepath", blend_path, "--force",
            )
            opened = payload.get("result", {})
            code2, payload2 = run_client(port, test_key, "scene-info")
            names2 = [
                o["name"] for o in payload2.get("result", {}).get("objects", [])
            ]
            check(
                "open_blend force membuka file + scene kembali",
                code == 0
                and os.path.abspath(opened.get("filepath", "")) == blend_path
                and "MuseTestCube" in names2,
                f"opened={opened.get('filepath')} objects={names2}",
            )
            code, payload = run_client(
                port, test_key, "open-blend",
                "--filepath", os.path.join(OUTPUT, "tidak-ada.blend"),
                "--force",
            )
            check(
                "open_blend file tidak ada = error jelas",
                code != 0 and "tidak ditemukan" in str(payload.get("error", "")),
                f"exit={code}",
            )
        finally:
            with open(stop_file, "w", encoding="utf-8") as handle:
                handle.write("stop\n")
            try:
                blender_proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                blender_proc.kill()
                blender_proc.wait(timeout=10)
            check(
                "proses Blender tes berhenti bersih",
                blender_proc.returncode == 0,
                f"returncode={blender_proc.returncode}",
            )

    failed = [name for name, ok, _ in RESULTS if not ok]
    print()
    print(f"HASIL: {len(RESULTS) - len(failed)}/{len(RESULTS)} lolos")
    if failed:
        print("GAGAL:", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
