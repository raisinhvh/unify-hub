"""
spatial_layout — position object hierarchies using evaluated world-space bounds.

description: Drop named objects to ground, center one on an axis-aligned support,
  or distribute them in a row with exact bounding-box gaps. Each named object
  moves with its descendants; geometry in the entire hierarchy contributes to
  its bounds. Preview with dry_run, or apply and verify the resulting placement.
tags: [layout, spatial, alignment, placement, bounds, hierarchy]
params:
  objects:  list[str], names of objects to position (required)
  action:   str, ground, on_top, or row (required)
  support:  str or null, support object name for on_top (default null)
  axis:     str, row axis x or y (default x)
  gap:      float, nonnegative spacing (default 0.0)
  ground_z: float, ground height (default 0.0)
  dry_run:  bool, preview without moving objects (default False)
"""
import math

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["objects", "action"],
    "properties": {
        "objects": {"type": "array", "items": {"type": "string"}},
        "action": {"type": "string", "enum": ["ground", "on_top", "row"]},
        "support": {"type": ["string", "null"], "default": None},
        "axis": {"type": "string", "enum": ["x", "y"], "default": "x"},
        "gap": {"type": "number", "minimum": 0, "default": 0.0},
        "ground_z": {"type": "number", "default": 0.0},
        "dry_run": {"type": "boolean", "default": False},
    },
}


def union_bounds(boxes):
    """Return the axis-aligned union of (low, high) pairs, without Blender."""
    boxes = list(boxes)
    if not boxes:
        raise ValueError("Hierarchy contains no geometry")
    lower = tuple(min(box[0][axis] for box in boxes) for axis in range(3))
    upper = tuple(max(box[1][axis] for box in boxes) for axis in range(3))
    return lower, upper


def plan(bounds, action, support=None, axis="x", gap=0.0, ground_z=0.0):
    if not bounds or not math.isfinite(gap) or gap < 0 or not math.isfinite(ground_z):
        raise ValueError("Nonempty bounds, finite ground_z and nonnegative finite gap required")
    if axis not in ("x", "y"):
        raise ValueError("Row axis must be x or y")
    all_bounds = list(bounds.values())
    if support is not None:
        all_bounds.append(support)
    for lower, upper in all_bounds:
        if len(lower) != 3 or len(upper) != 3:
            raise ValueError("Invalid bounds")
        if not all(math.isfinite(value) for value in (*lower, *upper)):
            raise ValueError("Invalid bounds")
        if any(low > high for low, high in zip(lower, upper)):
            raise ValueError("Invalid bounds")
    if action == "ground":
        return {
            name: (0, 0, ground_z + gap - lower[2])
            for name, (lower, upper) in bounds.items()
        }
    if action == "on_top":
        if support is None or len(bounds) != 1:
            raise ValueError("on_top requires one object and one support")
        name, (lower, upper) = next(iter(bounds.items()))
        support_lower, support_upper = support
        if any(
            upper[axis_index] - lower[axis_index]
            > support_upper[axis_index] - support_lower[axis_index] + 1e-7
            for axis_index in (0, 1)
        ):
            raise ValueError("Object footprint exceeds support bounds")
        translation = (
            (support_lower[0] + support_upper[0] - lower[0] - upper[0]) / 2,
            (support_lower[1] + support_upper[1] - lower[1] - upper[1]) / 2,
            support_upper[2] + gap - lower[2],
        )
        return {name: translation}
    if action == "row":
        axis_index = 0 if axis == "x" else 1
        translations = {}
        cursor = next(iter(bounds.values()))[0][axis_index]
        for name, (lower, upper) in bounds.items():
            translation = [0.0, 0.0, 0.0]
            translation[axis_index] = cursor - lower[axis_index]
            translations[name] = tuple(translation)
            cursor += upper[axis_index] - lower[axis_index] + gap
        return translations
    raise ValueError("Unknown layout action")


def world_bounds(obj, depsgraph):
    from mathutils import Vector

    geometry_types = {"MESH", "CURVE", "SURFACE", "FONT", "META"}
    boxes = []
    for member in (obj, *obj.children_recursive):
        evaluated = member.evaluated_get(depsgraph)
        if evaluated.type not in geometry_types:
            continue
        corners = [evaluated.matrix_world @ Vector(corner) for corner in evaluated.bound_box]
        lower = tuple(min(point[axis] for point in corners) for axis in range(3))
        upper = tuple(max(point[axis] for point in corners) for axis in range(3))
        boxes.append((lower, upper))
    if not boxes:
        raise ValueError("Hierarchy contains no geometry: " + obj.name)
    return union_bounds(boxes)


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
    if support_name and support is None:
        raise ValueError("Support must be an object in the scene")
    for obj in objects:
        if obj.constraints or obj.animation_data or obj.library or obj.override_library or any(obj.lock_location):
            raise ValueError("Unsupported constrained, animated, linked or locked object: " + obj.name)
        for other in objects:
            if other is not obj and obj in other.children_recursive:
                raise ValueError("Named objects must not be descendants of each other")
        if support is not None and (support == obj or support in obj.children_recursive):
            raise ValueError("Support depends on an object being moved")

    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    bounds = {obj.name: world_bounds(obj, depsgraph) for obj in objects}
    target = world_bounds(support, depsgraph) if support else None
    changes = plan(
        bounds,
        params["action"],
        target,
        params.get("axis", "x"),
        params.get("gap", 0.0),
        params.get("ground_z", 0.0),
    )
    if params.get("dry_run", False):
        return json.dumps({
            "applied": False,
            "note": "Preview only - nothing moved. Run again with dry_run false to apply.",
            "world_translation": changes,
        })

    original = {obj.name: obj.matrix_world.copy() for obj in objects}
    try:
        for obj in objects:
            matrix = original[obj.name].copy()
            matrix.translation += Vector(changes[obj.name])
            obj.matrix_world = matrix
        bpy.context.view_layer.update()
        for obj in objects:
            actual = world_bounds(obj, bpy.context.evaluated_depsgraph_get())
            expected = tuple(
                tuple(value + delta for value, delta in zip(point, changes[obj.name]))
                for point in bounds[obj.name]
            )
            for actual_point, expected_point in zip(actual, expected):
                if any(
                    abs(value - expected_value) > 1e-4 * max(1, abs(expected_value))
                    for value, expected_value in zip(actual_point, expected_point)
                ):
                    raise ValueError("Evaluated bounds differ from planned translation: " + obj.name)
        if support and world_bounds(support, bpy.context.evaluated_depsgraph_get()) != target:
            raise ValueError("Support bounds changed during placement")
    except BaseException:
        for obj in objects:
            obj.matrix_world = original[obj.name]
        bpy.context.view_layer.update()
        raise
    return json.dumps({"applied": True, "world_translation": changes})
