# Muse Blender Bridge

Jembatan supaya agen AI jarak jauh — dibuat untuk
[Muse](https://www.meta.com/muse/), agen AI personal dari Meta — bisa kerja
langsung di dalam Blender kamu: bikin/ubah object, material, kamera,
animasi, baca scene, dan render pakai GPU kamu, sementara kamu prompt dari
chat.

> **Disclaimer:** Proyek komunitas pihak ketiga, **bukan** produk resmi
> Meta dan **bukan** afiliasi/endorsement Blender Foundation.

**Versi saat ini: 1.2.0** — 13 command, termasuk inspeksi objek,
screenshot viewport, export model, undo, dan render animasi async
dengan progress + cancel. Lihat [CHANGELOG.md](CHANGELOG.md).

## Bedanya dari bridge MCP lain

Kebanyakan bridge Blender mengasumsikan AI-nya jalan di komputer yang sama
dengan Blender, dan sebagian menerima koneksi remote tanpa autentikasi —
siapa pun yang bisa menjangkau port-nya bisa menjalankan Python di Blender
kamu.

Bridge ini dirancang untuk agen **remote/cloud**:

- **Pairing kunci publik, tanpa rahasia bersama.** Agen memegang kunci
  privat RSA; addon hanya menyimpan kunci *publik* agen (modulus hex).
  Tidak ada token yang bisa bocor atau harus ditempel ke chat.
- **Setiap perintah ditandatangani** (RSA PKCS#1 v1.5 + SHA-256).
  Perintah yang diubah di tengah jalan gagal verifikasi.
- **Anti-replay:** timestamp lebih dari 5 menit ditolak, nonce sekali pakai.
- **Hanya jaringan privat:** bind ke IP [Tailscale](https://tailscale.com/)
  atau `127.0.0.1` — jangan pernah ke alamat publik.

## Syarat

- Blender **4.2+** (diuji di 4.5 LTS dan 5.3).
- Python 3.10+ dan `openssl` di sisi agen/client.
- Tailscale di kedua sisi kalau agennya remote (disarankan).

## Cara pasang

### 1. Pasang addon di Blender

1. Unduh `addon/muse_blender_bridge.py` dari repo ini.
2. Di Blender: **Edit → Preferences → Add-ons → Install from Disk…**
3. Pilih file-nya, aktifkan **Interface: Muse Blender Bridge**.
4. Di 3D Viewport tekan **N** — muncul tab **Muse Bridge**.

> **Habis update addon?** Restart Blender sepenuhnya sebelum Start, karena
> modul lama sering masih jalan di memori (penyebab klasik `auth_failed`).

### 2. Generate kunci (sisi agen/client)

```bash
python3 tools/generate_keypair.py
```

Kunci privat RSA-3072 ditulis ke `~/.ssh/muse_blender_bridge.pem` dan
**MODULUS HEX** (bagian publik) dicetak di terminal. Salin modulus dari
output itu langsung — jangan diketik ulang, satu karakter hilang saja
pairing gagal.

- Kunci privat tinggal di sisi agen. Jangan di-commit, jangan ditempel ke
  chat, jangan disalin ke komputer Blender.
- Modulus hex itu informasi publik, aman dibagikan.

### 3. Pairing + Start

Di tab **Muse Bridge** isi:

| Field | Isi |
|---|---|
| **Bind Address** | IP Tailscale komputer ini (bentuknya `100.x.x.x`), atau `127.0.0.1` kalau client di komputer yang sama |
| **Port** | `9927` (default) |
| **Muse Public Key** | MODULUS HEX dari langkah 2 |

Klik **Start Muse Bridge** sampai status **BERJALAN**.

> ⚠️ **Jangan bind `0.0.0.0` / IP publik, jangan port-forward di router.**
> Klik **Stop** kalau lagi tidak dipakai.

### 4. Tes dari client

```bash
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 ping
```

Harusnya balas JSON `"ok": true` berisi versi bridge dan Blender. Kalau
agen menjangkau Tailscale lewat proxy HTTP CONNECT, tambahkan
`--proxy http://127.0.0.1:3130` (sesuaikan).

## Cara pakai

Opsi global sebelum subcommand: `--host`, `--port`, `--proxy`,
`--timeout`, `--key` (path kunci privat, default
`~/.ssh/muse_blender_bridge.pem`).

```bash
# Cek koneksi + versi
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 ping

# Baca isi scene aktif
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 scene-info

# Jalankan kode Python (bpy) di Blender
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  exec --code 'import bpy; bpy.ops.mesh.primitive_cube_add(location=(0,0,1))'

# Jalankan dari file (lihat examples/)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  exec --file examples/build_mbg_truck.py

# Render scene ke PNG di komputer Blender
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  render-still --filepath /path/di/komputer/blender/render.png \
  --resolution-x 1280 --resolution-y 800

# Simpan backup .blend sebelum edit besar
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  save-copy --filepath /path/di/komputer/blender/backup.blend

# Detail satu objek
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  object-info --name Cube

# Screenshot viewport 3D (Blender GUI saja)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  viewport-screenshot --filepath /path/di/komputer/blender/viewport.png

# Buka .blend lain (menolak kalau file sekarang belum disimpan;
# backup bertimestamp dulu kecuali --no-backup)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  open-blend --filepath /path/di/komputer/blender/scene.blend

# Export model (glb/gltf/fbx/obj/stl/usd, format dari ekstensi)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  export-model --filepath /path/di/komputer/blender/model.glb

# Undo langkah terakhir (GUI saja)
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  undo --steps 1

# Render animasi async (PNG sequence), lalu poll/cancel
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  render-animation --filepath /path/di/komputer/blender/frames/frame_####.png \
  --frame-start 1 --frame-end 72
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  render-status --job-id <job_id_dari_render_animation>
python3 connector/muse_blender_client.py --host 100.x.x.x --port 9927 \
  render-cancel --job-id <job_id_dari_render_animation>
```

### Daftar command

| Command | Subcommand CLI | Fungsi |
|---|---|---|
| `ping` | `ping` | Cek koneksi; versi bridge + Blender dan file aktif |
| `get_scene_info` | `scene-info` | Nama scene, daftar objek, kamera, ringkasan setting render |
| `execute_bpy` | `exec` | Jalankan Python (`bpy`) di dalam Blender — inti fleksibilitasnya |
| `render_still` | `render-still` | Render scene aktif ke PNG |
| `save_copy` | `save-copy` | Simpan salinan backup `.blend` bertimestamp |
| `get_object_info` | `object-info` | Detail satu objek: transform, dimensi, parent/children, material, modifier, constraint, visibilitas, jumlah mesh, action animasi |
| `viewport_screenshot` | `viewport-screenshot` | Tangkap viewport 3D ke PNG (Blender GUI saja) |
| `open_blend` | `open-blend` | Buka `.blend` lain; menolak saat file sekarang dirty kecuali dipaksa, backup dulu secara default |
| `export_model` | `export-model` | Export glb/gltf/fbx/obj/stl/usd, bisa objek terpilih saja |
| `undo` | `undo` | Undo 1–50 langkah (Blender GUI saja) |
| `render_animation` | `render-animation` | Mulai job render animasi async (PNG sequence); langsung mengembalikan `job_id` |
| `render_status` | `render-status` | Cek job render: status, frame saat ini/total, persen, output |
| `render_cancel` | `render-cancel` | Batalkan job render di antara frame |

Catatan: path render/save adalah path **di komputer Blender**. Bridge hanya
hidup selama Blender terbuka dan status BERJALAN; tutup Blender atau klik
**Stop**, pintu tertutup total.

## Keamanan

- Addon hanya menyimpan kunci **publik** agen; tidak ada rahasia di
  preferences Blender.
- Perintah tanpa tanda tangan valid ditolak (`auth_failed`) dan tidak
  dieksekusi.
- Timestamp harus dalam 5 menit dari jam komputer Blender
  (`timestamp_expired`), nonce sekali pakai (`nonce_replay`).
- `execute_bpy` pada dasarnya menjalankan Python bebas di dalam Blender —
  itu memang tujuan tool ini. Perlakukan kunci privat seperti password.
- Bind hanya IP Tailscale / `127.0.0.1`. Stop saat tidak dipakai.

Lihat [SECURITY.md](SECURITY.md).

## Troubleshooting

| Gejala | Penyebab / perbaikan |
|---|---|
| `auth_failed` | Modulus salah tempel (karakter kurang/lebih — tempel ulang dari output generator, bukan dari transkripsi chat), atau Blender masih menjalankan modul addon lama setelah update: restart Blender, pastikan field-nya **Muse Public Key**, Start lagi. |
| `timestamp_expired` | Jam agen dan komputer Blender beda lebih dari 5 menit. Nyalakan sinkronisasi waktu otomatis di keduanya. |
| `nonce_replay` | Permintaan bertanda tangan yang sama terkirim dua kali. Ulangi saja; client normal membuat nonce baru tiap permintaan. |
| Connection refused / timeout | Bridge belum Start, Blender tertutup, alamat/port salah, atau Tailscale belum nyambung. Cek panel BERJALAN di alamat yang dituju. |

## Batasan yang diketahui

- `viewport_screenshot` dan `undo` butuh Blender GUI; di mode
  background/headless keduanya mengembalikan error jelas. Belum
  terverifikasi di Blender GUI Windows (tes headless hanya membuktikan
  jalur error-nya).
- `render_animation` outputnya PNG sequence (`frame_####.png`); muxing
  ke MP4 belum termasuk. Cancel berlaku di antara frame, jadi satu
  frame yang sangat berat tetap harus selesai dulu. Satu job render
  dalam satu waktu.
- Belum ada command transfer file: render, export, dan backup ditulis
  ke path di komputer Blender; mengambil filenya kembali ke sisi agen
  urusan kamu sendiri.
- Command jalan berurutan di main thread Blender; selama satu frame
  dirender, UI Blender ikut sibuk.

## Tes

```bash
# Tes end-to-end di Blender headless (27 cek).
# Arahkan BLENDER_BIN ke binary Blender kamu, atau pastikan
# `blender` ada di PATH.
BLENDER_BIN=/path/ke/blender python3 tests/run_test.py

# Tes client proxy CONNECT (tanpa Blender)
python3 tests/test_proxy_client.py
```

`tests/run_test.py` saat ini lolos **27/27** di Blender 4.5.9
headless, termasuk command v1.2 (object info, export model, render
animasi async sampai done, cancel di tengah job, open-blend
round-trip) dan penolakan request yang diubah, kunci salah, timestamp
kedaluwarsa, dan replay.

## Lisensi

GPL-3.0 — lihat [LICENSE](LICENSE).


### 0. Konekin Muse ke Tailscale kamu

Kalau Muse kamu jalan di cloud (bukan di komputer yang ada Blender-nya),
dua sisi ketemu lewat [Tailscale](https://tailscale.com/):

1. Pasang Tailscale di komputer Blender, login, catat alamat Tailscale-nya
   (bentuknya `100.x.x.x`). Biarkan Tailscale nyala selama kerja.
2. Di chat, minta Muse gabung ke tailnet kamu. Muse kasih link approval.
3. Buka link-nya, login pakai **akun Tailscale yang sama**, lalu approve
   device Muse. Approval ini sekali saja; device-nya bisa kamu cabut kapan
   pun dari admin console Tailscale.
4. Muse sekarang bisa menjangkau komputermu di alamat `100.x.x.x` itu —
   alamat itulah yang diisi di **Bind Address** addon dan jadi nilai
   `--host` di client.

Tailscale cuma jalan privatnya. Dia sendiri nggak memberi Muse kendali
atas komputermu: satu-satunya pintu adalah addon ini, hanya selama Blender
terbuka dan bridge dinyalakan, dan hanya untuk perintah yang ditandatangani
kunci privat yang sudah dipasangkan.

