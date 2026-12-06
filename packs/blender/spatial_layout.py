"""spatial_layout - Position objects using evaluated world-space bounds.
description: Ground, center on top of an axis-aligned support, or distribute objects in a row with exact bounding-box gaps. Preview or apply.
tags: layout, spatial, alignment, placement, bounds, constraints
"""
import math

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["objects", "action"],
    "properties": {
        "objects": {"type": "array", "items": {"type": "string"}},
        "action": {"type": "string", "enum": ["ground", "on_top", "row"]},
        "support": {"type": "string"},
        "axis": {"type": "string", "enum": ["x", "y"]},
        "gap": {"type": "number", "minimum": 0},
        "ground_z": {"type": "number"},
        "dry_run": {"type": "boolean"},
    },
}


def plan(bounds, action, support=None, axis="x", gap=0.0, ground_z=0.0):
    if not bounds or not math.isfinite(gap) or gap < 0 or not math.isfinite(ground_z):
        raise ValueError("Nonempty bounds, finite ground_z and nonnegative finite gap required")
    if axis not in ("x", "y"):
        raise ValueError("Row axis must be x or y")
    for low, high in list(bounds.values()) + ([support] if support else []):
        if len(low) != 3 or len(high) != 3 or not all(math.isfinite(v) for v in (*low, *high)) or any(a > b for a,b in zip(low,high)):
            raise ValueError("Invalid bounds")
    if action == "ground":
        return {name: (0,0,ground_z+gap-low[2]) for name,(low,high) in bounds.items()}
    if action == "on_top":
        if support is None or len(bounds) != 1:
            raise ValueError("on_top requires one object and one support")
        name,(low,high) = next(iter(bounds.items()))
        slo,shi = support
        if any(high[i]-low[i] > shi[i]-slo[i]+1e-7 for i in (0,1)):
            raise ValueError("Object footprint exceeds support bounds")
        return {name: ((slo[0]+shi[0]-low[0]-high[0])/2,
                       (slo[1]+shi[1]-low[1]-high[1])/2,
                       shi[2]+gap-low[2])}
    if action == "row":
        i = 0 if axis == "x" else 1
        result = {}
        cursor = next(iter(bounds.values()))[0][i]
        for name,(low,high) in bounds.items():
            shift = [0.0,0.0,0.0]
            shift[i] = cursor-low[i]
            result[name] = tuple(shift)
            cursor += high[i]-low[i]+gap
        return result
    raise ValueError("Unknown layout action")


def world_bounds(obj, depsgraph):
    evaluated = obj.evaluated_get(depsgraph)
    if evaluated.type not in {"MESH", "CURVE", "SURFACE", "FONT", "META"}:
        raise ValueError("Unsupported geometry object: " + obj.name)
    from mathutils import Vector
    corners = [evaluated.matrix_world @ Vector(p) for p in evaluated.bound_box]
    return tuple(min(p[i] for p in corners) for i in range(3)), tuple(max(p[i] for p in corners) for i in range(3))


def build(**params):
    import bpy
    import json
    from mathutils import Vector
    names = params["objects"]
    if not names or len(names) > 200 or len(set(names)) != len(names):
        raise ValueError("Supply 1–200 unique object names")
    if bpy.context.mode != "OBJECT":
        raise ValueError("Layout requires Object Mode")
    scene = bpy.context.scene
    objects = [scene.objects.get(name) for name in names]
    if any(obj is None for obj in objects):
        raise ValueError("All objects must exist in the active scene")
    support_name = params.get("support")
    support = scene.objects.get(support_name) if support_name else None
    if support_name and (support is None or support in objects):
        raise ValueError("Support must be a different object in the scene")
    for obj in objects:
        if obj.parent or obj.constraints or obj.animation_data or obj.library or obj.override_library or any(obj.lock_location):
            raise ValueError("Unsupported parented, constrained, animated, linked or locked object: " + obj.name)
        parent = support.parent if support else None
        while parent:
            if parent == obj:
                raise ValueError("Support depends on an object being moved")
            parent = parent.parent
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    bounds = {obj.name: world_bounds(obj, depsgraph) for obj in objects}
    target = world_bounds(support, depsgraph) if support else None
    changes = plan(bounds, params["action"], target, params.get("axis", "x"), params.get("gap", 0.0), params.get("ground_z", 0.0))
    if params.get("dry_run", True):
        return json.dumps({"applied": False, "world_translation": changes})
    original = {obj.name: obj.matrix_world.copy() for obj in objects}
    try:
        for obj in objects:
            matrix = original[obj.name].copy()
            matrix.translation += Vector(changes[obj.name])
            obj.matrix_world = matrix
        bpy.context.view_layer.update()
        for obj in objects:
            actual = world_bounds(obj, bpy.context.evaluated_depsgraph_get())
            expected = tuple(tuple(v+d for v,d in zip(p,changes[obj.name])) for p in bounds[obj.name])
            if any(abs(v-e) > 1e-4 * max(1,abs(e)) for p,q in zip(actual,expected) for v,e in zip(p,q)):
                raise ValueError("Evaluated bounds differ from planned translation: " + obj.name)
        if support and world_bounds(support, bpy.context.evaluated_depsgraph_get()) != target:
            raise ValueError("Support bounds changed during placement")
    except BaseException:
        for obj in objects:
            obj.matrix_world = original[obj.name]
        bpy.context.view_layer.update()
        raise
    return json.dumps({"applied": True, "world_translation": changes})
