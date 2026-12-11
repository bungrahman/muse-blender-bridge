# Security Policy

## Threat model

Muse Blender Bridge intentionally lets the holder of an RSA private key run
arbitrary Python (`execute_bpy`) inside the Blender instance where the
add-on is started. That is the product's purpose. The security boundary is
therefore:

1. **The private key** — whoever holds it controls that Blender.
2. **The bind address** — the bridge should only be reachable over a
   private network (Tailscale) or loopback.

## Built-in protections

- Every request must carry a valid RSA PKCS#1 v1.5 + SHA-256 signature over
  the command, parameters, timestamp, and nonce. Unsigned, wrongly signed,
  or tampered requests are rejected (`auth_failed`) and nothing executes.
- The add-on stores only the agent's **public** key; there is no shared
  secret/token to leak from the Blender machine.
- Timestamps must be within 5 minutes of the Blender machine's clock
  (`timestamp_expired`), and nonces are single-use (`nonce_replay`), so
  captured requests cannot be replayed.
- Requests are size-capped (1 MB).

## Safe operation checklist

- Bind only to your Tailscale IP or `127.0.0.1`. **Never** bind `0.0.0.0`
  or a public IP, and never port-forward the bridge port.
- Keep the private key on the agent/client side only. Never commit it to
  git, paste it into chat, or copy it to the Blender machine.
- Click **Stop** in the Muse Bridge panel when you are not actively using
  the bridge. Closing Blender also stops it.
- If a private key may have leaked, generate a new keypair
  (`tools/generate_keypair.py --force`), paste the new modulus into the
  add-on, and restart the bridge. The old key stops working immediately.
- Save a backup (`save-copy`) before letting an agent make large edits.

## Reporting a vulnerability

Please report security issues privately via GitHub Security Advisories on
this repository ("Security" tab → "Report a vulnerability") rather than
opening a public issue. Include the bridge version, Blender version, and
steps to reproduce. Do not include any private key material in a report.
