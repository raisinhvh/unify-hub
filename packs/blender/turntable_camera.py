"""
turntable_camera — one labeled contact sheet of a model from every angle.

description: Frames the named objects/collections from evenly spaced angles
  around their combined bounds, renders each angle with Workbench, and
  composites the frames into one PNG contact sheet with angle labels. Use it
  to judge silhouette, proportions and hidden details of a model in a single
  image. Workbench by default (fast and reliable headless); material mode uses
  the viewport material colours. Restores the scene camera, render settings,
  visibility and frame, and deletes the temporary camera afterwards.
tags: [review, turntable, render, preview]
params:
  target:     list[str], object and/or collection names to frame; collections
              include all of their objects
  frames:     int, number of angles, evenly spaced (default 8; angle 0 = front)
  size:       int, pixels per panel (default 512)
  elevation:  float, camera height above the target in degrees (default 20)
  shading:    "solid" | "material" (default "solid")
  projection: "ortho" | "persp" (default "ortho")
  out:        output PNG path (default //exports/turntable_<target>.png next to
              the .blend, or the temp folder when the file is unsaved)

Works in Blender 4.2+ and 5.x, live session or headless. Only bpy and numpy are
used for compositing (no PIL).
"""
SCHEMA = {
    "type": "object",
    "properties": {
        "target": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
            "description": "Object and/or collection names to frame.",
        },
        "frames": {"type": "integer", "minimum": 1, "maximum": 64, "default": 8},
        "size": {"type": "integer", "minimum": 64, "maximum": 2048, "default": 512},
        "elevation": {"type": "number", "minimum": -89, "maximum": 89, "default": 20},
        "shading": {"type": "string", "enum": ["solid", "material"], "default": "solid"},
        "projection": {"type": "string", "enum": ["ortho", "persp"], "default": "ortho"},
        "out": {"type": "string", "description": "Output PNG path."},
    },
    "required": ["target"],
}

import math
import os
import tempfile
import uuid

import bpy
import numpy as np
from mathutils import Vector

# 5x7 bitmap glyphs, so labels work without PIL, fonts or GPU text drawing.
_GLYPHS = {
    "A": "01110/10001/10001/11111/10001/10001/10001",
    "B": "11110/10001/10001/11110/10001/10001/11110",
    "C": "01110/10001/10000/10000/10000/10001/01110",
    "D": "11110/10001/10001/10001/10001/10001/11110",
    "E": "11111/10000/10000/11110/10000/10000/11111",
    "F": "11111/10000/10000/11110/10000/10000/10000",
    "G": "01110/10001/10000/10111/10001/10001/01110",
    "H": "10001/10001/10001/11111/10001/10001/10001",
    "I": "11111/00100/00100/00100/00100/00100/11111",
    "J": "00111/00010/00010/00010/00010/10010/01100",
    "K": "10001/10010/10100/11000/10100/10010/10001",
    "L": "10000/10000/10000/10000/10000/10000/11111",
    "M": "10001/11011/10101/10101/10001/10001/10001",
    "N": "10001/11001/10101/10011/10001/10001/10001",
    "O": "01110/10001/10001/10001/10001/10001/01110",
    "P": "11110/10001/10001/11110/10000/10000/10000",
    "Q": "01110/10001/10001/10001/10101/10010/01101",
    "R": "11110/10001/10001/11110/10100/10010/10001",
    "S": "01111/10000/10000/01110/00001/00001/11110",
    "T": "11111/00100/00100/00100/00100/00100/00100",
    "U": "10001/10001/10001/10001/10001/10001/01110",
    "V": "10001/10001/10001/10001/10001/01010/00100",
    "W": "10001/10001/10001/10101/10101/11011/10001",
    "X": "10001/10001/01010/00100/01010/10001/10001",
    "Y": "10001/10001/01010/00100/00100/00100/00100",
    "Z": "11111/00001/00010/00100/01000/10000/11111",
    "0": "01110/10001/10011/10101/11001/10001/01110",
    "1": "00100/01100/00100/00100/00100/00100/01110",
    "2": "01110/10001/00001/00010/00100/01000/11111",
    "3": "11110/00001/00001/01110/00001/00001/11110",
    "4": "00010/00110/01010/10010/11111/00010/00010",
    "5": "11111/10000/10000/11110/00001/00001/11110",
    "6": "01110/10000/10000/11110/10001/10001/01110",
    "7": "11111/00001/00010/00100/01000/01000/01000",
    "8": "01110/10001/10001/01110/10001/10001/01110",
    "9": "01110/10001/10001/01111/00001/00001/01110",
    " ": "00000/00000/00000/00000/00000/00000/00000",
    ".": "00000/00000/00000/00000/00000/00110/00110",
    "-": "00000/00000/00000/11111/00000/00000/00000",
    "_": "00000/00000/00000/00000/00000/00000/11111",
    ":": "00000/00110/00110/00000/00110/00110/00000",
    "/": "00001/00010/00010/00100/01000/01000/10000",
    "(": "00010/00100/01000/01000/01000/00100/00010",
    ")": "01000/00100/00010/00010/00010/00100/01000",
    "+": "00000/00100/00100/11111/00100/00100/00000",
    "?": "01110/10001/00001/00010/00100/00000/00100",
    "|": "00100/00100/00100/00100/00100/00100/00100",
}


def _glyph(ch):
    rows = _GLYPHS.get(ch.upper(), _GLYPHS["?"])
    return rows.split("/")


def _text(canvas, x, y, text, scale, color):
    """Draw uppercase 5x7 text with its top-left at (x, y)."""
    for i, ch in enumerate(text):
        gx = x + i * 6 * scale
        if gx >= canvas.shape[1]:
            break
        for r, row in enumerate(_glyph(ch)):
            for c, bit in enumerate(row):
                if bit != "1":
                    continue
                x0 = gx + c * scale
                y0 = y + r * scale
                canvas[y0:y0 + scale, x0:x0 + scale] = color


def _text_width(text, scale):
    return max(0, len(text) * 6 * scale - scale)


def _resolve_targets(names):
    """Object names (with their children) and collection names (recursive)."""
    objs, unknown = [], []
    for name in names or []:
        found = False
        obj = bpy.data.objects.get(name)
        if obj is not None:
            found = True
            for o in [obj] + list(obj.children_recursive):
                if o not in objs:
                    objs.append(o)
        col = bpy.data.collections.get(name)
        if col is not None:
            found = True
            for o in col.all_objects:
                if o not in objs:
                    objs.append(o)
        if not found:
            unknown.append(name)
    return objs, unknown


def _bounds(objs, depsgraph):
    lo = Vector((1e18, 1e18, 1e18))
    hi = Vector((-1e18, -1e18, -1e18))
    for obj in objs:
        ev = obj.evaluated_get(depsgraph)
        for corner in ev.bound_box:
            p = ev.matrix_world @ Vector(corner)
            lo = Vector((min(lo.x, p.x), min(lo.y, p.y), min(lo.z, p.z)))
            hi = Vector((max(hi.x, p.x), max(hi.y, p.y), max(hi.z, p.z)))
    if (hi - lo).length < 1e-6:
        return lo, lo + Vector((1, 1, 1))
    return lo, hi


def build(target=None, frames=8, size=512, elevation=20.0, shading="solid",
          projection="ortho", out=None):
    scene = bpy.context.scene
    if not target:
        return "turntable_camera: pass target=[object or collection names]."
    if isinstance(target, str):
        target = [target]
    if shading not in {"solid", "material"}:
        return "turntable_camera: shading must be 'solid' or 'material'."
    if projection not in {"ortho", "persp"}:
        return "turntable_camera: projection must be 'ortho' or 'persp'."
    count = max(1, min(int(frames), 64))
    size = max(64, min(int(size), 2048))
    elevation = max(-89.0, min(89.0, float(elevation)))

    objs, unknown = _resolve_targets(target)
    drawable = [o for o in objs if o.type not in {"CAMERA", "LIGHT", "SPEAKER"}]
    if not drawable:
        return "turntable_camera: no drawable objects found for %s." % ", ".join(target)

    # --- remember everything we touch
    old = {
        "frame": scene.frame_current,
        "camera": scene.camera,
        "engine": scene.render.engine,
        "rx": scene.render.resolution_x,
        "ry": scene.render.resolution_y,
        "pct": scene.render.resolution_percentage,
        "transparent": scene.render.film_transparent,
        "path": scene.render.filepath,
        "fmt": scene.render.image_settings.file_format,
        "mode": scene.render.image_settings.color_mode,
    }
    shading_state = scene.display.shading
    shade_keys = ("light", "studio_light", "color_type", "single_color", "show_object_outline",
                  "show_shadows", "show_cavity", "cavity_type", "background_type", "background_color")
    old_shading = {k: getattr(shading_state, k) for k in shade_keys if hasattr(shading_state, k)}
    hidden = [(o, o.hide_render) for o in scene.objects if o not in objs and not o.hide_render]
    forced_visible = [(o, o.hide_render) for o in objs if o.hide_render]

    cam_data = bpy.data.cameras.new("_turntable_cam")
    cam = bpy.data.objects.new("_turntable_cam", cam_data)
    scene.collection.objects.link(cam)
    # Write frames straight into the (existing) temp folder: some sandboxed
    # sessions deny creating and then writing inside a brand-new subdirectory.
    tmpdir = tempfile.gettempdir()
    token = "_unify_turntable_%s" % uuid.uuid4().hex[:10]
    frame_files = []
    panels = []
    try:
        for obj, _ in hidden:
            obj.hide_render = True
        for obj, _ in forced_visible:
            obj.hide_render = False

        scene.render.engine = "BLENDER_WORKBENCH"
        scene.display.shading.light = "STUDIO"
        scene.display.shading.color_type = "SINGLE" if shading == "solid" else "MATERIAL"
        if shading == "solid":
            scene.display.shading.single_color = (0.58, 0.62, 0.68)
        scene.display.shading.show_object_outline = True
        if hasattr(scene.display.shading, "show_shadows"):
            scene.display.shading.show_shadows = True
        scene.render.film_transparent = True
        scene.render.resolution_x = scene.render.resolution_y = size
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"
        scene.camera = cam

        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        lo, hi = _bounds(drawable, depsgraph)
        center = (lo + hi) / 2
        radius = max(((hi - lo) / 2).length, 0.01)

        cam_data.type = "ORTHO" if projection == "ortho" else "PERSP"
        cam_data.lens = 50.0
        cam_data.sensor_width = 36.0
        half_fov = math.atan((cam_data.sensor_width / 2) / cam_data.lens)
        distance = radius * 2.15 if projection == "ortho" else radius / math.sin(half_fov) * 1.06

        elev = math.radians(elevation)
        angles = [360.0 * i / count for i in range(count)]
        directions = [Vector((math.sin(math.radians(a)) * math.cos(elev),
                              -math.cos(math.radians(a)) * math.cos(elev),
                              math.sin(elev))) for a in angles]

        if projection == "ortho":
            # Fit the projected bounding box, not the bounding sphere: wide flat
            # models would otherwise sit small in a mostly empty panel.
            corners = [Vector((x, y, z)) for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)]
            need = 0.0
            for direction in directions:
                forward = -direction
                right = forward.cross(Vector((0, 0, 1)))
                if right.length < 1e-6:
                    right = Vector((1, 0, 0))
                right.normalize()
                up = right.cross(forward).normalized()
                for corner in corners:
                    rel = corner - center
                    need = max(need, abs(rel.dot(right)), abs(rel.dot(up)))
            cam_data.ortho_scale = max(need * 2.2, 0.02)
        cam_data.clip_start = max(0.001, distance - radius * 4)
        cam_data.clip_end = distance + radius * 6

        for angle, direction in zip(angles, directions):
            cam.location = center + direction * distance
            cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
            bpy.context.view_layer.update()
            path = os.path.join(tmpdir, "%s_%05.1f.png" % (token, angle))
            frame_files.append(path)
            scene.render.filepath = path
            bpy.ops.render.render(write_still=True)
            img = bpy.data.images.load(path, check_existing=False)
            buf = np.empty(size * size * 4, dtype=np.float32)
            img.pixels.foreach_get(buf)
            panels.append((angle, buf.reshape(size, size, 4)[::-1]))
            bpy.data.images.remove(img)

        # --- contact sheet layout
        cols = count if count <= 4 else 4
        rows = (count + cols - 1) // cols
        text_scale = max(1, size // 170)
        label_h = 7 * text_scale + 14
        title_h = 7 * text_scale + 18
        sheet_w = cols * size
        sheet_h = title_h + rows * (size + label_h)
        sheet = np.empty((sheet_h, sheet_w, 3), dtype=np.float32)
        # paper background with a light vertical gradient
        grad = np.linspace(0.94, 0.86, sheet_h, dtype=np.float32)[:, None, None]
        sheet[:] = np.broadcast_to(grad, sheet.shape)
        title_color = np.array((0.12, 0.13, 0.15), dtype=np.float32)
        label_color = np.array((0.16, 0.17, 0.19), dtype=np.float32)
        border = np.array((0.42, 0.44, 0.47), dtype=np.float32)

        first = bpy.path.clean_name(drawable[0].name) or "model"
        title = "TURNTABLE  %s%s  |  %d ANGLES  |  EL %g  |  %s %s" % (
            drawable[0].name.upper(),
            "" if len(drawable) == 1 else " + %d" % (len(drawable) - 1),
            count, elevation, shading.upper(), projection.upper())
        if _text_width(title, text_scale) > sheet_w - 16:
            title = title[:max(4, (sheet_w - 16) // (6 * text_scale))]
        _text(sheet, 10, 9, title, text_scale, title_color)

        for i, (angle, px) in enumerate(panels):
            col, row = i % cols, i // cols
            x0 = col * size
            y0 = title_h + row * (size + label_h)
            alpha = px[..., 3:4]
            rgb = px[..., :3]
            # soft vertical studio backdrop per panel, then the render over it
            pgrad = np.linspace(0.93, 0.78, size, dtype=np.float32)[:, None, None]
            bg = np.broadcast_to(pgrad, (size, size, 3))
            panel = rgb * alpha + bg * (1.0 - alpha)
            sheet[y0:y0 + size, x0:x0 + size] = panel
            # border + label
            sheet[y0:y0 + 2, x0:x0 + size] = border
            sheet[y0 + size - 2:y0 + size, x0:x0 + size] = border
            sheet[y0:y0 + size, x0:x0 + 2] = border
            sheet[y0:y0 + size, x0 + size - 2:x0 + size] = border
            label = "%d DEG" % round(angle)
            if count > 1 and abs(angle) < 1e-6:
                label += "  FRONT"
            elif count % 2 == 0 and abs(angle - 180.0) < 1e-6:
                label += "  BACK"
            _text(sheet, x0 + (size - _text_width(label, text_scale)) // 2,
                  y0 + size + 5, label, text_scale, label_color)

        if out is None:
            base = bpy.path.abspath("//exports") if bpy.data.filepath else tempfile.gettempdir()
            os.makedirs(base, exist_ok=True)
            out = os.path.join(base, "turntable_%s.png" % first)
        out = os.path.abspath(bpy.path.abspath(out))
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        img = bpy.data.images.new("_turntable_sheet", sheet_w, sheet_h, alpha=False)
        rgba = np.concatenate([sheet, np.ones((sheet_h, sheet_w, 1), np.float32)], axis=2)
        img.pixels.foreach_set(rgba[::-1].ravel())
        img.filepath_raw = out
        img.file_format = "PNG"
        img.save()
        bpy.data.images.remove(img)
    finally:
        for obj, visible in hidden:
            obj.hide_render = visible
        for obj, visible in forced_visible:
            obj.hide_render = visible
        scene.camera = old["camera"]
        bpy.data.objects.remove(cam, do_unlink=True)
        bpy.data.cameras.remove(cam_data)
        scene.render.engine = old["engine"]
        scene.render.resolution_x, scene.render.resolution_y = old["rx"], old["ry"]
        scene.render.resolution_percentage = old["pct"]
        scene.render.film_transparent = old["transparent"]
        scene.render.filepath = old["path"]
        scene.render.image_settings.file_format = old["fmt"]
        scene.render.image_settings.color_mode = old["mode"]
        for key, value in old_shading.items():
            try:
                setattr(shading_state, key, value)
            except (AttributeError, TypeError):
                pass
        scene.frame_set(old["frame"])
        for path in frame_files:
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass

    lines = [
        "Turntable: %d angles, %s, %s shading, elevation %g deg, %d px panels." % (
            count, projection, shading, elevation, size),
        "Target: %s (%d objects)%s" % (
            ", ".join(o.name for o in drawable[:6]) + (" ..." if len(drawable) > 6 else ""),
            len(drawable), "" if not unknown else "; not found: " + ", ".join(unknown)),
        "Layout: left to right, top to bottom. 0 deg = front (-Y); angle grows counter-clockwise from above.",
        "IMAGE: %s" % out,
    ]
    return "\n".join(lines)


if __name__ == "__main__":  # blender -b file.blend -P turntable_camera.py -- Cube
    import sys
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    print(build(target=args or None))
