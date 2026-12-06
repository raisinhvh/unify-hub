"""surface_probe - Batch precise surface queries on evaluated meshes.
description: Raycast world-space points against a named mesh and return hit positions, normals and distances. Useful for placement on uneven surfaces without screenshot guessing.
tags: spatial, raycast, placement, surface, inspection
"""
import math
import json

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["target", "origins"],
    "properties": {
        "target": {"type": "string"},
        "origins": {"type": "array"},
        "direction": {"type": "array", "items": {"type": "number"}},
        "max_distance": {"type": "number", "minimum": 0.000001},
    },
}

def vector3(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("Expected three coordinates")
    v = tuple(float(x) for x in value)
    if not all(math.isfinite(x) for x in v):
        raise ValueError("Nonfinite coordinates")
    return v

def normalized(value):
    v = vector3(value)
    length = math.hypot(*v)
    if not math.isfinite(length) or length == 0:
        raise ValueError("Direction must be finite and nonzero")
    return tuple(x / length for x in v)

def build(**params):
    import bpy
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    if bpy.context.mode != "OBJECT":
        raise ValueError("Surface queries require Object Mode")
    target = bpy.context.scene.objects.get(params["target"])
    if target is None or target.type != "MESH":
        raise ValueError("Target must be a mesh in the active scene")
    origins = params["origins"]
    if not isinstance(origins, list) or not 1 <= len(origins) <= 128:
        raise ValueError("Supply 1–128 ray origins")
    origins = [Vector(vector3(p)) for p in origins]
    direction = Vector(normalized(params.get("direction", (0,0,-1))))
    distance = float(params.get("max_distance", 1000))
    if not math.isfinite(distance) or distance <= 0:
        raise ValueError("max_distance must be positive and finite")
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    ev = target.evaluated_get(graph)
    matrix = ev.matrix_world.copy()
    inverse = matrix.inverted()
    normal_matrix = inverse.to_3x3().transposed()
    local_dir = inverse.to_3x3() @ direction
    factor = local_dir.length
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError("Invalid evaluated transform")
    tree = BVHTree.FromObject(target, graph)
    results = []
    for origin in origins:
        p,n,index,d = tree.ray_cast(inverse @ origin, local_dir / factor, distance * factor)
        if p is None:
            results.append(None)
            continue
        world = matrix @ p
        # For mirrored transforms, correct the oriented polygon normal.
        normal = normal_matrix @ n
        if matrix.to_3x3().determinant() < 0:
            normal.negate()
        normal.normalize()
        results.append({"point": list(world), "normal": list(normal), "distance": (world-origin).length, "evaluated_face": index})
    return json.dumps({"target": target.name, "hits": results}, separators=(",", ":"), allow_nan=False)
