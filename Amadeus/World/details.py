"""Extract the unbaked meshes and mechanisms from the Summer Wind .blend.

Run in Blender background mode, after bake.py has written build/baked.json.
All positions are in metres. Blender (x, y, z) becomes glTF (x, z, -y).
The source .blend and its linked data are never modified on disk.
"""
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
import json
import struct
import sys

import bpy
from mathutils import Euler, Matrix
import numpy as np

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
BAKED = set(json.loads((HERE / "build/baked.json").read_text(encoding="utf-8-sig")))
TARGET = HERE.parent / "web/lab/assets/details.glb"
SCENE = next(sc for sc in bpy.data.scenes if sc.name.startswith("01 "))
bpy.context.window.scene = SCENE
SCENE.frame_set(1)
GRAPH = bpy.context.evaluated_depsgraph_get()
AXIS = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)))
ROOT = Matrix.Identity(4)

# Retain the selected pivots, collapsing all static levels in between.
PIVOTS = {
    "往复齿轮 · 摇头": "fanHead", "低速旋转 · 四叶": "fanRotor", "一秒": "clockSeconds",
    "江户风铃": "bell", "风舌": "bellTongue", "短册": "bellPaper",
    "藤蔓": "vine0", "藤蔓.001": "vine1", "藤蔓.002": "vine2", "藤蔓.003": "vine3",
}
TRANSPARENCY = {
    "旧窗玻璃": .044, "真空管玻璃": .17, "小物 · 无色玻璃": .122,
    "江户风铃玻璃": .179, "冷凝水": .346, "羽纱 • 迎光薄幕": .55,
}

doc = {
    "asset": {"version": "2.0", "generator": "Amadeus / Summer Wind"},
    "extensionsUsed": ["KHR_mesh_quantization"],
    "extensionsRequired": ["KHR_mesh_quantization"],
    "scene": 0, "scenes": [{"name": "LabDetails", "nodes": []}],
    "nodes": [], "meshes": [], "materials": [], "textures": [], "images": [],
    "bufferViews": [], "accessors": [], "animations": [],
}
data = bytearray()


def add(collection, obj):
    items = doc[collection]
    items.append(obj)
    return len(items) - 1


def view(raw, **info):
    entry = dict(buffer=0, byteOffset=len(data), byteLength=len(raw), **info)
    data.extend(raw)
    data.extend(bytes(-len(data) % 4))
    return add("bufferViews", entry)


def accessor(values, *, bounds=False, normal=False, color=False, indices=False, attribute=False):
    a = np.ascontiguousarray(values)
    width = a.shape[1] if a.ndim == 2 else 1
    info = dict(componentType=5126, type={1: "SCALAR", 2: "VEC2", 3: "VEC3", 4: "VEC4"}[width],
                count=len(a))
    opts = {}
    if indices:
        small = a.max() < 65535
        a = a.astype("<u2" if small else "<u4")
        info["componentType"] = 5123 if small else 5125
        opts["target"] = 34963
    elif normal or color:
        # Align VEC3 to 4 bytes. Sixteen-bit linear colour keeps dark inks intact.
        scale = 127 if normal else 65535
        packed = np.zeros((len(a), 4), dtype=np.int8 if normal else "<u2")
        packed[:, :3] = np.rint(a.clip(-1 if normal else 0, 1) * scale)
        a = packed
        info.update(componentType=5120 if normal else 5123, normalized=True)
        opts.update(byteStride=a.strides[0], target=34962)
    else:
        a = a.astype("<f4", copy=False)
        if attribute:
            opts["target"] = 34962
        if bounds:
            info.update(min=np.atleast_1d(a.min(axis=0)).tolist(),
                        max=np.atleast_1d(a.max(axis=0)).tolist())
    return add("accessors", dict(bufferView=view(a.tobytes(), **opts), **info))


def write_glb():
    doc["buffers"] = [{"byteLength": len(data)}]
    text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    text += b" " * (-len(text) % 4)
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    tmp = HERE / "build/details.tmp"
    with tmp.open("wb") as f:
        f.write(struct.pack("<4sIII4s", b"glTF", 2, 28 + len(text) + len(data), len(text), b"JSON"))
        f.write(text)
        f.write(struct.pack("<I4s", len(data), b"BIN\0"))
        f.write(data)
    tmp.replace(TARGET)


def pivot_for(o):
    while o is not None:
        if o.name in PIVOTS:
            return PIVOTS[o.name]
        o = o.parent
    return None


def quaternion(matrix):
    q = (AXIS @ matrix @ AXIS.transposed()).to_quaternion().normalized()
    return [q.x, q.y, q.z, q.w]


def node(name, parent=None, **kwargs):
    i = add("nodes", dict(name=name, **kwargs))
    if parent is None:
        doc["scenes"][0]["nodes"].append(i)
    else:
        doc["nodes"][parent].setdefault("children", []).append(i)
    return i


nodes = {None: None}
world = {None: ROOT}
for name, pivot in PIVOTS.items():
    obj = SCENE.objects[name]
    parent = pivot_for(obj.parent)
    world[pivot] = obj.matrix_world.copy()
    local = world[parent].inverted() @ world[pivot]
    nodes[pivot] = node(pivot, nodes[parent], translation=list(AXIS.to_3x3() @ local.translation),
                        rotation=quaternion(local))


@lru_cache(None)
def texture(image):
    raw = image.packed_file.data if image.packed_file else Path(bpy.path.abspath(image.filepath)).read_bytes()
    assert raw.startswith(b"\x89PNG")
    src = add("images", dict(name=image.name, mimeType="image/png", bufferView=view(raw)))
    return add("textures", dict(source=src))


@lru_cache(None)
def material(m):
    # Share plain colours across objects. Only labels, translucent surfaces and
    # luminous elements need distinct texture, blending or emission state.
    ns = m.node_tree.nodes
    image = next((n.image for n in ns if n.type == "TEX_IMAGE"), None)
    p = next((n for n in ns if n.type == "BSDF_PRINCIPLED"), None)
    glow = p.inputs["Emission Strength"].default_value if p else 0
    alpha = TRANSPARENCY.get(m.name, 1)
    common = not image and glow < .4 and alpha == 1
    if common:
        return ("metal" if m.metallic > .35 else "solid"), False
    pbr = dict(metallicFactor=.08 if alpha < 1 else 0, roughnessFactor=m.roughness)
    mat = dict(name=m.name, doubleSided=True, pbrMetallicRoughness=pbr)
    if alpha < 1:
        mat.update(alphaMode="BLEND")
        pbr["baseColorFactor"] = [1, 1, 1, alpha]
    if image:
        tex = {"index": texture(image)}
        pbr["baseColorTexture"] = tex
        if glow:
            mat.update(emissiveTexture=tex, emissiveFactor=[min(1, glow * .64)] * 3)
    elif glow:
        rgb = p.inputs["Emission Color"].default_value[:3]
        mat["emissiveFactor"] = [min(1, c * glow) for c in rgb]
    materials[m.name] = add("materials", mat)
    return m.name, bool(image)


materials = {}
for name, metal, rough in (("solid", .02, .73), ("metal", .35, .36)):
    materials[name] = add("materials", dict(name=name, doubleSided=True,
                           pbrMetallicRoughness=dict(metallicFactor=metal, roughnessFactor=rough)))


def get(values, key, cols, dtype=np.float32):
    a = np.empty((len(values), cols), dtype=dtype)
    values.foreach_get(key, a.ravel())
    return a


groups = defaultdict(list)


def extract(obj):
    pivot = pivot_for(obj)
    evaluated = obj.evaluated_get(GRAPH)
    mesh = evaluated.to_mesh()
    if not mesh or not len(mesh.polygons):
        evaluated.to_mesh_clear()
        return
    transform = AXIS @ world[pivot].inverted() @ evaluated.matrix_world
    rotation = np.array(transform.to_3x3(), dtype=np.float32)
    pos = get(mesh.vertices, "co", 3)
    pos = pos @ rotation.T + np.array(transform.translation, dtype=np.float32)
    normals = get(mesh.corner_normals, "vector", 3) @ np.linalg.inv(rotation)
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-10)
    corners = get(mesh.loops, "vertex_index", 1, np.int32).ravel()
    tris = get(mesh.loop_triangles, "loops", 3, np.int32)
    if transform.to_3x3().determinant() < 0:
        tris = tris[:, ::-1]
    mids = get(mesh.loop_triangles, "material_index", 1, np.int32).ravel()
    section = "fixed"
    if not pivot and obj.users_collection[0].name.startswith(("19 ", "20 ")):
        section = "outside"
    morphs = []
    if obj.name == "浮纱":
        section = "sheer"
        keys = obj.data.shape_keys.key_blocks
        base = get(keys[0].data, "co", 3)
        for key in list(keys)[1:]:
            delta = (get(key.data, "co", 3) - base) @ rotation.T
            morphs.append(delta)
            pos -= key.value * delta
    for slot in np.unique(mids):
        mat = mesh.materials[slot]
        key, printed = material(mat)
        idx = tris[mids == slot].ravel()
        vi = corners[idx]
        cols = [pos[vi], normals[idx]]
        if printed:
            uv = get(mesh.uv_layers.active.data, "uv", 2)[idx]
            uv[:, 1] = 1 - uv[:, 1]
            cols.append(uv)
        else:
            cols.append(np.broadcast_to(np.array(mat.diffuse_color[:3], np.float32), (len(vi), 3)))
        cols.extend(delta[vi] for delta in morphs)
        groups[pivot, section, key, printed].append(np.concatenate(cols, axis=1))
    evaluated.to_mesh_clear()


objects = [o for o in SCENE.objects
           if o.type in {"MESH", "CURVE", "FONT", "SURFACE"}
           and not o.hide_render and o.visible_camera and o.name not in BAKED
           and not o.users_collection[0].name.startswith(("21 ", "27 ", "32 "))]
for obj in objects:
    extract(obj)
print("Geometry", len(objects), "objects,", len(groups), "batches", flush=True)


def emit_mesh(pivot, section, key, printed, arrays):
    a = np.concatenate(arrays)
    # Keep seams for UVs and hard normals. Deduplicate after quantizing normals
    # so that hidden floating-point differences don't split smooth surfaces.
    a[:, 3:6] = np.rint(a[:, 3:6] * 127) / 127
    a[a == 0] = 0
    records = a.view(np.dtype((np.void, a.strides[0]))).ravel()
    _, keep, ids = np.unique(records, return_index=True, return_inverse=True)
    ids = ids.reshape(-1, 3)
    ids = ids[(ids[:, 0] != ids[:, 1]) & (ids[:, 0] != ids[:, 2]) & (ids[:, 1] != ids[:, 2])]
    # Restore order of first use for the post-transform cache. Split the large
    # solid batch spatially, keeping indices within the unsigned-short limit.
    order = np.argsort(keep)
    remap = np.empty_like(order)
    remap[order] = np.arange(len(order))
    verts = a[keep[order]]
    ids = remap[ids]
    if not pivot and section == "fixed" and key == "solid":
        band = 0
        while len(ids):
            hit = np.flatnonzero(ids.max(axis=1) >= 64000)
            stop = hit[0] if len(hit) else len(ids)
            assert stop
            used, local = np.unique(ids[:stop].ravel(), return_inverse=True)
            emit_primitive(pivot, f"fixed{band}", key, printed, verts[used], local)
            ids = ids[stop:]
            if len(ids):
                remaining, local = np.unique(ids.ravel(), return_inverse=True)
                verts = verts[remaining]
                ids = local.reshape(-1, 3)
            band += 1
    else:
        emit_primitive(pivot, section, key, printed, verts, ids.ravel())


def emit_primitive(pivot, section, key, printed, verts, ids):
    attributes = dict(POSITION=accessor(verts[:, :3], bounds=True, attribute=True),
                      NORMAL=accessor(verts[:, 3:6], normal=True))
    if printed:
        attributes["TEXCOORD_0"] = accessor(verts[:, 6:8], attribute=True)
    else:
        attributes["COLOR_0"] = accessor(verts[:, 6:9], color=True)
    prim = dict(attributes=attributes, indices=accessor(ids.ravel(), indices=True),
                material=materials[key])
    name = f"{pivot or section}_{key}"
    mesh = dict(name=name, primitives=[prim])
    if section == "sheer":
        keys = SCENE.objects["浮纱"].data.shape_keys.key_blocks
        mesh["weights"] = [k.value for k in list(keys)[1:]]
        prim["targets"] = [dict(POSITION=accessor(verts[:, i:i+3], bounds=True, attribute=True))
                           for i in (9, 12)]
    mi = add("meshes", mesh)
    ni = node(name, nodes[pivot], mesh=mi)
    if section == "sheer":
        nodes["sheer"] = ni


for info, arrays in groups.items():
    if info == (None, "fixed", "solid", False):
        arrays.sort(key=lambda a: float(a[:, 2].mean()))
    emit_mesh(*info, arrays)
    arrays.clear()


# Sample Blender F-curves directly. Crossfade just the tail to remove a step
# at the end of the original non-looping shot. Continuous rotors use runtime time.
frames = np.arange(1, 290, 3)
timeline = accessor((frames - 1) / 24, bounds=True)
clip = {"name": "breeze", "samplers": [], "channels": []}


def animate(target, path, samples):
    values = np.array(samples, np.float32)
    for i in range(1, 9):
        w = (i - 1) / 8
        w = w * w * (3 - 2 * w)
        values[-i] = values[-i] * w + values[0] * (1 - w)
    if path == "rotation":
        values /= np.linalg.norm(values, axis=1, keepdims=True)
    elif path == "weights":
        values = values.ravel()
    clip["channels"].append(dict(sampler=len(clip["samplers"]),
                                 target={"node": nodes[target], "path": path}))
    clip["samplers"].append(dict(input=timeline, output=accessor(values)))


def curves(block):
    action = block.animation_data.action
    return [c for layer in action.layers for strip in layer.strips
            for bag in strip.channelbags for c in bag.fcurves]


for name, pivot in PIVOTS.items():
    if not pivot.startswith(("bell", "vine")):
        continue
    obj = SCENE.objects[name]
    parent = world[pivot_for(obj.parent)]
    basis = parent.inverted() @ world[pivot] @ obj.matrix_basis.inverted()
    channels = sorted(curves(obj), key=lambda c: c.array_index)
    assert len(channels) == 3
    animate(pivot, "rotation", [
        quaternion(basis @ Euler([c.evaluate(int(f)) for c in channels]).to_matrix().to_4x4())
        for f in frames
    ])
shapes = SCENE.objects["浮纱"].data.shape_keys
tracks = {c.data_path: c for c in curves(shapes)}
channels = [tracks[k.path_from_id("value")] for k in list(shapes.key_blocks)[1:]]
animate("sheer", "weights", [[c.evaluate(int(f)) for c in channels] for f in frames])
add("animations", clip)

assert all(doc["nodes"][nodes[k]].get("children") for k in PIVOTS.values())
assert len(doc["meshes"]) <= 80
write_glb()
print(TARGET, TARGET.stat().st_size, "bytes,", len(doc["images"]), "images,",
      len(clip["channels"]), "animation tracks")
