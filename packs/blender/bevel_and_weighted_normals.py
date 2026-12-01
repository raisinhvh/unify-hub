"""
bevel_and_weighted_normals — non-destructive bevel + weighted normals setup.

description: Adds (or updates, never duplicates) an angle-limited Bevel
  modifier and, by default, a Weighted Normal modifier to each named mesh, then
  sets smooth shading with a sharp-edge angle so hard edges stay crisp. Works
  with the old auto-smooth property (Blender 4.0 and earlier) and the
  4.1+/5.x model, where auto smooth is a smooth-by-angle/sharp-edge setup.
  Optionally applies the modifiers. Use it to make blocky or boolean-heavy
  models read well before rendering or export.
tags: [modeling, normals, bevel, shading]
params:
  objects:       list[str], mesh object names (names in, names out)
  width:         float, bevel width in object units (default 0.02)
  segments:      int, bevel segments (default 2)
  angle_limit:   float, bevel only on edges sharper than this, degrees (default 30)
  harden_normals: bool, add/update the Weighted Normal modifier (default True).
                 False adds only the Bevel and leaves an existing Weighted
                 Normal modifier alone.
  apply:         bool, apply both modifiers and leave plain mesh data (default False)
"""
SCHEMA = {
    "type": "object",
    "properties": {
        "objects": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        "width": {"type": "number", "minimum": 0, "default": 0.02},
        "segments": {"type": "integer", "minimum": 1, "default": 2},
        "angle_limit": {"type": "number", "minimum": 0, "maximum": 180, "default": 30},
        "harden_normals": {"type": "boolean", "default": True},
        "apply": {"type": "boolean", "default": False},
    },
    "required": ["objects"],
}

import math

import bpy
import bmesh

MOD_BEVEL = "Bevel"
MOD_WEIGHTED = "Weighted Normal"


def _ensure_single_user(obj):
    if obj.data.users > 1:
        obj.data = obj.data.copy()
        return True
    return False


def _set_smooth_shading(mesh, angle_rad):
    """Return a short note describing which auto-smooth mechanism was used."""
    if hasattr(mesh, "use_auto_smooth"):  # Blender <= 4.0
        if hasattr(mesh, "shade_smooth"):
            mesh.shade_smooth()
        else:
            for poly in mesh.polygons:
                poly.use_smooth = True
        mesh.use_auto_smooth = True
        mesh.auto_smooth_angle = angle_rad
        return "legacy auto smooth"

    # Blender 4.1+: smooth faces + sharp edges by angle is the auto-smooth equivalent.
    if hasattr(mesh, "shade_smooth"):
        mesh.shade_smooth()
    else:
        for poly in mesh.polygons:
            poly.use_smooth = True
    if hasattr(mesh, "set_sharp_from_angle"):
        mesh.set_sharp_from_angle(angle=angle_rad)
        return "smooth by angle (sharp edges, 4.1+)"
    # Fallback for builds without set_sharp_from_angle: mark sharp edges directly.
    bm = bmesh.new()
    bm.from_mesh(mesh)
    for edge in bm.edges:
        if len(edge.link_faces) == 2:
            edge.smooth = edge.calc_face_angle(0.0) <= angle_rad
        else:
            edge.smooth = True
    bm.to_mesh(mesh)
    bm.free()
    return "smooth by angle (sharp edges, bmesh fallback)"


def _find_modifier(obj, kind):
    return next((m for m in obj.modifiers if m.type == kind), None)


def _apply_modifier(obj, mod):
    with bpy.context.temp_override(object=obj, active_object=obj,
                                   selected_objects=[obj], selected_editable_objects=[obj]):
        bpy.ops.object.modifier_apply(modifier=mod.name)


def _poly_counts(obj):
    mesh = obj.data
    return len(mesh.vertices), len(mesh.polygons)


def build(objects=None, width=0.02, segments=2, angle_limit=30.0,
          harden_normals=True, apply=False):
    if not objects:
        return "bevel_and_weighted_normals: pass objects=[mesh names]."
    if isinstance(objects, str):
        objects = [objects]
    seen = set()
    objects = [n for n in objects if not (n in seen or seen.add(n))]
    try:
        width = float(width)
        segments = int(segments)
        angle_limit = float(angle_limit)
    except (TypeError, ValueError):
        return "bevel_and_weighted_normals: width, segments and angle_limit must be numbers."
    if width <= 0:
        return "bevel_and_weighted_normals: width must be > 0."
    if segments < 1:
        return "bevel_and_weighted_normals: segments must be >= 1."
    if not 0.0 < angle_limit < 180.0:
        return "bevel_and_weighted_normals: angle_limit must be between 0 and 180 degrees."

    angle_rad = math.radians(angle_limit)
    lines = []
    missing = []
    for name in objects:
        obj = bpy.data.objects.get(name)
        if obj is None:
            missing.append(name)
            continue
        if obj.type != "MESH":
            lines.append("%s: skipped (not a mesh, type %s)" % (name, obj.type))
            continue

        _ensure_single_user(obj)
        if apply and obj.data.shape_keys is not None:
            lines.append("%s: shape keys present, modifiers were NOT applied" % name)
            apply_this = False
        else:
            apply_this = bool(apply)
        before = _poly_counts(obj)

        bevel = _find_modifier(obj, "BEVEL")
        created_bevel = bevel is None
        if created_bevel:
            bevel = obj.modifiers.new(MOD_BEVEL, "BEVEL")
        bevel.name = bevel.name if not created_bevel else MOD_BEVEL
        bevel.width = width
        bevel.segments = segments
        bevel.limit_method = "ANGLE"
        bevel.angle_limit = angle_rad
        bevel.affect = "EDGES"
        bevel.harden_normals = False  # the Weighted Normal modifier does this better
        if hasattr(bevel, "use_clamp_overlap"):
            bevel.use_clamp_overlap = True

        weighted = _find_modifier(obj, "WEIGHTED_NORMAL")
        note = ""
        if harden_normals:
            created_weighted = weighted is None
            if created_weighted:
                weighted = obj.modifiers.new(MOD_WEIGHTED, "WEIGHTED_NORMAL")
            weighted.mode = "FACE_AREA"
            weighted.weight = 50
            weighted.keep_sharp = True
            if hasattr(weighted, "use_face_influence"):
                weighted.use_face_influence = True
            if hasattr(weighted, "thresh"):
                weighted.thresh = 0.0
            # make sure bevel evaluates before the weighted normal
            if weighted.name in obj.modifiers and bevel.name in obj.modifiers:
                bi = obj.modifiers.find(bevel.name)
                wi = obj.modifiers.find(weighted.name)
                if bi > wi:
                    obj.modifiers.move(bi, wi)
        else:
            note = " (existing Weighted Normal left untouched)" if weighted else ""

        shading_note = _set_smooth_shading(obj.data, angle_rad)

        applied = []
        if apply_this:
            wanted = [bevel] + ([weighted] if harden_normals and weighted else [])
            # apply in stack order, then re-find by name because RNA may invalidate
            names = [m.name for m in sorted(wanted, key=lambda m: obj.modifiers.find(m.name))]
            for mod_name in names:
                mod = obj.modifiers.get(mod_name)
                if mod is None:
                    continue
                try:
                    _apply_modifier(obj, mod)
                    applied.append(mod_name)
                except Exception as exc:  # context/shape-key problems
                    note += " (could not apply %s: %s)" % (mod_name, exc)
        after = _poly_counts(obj)

        mods = [m.name for m in obj.modifiers if m.type in {"BEVEL", "WEIGHTED_NORMAL"}]
        lines.append("%s: verts %d -> %d, faces %d -> %d | %s | bevel %.4g/%d seg @ %g deg | keep sharp | %s%s%s" % (
            name, before[0], after[0], before[1], after[1],
            "modifiers: " + (", ".join(mods) if mods else "none"),
            width, segments, angle_limit, shading_note,
            " | applied: " + ", ".join(applied) if applied else "",
            note))

    if missing:
        lines.append("Not found: " + ", ".join(missing))
    if not lines:
        return "bevel_and_weighted_normals: no mesh objects processed."
    return "\n".join(lines)


if __name__ == "__main__":  # blender -b file.blend -P bevel_and_weighted_normals.py -- Cube
    import sys
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    print(build(objects=args or None))
