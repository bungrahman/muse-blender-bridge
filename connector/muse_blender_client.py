#!/usr/bin/env python3
"""Klien CLI Muse Blender Bridge (sisi Muse, stdlib + openssl).

Setiap permintaan ditandatangani kunci privat Muse
(~/.ssh/muse_blender_bridge.pem secara default) dengan RSA PKCS#1 v1.5
+ SHA-256. Addon di Blender hanya memegang kunci publik Muse, jadi
tidak ada rahasia bersama. Kunci privat tidak pernah dicetak atau
disalin ke mana pun oleh klien ini.

Contoh:
    python3 muse_blender_client.py ping
    python3 muse_blender_client.py \
        --host 100.x.y.z --port 9927 --proxy http://127.0.0.1:3130 scene-info
"""

import argparse
import base64
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from urllib.parse import urlparse

DEFAULT_KEY = os.path.expanduser("~/.ssh/muse_blender_bridge.pem")


def canonical_request_bytes(command, params, timestamp, nonce):
    """Harus identik byte-per-byte dengan sisi addon."""
    payload = {
        "command": command,
        "params": params or {},
        "timestamp": timestamp,
        "nonce": nonce,
    }
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sign_message(key_path, message):
    """Tanda tangani message (RSA PKCS#1 v1.5 + SHA-256), hasil base64."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        with open(key_path, "rb") as handle:
            private_key = serialization.load_pem_private_key(
                handle.read(), password=None
            )
        signature = private_key.sign(
            message, padding.PKCS1v15(), hashes.SHA256()
        )
    except ImportError:
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", key_path],
            input=message,
            capture_output=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                "openssl gagal menandatangani: "
                + proc.stderr.decode("utf-8", "replace").strip()
            )
        signature = proc.stdout
    return base64.b64encode(signature).decode("ascii")


def build_signed_request(key_path, command, params, timestamp=None, nonce=None):
    timestamp = int(time.time()) if timestamp is None else timestamp
    nonce = secrets.token_hex(16) if nonce is None else nonce
    params = params or {}
    message = canonical_request_bytes(command, params, timestamp, nonce)
    return {
        "command": command,
        "params": params,
        "timestamp": timestamp,
        "nonce": nonce,
        "signature": sign_message(key_path, message),
    }


def _connect(host, port, proxy, timeout):
    if not proxy:
        return socket.create_connection((host, port), timeout=timeout)
    parsed = urlparse(proxy)
    if parsed.scheme != "http" or not parsed.hostname:
        raise ValueError(f"--proxy harus berbentuk http://host:port, dapat: {proxy!r}")
    proxy_port = parsed.port or 80
    sock = socket.create_connection((parsed.hostname, proxy_port), timeout=timeout)
    sock.settimeout(timeout)
    request = (
        f"CONNECT {host}:{port} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Proxy-Connection: keep-alive\r\n\r\n"
    )
    sock.sendall(request.encode("ascii"))
    response = b""
    while b"\r\n\r\n" not in response:
        chunk = sock.recv(4096)
        if not chunk:
            sock.close()
            raise ConnectionError("proxy menutup koneksi saat CONNECT")
        response += chunk
        if len(response) > 65536:
            sock.close()
            raise ConnectionError("respons proxy terlalu besar")
    status_line = response.split(b"\r\n", 1)[0].decode("iso-8859-1", "replace")
    parts = status_line.split()
    if len(parts) < 2 or parts[1] != "200":
        sock.close()
        raise ConnectionError(f"CONNECT via proxy gagal: {status_line}")
    return sock


def send_payload(host, port, proxy, timeout, payload):
    with _connect(host, port, proxy, timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        buffer = b""
        while b"\n" not in buffer:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buffer += chunk
    line = buffer.split(b"\n", 1)[0].strip()
    if not line:
        raise ConnectionError("tidak ada respons dari Muse Blender Bridge")
    return json.loads(line.decode("utf-8"))


def send_command(host, port, proxy, timeout, key_path, command, params):
    payload = build_signed_request(key_path, command, params)
    return send_payload(host, port, proxy, timeout, payload)


def build_parser():
    parser = argparse.ArgumentParser(description="Klien Muse Blender Bridge")
    parser.add_argument("--host", default="127.0.0.1", help="alamat bridge (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=9927, help="port bridge (default 9927)")
    parser.add_argument("--proxy", default=None, help="proxy HTTP CONNECT, mis. http://127.0.0.1:3130")
    parser.add_argument("--timeout", type=float, default=300, help="timeout detik (default 300)")
    parser.add_argument(
        "--key",
        default=DEFAULT_KEY,
        help=f"kunci privat Muse (default {DEFAULT_KEY})",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    sub.add_parser("ping", help="cek koneksi + versi Blender/bridge")
    sub.add_parser("scene-info", help="ringkasan scene aktif")

    p_exec = sub.add_parser("exec", help="jalankan kode Python di Blender")
    group = p_exec.add_mutually_exclusive_group(required=True)
    group.add_argument("--code", help="kode Python inline")
    group.add_argument("--file", help="path file .py berisi kode")

    p_render = sub.add_parser("render-still", help="render scene ke PNG")
    p_render.add_argument("--filepath", required=True)
    p_render.add_argument("--resolution-x", type=int)
    p_render.add_argument("--resolution-y", type=int)
    p_render.add_argument("--samples", type=int)

    p_save = sub.add_parser("save-copy", help="simpan salinan backup .blend")
    p_save.add_argument("--filepath", help="path tujuan (opsional)")

    p_obj = sub.add_parser("object-info", help="detail satu objek")
    p_obj.add_argument("--name", required=True)

    p_shot = sub.add_parser(
        "viewport-screenshot", help="screenshot 3D viewport (GUI saja)"
    )
    p_shot.add_argument("--filepath", required=True)
    p_shot.add_argument("--resolution-x", type=int)
    p_shot.add_argument("--resolution-y", type=int)

    p_open = sub.add_parser("open-blend", help="buka file .blend lain")
    p_open.add_argument("--filepath", required=True)
    p_open.add_argument("--force", action="store_true",
                        help="tetap buka walau file saat ini dirty")
    p_open.add_argument("--no-backup", action="store_true",
                        help="jangan backup file saat ini dulu")

    p_export = sub.add_parser("export-model", help="export glb/gltf/fbx/obj/stl/usd")
    p_export.add_argument("--filepath", required=True)
    p_export.add_argument("--format", help="glb|gltf|fbx|obj|stl|usd (default: dari ekstensi)")
    p_export.add_argument("--selected-only", action="store_true")

    p_undo = sub.add_parser("undo", help="undo di Blender GUI")
    p_undo.add_argument("--steps", type=int, default=1)

    p_anim = sub.add_parser(
        "render-animation", help="mulai render animasi async (PNG sequence)"
    )
    p_anim.add_argument("--filepath", required=True,
                        help="pola output, mis. frame_####.png")
    p_anim.add_argument("--frame-start", type=int)
    p_anim.add_argument("--frame-end", type=int)
    p_anim.add_argument("--resolution-x", type=int)
    p_anim.add_argument("--resolution-y", type=int)
    p_anim.add_argument("--samples", type=int)

    p_status = sub.add_parser("render-status", help="status job render animasi")
    p_status.add_argument("--job-id", required=True)

    p_cancel = sub.add_parser("render-cancel", help="cancel job render animasi")
    p_cancel.add_argument("--job-id", required=True)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    key_path = os.path.expanduser(args.key)
    if not os.path.isfile(key_path):
        print(
            json.dumps(
                {"ok": False, "error": f"kunci privat Muse tidak ditemukan: {key_path}"}
            ),
            file=sys.stderr,
        )
        return 2

    if args.subcommand == "ping":
        command, params = "ping", {}
    elif args.subcommand == "scene-info":
        command, params = "get_scene_info", {}
    elif args.subcommand == "exec":
        code = args.code
        if args.file:
            with open(args.file, "r", encoding="utf-8") as handle:
                code = handle.read()
        command, params = "execute_bpy", {"code": code}
    elif args.subcommand == "render-still":
        command = "render_still"
        params = {
            "filepath": args.filepath,
            "resolution_x": args.resolution_x,
            "resolution_y": args.resolution_y,
            "samples": args.samples,
        }
        params = {k: v for k, v in params.items() if v is not None}
    elif args.subcommand == "save-copy":
        command = "save_copy"
        params = {"filepath": args.filepath} if args.filepath else {}
    elif args.subcommand == "object-info":
        command, params = "get_object_info", {"name": args.name}
    elif args.subcommand == "viewport-screenshot":
        command = "viewport_screenshot"
        params = {
            "filepath": args.filepath,
            "resolution_x": args.resolution_x,
            "resolution_y": args.resolution_y,
        }
        params = {k: v for k, v in params.items() if v is not None}
    elif args.subcommand == "open-blend":
        command = "open_blend"
        params = {
            "filepath": args.filepath,
            "force": args.force,
            "backup_first": not args.no_backup,
        }
    elif args.subcommand == "export-model":
        command = "export_model"
        params = {
            "filepath": args.filepath,
            "format": args.format,
            "selected_only": args.selected_only,
        }
        params = {k: v for k, v in params.items() if v is not None}
    elif args.subcommand == "undo":
        command, params = "undo", {"steps": args.steps}
    elif args.subcommand == "render-animation":
        command = "render_animation"
        params = {
            "filepath": args.filepath,
            "frame_start": args.frame_start,
            "frame_end": args.frame_end,
            "resolution_x": args.resolution_x,
            "resolution_y": args.resolution_y,
            "samples": args.samples,
        }
        params = {k: v for k, v in params.items() if v is not None}
    elif args.subcommand == "render-status":
        command, params = "render_status", {"job_id": args.job_id}
    elif args.subcommand == "render-cancel":
        command, params = "render_cancel", {"job_id": args.job_id}
    else:  # pragma: no cover
        raise AssertionError(args.subcommand)

    try:
        response = send_command(
            args.host, args.port, args.proxy, args.timeout, key_path, command, params
        )
    except (OSError, ConnectionError, ValueError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1

    print(json.dumps(response, indent=2, ensure_ascii=False))
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
