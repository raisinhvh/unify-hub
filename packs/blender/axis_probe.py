"""
axis_probe — learn what each bone's rotation axes do in character space, once per rig, and save the map.

description: For every pose bone of an armature (or the given controls), rotate +/- N degrees about each local axis
  at the rest pose and measure where the limb's far point goes in CHARACTER space (forward, up, character-right).
  Prints a map such as "LeftUpperLeg  +X: -forward  -X: +forward  +Y: twist ...". With save: true the map is written
  next to the .blend as //rigs/<armature>.axismap.json. Pose from the map instead of guessing axes: rig joint frames
  are often rotated (Roblox Motor6D C0 frames, Mixamo, Rigify), so local X is rarely world X.
  Library use: other scripts call load_map(armature) (see below). Pure maths, never changes the scene.
tags: [rig, axes, setup, animation, r6, r15]
params:
  armature: str, armature object name (default: the active object if it is an armature, else the first armature)
  controls: list[str], bone names to probe (default: every pose bone)
  forward: "-Y" | "+Y" | "-X" | "+X", world direction the character faces (default "-Y", Blender front view)
  degrees: float, probe angle (default 30)
  save: bool, write //rigs/<armature>.axismap.json next to the saved .blend (default false)

Map shape (returned by load_map, stored in the JSON file):
  {
    "armature": "R15Rig",
    "forward": "-Y",
    "degrees": 30.0,
    "bones": {
      "LeftUpperLeg": {
        "+X": {"main": "forward", "vector": [-0.97, 0.26, 0.0], "axis": [0.0, 0.0, 1.0]},
        "-X": {...}, "+Y": {...}, "-Y": {...}, "+Z": {...}, "-Z": {...}
      }
    }
  }
  "+X" = a positive rotation about the bone's local X axis, which at rest is the X Euler channel (or a quaternion
  about local X). "vector" = [forward, up, char-right] of the far point's displacement divided by the largest
  displacement possible for that lever, so its length is about 1 for a pure swing and about 0 for a twist; its signs
  say which way the limb goes. "main" = "twist" when that length is under 0.25, else the dominant component name
  ("forward" | "up" | "char-right"), unsigned: read the sign from "vector". "axis" = the rotation axis itself in
  [forward, up, char-right]. Character-right = forward x up (facing -Y with Z up: character-right is world -X).
  The map describes the rest pose; with the bone's other channels near zero it holds for posing as well.

Library functions (stable for other scripts, e.g. pose_tools via load_script("axis_probe")):
  load_map(armature, forward="-Y", refresh=False) -> map dict as above. Reads //rigs/<armature>.axismap.json; probes
    (and saves, when the .blend is saved) if the file is missing, was made for another forward, lacks a current bone
    or refresh is true.
  probe_map(armature, controls=None, forward="-Y", degrees=30) -> map dict, never saved.
  best_axis(axis_map, bone, direction) -> ("+X", score): the local axis whose rotation moves the bone's far point
    most along direction ("forward" | "-forward" | "up" | "-up" | "char-right" | "-char-right").

Headless: blender -b file.blend -P axis_probe.py -- '{"armature": "R15Rig", "save": true}'
"""
import json
import math
import os
import re
import sys

import bpy
from mathutils import Matrix, Vector

SCHEMA = {
    "type": "object",
    "properties": {
        "armature": {"type": "string"},
        "controls": {"type": "array", "items": {"type": "string"}},
        "forward": {"type": "string", "enum": ["-Y", "+Y", "-X", "+X"], "default": "-Y"},
        "degrees": {"type": "number", "minimum": 5, "maximum": 90, "default": 30},
        "save": {"type": "boolean", "default": False},
    },
}

FORWARD_VECTORS = {
    "-Y": Vector((0, -1, 0)),
    "+Y": Vector((0, 1, 0)),
    "-X": Vector((-1, 0, 0)),
    "+X": Vector((1, 0, 0)),
}
COMPONENT_NAMES = ("forward", "up", "char-right")
AXIS_KEYS = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")
LOCAL_AXES = {
    "X": Vector((1, 0, 0)),
    "Y": Vector((0, 1, 0)),
    "Z": Vector((0, 0, 1)),
}
TWIST_LIMIT = 0.25
# A part mesh whose centre sits this close to the joint (relative to its size) has no useful lever along the centre,
# e.g. a torso pivoting at its middle; the point straight above the pivot is used instead.
CENTRED_RATIO = 0.25
MAP_FOLDER = "rigs"


def _find_armature(name):
    if name:
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != "ARMATURE":
            return None
        return obj
    active = bpy.context.view_layer.objects.active
    if active is not None and active.type == "ARMATURE":
        return active
    for obj in bpy.context.scene.objects:
        if obj.type == "ARMATURE":
            return obj
    return None


def _character_basis(forward):
    forward_vector = FORWARD_VECTORS[forward]
    up_vector = Vector((0, 0, 1))
    right_vector = forward_vector.cross(up_vector).normalized()
    return forward_vector, up_vector, right_vector


def _bone_meshes(armature, bone_name):
    return [
        child for child in armature.children
        if child.type == "MESH" and child.parent_type == "BONE" and child.parent_bone == bone_name
    ]


def _rest_points_of_meshes(armature, pose_bone, meshes):
    """Vertices of bone-parented meshes, moved from the current pose back to the rest pose (armature space)."""
    armature_inverse = armature.matrix_world.inverted()
    posed_to_rest = pose_bone.bone.matrix_local @ pose_bone.matrix.inverted()
    points = []
    for mesh_object in meshes:
        to_armature_rest = posed_to_rest @ armature_inverse @ mesh_object.matrix_world
        for vertex in mesh_object.data.vertices:
            points.append(to_armature_rest @ vertex.co)
    return points


def _lever_point(armature, pose_bone, up_in_armature):
    """Rest-pose armature-space point that shows the bone's motion best (its far end)."""
    bone = pose_bone.bone
    head = bone.head_local
    points = _rest_points_of_meshes(armature, pose_bone, _bone_meshes(armature, pose_bone.name))
    if not points:
        return bone.tail_local.copy()
    low = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
    high = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
    centre = (low + high) / 2
    half_size = max((high - low) / 2)
    offset = centre - head
    if offset.length > CENTRED_RATIO * half_size:
        direction = offset.normalized()
    else:
        direction = up_in_armature
    # Average the far face rather than taking one corner, so the lever lies along the limb, not across it.
    projections = [(point - head).dot(direction) for point in points]
    far = max(projections)
    tolerance = 0.02 * max(half_size, 1e-4)
    far_points = [point for point, value in zip(points, projections) if value >= far - tolerance]
    return sum(far_points, Vector()) / len(far_points)


def _components(vector, basis):
    return [round(vector.dot(axis), 3) + 0.0 for axis in basis]


def _probe_bone(armature, pose_bone, basis, degrees):
    world = armature.matrix_world
    up_in_armature = (world.inverted().to_3x3() @ basis[1]).normalized()
    rest = pose_bone.bone.matrix_local
    lever_point = _lever_point(armature, pose_bone, up_in_armature)
    lever_world = world.to_3x3() @ (lever_point - pose_bone.bone.head_local)
    lever_length = max(lever_world.length, 1e-6)
    chord = 2 * math.sin(math.radians(degrees) / 2) * lever_length
    start = world @ lever_point
    entries = {}
    for key in AXIS_KEYS:
        sign = 1 if key[0] == "+" else -1
        axis_name = key[1]
        rotation = Matrix.Rotation(math.radians(degrees) * sign, 4, axis_name)
        moved = world @ rest @ rotation @ rest.inverted() @ lever_point
        vector = _components((moved - start) / chord, basis)
        axis_world = (world.to_3x3() @ rest.to_3x3() @ LOCAL_AXES[axis_name]).normalized() * sign
        magnitude = math.sqrt(sum(value * value for value in vector))
        if magnitude < TWIST_LIMIT:
            main = "twist"
        else:
            dominant = max(range(3), key=lambda index: abs(vector[index]))
            main = COMPONENT_NAMES[dominant]
        entries[key] = {
            "main": main,
            "vector": vector,
            "axis": _components(axis_world, basis),
        }
    return entries


def probe_map(armature, controls=None, forward="-Y", degrees=30):
    """Probe without saving. armature: object or name. Returns the map dict (see module docstring)."""
    armature_object = armature if isinstance(armature, bpy.types.Object) else _find_armature(armature)
    if armature_object is None:
        raise ValueError("No armature named %r" % armature)
    if forward not in FORWARD_VECTORS:
        raise ValueError("forward must be one of %s" % ", ".join(FORWARD_VECTORS))
    bpy.context.view_layer.update()
    basis = _character_basis(forward)
    pose_bones = armature_object.pose.bones
    names = list(controls) if controls else [pose_bone.name for pose_bone in pose_bones]
    bones = {}
    for name in names:
        pose_bone = pose_bones.get(name)
        if pose_bone is None:
            continue
        bones[name] = _probe_bone(armature_object, pose_bone, basis, float(degrees))
    return {
        "armature": armature_object.name,
        "forward": forward,
        "degrees": float(degrees),
        "bones": bones,
    }


def map_path(armature_name):
    """Absolute path of //rigs/<armature>.axismap.json, or None while the .blend is unsaved."""
    if not bpy.data.filepath:
        return None
    safe_name = re.sub(r'[<>:"/\\|?*\s]+', "_", armature_name).strip("_") or "armature"
    folder = os.path.join(os.path.dirname(bpy.data.filepath), MAP_FOLDER)
    return os.path.join(folder, safe_name + ".axismap.json")


def save_map(axis_map):
    """Write the map next to the .blend. Returns the path, or None when the .blend is unsaved."""
    path = map_path(axis_map["armature"])
    if path is None:
        return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(axis_map, handle, indent=1)
    return path


def load_map(armature, forward="-Y", refresh=False):
    """Saved axis map of an armature (object or name); probes and saves it when missing or out of date."""
    armature_object = armature if isinstance(armature, bpy.types.Object) else _find_armature(armature)
    if armature_object is None:
        raise ValueError("No armature named %r" % armature)
    saved = None if refresh else _read_saved(map_path(armature_object.name))
    if saved is not None:
        current_bones = {pose_bone.name for pose_bone in armature_object.pose.bones}
        if saved.get("forward") == forward and current_bones <= set(saved.get("bones", {})):
            return saved
    axis_map = probe_map(armature_object, forward=forward)
    save_map(axis_map)
    return axis_map


def _read_saved(path):
    if path is None or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def best_axis(axis_map, bone, direction):
    """("+X", score) whose rotation moves the bone's far point most along a character direction."""
    negative = direction.startswith("-")
    component = COMPONENT_NAMES.index(direction.lstrip("-+"))
    entries = axis_map["bones"][bone]
    scored = []
    for key in AXIS_KEYS:
        value = entries[key]["vector"][component]
        scored.append((-value if negative else value, key))
    score, key = max(scored)
    return key, score


def _describe(entry):
    if entry["main"] == "twist":
        return "twist"
    component = COMPONENT_NAMES.index(entry["main"])
    sign = "+" if entry["vector"][component] > 0 else "-"
    return sign + entry["main"]


def _format_map(axis_map, armature_object):
    basis = _character_basis(axis_map["forward"])
    right = tuple(int(round(value)) for value in basis[2])
    lines = [
        "Axis map for %s (facing %s, character-right = world %s, probe %g deg at rest):"
        % (axis_map["armature"], axis_map["forward"], right, axis_map["degrees"]),
        "  +A: <dominant direction of the far point> [forward, up, char-right]; -A is the mirror.",
    ]
    width = max((len(name) for name in axis_map["bones"]), default=4)
    for name, entries in axis_map["bones"].items():
        parts = []
        for axis_name in "XYZ":
            entry = entries["+" + axis_name]
            parts.append("+%s %-12s %s" % (axis_name, _describe(entry), _vector_text(entry["vector"])))
        mode = armature_object.pose.bones[name].rotation_mode
        lines.append("  %-*s  %s  (%s)" % (width, name, "  ".join(parts), mode))
    lines.append("Rotation mode per bone matters: keep it, and key only the channels you mean to move.")
    return lines


def _vector_text(vector):
    return "[" + " ".join("%+.2f" % value for value in vector) + "]"


def build(armature=None, controls=None, forward="-Y", degrees=30, save=False):
    armature_object = _find_armature(armature)
    if armature_object is None:
        if armature:
            return "No armature named %r." % armature
        return "No armature in the scene; pass armature=<name>."
    axis_map = probe_map(armature_object, controls=controls, forward=forward, degrees=degrees)
    if controls:
        missing = [name for name in controls if name not in axis_map["bones"]]
    else:
        missing = []
    lines = _format_map(axis_map, armature_object)
    if missing:
        lines.append("Not found: %s" % ", ".join(missing))
    if save:
        # A probe of a few controls adds to the saved map instead of replacing the other bones.
        saved = _read_saved(map_path(armature_object.name))
        if controls and saved and saved.get("forward") == forward:
            merged_bones = dict(saved.get("bones", {}))
            merged_bones.update(axis_map["bones"])
            axis_map = dict(axis_map, bones=merged_bones)
        path = save_map(axis_map)
        if path is None:
            lines.append("Not saved: the .blend is unsaved (the map lives next to it in //%s/)." % MAP_FOLDER)
        else:
            lines.append("Saved: %s" % path)
    return "\n".join(lines)


def _params_from_argv():
    """blender -b file.blend -P axis_probe.py -- '{"save": true}'"""
    if "--" not in sys.argv:
        return {}
    extra = sys.argv[sys.argv.index("--") + 1:]
    if not extra:
        return {}
    return json.loads(" ".join(extra))


if __name__ == "__main__":
    print(build(**_params_from_argv()))
