"""
pose_tools — character-relative posing, pose library load/save, and L/R mirroring on any armature.

description: One call poses and keys many bones over many frames without axis
  guessing, and moves poses between Blender and the shared animation library.
  action "key": keys [{frame, pose: {bone: {swing, spread, twist, offset}}, easing}].
    swing  = degrees, limb tip moves forward (+) / back (-)
    spread = degrees, limb tip moves character-outward (+) for left/right limbs,
             toward character-right for centre bones (head, torso)
    twist  = degrees about the limb, + turns its front outward (centre bones: to
             character-right)
    offset = [forward, up, right] translation at the joint in scene units (the
             detached-limb trick); values are absolute from the rest pose, and
             components you leave out keep their current value.
    Axes come from the axis_probe map (load_map) plus the rig's rest geometry;
    each bone keeps its rotation mode, and only channels that change (or are
    already animated, so the key holds) get keys; a requested value that equals
    the current one (swing 0 at rest on the first key) is still keyed when the
    same call animates that channel at another frame.
  action "load": apply a library pose (Joints = Motor6D.Transform CFrames, studs)
    to bones with the same Roblox part names (or a rename map), using the
    exporter's math in reverse, and key it.
  action "save": write the pose at a frame to the library as Joints (refuses to
    overwrite without overwrite=true).
  action "mirror": mirror a frame's pose, or a named library pose, left <-> right
    (or copy one side onto the other) through the bones' rest frames and names.
  action "list": library poses filtered by query, tag, rig or category.
  Library: global ${UNIFY_HOME or ~/.unify}/memory/tools/animation-library/poses.json,
  project <P>/.unify/animation-tools/library/poses.json (<P> = `project` param or
  the nearest ancestor of the .blend folder holding .unify); project wins on a
  name clash. Restores the current frame.
tags: [animation, pose, library, mirror, roblox, r6, r15]
params:
  action:   "key" | "load" | "save" | "mirror" | "list"
  armature: armature object name (default: the only armature in the scene)
  keys:     key only: list of {frame, pose: {bone: {swing, spread, twist, offset}}, easing}
  easing:   default easing per key: "Constant" | "Linear" | "Bezier" | Blender style
            ("CUBIC", "SINE/EASE_OUT", "ELASTIC:EASE_IN", ...) | Roblox style
            ("CubicV2/InOut", "Bounce/Out", ...). Omitted = Blender's default (Bezier).
  forward:  "-Y" | "+Y" | "-X" | "+X" character facing in world; overrides the map
            and the armature's "unify_forward" property
  name:     load/save/mirror: library pose name
  frame:    load/save/mirror: frame to key or read (default current frame)
  source_frame: mirror: frame to read the pose from (default `frame`)
  side:     mirror: null = flip whole pose, "left_to_right" / "right_to_left" = copy one side
  bones:    optional list of bone names to limit load/save/mirror to
  rename:   load/save: {library joint name: bone name} for rigs with other bone names
  weight:   load: 0..1 blend from the current pose toward the library pose (default 1)
  key:      load/mirror: insert keyframes (default true); false only sets the pose
  description, tags, category, rig, scope ("global" | "project"), overwrite: save fields
  query, tag, rig, category, limit: list filters
  project:  absolute project folder (default: found from the .blend path)
"""
import importlib.util
import json
import math
import os
import re
import tempfile

import bpy
from mathutils import Euler, Matrix, Vector

SCHEMA = {
    "type": "object",
    "required": ["action"],
    "properties": {
        "action": {"type": "string", "enum": ["key", "load", "save", "mirror", "list"]},
        "armature": {"type": "string"},
        "keys": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["frame", "pose"],
                "properties": {
                    "frame": {"type": "number"},
                    "easing": {"type": "string"},
                    "pose": {
                        "type": "object",
                        "additionalProperties": {
                            "type": "object",
                            "properties": {
                                "swing": {"type": "number"},
                                "spread": {"type": "number"},
                                "twist": {"type": "number"},
                                "offset": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                            },
                        },
                    },
                },
            },
        },
        "easing": {"type": "string"},
        "forward": {"type": "string", "enum": ["-Y", "+Y", "-X", "+X"]},
        "name": {"type": "string"},
        "frame": {"type": "number"},
        "source_frame": {"type": "number"},
        "side": {"type": ["string", "null"], "enum": ["left_to_right", "right_to_left", None]},
        "bones": {"type": "array", "items": {"type": "string"}},
        "rename": {"type": "object", "additionalProperties": {"type": "string"}},
        "weight": {"type": "number", "minimum": 0, "maximum": 1, "default": 1},
        "key": {"type": "boolean", "default": True},
        "description": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "category": {"type": "string", "enum": ["combat", "locomotion", "idle", "emote", "interaction", "hold", "sit", "misc"]},
        "rig": {"type": "string"},
        "scope": {"type": "string", "enum": ["global", "project"], "default": "global"},
        "overwrite": {"type": "boolean", "default": False},
        "query": {"type": "string"},
        "tag": {"type": "string"},
        "limit": {"type": "integer", "default": 50},
        "project": {"type": "string"},
    },
}

CATEGORIES = ("combat", "locomotion", "idle", "emote", "interaction", "hold", "sit", "misc")
FORWARD_VECTORS = {
    "-Y": Vector((0, -1, 0)),
    "+Y": Vector((0, 1, 0)),
    "-X": Vector((-1, 0, 0)),
    "+X": Vector((1, 0, 0)),
}
WORLD_UP = Vector((0, 0, 1))
# Below this many scene units a direction is treated as "no direction".
_TINY = 0.05
# Snap a limb direction to the nearest character axis when within this angle.
_SNAP_COSINE = math.cos(math.radians(40))
_VALUE_EPSILON = 1e-6


# ---------------------------------------------------------------- small helpers

def _find_armature(name):
    if name:
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != "ARMATURE":
            raise ValueError("No armature object named %r." % name)
        return obj
    armatures = [obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE"]
    if len(armatures) != 1:
        raise ValueError("Found %d armatures (%s); pass armature." % (len(armatures), ", ".join(obj.name for obj in armatures) or "none"))
    return armatures[0]


def _load_sibling(name):
    """Another library script: load_script inside a library run, else the file next to this one."""
    loader = globals().get("load_script")
    if loader is not None:
        return loader(name)
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def armature_meters(armature_object):
    """Studs per armature data unit, exactly as blender_export_animation computes it."""
    scale = armature_object.matrix_world.to_scale()
    return (abs(scale.x) + abs(scale.y) + abs(scale.z)) / 3.0 * bpy.context.scene.unit_settings.scale_length


def cframe_to_matrix(components):
    """12 CFrame components (x, y, z, R00..R22) -> 4x4 Matrix."""
    rotation = components[3:12]
    return Matrix((
        (rotation[0], rotation[1], rotation[2], components[0]),
        (rotation[3], rotation[4], rotation[5], components[1]),
        (rotation[6], rotation[7], rotation[8], components[2]),
        (0, 0, 0, 1),
    ))


def matrix_to_cframe(location, rotation):
    """Translation (studs) + 3x3 rotation -> 12 CFrame components, rounded."""
    components = [location.x, location.y, location.z]
    for row in range(3):
        for column in range(3):
            components.append(rotation[row][column])
    return [round(value, 6) + 0.0 for value in components]


def side_of(name):
    """'left', 'right' or None from a bone name (Left Arm, LeftHand, arm.L, hand_r, L_foot...)."""
    lowered = name.lower()
    if "left" in lowered:
        return "left"
    if "right" in lowered:
        return "right"
    if re.search(r"[._\- ]l$", lowered) or re.match(r"^l[._\- ]", lowered):
        return "left"
    if re.search(r"[._\- ]r$", lowered) or re.match(r"^r[._\- ]", lowered):
        return "right"
    return None


def partner_name(name, names):
    """The mirror partner of a bone name among `names`, or None."""
    candidates = []
    for left, right in (("Left", "Right"), ("left", "right"), ("LEFT", "RIGHT")):
        if left in name:
            candidates.append(name.replace(left, right))
        if right in name:
            candidates.append(name.replace(right, left))
    swap = {"L": "R", "R": "L", "l": "r", "r": "l"}
    suffix = re.match(r"^(.*[._\- ])([LRlr])$", name)
    if suffix:
        candidates.append(suffix.group(1) + swap[suffix.group(2)])
    prefix = re.match(r"^([LRlr])([._\- ].*)$", name)
    if prefix:
        candidates.append(swap[prefix.group(1)] + prefix.group(2))
    for candidate in candidates:
        if candidate in names and candidate != name:
            return candidate
    return None


def _rest_rotation(bone):
    return bone.matrix_local.to_3x3().normalized()


# ---------------------------------------------------------------- F-curves and keying

def _action_fcurves(armature_object):
    animation = armature_object.animation_data
    if animation is None or animation.action is None:
        return []
    action = animation.action
    legacy = getattr(action, "fcurves", None)
    if legacy is not None:
        return list(legacy)
    try:
        from bpy_extras import anim_utils
        channelbag = anim_utils.action_get_channelbag_for_slot(action, animation.action_slot)
    except Exception:
        channelbag = None
    return list(channelbag.fcurves) if channelbag is not None else []


def _fcurve(armature_object, data_path, index):
    for curve in _action_fcurves(armature_object):
        if curve.data_path == data_path and curve.array_index == index:
            return curve
    return None


_STYLE_NAMES = {
    "CONSTANT": "CONSTANT",
    "LINEAR": "LINEAR",
    "BEZIER": "BEZIER",
    "CUBICV2": "CUBIC",
    "CUBIC": "CUBIC",
    "SINE": "SINE",
    "QUAD": "QUAD",
    "QUART": "QUART",
    "QUINT": "QUINT",
    "EXPO": "EXPO",
    "CIRC": "CIRC",
    "BACK": "BACK",
    "BOUNCE": "BOUNCE",
    "ELASTIC": "ELASTIC",
}
_DIRECTION_NAMES = {
    "": None,
    "AUTO": "AUTO",
    "IN": "EASE_IN",
    "EASEIN": "EASE_IN",
    "EASE_IN": "EASE_IN",
    "OUT": "EASE_OUT",
    "EASEOUT": "EASE_OUT",
    "EASE_OUT": "EASE_OUT",
    "INOUT": "EASE_IN_OUT",
    "EASEINOUT": "EASE_IN_OUT",
    "EASE_IN_OUT": "EASE_IN_OUT",
}


def parse_easing(text):
    """Easing text -> (interpolation, easing) for Blender keyframes, or None to keep Blender's default.

    Accepts "Constant", "Linear", "Bezier", Blender names ("CUBIC", "SINE/EASE_OUT",
    "ELASTIC:EASE_IN") and Roblox names ("CubicV2/InOut", "Bounce/Out").
    """
    if text is None or str(text).strip() == "":
        return None
    raw = str(text).strip().upper().replace(" ", "")
    style, direction = raw, ""
    for separator in ("/", ":", "."):
        if separator in raw:
            style, direction = raw.split(separator, 1)
            break
    if style not in _STYLE_NAMES:
        raise ValueError("Unknown easing %r. Use Constant, Linear, Bezier, a Blender easing (CUBIC/EASE_OUT) or a Roblox one (CubicV2/InOut)." % text)
    if direction not in _DIRECTION_NAMES:
        raise ValueError("Unknown easing direction in %r: use In, Out, InOut (or EASE_IN, EASE_OUT, EASE_IN_OUT)." % text)
    interpolation = _STYLE_NAMES[style]
    easing = _DIRECTION_NAMES[direction]
    if interpolation in ("CONSTANT", "LINEAR", "BEZIER"):
        return interpolation, "AUTO"
    # Blender's AUTO easing is "in" for most curves, but the exporter writes AUTO as InOut:
    # make it explicit so Blender's preview and Roblox agree.
    return interpolation, easing or "EASE_IN_OUT"


def _set_easing(armature_object, keyed_paths, frame, easing):
    if easing is None:
        return
    interpolation, ease = easing
    for data_path, index in keyed_paths:
        curve = _fcurve(armature_object, data_path, index)
        if curve is None:
            continue
        for point in curve.keyframe_points:
            if abs(point.co.x - frame) < 0.01:
                point.interpolation = interpolation
                point.easing = ease


def apply_channels(armature_object, pose_bone, frame, location=None, rotation=None, key=True, easing=None, unchanged=None):
    """Set a pose bone's location (bone-local) and/or rotation (3x3, bone-local) in its own rotation mode.

    Keys a channel when its value changes, or when it is already animated (so the key holds
    the value at this frame). Quaternion and axis-angle channels are keyed as a group.
    Channels left unkeyed because they already hold the value are appended to `unchanged`
    as (data_path, index, value) when a list is passed.
    Returns the list of keyed (data_path, index).
    """
    to_key = []

    def skip(data_path, index, value):
        if unchanged is not None:
            unchanged.append((data_path, index, value))

    if location is not None:
        data_path = pose_bone.path_from_id("location")
        for index in range(3):
            changed = abs(pose_bone.location[index] - location[index]) > _VALUE_EPSILON
            if changed or _fcurve(armature_object, data_path, index) is not None:
                pose_bone.location[index] = location[index]
                to_key.append((data_path, index))
            else:
                skip(data_path, index, pose_bone.location[index])
    if rotation is not None:
        mode = pose_bone.rotation_mode
        if mode == "QUATERNION":
            quaternion = rotation.to_quaternion()
            current = pose_bone.rotation_quaternion
            if quaternion.dot(current) < 0:
                quaternion.negate()
            data_path = pose_bone.path_from_id("rotation_quaternion")
            changed = any(abs(quaternion[index] - current[index]) > _VALUE_EPSILON for index in range(4))
            animated = any(_fcurve(armature_object, data_path, index) is not None for index in range(4))
            if changed or animated:
                pose_bone.rotation_quaternion = quaternion
                to_key.extend((data_path, index) for index in range(4))
            else:
                for index in range(4):
                    skip(data_path, index, current[index])
        elif mode == "AXIS_ANGLE":
            axis, angle = rotation.to_quaternion().to_axis_angle()
            values = (angle, axis.x, axis.y, axis.z)
            current = pose_bone.rotation_axis_angle
            data_path = pose_bone.path_from_id("rotation_axis_angle")
            changed = any(abs(values[index] - current[index]) > _VALUE_EPSILON for index in range(4))
            animated = any(_fcurve(armature_object, data_path, index) is not None for index in range(4))
            if changed or animated:
                pose_bone.rotation_axis_angle = values
                to_key.extend((data_path, index) for index in range(4))
            else:
                for index in range(4):
                    skip(data_path, index, current[index])
        else:
            euler = rotation.to_euler(mode, pose_bone.rotation_euler)
            data_path = pose_bone.path_from_id("rotation_euler")
            for index in range(3):
                changed = abs(pose_bone.rotation_euler[index] - euler[index]) > _VALUE_EPSILON
                if changed or _fcurve(armature_object, data_path, index) is not None:
                    pose_bone.rotation_euler[index] = euler[index]
                    to_key.append((data_path, index))
                else:
                    skip(data_path, index, pose_bone.rotation_euler[index])
    if key:
        for data_path, index in to_key:
            prop = data_path.rsplit(".", 1)[-1]
            pose_bone.keyframe_insert(data_path=prop, index=index, frame=frame, group=pose_bone.name)
        _set_easing(armature_object, to_key, frame, easing)
    return to_key


def _key_pending_holds(armature_object, pending_holds):
    """Key held channels whose F-curve now exists (animated elsewhere in the call). Returns the count."""
    count = 0
    for frame, data_path, index, value, easing, bone_name in pending_holds:
        curve = _fcurve(armature_object, data_path, index)
        if curve is None:
            continue
        if any(abs(point.co.x - frame) < 0.01 for point in curve.keyframe_points):
            continue
        point = curve.keyframe_points.insert(frame, value)
        if easing is not None:
            point.interpolation, point.easing = easing
        count += 1
    return count


# ---------------------------------------------------------------- character axes and limb frames

def _forward_from(value):
    if value is None:
        return None
    if isinstance(value, str):
        return FORWARD_VECTORS.get(value.strip().upper())
    try:
        vector = Vector(value)
        return vector.normalized() if vector.length > 0 else None
    except (TypeError, ValueError):
        return None


def load_axis_map(armature_object, forward_param=None):
    """The axis_probe map for this armature, or None when the probe isn't available.

    The probe is told the facing when it is known (forward param, else the armature's
    "unify_forward"), so its forward/char-right labels match this rig.
    """
    try:
        probe = _load_sibling("axis_probe")
    except (FileNotFoundError, ImportError, NameError):
        return None
    loader = getattr(probe, "load_map", None)
    if loader is None:
        return None
    facing = forward_param or armature_object.get("unify_forward")
    try:
        if isinstance(facing, str) and facing.strip().upper() in FORWARD_VECTORS:
            return loader(armature_object.name, forward=facing.strip().upper())
        return loader(armature_object.name)
    except Exception as error:  # A broken probe must not block posing: fall back to rest geometry.
        return {"error": "%s: %s" % (type(error).__name__, error)}


def character_axes(armature_object, axis_map, forward_param):
    """(forward, up, right, source) as unit vectors in ARMATURE space."""
    candidates = [
        (forward_param, "forward param"),
        (armature_object.get("unify_forward"), "armature unify_forward"),
        ((axis_map or {}).get("forward"), "axis map"),
        ("-Y", "default -Y"),
    ]
    forward_world, source = None, None
    for value, label in candidates:
        forward_world = _forward_from(value)
        if forward_world is not None:
            source = label
            break
    right_world = forward_world.cross(WORLD_UP).normalized()
    to_armature = armature_object.matrix_world.to_3x3().normalized().inverted()
    forward = (to_armature @ forward_world).normalized()
    up = (to_armature @ WORLD_UP).normalized()
    right = (to_armature @ right_world).normalized()
    return forward, up, right, source


def _bone_meshes(armature_object, bone):
    """Points (armature space, rest) of the geometry that follows this bone."""
    points = []
    armature_inverse = armature_object.matrix_world.inverted()
    long_axes = []
    for obj in armature_object.children:
        if obj.type != "MESH" or obj.parent_type != "BONE" or obj.parent_bone != bone.name:
            continue
        rest_matrix = bone.matrix_local @ Matrix.Translation((0, bone.length, 0)) @ obj.matrix_parent_inverse @ obj.matrix_basis
        corners = [rest_matrix @ Vector(corner) for corner in obj.bound_box]
        points.extend(corners)
        # Longest box edge direction, if clearly the longest.
        edges = [corners[4] - corners[0], corners[3] - corners[0], corners[1] - corners[0]]
        edges.sort(key=lambda edge: -edge.length)
        if edges[0].length > 1.25 * edges[1].length:
            long_axes.append(edges[0].normalized())
    if points:
        return points, (long_axes[0] if len(long_axes) == 1 else None)
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or bone.name not in obj.vertex_groups:
            continue
        if not any(mod.type == "ARMATURE" and mod.object == armature_object for mod in obj.modifiers):
            continue
        group_index = obj.vertex_groups[bone.name].index
        to_armature = armature_inverse @ obj.matrix_world
        for vertex in obj.data.vertices[:20000]:
            for group in vertex.groups:
                if group.group == group_index and group.weight > 0.5:
                    points.append(to_armature @ vertex.co)
                    break
    return points, None


def _snap(direction, axes):
    best, best_dot = None, 0.0
    for axis in axes:
        for signed in (axis, -axis):
            dot = direction.normalized().dot(signed)
            if dot > best_dot:
                best, best_dot = signed, dot
    return best.copy() if best is not None and best_dot >= _SNAP_COSINE else direction.normalized()


def limb_direction(armature_object, bone, axes, map_entry):
    """Unit vector (armature space, rest) from the joint toward the limb's far end, and how it was found."""
    forward, up, right = axes
    head = bone.head_local
    reach, how = None, None
    children = list(bone.children)
    if children:
        average = Vector((0, 0, 0))
        for child in children:
            average += child.head_local
        average /= len(children)
        if (average - head).length > _TINY:
            reach, how = average - head, "child joints"
    if reach is None:
        points, long_axis = _bone_meshes(armature_object, bone)
        if points:
            center = Vector((0, 0, 0))
            for point in points:
                center += point
            center /= len(points)
            offset = center - head
            if offset.length <= _TINY:
                reach, how = up.copy(), "centred part (up)"
            elif long_axis is not None and abs(offset.dot(long_axis)) > 0.3 * offset.length:
                reach, how = long_axis * (1 if offset.dot(long_axis) > 0 else -1), "part long axis"
            else:
                reach, how = offset, "part centre"
    if reach is None:
        reach, how = bone.tail_local - head, "bone tail"
    # Prefer the probe's twist axis (exact local axis), signed toward the reach.
    if map_entry:
        for axis_name, local in (("X", Vector((1, 0, 0))), ("Y", Vector((0, 1, 0))), ("Z", Vector((0, 0, 1)))):
            info = map_entry.get("+" + axis_name) or {}
            if info.get("main") == "twist":
                twist_axis = _rest_rotation(bone) @ local
                if twist_axis.dot(reach) < 0:
                    twist_axis = -twist_axis
                reach, how = twist_axis, "probe twist axis +%s (%s)" % (axis_name, how)
                break
    return _snap(reach, axes), how


def limb_frame(armature_object, bone, axes, map_entry):
    """Orthonormal (swing_axis, spread_axis, twist_axis) in armature space plus the twist sign.

    Rotating +angle about swing_axis moves the tip forward, about spread_axis moves it outward,
    and twist_sign * angle about twist_axis turns the limb's front outward.
    """
    forward, up, right = axes
    direction, how = limb_direction(armature_object, bone, axes, map_entry)
    side = side_of(bone.name)
    outward = -right if side == "left" else right
    swing = direction.cross(forward)
    if swing.length < 0.3:
        swing = right.copy()
    swing.normalize()
    spread = direction.cross(outward)
    if spread.length < 0.3:
        spread = outward.cross(up)
    spread = spread - swing * swing.dot(spread)
    if spread.length < 1e-6:
        spread = swing.cross(direction)
    spread.normalize()
    twist_axis = swing.cross(spread).normalized()
    reference = forward.cross(outward)
    if abs(direction.dot(reference)) > 1e-3:
        wanted_twist = direction if direction.dot(reference) > 0 else -direction
    else:
        wanted_twist = -direction if side == "left" else direction
    twist_sign = 1.0 if twist_axis.dot(wanted_twist) >= 0 else -1.0
    return {
        "swing": swing,
        "spread": spread,
        "twist": twist_axis,
        "twist_sign": twist_sign,
        "direction": direction,
        "how": how,
    }


def _frame_matrix(frame):
    """Columns swing, spread, twist (a proper rotation)."""
    return Matrix((frame["swing"], frame["spread"], frame["twist"])).transposed()


def decompose(pose_bone, frame):
    """The bone's current rotation as (swing, spread, twist) in radians, so unspecified components keep their value."""
    rest = _rest_rotation(pose_bone.bone)
    basis_rotation = pose_bone.matrix_basis.to_3x3().normalized()
    armature_rotation = rest @ basis_rotation @ rest.transposed()
    axes = _frame_matrix(frame)
    local = axes.transposed() @ armature_rotation @ axes
    # 'ZYX' order: matrix = Rx(swing) @ Ry(spread) @ Rz(twist).
    euler = local.to_euler("ZYX")
    return euler.x, euler.y, euler.z * frame["twist_sign"]


def compose(pose_bone, frame, swing, spread, twist):
    """Bone-local 3x3 rotation for absolute swing/spread/twist (radians) from the rest pose."""
    rest = _rest_rotation(pose_bone.bone)
    axes = _frame_matrix(frame)
    local = Euler((swing, spread, twist * frame["twist_sign"]), "ZYX").to_matrix()
    armature_rotation = axes @ local @ axes.transposed()
    return rest.transposed() @ armature_rotation @ rest


# ---------------------------------------------------------------- library storage

def _unify_home():
    return os.environ.get("UNIFY_HOME") or os.path.join(os.path.expanduser("~"), ".unify")


def global_library_path():
    return os.path.join(_unify_home(), "memory", "tools", "animation-library", "poses.json")


def project_root(project=None):
    if project:
        return project
    if not bpy.data.filepath:
        return None
    home = os.path.normcase(os.path.abspath(_unify_home()))
    folder = os.path.dirname(os.path.abspath(bpy.data.filepath))
    while True:
        candidate = os.path.join(folder, ".unify")
        # The Unify home folder (~/.unify) is global storage, not a project.
        if os.path.isdir(candidate) and os.path.normcase(os.path.abspath(candidate)) != home:
            return folder
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent


def project_library_path(project=None):
    root = project_root(project)
    return os.path.join(root, ".unify", "animation-tools", "library", "poses.json") if root else None


def _read_library(path):
    if not path or not os.path.isfile(path):
        return []
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError("%s is not a JSON list of poses." % path)
    return data


def _write_library(path, entries):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    entries = sorted(entries, key=lambda entry: str(entry.get("Name", "")).lower())
    handle, temporary = tempfile.mkstemp(dir=folder, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(entries, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    os.replace(temporary, path)


def library_poses(project=None):
    """{lowercase name: (entry, scope, path)}; project entries replace global ones."""
    merged = {}
    for scope, path in (("global", global_library_path()), ("project", project_library_path(project))):
        for entry in _read_library(path):
            if isinstance(entry, dict) and entry.get("Name"):
                merged[str(entry["Name"]).lower()] = (entry, scope, path)
    return merged


def _find_pose(name, project):
    poses = library_poses(project)
    found = poses.get(str(name).lower())
    if found is None:
        names = ", ".join(sorted(entry["Name"] for entry, _, _ in poses.values())) or "none"
        raise ValueError("No library pose %r. Poses: %s" % (name, names))
    return found


def _guess_rig(armature_object):
    if armature_object.get("unify_rig"):
        return str(armature_object["unify_rig"])
    names = {bone.name for bone in armature_object.data.bones}
    if "UpperTorso" in names or "LowerTorso" in names:
        return "R15"
    if "Torso" in names and ("Left Arm" in names or "Right Arm" in names):
        return "R6"
    return armature_object.name


def library_bases(armature_object, entry, rename):
    """{bone name: (location in armature units, 3x3 rotation)} from a library entry, plus skipped joints."""
    meters = armature_meters(armature_object)
    bones = armature_object.pose.bones
    bases, skipped = {}, []
    for joint_name, components in (entry.get("Joints") or {}).items():
        bone_name = (rename or {}).get(joint_name, joint_name)
        if bone_name not in bones or len(components) != 12:
            skipped.append(joint_name)
            continue
        matrix = cframe_to_matrix(components)
        bases[bone_name] = (matrix.to_translation() / meters, matrix.to_3x3().normalized())
    return bases, skipped


# ---------------------------------------------------------------- actions

def _action_key(armature_object, keys, default_easing, forward):
    if not keys:
        return "keys is empty: pass [{frame, pose: {bone: {swing, spread, twist, offset}}, easing}]."
    axis_map = load_axis_map(armature_object, forward)
    forward_axis, up_axis, right_axis, forward_source = character_axes(armature_object, axis_map, forward)
    axes = (forward_axis, up_axis, right_axis)
    map_bones = (axis_map or {}).get("bones") or {}
    meters_scale = armature_meters(armature_object) / bpy.context.scene.unit_settings.scale_length
    pose_bones = armature_object.pose.bones
    missing = sorted({bone for item in keys for bone in (item.get("pose") or {}) if bone not in pose_bones})
    if missing:
        return "Unknown bones: %s. Bones: %s" % (", ".join(missing), ", ".join(bone.name for bone in pose_bones))
    frames = {}
    scene = bpy.context.scene
    original_frame = scene.frame_current
    report = []
    # Requested channels that already held the value (e.g. swing 0 at rest on frame 1): they get a key
    # afterwards when a later key in this call animates them, so the motion starts from that value.
    pending_holds = []
    try:
        for item in sorted(keys, key=lambda entry: entry["frame"]):
            frame = item["frame"]
            easing = parse_easing(item.get("easing", default_easing))
            scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
            keyed_bones = []
            for bone_name, values in (item.get("pose") or {}).items():
                pose_bone = pose_bones[bone_name]
                if bone_name not in frames:
                    frames[bone_name] = limb_frame(armature_object, pose_bone.bone, axes, map_bones.get(bone_name))
                limb = frames[bone_name]
                rotation = None
                if any(name in values for name in ("swing", "spread", "twist")):
                    current_swing, current_spread, current_twist = decompose(pose_bone, limb)
                    swing = math.radians(values["swing"]) if "swing" in values else current_swing
                    spread = math.radians(values["spread"]) if "spread" in values else current_spread
                    twist = math.radians(values["twist"]) if "twist" in values else current_twist
                    rotation = compose(pose_bone, limb, swing, spread, twist)
                location = None
                if values.get("offset") is not None:
                    forward_amount, up_amount, right_amount = values["offset"]
                    offset = forward_axis * forward_amount + up_axis * up_amount + right_axis * right_amount
                    location = _rest_rotation(pose_bone.bone).transposed() @ (offset / meters_scale)
                unchanged = []
                keyed = apply_channels(armature_object, pose_bone, frame, location=location, rotation=rotation, key=True, easing=easing, unchanged=unchanged)
                pending_holds.extend((frame, data_path, index, value, easing, bone_name) for data_path, index, value in unchanged)
                keyed_bones.append("%s(%d)" % (bone_name, len(keyed)))
            report.append("f%g: %s%s" % (frame, ", ".join(keyed_bones), " [%s]" % "/".join(easing) if easing else ""))
    finally:
        scene.frame_set(original_frame)
    held = _key_pending_holds(armature_object, pending_holds)
    lines = ["Keyed %d frames on %s (channels keyed per bone in brackets):" % (len(report), armature_object.name)]
    lines.extend("  " + line for line in report)
    if held:
        lines.append("Also keyed %d requested channels that already held their value, because the same call animates them at other frames." % held)
    lines.append("Character axes from %s; axis map: %s." % (
        forward_source,
        "axis_probe" if axis_map and not axis_map.get("error") else ("axis_probe failed (%s); rest geometry only" % axis_map["error"] if axis_map else "axis_probe unavailable; rest geometry only")))
    for bone_name, limb in frames.items():
        lines.append("  %s: limb direction from %s" % (bone_name, limb["how"]))
    return "\n".join(lines)


def _action_load(armature_object, name, frame, bones, rename, weight, key, easing, project):
    if not name:
        return "Pass name: the library pose to load (action list shows them)."
    entry, scope, path = _find_pose(name, project)
    bases, skipped = library_bases(armature_object, entry, rename)
    if bones:
        bases = {bone: value for bone, value in bases.items() if bone in bones}
    if not bases:
        return "Pose %r has no joints matching bones of %s (joints: %s). Pass rename {joint: bone}." % (
            entry["Name"], armature_object.name, ", ".join(entry.get("Joints") or {}))
    scene = bpy.context.scene
    original_frame = scene.frame_current
    frame = original_frame if frame is None else frame
    ease = parse_easing(easing)
    keyed_total = 0
    try:
        if key:
            scene.frame_set(int(frame))
        for bone_name, (location, rotation) in bases.items():
            pose_bone = armature_object.pose.bones[bone_name]
            if weight < 1.0:
                current = pose_bone.matrix_basis
                location = current.to_translation().lerp(location, weight)
                rotation = current.to_quaternion().slerp(rotation.to_quaternion(), weight).to_matrix()
            keyed_total += len(apply_channels(armature_object, pose_bone, frame, location=location, rotation=rotation, key=key, easing=ease))
    finally:
        if key:
            scene.frame_set(original_frame)
    rig = _guess_rig(armature_object)
    lines = ["Loaded %s pose %r (%s, rig %s) onto %s at frame %g: %d bones, %d channels %s." % (
        scope, entry["Name"], path, entry.get("Rig", "?"), armature_object.name, frame, len(bases), keyed_total, "keyed" if key else "set (not keyed)")]
    if weight < 1.0:
        lines.append("Blended %.0f%% toward the library pose." % (weight * 100))
    if skipped:
        lines.append("Skipped joints with no matching bone: %s (pass rename {joint: bone})." % ", ".join(skipped))
    if entry.get("Rig") and entry.get("Rig") != rig:
        lines.append("Warning: pose rig %s differs from this armature (%s)." % (entry.get("Rig"), rig))
    return "\n".join(lines)


def _action_save(armature_object, name, frame, bones, rename, description, tags, category, rig, scope, overwrite, project):
    if not name:
        return "Pass name for the pose."
    category = category or "misc"
    if category not in CATEGORIES:
        return "category must be one of %s." % ", ".join(CATEGORIES)
    if scope == "project":
        path = project_library_path(project)
        if path is None:
            return "No project found (no .unify folder above the .blend, and no project param); save with scope global or pass project."
    else:
        path = global_library_path()
    entries = _read_library(path)
    clash = [entry for entry in entries if str(entry.get("Name", "")).lower() == name.lower()]
    if clash and not overwrite:
        return "Pose %r already exists in %s. Pass overwrite=true to replace it, or pick another name." % (clash[0]["Name"], path)
    scene = bpy.context.scene
    original_frame = scene.frame_current
    frame = original_frame if frame is None else frame
    meters = armature_meters(armature_object)
    joint_of = {bone: joint for joint, bone in (rename or {}).items()}
    joints = {}
    try:
        scene.frame_set(int(frame))
        for pose_bone in armature_object.pose.bones:
            if bones and pose_bone.name not in bones:
                continue
            if not bones and pose_bone.parent is None:
                continue  # The root part has no Motor6D; library poses hold joints only.
            basis = pose_bone.matrix_basis
            joints[joint_of.get(pose_bone.name, pose_bone.name)] = matrix_to_cframe(basis.to_translation() * meters, basis.to_3x3().normalized())
    finally:
        scene.frame_set(original_frame)
    entry = {
        "Name": name,
        "Rig": rig or _guess_rig(armature_object),
        "Description": description or "",
        "Tags": list(tags or []),
        "Category": category,
        "Source": "authored",
        "Authoring": "blender",
        "Joints": joints,
    }
    if bpy.data.filepath:
        entry["Blend"] = os.path.abspath(bpy.data.filepath)
    kept = [existing for existing in entries if str(existing.get("Name", "")).lower() != name.lower()]
    kept.append(entry)
    _write_library(path, kept)
    lines = ["Saved pose %r (%s, %d joints, frame %g of %s) to %s%s." % (name, entry["Rig"], len(joints), frame, armature_object.name, path, " (replaced)" if clash else "")]
    if scope == "global":
        project_path = project_library_path(project)
        if project_path and any(str(existing.get("Name", "")).lower() == name.lower() for existing in _read_library(project_path)):
            lines.append("Note: the project library also has %r, and project poses win on a name clash." % name)
    return "\n".join(lines)


def mirror_bases(armature_object, source, side, bones, axes):
    """Mirror {bone: (location, rotation)} through the rig's L/R pairs and rest frames.

    For bone b with partner m (b itself for centre bones), K = Rest(m)^T S Rest(b) with S the
    reflection across the character's mid plane; the mirrored basis is K^T basis(m) K.
    """
    bone_list = armature_object.data.bones
    names = {bone.name for bone in bone_list}
    forward, up, right = axes
    difference = Vector((0, 0, 0))
    for bone in bone_list:
        if side_of(bone.name) == "left":
            partner = partner_name(bone.name, names)
            if partner:
                difference += bone_list[bone.name].head_local - bone_list[partner].head_local
    normal = difference.normalized() if difference.length > 1e-6 else right
    reflection = Matrix.Identity(3) - 2.0 * Matrix((
        (normal.x * normal.x, normal.x * normal.y, normal.x * normal.z),
        (normal.y * normal.x, normal.y * normal.y, normal.y * normal.z),
        (normal.z * normal.x, normal.z * normal.y, normal.z * normal.z),
    ))
    result, unpaired = {}, []
    for bone in bone_list:
        if bones and bone.name not in bones:
            continue
        bone_side = side_of(bone.name)
        if side == "left_to_right" and bone_side != "right":
            continue
        if side == "right_to_left" and bone_side != "left":
            continue
        partner = bone.name if bone_side is None else partner_name(bone.name, names)
        if partner is None:
            unpaired.append(bone.name)
            continue
        if partner not in source:
            continue
        location, rotation = source[partner]
        flip = _rest_rotation(bone_list[partner]).transposed() @ reflection @ _rest_rotation(bone)
        result[bone.name] = (flip.transposed() @ location, flip.transposed() @ rotation @ flip)
    return result, unpaired, normal


def _action_mirror(armature_object, name, frame, source_frame, side, bones, rename, key, easing, forward, project):
    if side not in (None, "left_to_right", "right_to_left"):
        return "side must be null, left_to_right or right_to_left."
    scene = bpy.context.scene
    original_frame = scene.frame_current
    frame = original_frame if frame is None else frame
    source_frame = frame if source_frame is None else source_frame
    forward_axis, up_axis, right_axis, _ = character_axes(armature_object, None, forward)
    ease = parse_easing(easing)
    try:
        if name:
            entry, scope, _ = _find_pose(name, project)
            source, skipped = library_bases(armature_object, entry, rename)
            origin = "library pose %r (%s)" % (entry["Name"], scope)
        else:
            scene.frame_set(int(source_frame))
            source = {}
            for pose_bone in armature_object.pose.bones:
                basis = pose_bone.matrix_basis
                source[pose_bone.name] = (basis.to_translation(), basis.to_3x3().normalized())
            origin = "frame %g" % source_frame
        mirrored, unpaired, normal = mirror_bases(armature_object, source, side, bones, (forward_axis, up_axis, right_axis))
        if key:
            scene.frame_set(int(frame))
        keyed_total = 0
        for bone_name, (location, rotation) in mirrored.items():
            pose_bone = armature_object.pose.bones[bone_name]
            keyed_total += len(apply_channels(armature_object, pose_bone, frame, location=location, rotation=rotation, key=key, easing=ease))
    finally:
        if key:
            scene.frame_set(original_frame)
    lines = ["Mirrored %s %s onto frame %g of %s: %d bones, %d channels %s (mirror plane normal %s in armature space)." % (
        origin, side or "left<->right", frame, armature_object.name, len(mirrored), keyed_total, "keyed" if key else "set",
        tuple(round(value, 3) for value in normal))]
    if unpaired:
        lines.append("No partner found for: %s (left unchanged)." % ", ".join(unpaired))
    return "\n".join(lines)


def _action_list(query, tag, rig, category, limit, project):
    poses = library_poses(project)
    lines = []
    for lowered in sorted(poses):
        entry, scope, _ = poses[lowered]
        if rig and str(entry.get("Rig", "")).lower() != rig.lower():
            continue
        if category and str(entry.get("Category", "")).lower() != category.lower():
            continue
        if tag and not any(tag.lower() in str(value).lower() for value in entry.get("Tags") or []):
            continue
        if query:
            haystack = " ".join([str(entry.get("Name", "")), str(entry.get("Description", "")), " ".join(map(str, entry.get("Tags") or []))]).lower()
            if query.lower() not in haystack:
                continue
        lines.append("  %s [%s, %s, %s] %s — %s (tags: %s)" % (
            entry["Name"], entry.get("Rig", "?"), entry.get("Category", "uncategorized"), scope,
            "%d joints" % len(entry.get("Joints") or {}), entry.get("Description", ""), ", ".join(entry.get("Tags") or [])))
    shown = lines[:limit]
    header = "%d of %d library poses (global %s; project %s):" % (
        len(lines), len(poses), global_library_path(), project_library_path(project) or "none")
    if len(lines) > limit:
        shown.append("  ... %d more (raise limit or filter)" % (len(lines) - limit))
    return "\n".join([header] + shown)


# ---------------------------------------------------------------- entry point

def build(action=None, armature=None, keys=None, easing=None, forward=None, name=None, frame=None, source_frame=None,
          side=None, bones=None, rename=None, weight=1.0, key=True, description=None, tags=None, category=None, rig=None,
          scope="global", overwrite=False, query=None, tag=None, limit=50, project=None):
    if action == "list":
        return _action_list(query, tag, rig, category, limit, project)
    if action not in ("key", "load", "save", "mirror"):
        return "action must be key, load, save, mirror or list."
    armature_object = _find_armature(armature)
    if action == "key":
        return _action_key(armature_object, keys, easing, forward)
    if action == "load":
        return _action_load(armature_object, name, frame, bones, rename, float(weight), key, easing, project)
    if action == "save":
        return _action_save(armature_object, name, frame, bones, rename, description, tags, category, rig, scope, overwrite, project)
    return _action_mirror(armature_object, name, frame, source_frame, side, bones, rename, key, easing, forward, project)


if __name__ == "__main__":
    print(build(action="list"))
