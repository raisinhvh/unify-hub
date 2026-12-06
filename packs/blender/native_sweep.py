"""native_sweep - Create editable swept curves with automatic radial resolution.
description: Build tubes, cables, rails and pipes from a polyline using Blender's native curve bevel. Specify a radius and quality level rather than individual vertices.
tags: modeling, curve, sweep, pipe, cable, procedural
"""
import math

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["name", "points", "radius"],
    "properties": {
        "name": {"type": "string"},
        "points": {"type": "array"},
        "radius": {"type": "number", "minimum": 0.000001},
        "bevel_resolution": {"type": "integer", "minimum": 0, "maximum": 8},
        "closed": {"type": "boolean"},
        "caps": {"type": "boolean"},
    },
}

def validate_path(points, radius, resolution, closed):
    if not isinstance(points, (list,tuple)) or not 2 <= len(points) <= 2048:
        raise ValueError("Supply 2–2048 path points")
    if not math.isfinite(radius) or radius <= 0:
        raise ValueError("Radius must be positive and finite")
    if type(resolution) is not int or not 0 <= resolution <= 8:
        raise ValueError("Bevel resolution must be 0–8")
    path = []
    for p in points:
        if not isinstance(p,(list,tuple)) or len(p) != 3:
            raise ValueError("Each point needs three coordinates")
        p = tuple(float(x) for x in p)
        if not all(math.isfinite(x) for x in p):
            raise ValueError("Nonfinite path coordinate")
        if path and math.dist(p,path[-1]) <= 1e-9:
            raise ValueError("Consecutive path points must be distinct")
        path.append(p)
    if closed and (len(path) < 3 or math.dist(path[0],path[-1]) <= 1e-9):
        raise ValueError("Closed path needs at least three points; do not repeat the first point")
    return path

def build(**params):
    import bpy
    name = params["name"]
    if not isinstance(name,str) or not name.strip() or bpy.data.objects.get(name):
        raise ValueError("Supply a unique nonempty object name")
    radius = float(params["radius"])
    resolution = params.get("bevel_resolution",2)
    closed = params.get("closed",False)
    path = validate_path(params["points"],radius,resolution,closed)
    curve = bpy.data.curves.new(name, type="CURVE")
    obj = None
    try:
        curve.dimensions = "3D"
        curve.bevel_depth = radius
        curve.bevel_resolution = resolution
        curve.use_fill_caps = bool(params.get("caps",True)) and not closed
        spline = curve.splines.new("POLY")
        spline.points.add(len(path)-1)
        for point,co in zip(spline.points,path):
            point.co = (*co,1)
        spline.use_cyclic_u = closed
        obj = bpy.data.objects.new(name,curve)
        bpy.context.scene.collection.objects.link(obj)
    except BaseException:
        if obj is not None:
            bpy.data.objects.remove(obj,do_unlink=True)
        if curve.users == 0:
            bpy.data.curves.remove(curve)
        raise
    return "Created editable curve %s with %d path points and radius %g; bevel resolution %d. Check tight bends for self-intersections." % (obj.name,len(path),radius,resolution)
