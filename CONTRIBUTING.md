# Contributing

Welcome, and thank you for stopping by! 🎉

Muse Blender Bridge is a small community project, and contributions of every
size are genuinely welcome — a bug report, a documentation fix, a new
example scene, or a feature. You do not need to be an expert in Blender,
Python, or cryptography to help.

## Ways to contribute

- **Report a bug** — open an issue with your Blender version, operating
  system, what you did, what you expected, and what happened instead.
  Please never paste private keys, tokens, or your Tailscale IP in an issue.
- **Improve the docs** — clearer setup steps, translations, screenshots.
- **Add an example** — a small `bpy` script under `examples/` that builds
  something fun through the bridge.
- **Fix or extend the code** — the addon (`addon/`), the client
  (`connector/`), or the tools (`tools/`).

## Ground rules

1. **Security first.** This bridge can run Python inside someone's Blender.
   Any change that touches authentication, signing, timestamps, nonces, or
   network binding needs a clear explanation in the pull request, and must
   not weaken the existing protections (signed requests, public-key
   pairing, anti-replay, private-network binding).
2. **No secrets in git.** Never commit private keys (`*.pem`), tokens,
   personal IP addresses, or local paths. The `.gitignore` helps, but check
   your diff before pushing.
3. **Keep it dependency-light.** The addon uses only Blender's bundled
   Python; the client uses the standard library plus `openssl` (and
   `cryptography` when available). New dependencies need a good reason.
4. **Test what you change.** Run the tests in `tests/` where possible, and
   describe how you verified your change (Blender version, commands run).
5. **Be kind.** Assume good faith, keep discussions technical and friendly,
   and help newcomers the way you would want to be helped.

## Pull requests

1. Fork the repo and create a branch from `main`.
2. Make your change, keeping it focused — one topic per pull request.
3. Update `README.md` / `README.id.md` and `CHANGELOG.md` if behavior or
   setup changes.
4. Open the pull request with a short summary of what and why.

By contributing, you agree that your contribution is licensed under the
project's [GPL-3.0 license](LICENSE).

First time contributing to open source? Welcome aboard — open an issue and
say hello, we are happy to point you at a good first task. 🙌
