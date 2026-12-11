# Examples

## build_mbg_truck.py

Builds a stylized white box truck (Indonesian "Satuan Pelayanan Pemenuhan
Gizi" / Badan Gizi Nasional livery) from primitives: cab, cargo box, wheels
with white rims, blue striping, circular emblems, side lettering on both
sides, camera, sun light, and ground plane.

> ⚠️ This script **deletes every object in the current scene** before
> building. Run it in a throwaway Blender file, or save a backup first
> with the client's `save-copy` command.

Run it through the bridge (bridge must be started in Blender first — see
the main [README](../README.md)):

```bash
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  exec --file examples/build_mbg_truck.py

python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  render-still --filepath /path/on/blender/machine/truck.png \
  --resolution-x 1280 --resolution-y 800
```

Replace `100.x.x.x` with the Blender machine's Tailscale IP and the render
path with a path on that machine. The script assigns a `result` dict with
the object count, which the client prints as JSON.

## Sample renders

![MBG truck render](mbg-truck-render.png)

![MBG truck from four sides](mbg-truck-angles.png)
