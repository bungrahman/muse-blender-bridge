# Changelog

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
