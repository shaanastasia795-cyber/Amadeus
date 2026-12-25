"""Bake a UV atlas from the V3 Cycles sets, without saving the source .blend."""
from pathlib import Path
import bpy
import numpy as np
import math
import json
import sys
import time

sys.stdout.reconfigure(encoding='utf-8')
root = Path(__file__).resolve().parent
out = root.parent / 'web/lab/assets'
build = root / 'build'
out.mkdir(parents=True, exist_ok=True)
build.mkdir(exist_ok=True)
args = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
size = int(args[0]) if args else 4096
samples = int(args[1]) if len(args)>1 else 32
scene = bpy.context.scene
scene.frame_set(1)
dg = bpy.context.evaluated_depsgraph_get()

def select(o):
    if o.hide_render or o.type != 'MESH' or len(o.data.materials) != 1:
        return False
    # Prints keep their authored UVs. Moving parts, glazing, thin cables and
    # round metal fittings get real-time shading in details.glb.
    mat = o.active_material
    if not mat or any(t in mat.name for t in ('印刷', '玻璃', '胶纸', '空气中', '液', '羽纱', '荧光灯')):
        return False
    group = o.users_collection[0].name[:2]
    if group in ('14', '19', '20', '21', '27', '28', '29', '32'):
        return False
    a,b,c = sorted(o.dimensions)
    if group == '00':
        return o.name.startswith('条板')
    if mat.metallic > .52 and b < .15:
        return False
    if o.name.startswith(('实验区棉帘', '亚麻窗帘', '酒红门帘', '褐色搭巾')):
        return True
    return b*c > .012 and b > .033 and (len(o.data.vertices)<340 or b > .18)

items = sorted([o for o in scene.objects if select(o)],key=lambda o:o.name)
print('Baking',len(items),flush=True)
(build / 'baked.json').write_text(json.dumps([o.name for o in items],ensure_ascii=False,indent=1),encoding='utf8')
if not size:
    sys.exit(0)


def array(seq, key, width, typ=np.float32):
    data = np.empty(len(seq)*width,dtype=typ)
    seq.foreach_get(key,data)
    return data.reshape(-1,width) if width>1 else data

# The room consists mainly of individually bevelled boxes. An independent
# six-way projection per part gives the flat walls and wood long, unbroken UVs.
coords,local,faces,starts,slots,smooth = [],[],[],[],[],[]
islands = []
materials = {}
first_v = first_l = 0
for o in items:
    ev = o.evaluated_get(dg)
    m = ev.to_mesh()
    p = array(m.vertices,'co',3)
    mat = np.asarray(ev.matrix_world,dtype='f')
    world = p @ mat[:3,:3].T + mat[:3,3]
    coords.append(world)
    local.append(p)
    vi = array(m.loops,'vertex_index',1,np.int32)
    faces.append(vi + first_v)
    starts.append(array(m.polygons,'loop_start',1,np.int32) + first_l)
    smooth.append(array(m.polygons,'use_smooth',1,np.bool_))
    slots.append(np.full(len(m.polygons),materials.setdefault(o.active_material,len(materials)),dtype=np.int32))
    n = array(m.polygons,'normal',3)
    ax = np.abs(n).argmax(axis=1)
    group = ax*2 + (n[np.arange(len(ax)),ax] < 0)
    if o.name.startswith(('实验区棉帘','亚麻窗帘','酒红门帘')):
        group[:] = 2
    if o.name.startswith('褐色搭巾'):
        group[:] = 4
    g = np.repeat(group,array(m.polygons,'loop_total',1,np.int32))
    # Back faces of outside walls and the undersides of boards are hidden.
    for side in np.unique(g):
        ids = np.flatnonzero(g==side)
        axes = [i for i in range(3) if i!=side//2]
        uv = p[vi[ids]][:,axes] * np.linalg.norm(mat[:3,:3],axis=0)[axes]
        uv -= uv.min(axis=0)
        if np.ptp(uv[:,0]) < np.ptp(uv[:,1]):
            uv = uv[:,::-1]
        span = uv.max(axis=0)
        center = world[vi[ids]].mean(axis=0)
        normal = mat[:3,side//2] * (1 if side%2==0 else -1)
        density = 1.
        if (center[2] < -.002 or center[2]>2.823 or abs(center[0])>2.49
            or center[1] < .073 or center[1] > 7.34):
            density = .085
        elif o.name.startswith('条板') and side==4:
            density = 1.18
        elif center[2]>2.68:
            density = .62
        elif span[0] < .36:
            density = .82
        islands.append((ids+first_l, uv/np.maximum(span,1e-7),span*density))
    first_v += len(p)
    first_l += len(vi)
    ev.to_mesh_clear()

border = max(3,round(size / 890))
def pack(res):
    wh = np.maximum(2,np.ceil(res * dims).astype('i')) + border*2
    x=y=row=0
    loc = np.zeros_like(wh)
    for i in np.lexsort((-wh[:,0],-wh[:,1])):
        w,h = wh[i]
        if w>size:
            return None
        if x+w>size:
            x=0
            y+=row
            row=0
        if y+h>size:
            return None
        loc[i] = (x+border,y+border)
        row=max(row,h)
        x+=w
    return loc,wh-2*border

dims = np.array([i[2] for i in islands])
res = int(size/np.sqrt(np.prod(dims,axis=1).sum()))
while res and pack(res) is None:
    res = int(res*.98)
origins,wh = pack(res)
print('Islands',len(islands), 'texels/m',res,'verts',first_v,'loops',first_l,flush=True)
uvs = np.zeros((first_l,2),dtype='f')
for (ids,st,_),origin,extent in zip(islands,origins,wh):
    uvs[ids] = (origin + st*extent) / size

# Merge once for Cycles. Object coordinates are an explicit attribute so
# elongated wood fibres stay aligned with each piece of furniture.
mesh = bpy.data.meshes.new('Architecture')
mesh.vertices.add(first_v)
mesh.vertices.foreach_set('co',np.concatenate(coords).ravel())
mesh.loops.add(first_l)
mesh.loops.foreach_set('vertex_index',np.concatenate(faces))
polystarts=np.concatenate(starts)
mesh.polygons.add(len(polystarts))
mesh.polygons.foreach_set('loop_start',polystarts)
mesh.polygons.foreach_set('use_smooth',np.concatenate(smooth))
for material in materials:
    copy = material.copy()
    mesh.materials.append(copy)
    tree = copy.node_tree
    for node in list(tree.nodes):
        if node.type=='TEX_COORD' and node.outputs['Object'].is_linked:
            attr = tree.nodes.new('ShaderNodeAttribute')
            attr.attribute_name = 'LocalSpace'
            for edge in list(node.outputs['Object'].links):
                tree.links.new(attr.outputs['Vector'],edge.to_socket)
mesh.polygons.foreach_set('material_index',np.concatenate(slots))
mesh.update()
mesh.attributes.new('LocalSpace','FLOAT_VECTOR','POINT').data.foreach_set('vector',np.concatenate(local).ravel())
mesh.uv_layers.new(name='Radiance').data.foreach_set('uv',uvs.ravel())
mesh.update()
obj = bpy.data.objects.new('Architecture',mesh)
# All three light rigs share the architecture collection.
items[0].users_collection[0].objects.link(obj)
obj.hide_select=False
for o in items:
    o.hide_render=True
    o.hide_set(True)
for coll in scene.collection.children:
    coll.hide_select=False
bpy.ops.object.select_all(action='DESELECT')
bpy.context.view_layer.objects.active=obj
obj.select_set(True)

# Store only positions and UVs. Materials and illumination are already evaluated.
def save_glb():
    import struct
    vi = np.concatenate(faces)
    pos = np.concatenate(coords)[vi][:,[0,2,1]]
    pos[:,2] *= -1
    st = uvs.copy()
    st[:,1] = 1-st[:,1]
    tri = array(mesh.loop_triangles,'loops',3,np.uint32)
    blob = bytearray()
    doc = dict(asset={'version':'2.0'},scene=0,scenes=[dict(nodes=[0])],
               nodes=[dict(name='Architecture',mesh=0)],accessors=[],bufferViews=[],
               meshes=[dict(primitives=[dict(attributes=dict(POSITION=0,TEXCOORD_0=1),indices=2)])])
    for i,a in enumerate([pos,st,tri.ravel()]):
        view=dict(buffer=0,byteLength=a.nbytes,byteOffset=len(blob))
        doc['bufferViews'].append(view)
        acc=dict(bufferView=i,componentType=5125 if i==2 else 5126,count=len(a),type=['VEC3','VEC2','SCALAR'][i])
        if i==0:
            acc.update(min=a.min(axis=0).tolist(),max=a.max(axis=0).tolist())
        doc['accessors'].append(acc)
        blob.extend(a.tobytes())
    doc['buffers']=[dict(byteLength=len(blob))]
    header = json.dumps(doc).encode()
    header += b' '*(-len(header)%4)
    with (out/'architecture.glb').open('wb') as f:
        f.write(struct.pack('<4sIII4s',b'glTF',2,28+len(header)+len(blob),len(header),b'JSON'))
        f.write(header)
        f.write(struct.pack('<I4s',len(blob),b'BIN\0'))
        f.write(blob)
save_glb()

prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type='OPTIX'
devices = prefs.get_devices_for_type('OPTIX')
for dev in devices:
    dev.use=dev.type=='OPTIX'
image = bpy.data.images.new('Radiance',size,size,alpha=False,float_buffer=True)
for m in mesh.materials:
    node = m.node_tree.nodes.new('ShaderNodeTexImage')
    node.image = image
    m.node_tree.nodes.active = node

for tag in (args[2:] or ['day','amber','night']):
    sc = sorted(bpy.data.scenes,key=lambda s:s.name)[dict(day=0,amber=4,night=2)[tag]]
    bpy.context.window.scene = sc
    sc.frame_set(1)
    bpy.context.view_layer.objects.active=obj
    obj.select_set(True)
    sc.cycles.device='GPU' if any(d.use for d in devices) else 'CPU'
    sc.cycles.use_auto_tile=False
    sc.cycles.samples=samples
    sc.cycles.use_denoising=True
    sc.cycles.denoiser='OPENIMAGEDENOISE'
    sc.cycles.max_bounces=5
    sc.cycles.diffuse_bounces=3
    sc.cycles.glossy_bounces=2
    sc.cycles.sample_clamp_indirect=3.
    sc.render.bake.use_clear=True
    sc.render.bake.margin=border
    sc.render.bake.margin_type='EXTEND'
    sc.render.bake.target='IMAGE_TEXTURES'
    print('Begin',tag,time.ctime(),flush=True)
    bpy.ops.object.bake(type='COMBINED', pass_filter={'DIRECT','INDIRECT','DIFFUSE','GLOSSY','EMIT','TRANSMISSION'},
                        use_clear=True, margin=border, margin_type='EXTEND')
    sc.render.image_settings.file_format='JPEG'
    sc.render.image_settings.quality=96
    sc.render.image_settings.color_mode='RGB'
    image.save_render(str(out/(tag+'.jpg')),scene=sc)
    print('Saved',tag,time.ctime(),flush=True)

