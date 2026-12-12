# Muse Blender Bridge

Let a remote AI agent — built for [Muse](https://www.meta.com/muse/), Meta's
personal AI agent — work live inside your Blender: create and edit objects,
materials, cameras and animation, read the scene, and render on your GPU,
while you prompt from chat.

Bahasa Indonesia: lihat [README.id.md](README.id.md).

**Current version: 1.2.0** — 13 commands, including object inspection,
viewport screenshots, model export, undo, and asynchronous animation
rendering with progress and cancel. See [CHANGELOG.md](CHANGELOG.md).

> **Disclaimer:** This is an independent third-party community project. It is
> **not** an official product of Meta, and it is **not** affiliated with or
> endorsed by the Blender Foundation. "Muse" is a product of Meta; "Blender"
> is a trademark of the Blender Foundation.

![MBG truck built through the bridge](examples/mbg-truck-render.png)

![The same scene live in Blender, driven through the bridge](examples/blender-screenshot.png)

*Example: an MBG (Makan Bergizi Gratis) box truck modeled and rendered in a
user's Blender entirely through this bridge — see
[`examples/build_mbg_truck.py`](examples/build_mbg_truck.py).*

## Why another Blender bridge?

Most Blender MCP bridges assume the AI client runs on the **same machine** as
Blender, and several accept unauthenticated remote connections — meaning
anyone who can reach the port can run arbitrary Python inside your Blender.

Muse Blender Bridge is designed for the opposite setup: the agent runs
**remotely** (in the cloud), and only your Blender is local. So every single
request is authenticated:

- **Public-key pairing, no shared secret.** The agent holds an RSA private
  key; the add-on only stores the agent's *public* key (modulus hex). There
  is no token to leak, copy, or paste into chat.
- **Every request is signed** (RSA PKCS#1 v1.5 + SHA-256) over the command,
  parameters, timestamp, and nonce. Tampered requests fail verification.
- **Anti-replay:** timestamps older than 5 minutes are rejected, and each
  nonce can be used only once.
- **Private network only:** the bridge is meant to bind to your
  [Tailscale](https://tailscale.com/) IP (or `127.0.0.1` for local use) —
  never to a public address.

The protocol is a small JSON-over-TCP API (one request per connection), not
MCP. A thin CLI client on the agent side signs and sends commands.

## Architecture

```
  Agent side (cloud / another machine)        Your machine
 ┌───────────────────────────────────┐      ┌──────────────────────────────┐
 │ connector/muse_blender_client.py  │      │ Blender                      │
 │  - holds RSA private key          │      │  └─ Muse Blender Bridge      │
 │  - signs every request            │ ───► │     add-on (TCP server)      │
 │  - optional HTTP CONNECT proxy    │ tail-│  - holds agent public key    │
 └───────────────────────────────────┘ scale│  - verifies signature,       │
                                            │    timestamp, nonce          │
                                            │  - runs command on main      │
                                            │    thread via bpy            │
                                            └──────────────────────────────┘
```

Commands (13): `ping`, `get_scene_info`, `execute_bpy`, `render_still`,
`save_copy`, `get_object_info`, `viewport_screenshot`, `open_blend`,
`export_model`, `undo`, `render_animation`, `render_status`,
`render_cancel`. See the command table under [Usage](#usage).

## Requirements

- Blender **4.2+** on your machine (developed/tested on 4.5 LTS and 5.3).
- Python 3.10+ and `openssl` on the agent/client side (the client also uses
  the `cryptography` package if installed, but falls back to `openssl`).
- [Tailscale](https://tailscale.com/) on both sides if the agent is remote
  (recommended), or just `127.0.0.1` if the client runs on the same machine.

## Installation

### 0. Connect Muse to your tailnet

If your Muse agent runs in the cloud (not on the Blender machine), the two
sides meet over [Tailscale](https://tailscale.com/):

1. Install Tailscale on the Blender machine, sign in, and note its Tailscale
   IP (looks like `100.x.x.x`). Keep Tailscale running while you work.
2. In chat, ask Muse to join your tailnet. Muse gives you an approval link.
3. Open the link, sign in with the **same Tailscale account**, and approve
   Muse's device. This approval is one-time; you can revoke the device any
   time from the Tailscale admin console.
4. Muse can now reach your machine at its `100.x.x.x` address — that is the
   address you put in the addon's **Bind Address** field below, and the
   `--host` value for the client.

Tailscale is only the private road between the two machines. It does not by
itself give Muse control of your computer: the only door is this addon,
only while Blender is open and the bridge is started, and only for requests
signed with the paired private key.


### 1. Install the add-on in Blender

1. Download `addon/muse_blender_bridge.py` from this repo.
2. In Blender: **Edit → Preferences → Add-ons → Install from Disk…**
   (in some versions this is under the small dropdown arrow at the top-right
   of the Add-ons page).
3. Select `muse_blender_bridge.py`, then enable **Interface: Muse Blender
   Bridge**.
4. In the 3D Viewport press **N** to open the sidebar — there is now a
   **Muse Bridge** tab.

> **Updating the add-on?** Installing over an already-loaded add-on does not
> always reload the running module. After installing a new version, fully
> restart Blender before pressing Start, or you may keep running the old
> version (a classic cause of `auth_failed`).

### 2. Generate a keypair (agent/client side)

```bash
python3 tools/generate_keypair.py
```

This writes an RSA-3072 private key to `~/.ssh/muse_blender_bridge.pem`
(use `--out` for a different path) and prints the **MODULUS HEX** — the
public half. Copy the modulus from the terminal output or a file, not by
re-typing it; a single missing character breaks pairing.

- The private key stays on the agent side. Never commit it, never paste it
  into chat, never copy it to the Blender machine.
- The modulus hex is public information and is safe to share.

### 3. Pair and start the bridge

In Blender's **Muse Bridge** sidebar tab, fill in:

| Field | Value |
|---|---|
| **Bind Address** | Your machine's Tailscale IP (looks like `100.x.x.x`), or `127.0.0.1` for same-machine use |
| **Port** | `9927` (default; any free port works) |
| **Muse Public Key** | The MODULUS HEX from step 2 |

Then click **Start Muse Bridge**. The panel shows
`Status: BERJALAN` ("running") with the address when it is listening.

> ⚠️ **Never bind to `0.0.0.0` or a public IP, and never port-forward the
> bridge port on your router.** Signed requests protect you, but there is no
> reason to expose the port to the internet. Bind to the Tailscale IP only,
> and click **Stop** when you are not using it.

### 4. Test from the client

```bash
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 ping
```

Expected: JSON with `"ok": true`, the bridge version, and your Blender
version. If your agent reaches Tailscale through an HTTP CONNECT proxy, add
`--proxy http://127.0.0.1:3130` (adjust host/port to your setup).

## Usage

Global options come **before** the subcommand:
`--host`, `--port`, `--proxy`, `--timeout`, `--key` (private key path,
default `~/.ssh/muse_blender_bridge.pem`).

```bash
# Check connection, bridge + Blender version
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 ping

# Read the active scene (objects, camera, render settings)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 scene-info

# Run Python (bpy) inside Blender — inline
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  exec --code 'import bpy; bpy.ops.mesh.primitive_cube_add(location=(0,0,1))'

# Run Python from a file (see examples/)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  exec --file examples/build_mbg_truck.py

# Render the current scene to a PNG on the Blender machine
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  render-still --filepath /path/on/blender/machine/render.png \
  --resolution-x 1280 --resolution-y 800

# Save a backup copy of the current .blend before big edits
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  save-copy --filepath /path/on/blender/machine/backup.blend

# Inspect one object in detail
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  object-info --name Cube

# Screenshot the 3D viewport (GUI Blender only)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  viewport-screenshot --filepath /path/on/blender/machine/viewport.png

# Open another .blend (refuses if current file has unsaved changes;
# saves a timestamped backup first unless --no-backup)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  open-blend --filepath /path/on/blender/machine/scene.blend

# Export the model (glb/gltf/fbx/obj/stl/usd, format from extension)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  export-model --filepath /path/on/blender/machine/model.glb

# Undo the last step in Blender (GUI only)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  undo --steps 1

# Render an animation asynchronously (PNG sequence), then poll/cancel
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  render-animation --filepath /path/on/blender/machine/frames/frame_####.png \
  --frame-start 1 --frame-end 72
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  render-status --job-id <job_id_from_render_animation>
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  render-cancel --job-id <job_id_from_render_animation>
```

### Command reference

| Command | CLI subcommand | What it does |
|---|---|---|
| `ping` | `ping` | Check connection; returns bridge + Blender version and current file |
| `get_scene_info` | `scene-info` | Scene name, object list, camera, render settings summary |
| `execute_bpy` | `exec` | Run Python (`bpy`) inside Blender — the core flexibility |
| `render_still` | `render-still` | Render the active scene to a PNG |
| `save_copy` | `save-copy` | Save a timestamped backup copy of the current `.blend` |
| `get_object_info` | `object-info` | Detailed info for one object: transform, dimensions, parent/children, materials, modifiers, constraints, visibility, mesh counts, animation action |
| `viewport_screenshot` | `viewport-screenshot` | Capture the 3D viewport to PNG (GUI Blender only) |
| `open_blend` | `open-blend` | Open another `.blend`; refuses while current file is dirty unless forced, backs up first by default |
| `export_model` | `export-model` | Export glb/gltf/fbx/obj/stl/usd, optionally selected objects only |
| `undo` | `undo` | Undo 1–50 steps (GUI Blender only) |
| `render_animation` | `render-animation` | Start an async animation render job (PNG sequence); returns a `job_id` immediately |
| `render_status` | `render-status` | Poll a render job: status, current/total frames, percent, outputs |
| `render_cancel` | `render-cancel` | Cancel a render job between frames |

Notes:

- `exec` code runs with `bpy` available; assign a JSON-serializable dict to
  a variable named `result` to get values back, and `print()` output is
  returned too.
- Render/save paths are paths **on the Blender machine**.
- The bridge only works while Blender is open and the bridge is started.
  Closing Blender or clicking **Stop** closes the door completely.

## Security model

- The add-on stores only the agent's **public** key. Nothing secret lives in
  Blender preferences.
- Every request must carry a valid RSA signature over its exact contents;
  unsigned, wrongly signed, or tampered requests are rejected with
  `auth_failed` and nothing is executed.
- Timestamps must be within 5 minutes of the Blender machine's clock
  (`timestamp_expired` otherwise), and nonces are single-use
  (`nonce_replay` on reuse), so captured requests cannot be replayed.
- `execute_bpy` is, by design, arbitrary Python execution inside Blender —
  that is the point of the tool. Treat the private key like a password:
  whoever holds it can control that Blender. Keep it off the Blender
  machine, out of git, and out of chat.
- Bind only to a Tailscale IP or `127.0.0.1`. Do not bind `0.0.0.0`, do not
  use a public IP, and do not port-forward.
- Click **Stop** when you are done for the session.

See [SECURITY.md](SECURITY.md) for reporting issues.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `auth_failed` | Wrong modulus pasted (missing/extra characters — re-paste from the generator output, not from a chat transcription), or Blender is still running the old add-on module after an update: fully restart Blender, confirm the field says **Muse Public Key**, then Start again. |
| `timestamp_expired` | Clocks out of sync by more than 5 minutes between agent and Blender machine. Enable automatic time sync on both. |
| `nonce_replay` | The same signed request was sent twice. Normal clients generate a fresh nonce per request; just retry. |
| Connection refused / timeout | Bridge not started, Blender closed, wrong bind address/port, or Tailscale not connected on one side. Check the panel shows BERJALAN with the address you are dialing. |
| `kunci privat Muse tidak ditemukan` | Client cannot find the private key; pass `--key /path/to/key.pem` or generate one (step 2). |

## Known limitations

- `viewport_screenshot` and `undo` need a GUI Blender; in
  background/headless mode they return a clear error. They are not yet
  verified on Windows GUI Blender (headless tests only prove the error
  path).
- `render_animation` outputs a PNG sequence (`frame_####.png`); muxing
  to MP4 is not included yet. Cancel takes effect between frames, so a
  single very heavy frame still has to finish. One render job at a
  time.
- There is no file-transfer command yet: renders, exports, and backups
  are written to paths on the Blender machine, and getting the files
  back to the agent side is up to you.
- Commands run sequentially on Blender's main thread; while a frame is
  rendering, the Blender UI is busy.

## Tests

```bash
# End-to-end test in a headless Blender (27 checks).
# Point BLENDER_BIN at your Blender binary, or have `blender` on PATH.
BLENDER_BIN=/path/to/blender python3 tests/run_test.py

# Proxy CONNECT client test (no Blender needed)
python3 tests/test_proxy_client.py
```

`tests/run_test.py` currently passes **27/27** in headless Blender
4.5.9, including the v1.2 commands (object info, model export,
async animation render to done, cancel mid-job, open-blend
round-trip) and rejection of tampered, wrong-key, expired, and
replayed requests.

Test artifacts and throwaway test keys are written to `tests/output/`
(git-ignored).

## Repository layout

```
addon/muse_blender_bridge.py     Blender add-on (TCP server + signature check)
connector/muse_blender_client.py CLI client (signs and sends commands)
tools/generate_keypair.py        Generate RSA-3072 keypair, print modulus hex
examples/build_mbg_truck.py      Example scene built via exec --file
tests/                           Headless-Blender and proxy tests
```

## License

GPL-3.0 — see [LICENSE](LICENSE). Blender add-ons that use the `bpy` API
are distributed under the GPL, and this project follows that.
