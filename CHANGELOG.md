# Changelog

## v1.2.0

New commands (add-on + CLI client); the public-key signature security
model is unchanged. Total commands: 13.

- `get_object_info` — detailed info for one object (transform,
  dimensions, parent/children, materials, modifiers, constraints,
  visibility, mesh vertex/polygon counts, animation action); clear
  error when the object does not exist.
- `viewport_screenshot` — capture the 3D viewport to PNG. GUI Blender
  only; background/headless mode returns a clear error.
- `open_blend` — open another `.blend` file; refuses while the current
  file is dirty unless `force` is set, and saves a timestamped backup
  copy first by default (`backup_first`).
- `export_model` — export glb/gltf/fbx/obj/stl/usd; format inferred
  from the file extension or given via `format` (a mismatch is
  rejected); `selected_only` supported.
- `undo` — undo 1–50 steps. GUI Blender only; headless returns a clear
  error.
- `render_animation` / `render_status` / `render_cancel` — asynchronous
  animation rendering, one frame per timer tick, output as a PNG
  sequence (`frame_####.png`); progress can be polled, cancel takes
  effect between frames, and render settings + current frame are
  restored on done/cancel/error. Video muxing is not included yet.

Tests: `tests/run_test.py` expanded to 27 end-to-end checks in headless
Blender 4.5.9 — all passing, including a 3-frame `render_animation`
job run to done, `render_cancel` mid-job, and the `open_blend`
round-trip. `viewport_screenshot`/`undo` are not yet verified in a
Windows GUI Blender (tests only prove their headless error path).

## v1.1.0

- Replaced the shared pairing token with **public-key pairing**: the agent
  signs every request with an RSA private key (PKCS#1 v1.5 + SHA-256); the
  add-on stores only the agent's public key (modulus hex, exponent 65537 by
  default). No secret ever needs to be transferred to the Blender machine
  or pasted into chat.
- Added timestamp freshness check (5-minute window) and single-use nonces
  for replay protection (`timestamp_expired`, `nonce_replay`).
- Client signs via the `cryptography` package when available, otherwise
  falls back to the `openssl` CLI.
- Verified end-to-end over Tailscale against a remote Blender, including
  scene read, object creation, render, and backup save; wrong-key,
  tampered, expired, and replayed requests are all rejected.

## v1.0.0

- Initial release: Blender add-on running a small TCP/JSON server with a
  Start/Stop sidebar panel, bind address and port settings, and shared
  pairing-token authentication.
- Commands: `ping`, `get_scene_info`, `execute_bpy`, `render_still`,
  `save_copy`.
- CLI client with optional HTTP CONNECT proxy support.
- Headless-Blender test harness and proxy client test.
