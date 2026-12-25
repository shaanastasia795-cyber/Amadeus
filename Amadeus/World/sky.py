"""Render only the V3 sky dome and clouds. Streets and wires stay 3D."""
import math
from pathlib import Path
import bpy
out = Path(__file__).resolve().parent.parent/'web/lab/assets'
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type='OPTIX'
for d in prefs.get_devices_for_type('OPTIX'):
    d.use=d.type=='OPTIX'
for tag,i in [('day',0),('amber',4)]:
    scene=sorted(bpy.data.scenes,key=lambda x:x.name)[i]
    bpy.context.window.scene=scene
    scene.frame_set(1)
    for c in scene.view_layers[0].layer_collection.children:
        if not c.name.startswith(('21 ','33 ','16 ')):
            c.exclude=True
    data=bpy.data.cameras.new('Panorama')
    data.type='PANO'
    data.panorama_type='EQUIRECTANGULAR'
    camera=bpy.data.objects.new('Sky',data)
    scene.collection.objects.link(camera)
    camera.location=(.3,1.46,1.42)
    camera.rotation_euler=(math.pi/2,0,-math.pi/2)
    scene.camera=camera
    scene.cycles.samples=8
    scene.cycles.use_denoising=False
    r=scene.render
    r.use_compositing=False
    r.use_motion_blur=False
    r.resolution_x=4096
    r.resolution_y=2048
    r.resolution_percentage=100
    r.image_settings.file_format='JPEG'
    r.image_settings.quality=94
    r.filepath=str(out/('sky-'+tag+'.jpg'))
    bpy.ops.render.render(write_still=True,scene=scene.name)

