"""
surface_probe — batch precise surface queries on evaluated meshes.

description: Raycast world-space origins against a named mesh and return hit
  positions, outward normals, distances and evaluated face indices. Optionally
  return XYZ Euler rotations aligning +Z to each hit normal for slope placement.
  Useful for placement on uneven surfaces without screenshot guessing.
tags: [spatial, raycast, placement, surface, inspection]
params:
  target:       str, mesh object name in the active scene (required)
  origins:      list[list[float]], 1–128 world-space ray origins (required)
  direction:    list[float], world-space ray direction (default [0, 0, -1])
  max_distance: float, maximum world-space ray distance (default 1000)
  align:        bool, include rotation_euler for each hit (default False)
"""
import json
import math

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["target", "origins"],
    "properties": {
        "target": {"type": "string"},
        "origins": {"type": "array"},
        "direction": {"type": "array", "items": {"type": "number"}, "default": [0, 0, -1]},
        "max_distance": {"type": "number", "minimum": 0.000001, "default": 1000},
        "align": {"type": "boolean", "default": False},
    },
}


def vector3(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("Expected three coordinates")
    coordinates = tuple(float(coordinate) for coordinate in value)
    if not all(math.isfinite(coordinate) for coordinate in coordinates):
        raise ValueError("Nonfinite coordinates")
    return coordinates


def normalized(value):
    coordinates = vector3(value)
    length = math.hypot(*coordinates)
    if not math.isfinite(length) or length == 0:
        raise ValueError("Direction must be finite and nonzero")
    return tuple(coordinate / length for coordinate in coordinates)


def world_normal(matrix3x3_inverse_transpose, local_normal):
    """Transform a normal using row-major inverse-transpose rows and normalize it."""
    coordinates = vector3(local_normal)
    transformed = tuple(
        sum(row[column] * coordinates[column] for column in range(3))
        for row in matrix3x3_inverse_transpose
    )
    return normalized(transformed)


def alignment_euler(normal):
    """Return XYZ Euler radians that rotate +Z onto the supplied normal."""
    normal_x, normal_y, normal_z = normalized(normal)
    rotation_x = math.atan2(-normal_y, math.hypot(normal_x, normal_z))
    rotation_y = math.atan2(normal_x, normal_z)
    return (rotation_x, rotation_y, 0.0)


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
    world_origins = [Vector(vector3(origin)) for origin in origins]
    world_direction = Vector(normalized(params.get("direction", (0, 0, -1))))
    max_distance = float(params.get("max_distance", 1000))
    if not math.isfinite(max_distance) or max_distance <= 0:
        raise ValueError("max_distance must be positive and finite")
    align = params.get("align", False)

    bpy.context.view_layer.update()
    dependency_graph = bpy.context.evaluated_depsgraph_get()
    evaluated_target = target.evaluated_get(dependency_graph)
    world_matrix = evaluated_target.matrix_world.copy()
    inverse_matrix = world_matrix.inverted()
    normal_matrix = inverse_matrix.to_3x3().transposed()
    local_direction = inverse_matrix.to_3x3() @ world_direction
    local_direction_length = local_direction.length
    if not math.isfinite(local_direction_length) or local_direction_length <= 0:
        raise ValueError("Invalid evaluated transform")
    tree = BVHTree.FromObject(target, dependency_graph)
    results = []
    for world_origin in world_origins:
        local_origin = inverse_matrix @ world_origin
        local_point, local_normal, face_index, local_distance = tree.ray_cast(
            local_origin,
            local_direction / local_direction_length,
            max_distance * local_direction_length,
        )
        if local_point is None:
            results.append(None)
            continue
        world_point = world_matrix @ local_point
        normal = world_normal(normal_matrix, local_normal)
        hit = {
            "point": list(world_point),
            "normal": list(normal),
            "distance": (world_point - world_origin).length,
            "evaluated_face": face_index,
        }
        if align:
            hit["rotation_euler"] = list(alignment_euler(normal))
        results.append(hit)
    return json.dumps(
        {"target": target.name, "hits": results},
        separators=(",", ":"),
        allow_nan=False,
    )
