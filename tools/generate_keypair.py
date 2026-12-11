#!/usr/bin/env python3
"""Generate an RSA-3072 keypair for Muse Blender Bridge pairing.

The private key is written to the file you choose (default
~/.ssh/muse_blender_bridge.pem) and must stay on the agent/client side.
Only the public modulus hex printed at the end is pasted into the
Blender add-on's "Muse Public Key" field. The modulus is public
information; the private key is a secret -- never commit it, never
paste it into chat, and never copy it to the Blender machine.

Requires the `openssl` command-line tool.

Usage:
    python3 tools/generate_keypair.py
    python3 tools/generate_keypair.py --out ~/.ssh/muse_blender_bridge.pem
    python3 tools/generate_keypair.py --out ./my-key.pem --force
"""

import argparse
import os
import re
import subprocess
import sys

DEFAULT_OUT = os.path.expanduser("~/.ssh/muse_blender_bridge.pem")


def run_openssl(args):
    try:
        proc = subprocess.run(
            ["openssl"] + args, capture_output=True, text=True, timeout=120
        )
    except FileNotFoundError:
        print(
            "ERROR: `openssl` not found. Install OpenSSL and try again.",
            file=sys.stderr,
        )
        raise SystemExit(1)
    if proc.returncode != 0:
        print(
            "ERROR: openssl failed: " + proc.stderr.strip(), file=sys.stderr
        )
        raise SystemExit(1)
    return proc.stdout


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate an RSA-3072 keypair for Muse Blender Bridge"
    )
    parser.add_argument(
        "--out",
        default=DEFAULT_OUT,
        help=f"private key output path (default {DEFAULT_OUT})",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite the output file if it already exists",
    )
    args = parser.parse_args(argv)

    out_path = os.path.expanduser(args.out)
    if os.path.exists(out_path) and not args.force:
        print(
            f"ERROR: {out_path} already exists. "
            "Use --force to overwrite it (this invalidates the old pairing).",
            file=sys.stderr,
        )
        return 1

    parent = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(parent, exist_ok=True)

    # Generate the private key directly to disk; it is never printed.
    run_openssl(
        [
            "genpkey",
            "-algorithm",
            "RSA",
            "-pkeyopt",
            "rsa_keygen_bits:3072",
            "-pkeyopt",
            "rsa_keygen_pubexp:65537",
            "-out",
            out_path,
        ]
    )
    try:
        os.chmod(out_path, 0o600)
    except OSError:
        pass  # e.g. Windows filesystems

    modulus_out = run_openssl(
        ["rsa", "-in", out_path, "-modulus", "-noout"]
    ).strip()
    match = re.fullmatch(r"Modulus=([0-9A-Fa-f]+)", modulus_out)
    if not match:
        print("ERROR: could not parse modulus from openssl output.", file=sys.stderr)
        return 1
    modulus_hex = match.group(1).upper()

    print(f"Private key written to: {out_path}")
    print("Keep that file secret. Never commit it and never send it anywhere.")
    print()
    print("Paste this MODULUS HEX into the add-on's 'Muse Public Key' field:")
    print(modulus_hex)
    print()
    print(f"(modulus length: {len(modulus_hex)} hex chars, exponent 65537)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
