"""Harness sisi Blender untuk tes Muse Blender Bridge (mode background).

Dijalankan oleh run_test.py lewat:
    blender -b --factory-startup -noaudio --python blender_harness.py -- \
        <port> <ready_file> <stop_file>

Kunci publik tes dibaca dari environment MUSE_BLENDER_PUBLIC_KEY (modulus hex).
Loop utama memompa antrean perintah karena mode background tidak punya
event loop GUI untuk bpy.app.timers.
"""

import importlib.util
import os
import sys
import time

import bpy

ADDON_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..",
    "addon",
    "muse_blender_bridge.py",
)


def load_addon():
    spec = importlib.util.spec_from_file_location(
        "muse_blender_bridge", os.path.normpath(ADDON_PATH)
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    argv = sys.argv[sys.argv.index("--") + 1 :]
    port = int(argv[0])
    ready_file, stop_file = argv[1], argv[2]
    public_key = os.environ["MUSE_BLENDER_PUBLIC_KEY"]

    bridge = load_addon()
    bridge.register()
    bridge.start_server("127.0.0.1", port, public_key)
    print(f"[harness] bridge jalan di 127.0.0.1:{port}", flush=True)

    with open(ready_file, "w", encoding="utf-8") as handle:
        handle.write("ready\n")

    deadline = time.time() + 300
    try:
        while time.time() < deadline:
            bridge.process_queue()
            if os.path.exists(stop_file):
                break
            time.sleep(0.02)
    finally:
        bridge.stop_server()
        bridge.unregister()
        print("[harness] bridge berhenti bersih", flush=True)


if __name__ == "__main__":
    main()
