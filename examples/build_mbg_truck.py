import bpy, math
from mathutils import Vector

# Hapus semua object
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
for coll in (bpy.data.meshes, bpy.data.curves, bpy.data.cameras, bpy.data.lights):
    pass

def mat(name, color, rough=0.45, metallic=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1.0)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metallic
    return m

WHITE = mat("Putih", (0.96,0.96,0.97), 0.35)
BLUE = mat("BiruTua", (0.02,0.12,0.55), 0.4)
LBLUE = mat("BiruMuda", (0.1,0.35,0.95), 0.4)
YELLOW = mat("Kuning", (0.98,0.75,0.1), 0.45)
BLACK = mat("Hitam", (0.03,0.03,0.04), 0.7)
GLASS = mat("Kaca", (0.08,0.12,0.16), 0.15, 0.1)
GREY = mat("Abu", (0.45,0.47,0.5), 0.6)
GROUND = mat("Lantai", (0.82,0.78,0.72), 0.9)
RED = mat("Merah", (0.8,0.08,0.08), 0.4)
CREAM = mat("Krem", (0.98,0.9,0.7), 0.5)

def box(name, loc, scale, material, bevel=0.03, rot=(0,0,0)):
    bpy.ops.mesh.primitive_cube_add(location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.dimensions = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel > 0:
        mod = o.modifiers.new("Bevel", 'BEVEL')
        mod.width = bevel
        mod.segments = 3
    if material:
        o.data.materials.append(material)
    return o

def cyl(name, loc, radius, depth, material, rot=(math.radians(90),0,0), verts=32):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=radius, depth=depth, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    if material:
        o.data.materials.append(material)
    for p in o.data.polygons:
        p.use_smooth = True
    return o

def torus(name, loc, major, minor, material, rot=(0,0,0)):
    bpy.ops.mesh.primitive_torus_add(major_radius=major, minor_radius=minor, major_segments=32, minor_segments=10, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    if material:
        o.data.materials.append(material)
    return o

def text_obj(name, body, loc, size, material, side=-1, align='CENTER'):
    # side -1: menghadap -Y (sisi kamera), terbaca normal dari -Y
    bpy.ops.object.text_add(location=loc)
    o = bpy.context.active_object
    o.name = name
    o.data.body = body
    o.data.size = size
    o.data.align_x = align
    o.data.align_y = 'CENTER'
    o.data.extrude = 0.008
    o.data.space_line = 1.15
    if side < 0:
        o.rotation_euler = (math.radians(90), 0, 0)
    else:
        o.rotation_euler = (math.radians(90), 0, math.radians(180))
    if material:
        o.data.materials.append(material)
    return o

def emblem(name, loc, r, side=-1):
    y = loc[1]
    cyl(name+"_lingkaran", loc, r, 0.03, BLUE)
    cyl(name+"_dalam", (loc[0], y + side*0.012, loc[2]), r*0.78, 0.03, CREAM)
    cyl(name+"_inti", (loc[0], y + side*0.024, loc[2]), r*0.45, 0.03, YELLOW)
    torus(name+"_ring", (loc[0], y + side*0.02, loc[2]), r*0.62, r*0.07, BLUE, rot=(math.radians(90),0,0))

# Lantai
box("Lantai", (0,0,-0.06), (30,30,0.12), GROUND, bevel=0)

# Sasis
box("Sasis", (0.1,0,0.62), (6.6,1.9,0.28), BLACK, bevel=0.04)

# Kabin depan (x negatif = depan)
box("KabinBawah", (-2.35,0,1.15), (1.9,2.05,1.05), WHITE, bevel=0.09)
box("KabinAtas", (-2.15,0,2.02), (1.55,1.95,0.95), WHITE, bevel=0.09)
box("AtapKabin", (-2.12,0,2.53), (1.65,2.0,0.12), WHITE, bevel=0.05)
# Hidung miring depan
box("Hidung", (-3.28,0,1.28), (0.35,1.95,0.75), WHITE, bevel=0.08, rot=(0,math.radians(-12),0))
# Kaca depan miring (polos, tanpa mata)
box("KacaDepan", (-2.88,0,2.08), (0.06,1.7,0.78), GLASS, bevel=0.02, rot=(0,math.radians(-16),0))
# Kaca samping dua sisi
for s in (-1,1):
    box(f"KacaSamping{s}", (-2.28, s*0.99, 2.08), (1.05,0.04,0.62), GLASS, bevel=0.02)
    # strip biru bawah kabin
    box(f"StripKabin{s}", (-2.35, s*1.04, 0.82), (1.85,0.03,0.22), LBLUE, bevel=0.01)
    # emblem pintu + tulisan
    emblem(f"EmblemPintu{s}", (-2.72, s*1.045, 1.42), 0.17, side=s)
    text_obj(f"TeksPintu{s}", "BADAN\nGIZI\nNASIONAL", (-2.02, s*1.05, 1.48), 0.125, BLUE, side=s)
    # handle pintu
    box(f"Handle{s}", (-1.72, s*1.05, 1.62), (0.28,0.03,0.05), BLACK, bevel=0.01)
    # spion
    box(f"Spion{s}", (-2.95, s*1.12, 2.15), (0.08,0.16,0.34), BLACK, bevel=0.02)

# Lampu depan + grille + bumper
for s in (-1,1):
    box(f"Lampu{s}", (-3.42, s*0.68, 1.22), (0.08,0.42,0.28), CREAM, bevel=0.03)
box("Grille", (-3.44,0,1.05), (0.07,0.8,0.3), GREY, bevel=0.02)
box("BumperDepan", (-3.45,0,0.68), (0.18,2.05,0.3), WHITE, bevel=0.05)

# Boks kargo
box("Boks", (1.35,0,2.02), (3.9,2.25,2.55), WHITE, bevel=0.05)
box("AtapBoks", (1.35,0,3.34), (4.0,2.32,0.12), WHITE, bevel=0.04)
# Pintu belakang boks
box("PintuBelakang", (3.32,0,2.02), (0.05,2.1,2.4), WHITE, bevel=0.02)
box("GarisBelakang", (3.36,0,2.02), (0.03,0.04,2.3), GREY, bevel=0)
for s in (-1,1):
    box(f"LampuBelakang{s}", (3.36, s*0.95, 0.95), (0.06,0.22,0.34), RED, bevel=0.02)

# Livery dua sisi boks
for s in (-1,1):
    y = s*1.14
    # strip biru tebal bawah
    box(f"StripBoks{s}", (1.55, y, 1.02), (3.55,0.03,0.3), LBLUE, bevel=0.01)
    # garis diagonal putih di ujung depan strip
    for i in range(3):
        box(f"Diagonal{s}_{i}", (-0.28+i*0.24, y+s*0.012, 1.02), (0.09,0.03,0.34), WHITE, bevel=0, rot=(0,0,0))
        # miringkan di bidang sisi: rotasi sumbu Y lokal tidak tepat; pakai rotasi Z pada objek tipis
        bpy.context.active_object.rotation_euler = (0, math.radians(28), 0)
    emblem(f"EmblemBoks{s}", (1.35, y, 2.72), 0.34, side=s)
    text_obj(f"TeksBoks{s}", "SATUAN PELAYANAN\nPEMENUHAN GIZI", (1.35, y+s*0.01, 2.02), 0.30, BLUE, side=s)
    # ornamen batik pojok atas belakang: lingkaran-lingkaran biru/kuning
    cx, cz = 2.95, 2.95
    for dx,dz,r,m in [(0,0,0.20,BLUE),(0.28,0.10,0.15,YELLOW),(-0.28,0.10,0.15,YELLOW),(0.14,-0.24,0.14,BLUE),(-0.14,-0.24,0.14,BLUE),(0.30,-0.18,0.11,YELLOW),(-0.30,-0.18,0.11,YELLOW)]:
        torus(f"Batik{s}_{dx}_{dz}", (cx+dx, y+s*0.015, cz+dz), r, 0.028, m, rot=(math.radians(90),0,0))

# Roda: ban hitam, velg putih, jari-jari
def wheel(name, x, s):
    y = s*1.02
    cyl(name+"_ban", (x,y,0.58), 0.58, 0.34, BLACK)
    cyl(name+"_velg", (x, y+s*0.10, 0.58), 0.36, 0.18, WHITE)
    cyl(name+"_hub", (x, y+s*0.20, 0.58), 0.11, 0.06, GREY)
    for i in range(5):
        a = math.radians(i*72)
        box(f"{name}_jari{i}", (x+math.cos(a)*0.20, y+s*0.19, 0.58+math.sin(a)*0.20), (0.30,0.04,0.09), WHITE, bevel=0.01, rot=(0,-a,0))

for s in (-1,1):
    wheel(f"RodaDepan{s}", -2.35, s)
    wheel(f"RodaBelakang{s}", 2.15, s)
    # fender lengkung sederhana di atas roda
    torus(f"FenderDepan{s}", (-2.35, s*1.06, 0.62), 0.68, 0.09, WHITE, rot=(math.radians(90),0,0))
    torus(f"FenderBelakang{s}", (2.15, s*1.06, 0.62), 0.68, 0.09, WHITE, rot=(math.radians(90),0,0))

# Kamera + lampu + dunia
bpy.ops.object.camera_add(location=(-8.5,-10.5,4.2))
cam = bpy.context.active_object
cam.name = "Camera"
direction = Vector((0.2,0,1.5)) - cam.location
cam.rotation_euler = direction.to_track_quat('-Z','Y').to_euler()
cam.data.lens = 42
bpy.context.scene.camera = cam

bpy.ops.object.light_add(type='SUN', location=(5,-6,10))
sun = bpy.context.active_object
sun.name = "Sun"
sun.data.energy = 4.5
sun.rotation_euler = (math.radians(50), math.radians(10), math.radians(-35))

world = bpy.data.worlds.new("World") if not bpy.data.worlds else bpy.data.worlds[0]
bpy.context.scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.85,0.88,0.92,1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.7

scene = bpy.context.scene
try:
    scene.render.engine = 'BLENDER_EEVEE_NEXT'
except Exception:
    scene.render.engine = 'BLENDER_EEVEE'
scene.render.resolution_x = 1280
scene.render.resolution_y = 800

bpy.ops.object.select_all(action='DESELECT')
result = {"objects": len(scene.objects), "names_sample": [o.name for o in scene.objects][:12]}
print("MBG truck built:", len(scene.objects), "objects")
