"""
onion_skin — one image that shows a whole animation: time-coloured onion skin, effector trails and a contact sheet.

description: Render sampled frames of an animation as a time-coloured onion-skin overlay per view (blue = start,
  cyan, yellow, red = end), with trails for hands, feet and head (one dark dot per frame, so dot spacing is the
  timing) and optionally a labelled contact sheet of the sampled frames. Works for loose part rigs (R6 imported as
  part objects) and any armature (R6/R15 Roblox rigs, Mixamo, Rigify-like names; falls back to leaf bones).
  Returns a text summary: sampled frames, per-effector peak speed and abrupt starts/stops (pops), per-bone peak
  angular speed with spike frames, and planted-foot drift. Use it to review an animation instead of single frames.
tags: [animation, review, preview, rig, r6, r15]
params:
  target: str | list[str], armature or object names to draw and trail (children and meshes deformed by a named
    armature are included). Default: every visible drawable object, trails from every armature / R6 part set.
  frame_start, frame_end: int (default scene range)
  count: int, frames to sample evenly (default 12, max 60)
  step: int, sample every Nth frame instead of count
  frames: list[int], exact frames to sample instead of count/step
  key_frames: list[int], frames drawn stronger and outlined. Default: frames that hold keyframes on the target's
    actions (if 16 or fewer), else first and last
  modes: list of "onion" | "trails" | "sheet" (default ["onion", "trails"]). sheet = labelled grid of the sampled
    frames, written as a second PNG (<out>_sheet.png)
  views: list of "front" | "right" | "left" | "back" | "top" (default ["front", "right"])
  bones: list[str], bone names on the target armatures to trail instead of the automatic hands/feet/head
  trails: list of ["Object", [x, y, z]] (object-local point) or ["Armature", "bone"] (bone tail), replaces the
    automatic effectors
  size: int, pixels per view (default 512)
  ghost_alpha: float, fill opacity of in-between poses (default 0.18)
  key_alpha: float, fill opacity of key poses, which are also outlined (default 0.45)
  forward: "-Y" | "+Y" | "-X" | "+X", direction the character faces (default "-Y", Blender front view)
  plant_height: float, a foot within this height of its lowest point counts as planted (default 3% of the
    character height)
  ground_speed: float, units/frame the ground moves under an in-place locomotion cycle (default 0). Planted feet
    of an in-place walk slide backwards by design; pass the treadmill speed so only real sliding is reported
  out: output PNG path (default //exports/onion_<action>.png next to the .blend, or the temp folder when unsaved)

Restores frame, camera, render/shading/colour settings and render visibility. Live session or headless:
  blender -b file.blend -P onion_skin.py -- '{"count": 24, "modes": ["onion", "trails", "sheet"]}'
"""
import json
import math
import os
import re
import sys
import tempfile
import time

import bpy
import numpy as np
from mathutils import Vector

SCHEMA = {
    "type": "object",
    "properties": {
        "target": {"type": ["string", "array"], "items": {"type": "string"}},
        "frame_start": {"type": "integer"},
        "frame_end": {"type": "integer"},
        "count": {"type": "integer", "minimum": 2, "maximum": 60, "default": 12},
        "step": {"type": "integer", "minimum": 1},
        "frames": {"type": "array", "items": {"type": "integer"}},
        "key_frames": {"type": "array", "items": {"type": "integer"}},
        "modes": {
            "type": "array",
            "items": {"type": "string", "enum": ["onion", "trails", "sheet"]},
            "default": ["onion", "trails"],
        },
        "views": {
            "type": "array",
            "items": {"type": "string", "enum": ["front", "right", "left", "back", "top"]},
            "default": ["front", "right"],
        },
        "bones": {"type": "array", "items": {"type": "string"}},
        "trails": {"type": "array", "items": {"type": "array"}},
        "size": {"type": "integer", "minimum": 128, "maximum": 2048, "default": 512},
        "ghost_alpha": {"type": "number", "default": 0.18},
        "key_alpha": {"type": "number", "default": 0.45},
        "forward": {"type": "string", "enum": ["-Y", "+Y", "-X", "+X"], "default": "-Y"},
        "plant_height": {"type": "number"},
        "ground_speed": {"type": "number", "default": 0},
        "out": {"type": "string"},
    },
}

MAX_SAMPLES = 60
MAX_DEFAULT_KEY_FRAMES = 16
DRIFT_THRESHOLD = 0.05

TIME_COLOR_STOPS = (
    (0.00, (0.15, 0.35, 1.0)),
    (0.35, (0.1, 0.8, 0.9)),
    (0.65, (0.95, 0.85, 0.1)),
    (1.00, (1.0, 0.15, 0.1)),
)

# Direction the camera looks FROM (Blender is Z-up; the character faces -Y by default).
VIEW_DIRECTIONS = {
    "front": Vector((0, -1, 0)),
    "back": Vector((0, 1, 0)),
    "right": Vector((1, 0, 0)),
    "left": Vector((-1, 0, 0)),
    "top": Vector((0, 0, 1)),
}

FORWARD_VECTORS = {
    "-Y": Vector((0, -1, 0)),
    "+Y": Vector((0, 1, 0)),
    "-X": Vector((-1, 0, 0)),
    "+X": Vector((1, 0, 0)),
}

DRAWABLE_TYPES = {
    "MESH",
    "CURVE",
    "SURFACE",
    "META",
    "FONT",
    "GPENCIL",
    "GREASEPENCIL",
    "CURVES",
    "POINTCLOUD",
    "VOLUME",
}

# Loose R6 parts: (kind, side). Imported Roblox parts have local Z up, so the hand/foot is the bottom face centre.
R6_PARTS = {
    "right arm": ("hand", "right"),
    "left arm": ("hand", "left"),
    "right leg": ("foot", "right"),
    "left leg": ("foot", "left"),
    "head": ("head", ""),
}

# Loose R15 parts: the part itself is the effector (its bounding-box centre).
R15_PARTS = {
    "righthand": ("hand", "right"),
    "lefthand": ("hand", "left"),
    "rightfoot": ("foot", "right"),
    "leftfoot": ("foot", "left"),
    "head": ("head", ""),
}

FINGER_TOKENS = {"index", "middle", "ring", "pinky", "little", "thumb", "finger", "fingers", "palm", "f", "carpal"}
HELPER_TOKENS = {"mch", "org", "ik", "fk", "ctrl", "ctl", "con", "pole", "target", "tgt", "vis", "tweak", "roll", "twist"}
END_TOKENS = {"end", "top", "nub", "tip", "heel", "toe", "toes", "ball"}


# ---------------------------------------------------------------------------------------------------------------
# Small helpers


def _time_color(t):
    """C3 time colour: blue -> cyan -> yellow -> red."""
    t = min(max(t, 0.0), 1.0)
    for (t0, c0), (t1, c1) in zip(TIME_COLOR_STOPS, TIME_COLOR_STOPS[1:]):
        if t <= t1:
            k = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            return tuple(c0[i] + (c1[i] - c0[i]) * k for i in range(3))
    return TIME_COLOR_STOPS[-1][1]


def _name_tokens(name):
    """'mixamorig:RightHand' -> ['right', 'hand'], 'DEF-hand.R' -> ['def', 'hand', 'r'], 'Right Arm.001' -> ['right', 'arm']."""
    base = name.split(":")[-1]
    base = re.sub(r"\.\d{3}$", "", base)
    base = re.sub(r"([a-z])([A-Z])", r"\1 \2", base)
    return re.findall(r"[a-z]+|\d+", base.lower())


def _base_name(name):
    return re.sub(r"\.\d{3}$", "", name).strip().lower()


def _side_of(tokens):
    if "right" in tokens or "r" in tokens:
        return "right"
    if "left" in tokens or "l" in tokens:
        return "left"
    return ""


def _effector_kind(tokens):
    """(kind, tier) of an end-effector name, lower tier = better match, or None."""
    token_set = set(tokens)
    if token_set & FINGER_TOKENS:
        return None
    if "head" in token_set and not token_set & END_TOKENS:
        return ("head", 0)
    if token_set & END_TOKENS:
        return None
    if "hand" in token_set:
        return ("hand", 0)
    if "wrist" in token_set:
        return ("hand", 1)
    if "forearm" in token_set or ("lower" in token_set and "arm" in token_set):
        return ("hand", 2)
    if "arm" in token_set and "upper" not in token_set:
        return ("hand", 3)
    if "foot" in token_set:
        return ("foot", 0)
    if "ankle" in token_set:
        return ("foot", 1)
    if token_set & {"shin", "calf", "shank"} or ("lower" in token_set and "leg" in token_set):
        return ("foot", 2)
    if "leg" in token_set and not token_set & {"upper", "thigh"}:
        return ("foot", 3)
    return None


def _scene_object(name):
    obj = bpy.context.scene.objects.get(name)
    if obj is None:
        raise ValueError("No object named %r in the scene." % name)
    return obj


def _action_fcurves(id_data):
    """F-curves of the action assigned to id_data (layered actions in 4.4+, legacy fcurves before)."""
    anim = getattr(id_data, "animation_data", None)
    if anim is None or anim.action is None:
        return []
    action = anim.action
    curves = []
    slot = getattr(anim, "action_slot", None)
    for layer in getattr(action, "layers", []):
        for strip in layer.strips:
            if slot is not None:
                bag = strip.channelbag(slot)
                if bag is not None:
                    curves.extend(bag.fcurves)
            else:
                for bag in strip.channelbags:
                    curves.extend(bag.fcurves)
    if not curves and hasattr(action, "fcurves"):
        curves = list(action.fcurves)
    return curves


def _snapshot(owner, names):
    saved = []
    for name in names:
        if not hasattr(owner, name):
            continue
        value = getattr(owner, name)
        if hasattr(value, "__len__") and not isinstance(value, str):
            value = tuple(value)
        saved.append((owner, name, value))
    return saved


def _restore(saved):
    for owner, name, value in saved:
        try:
            setattr(owner, name, value)
        except (AttributeError, TypeError, ValueError):
            pass


# ---------------------------------------------------------------------------------------------------------------
# Effectors (trail points)


class Effector:
    """A point that follows the rig: an object-local point, or a point in a pose bone's space."""

    def __init__(self, label, kind, obj, bone_name=None, local_point=None):
        self.label = label
        self.kind = kind
        self.obj = obj
        self.bone_name = bone_name
        self.local_point = local_point

    def world_position(self):
        if self.bone_name is None:
            return self.obj.matrix_world @ self.local_point
        pose_bone = self.obj.pose.bones.get(self.bone_name)
        if pose_bone is None:
            return None
        return self.obj.matrix_world @ pose_bone.matrix @ self.local_point


def _bone_far_point(armature, pose_bone):
    """Bone-space effector point. Uses the far face of a bone-parented block mesh (Roblox-style rigs, where the bone
    sits at the joint pivot and the hand is the end of the part away from it), else the bone tail."""
    tail = Vector((0.0, pose_bone.bone.length, 0.0))
    meshes = [
        child for child in armature.children
        if child.type == "MESH" and child.parent_type == "BONE" and child.parent_bone == pose_bone.name
    ]
    if not meshes:
        return tail
    mesh = max(meshes, key=lambda m: m.dimensions.length)
    corners = [mesh.matrix_world @ Vector(corner) for corner in mesh.bound_box]
    center = sum(corners, Vector()) / 8
    pivot = armature.matrix_world @ pose_bone.head
    reach = center - pivot
    if reach.length < 0.1 * max(mesh.dimensions.length, 1e-6):
        return tail
    local_corners = [Vector(corner) for corner in mesh.bound_box]
    local_min = Vector(map(min, *local_corners))
    local_max = Vector(map(max, *local_corners))
    local_center = (local_min + local_max) / 2
    best_point = None
    best_score = -1e30
    for axis in range(3):
        for bound in (local_min, local_max):
            face = local_center.copy()
            face[axis] = bound[axis]
            world_face = mesh.matrix_world @ face
            score = (world_face - center).dot(reach)
            if score > best_score:
                best_score = score
                best_point = world_face
    bone_space = (armature.matrix_world @ pose_bone.matrix).inverted_safe()
    return bone_space @ best_point


def _armature_effectors(armature, bone_names=None):
    pose_bones = armature.pose.bones
    if bone_names:
        chosen = [pose_bones[name] for name in bone_names if name in pose_bones]
        effectors = []
        for pose_bone in chosen:
            guess = _effector_kind(_name_tokens(pose_bone.name))
            effectors.append((pose_bone, guess[0] if guess else "custom"))
    else:
        best = {}
        for pose_bone in pose_bones:
            tokens = _name_tokens(pose_bone.name)
            guess = _effector_kind(tokens)
            if guess is None:
                continue
            kind, tier = guess
            side = "" if kind == "head" else _side_of(tokens)
            is_helper = bool(set(tokens) & HELPER_TOKENS)
            rank = (tier, is_helper, not pose_bone.bone.use_deform, len(pose_bone.name))
            key = (kind, side)
            if key not in best or rank < best[key][0]:
                best[key] = (rank, pose_bone)
        effectors = [(entry[1], key[0]) for key, entry in sorted(best.items())]
        if not effectors:
            root_head = pose_bones[0].head if len(pose_bones) else Vector()
            leaves = [
                pose_bone for pose_bone in pose_bones
                if not pose_bone.children and not set(_name_tokens(pose_bone.name)) & HELPER_TOKENS
            ]
            leaves.sort(key=lambda pose_bone: -(pose_bone.tail - root_head).length)
            effectors = [(pose_bone, "leaf") for pose_bone in leaves[:8]]
    result = []
    for pose_bone, kind in effectors:
        result.append(Effector(pose_bone.name, kind, armature, pose_bone.name, _bone_far_point(armature, pose_bone)))
    return result


def _loose_part_effectors(objects):
    effectors = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        base = _base_name(obj.name)
        corners = [Vector(corner) for corner in obj.bound_box]
        local_min = Vector(map(min, *corners))
        local_max = Vector(map(max, *corners))
        local_center = (local_min + local_max) / 2
        if base in R6_PARTS:
            kind = R6_PARTS[base][0]
            point = local_center.copy()
            point.z = local_max.z if kind == "head" else local_min.z
            effectors.append(Effector(obj.name, kind, obj, None, point))
        elif base.replace(" ", "") in R15_PARTS:
            kind = R15_PARTS[base.replace(" ", "")][0]
            effectors.append(Effector(obj.name, kind, obj, None, local_center))
    return effectors


def _explicit_effectors(trail_specs):
    effectors = []
    for spec in trail_specs:
        name, where = spec[0], spec[1]
        obj = _scene_object(name)
        if obj.type == "ARMATURE" and isinstance(where, str):
            pose_bone = obj.pose.bones.get(where)
            if pose_bone is None:
                raise ValueError("Armature %r has no bone %r." % (name, where))
            guess = _effector_kind(_name_tokens(where))
            effectors.append(Effector(where, guess[0] if guess else "custom", obj, where, _bone_far_point(obj, pose_bone)))
        else:
            guess = _effector_kind(_name_tokens(name))
            effectors.append(Effector(name, guess[0] if guess else "custom", obj, None, Vector(where)))
    return effectors


# ---------------------------------------------------------------------------------------------------------------
# What to draw


def _resolve_targets(target):
    """Returns (armatures, drawn objects)."""
    scene = bpy.context.scene
    if target is None:
        armatures = [obj for obj in scene.objects if obj.type == "ARMATURE" and obj.visible_get()]
        drawn = [
            obj for obj in scene.objects
            if obj.type in DRAWABLE_TYPES and obj.visible_get() and not obj.name.startswith("_onion")
        ]
        return armatures, drawn
    names = [target] if isinstance(target, str) else list(target)
    roots = [_scene_object(name) for name in names]
    armatures = [obj for obj in roots if obj.type == "ARMATURE"]
    drawn = []
    seen = set()

    def add(obj):
        if obj.name in seen or obj.type not in DRAWABLE_TYPES:
            return
        seen.add(obj.name)
        drawn.append(obj)

    for root in roots:
        add(root)
        for child in root.children_recursive:
            if child.visible_get():
                add(child)
    for obj in scene.objects:
        for modifier in getattr(obj, "modifiers", []):
            if modifier.type == "ARMATURE" and modifier.object in armatures and obj.visible_get():
                add(obj)
    return armatures, drawn


def _armature_driven(obj, armatures):
    if obj.parent in armatures:
        return True
    return any(modifier.type == "ARMATURE" and modifier.object in armatures for modifier in getattr(obj, "modifiers", []))


def _keyed_frames(ids, first, last):
    keyed = set()
    stepped = False
    for id_data in ids:
        for curve in _action_fcurves(id_data):
            for point in curve.keyframe_points:
                frame = int(round(point.co[0]))
                if first <= frame <= last:
                    keyed.add(frame)
                    if point.interpolation == "CONSTANT":
                        stepped = True
    return sorted(keyed), stepped


def _choose_frames(scene, frame_start, frame_end, count, step, frames):
    if frames:
        return sorted(set(int(frame) for frame in frames))
    first = scene.frame_start if frame_start is None else int(frame_start)
    last = scene.frame_end if frame_end is None else int(frame_end)
    if last < first:
        first, last = last, first
    if step:
        chosen = list(range(first, last + 1, max(1, int(step))))
        if chosen[-1] != last:
            chosen.append(last)
        return chosen
    sample_count = min(max(2, int(count)), MAX_SAMPLES)
    return sorted(set(round(first + (last - first) * i / (sample_count - 1)) for i in range(sample_count)))


def _limit_samples(frames, key_frames):
    if len(frames) <= MAX_SAMPLES:
        return frames
    others = [frame for frame in frames if frame not in key_frames]
    room = max(MAX_SAMPLES - len(key_frames), 2)
    stride = len(others) / room
    kept = {others[int(i * stride)] for i in range(room)}
    return sorted(kept | set(key_frames))


# ---------------------------------------------------------------------------------------------------------------
# Numbers: speeds, spikes, drift


def _bone_rotations(armature):
    rotations = {}
    for pose_bone in armature.pose.bones:
        if pose_bone.parent is None:
            matrix = pose_bone.matrix
        else:
            matrix = pose_bone.parent.matrix.inverted_safe() @ pose_bone.matrix
        rotations[pose_bone.name] = matrix.to_quaternion()
    return rotations


def _object_rotation(obj):
    if obj.parent is None:
        return obj.matrix_world.to_quaternion()
    return (obj.parent.matrix_world.inverted_safe() @ obj.matrix_world).to_quaternion()


def _angle_degrees(rotation_a, rotation_b):
    angle = rotation_a.rotation_difference(rotation_b).angle
    return math.degrees(min(angle, 2 * math.pi - angle))


def _spike_frames(speeds, all_frames, minimum, floor):
    """speeds[k] is the motion from all_frames[k] to all_frames[k + 1]. A spike is a step more than 3x faster than
    the step before (abrupt start) or after (abrupt stop)."""
    starts = []
    stops = []
    for k, speed in enumerate(speeds):
        if speed < minimum:
            continue
        if k > 0 and speed > 3 * max(speeds[k - 1], floor):
            starts.append(all_frames[k + 1])
        if k < len(speeds) - 1 and speed > 3 * max(speeds[k + 1], floor):
            stops.append(all_frames[k + 1])
    return starts, stops


def _frame_list(frames, limit=6):
    text = ", ".join("f%d" % frame for frame in frames[:limit])
    if len(frames) > limit:
        text += " (+%d more)" % (len(frames) - limit)
    return text


def _trail_summary(effectors, positions, all_frames, character_height):
    lines = []
    minimum = 0.03 * character_height
    floor = 0.004 * character_height
    for index, effector in enumerate(effectors):
        points = positions[index]
        speeds = [
            (b - a).length if a is not None and b is not None else 0.0
            for a, b in zip(points, points[1:])
        ]
        if not speeds:
            continue
        peak = max(speeds)
        if peak < 0.002 * character_height:
            lines.append("%s: still" % effector.label)
            continue
        line = "%s: peak %.2f u/frame at f%d" % (effector.label, peak, all_frames[speeds.index(peak) + 1])
        starts, stops = _spike_frames(speeds, all_frames, minimum, floor)
        if starts:
            line += "; abrupt start at " + _frame_list(starts)
        if stops:
            line += "; abrupt stop at " + _frame_list(stops)
        lines.append(line)
    return lines


def _angular_summary(rotation_tracks, all_frames, limit=12):
    """rotation_tracks: {label: [quaternion per frame]}. Lists moving bones by peak, spiking ones first."""
    rows = []
    for label, rotations in rotation_tracks.items():
        speeds = [_angle_degrees(a, b) for a, b in zip(rotations, rotations[1:])]
        if not speeds or max(speeds) < 0.5:
            continue
        peak = max(speeds)
        starts, stops = _spike_frames(speeds, all_frames, 4.0, 1.0)
        spikes = sorted(set(starts) | set(stops))
        rows.append((bool(spikes), peak, label, all_frames[speeds.index(peak) + 1], spikes))
    rows.sort(key=lambda row: (not row[0], -row[1]))
    lines = []
    for has_spikes, peak, label, peak_frame, spikes in rows[:limit]:
        line = "  %s: peak %.1f deg/frame at f%d" % (label, peak, peak_frame)
        if spikes:
            line += "; spikes at " + _frame_list(spikes)
        lines.append(line)
    if len(rows) > limit:
        lines.append("  (%d more moving, no spikes)" % (len(rows) - limit))
    return lines


def _foot_drift(effectors, positions, all_frames, character_height, plant_height, ground_speed, forward):
    """Planted = within plant_height of the foot's lowest point for 3+ frames. Drift = largest horizontal distance
    from where the plant started (ends trimmed by one frame on long plants: contact transitions are not slides)."""
    tolerance = plant_height if plant_height is not None else 0.03 * character_height
    lines = []
    planted_feet = []
    run_velocities = []
    for index, effector in enumerate(effectors):
        if effector.kind != "foot":
            continue
        points = positions[index]
        if any(point is None for point in points):
            continue
        lowest = min(point.z for point in points)
        planted = [point.z <= lowest + tolerance for point in points]
        runs = []
        start = None
        for k, is_planted in enumerate(planted + [False]):
            if is_planted and start is None:
                start = k
            elif not is_planted and start is not None:
                if k - start >= 3:
                    runs.append((start, k - 1))
                start = None
        for first, last in runs:
            if last - first >= 4:
                first += 1
                last -= 1
            anchor = points[first]
            drift = 0.0
            for k in range(first, last + 1):
                compensated = points[k] + forward * ground_speed * (k - first)
                offset = compensated - anchor
                drift = max(drift, math.hypot(offset.x, offset.y))
            planted_feet.append("%s f%d-f%d" % (effector.label, all_frames[first], all_frames[last]))
            if drift > DRIFT_THRESHOLD:
                lines.append("%s: drift %.2f while planted f%d-f%d" % (effector.label, drift, all_frames[first], all_frames[last]))
                travel = (points[last] - points[first]).dot(forward) / max(last - first, 1)
                run_velocities.append(travel)
    if not planted_feet:
        return lines
    if not lines:
        lines.append("Planted feet: no drift > %.2f (%s)" % (DRIFT_THRESHOLD, "; ".join(planted_feet[:4])))
    elif ground_speed == 0 and len(run_velocities) >= 2:
        backwards = [velocity for velocity in run_velocities if velocity < 0]
        if len(backwards) == len(run_velocities):
            average = sum(backwards) / len(backwards)
            if all(abs(velocity - average) < 0.25 * abs(average) for velocity in backwards):
                lines.append(
                    "Every planted foot slides backwards at about %.3f u/frame: an in-place cycle? "
                    "Pass ground_speed=%.3f to ignore the treadmill motion." % (-average, -average)
                )
    return lines


# ---------------------------------------------------------------------------------------------------------------
# Pixels: font, lines, outlines


GLYPHS = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "011", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
    "A": ("010", "101", "111", "101", "101"),
    "B": ("110", "101", "110", "101", "110"),
    "C": ("011", "100", "100", "100", "011"),
    "D": ("110", "101", "101", "101", "110"),
    "E": ("111", "100", "110", "100", "111"),
    "F": ("111", "100", "110", "100", "100"),
    "G": ("011", "100", "101", "101", "011"),
    "H": ("101", "101", "111", "101", "101"),
    "I": ("111", "010", "010", "010", "111"),
    "K": ("101", "110", "100", "110", "101"),
    "L": ("100", "100", "100", "100", "111"),
    "M": ("101", "111", "111", "101", "101"),
    "N": ("110", "101", "101", "101", "101"),
    "O": ("010", "101", "101", "101", "010"),
    "P": ("110", "101", "110", "100", "100"),
    "R": ("110", "101", "110", "101", "101"),
    "S": ("011", "100", "010", "001", "110"),
    "T": ("111", "010", "010", "010", "010"),
    "U": ("101", "101", "101", "101", "111"),
    "V": ("101", "101", "101", "101", "010"),
    "W": ("101", "101", "111", "111", "101"),
    "Y": ("101", "101", "010", "010", "010"),
    "-": ("000", "000", "111", "000", "000"),
    ":": ("000", "010", "000", "010", "000"),
    ".": ("000", "000", "000", "000", "010"),
    ">": ("100", "010", "001", "010", "100"),
    " ": ("000", "000", "000", "000", "000"),
}
GLYPH_BITMAPS = {
    char: np.array([[cell == "1" for cell in row] for row in rows], dtype=bool) for char, rows in GLYPHS.items()
}


def _text_width(text, scale):
    return len(text) * 4 * scale - scale


def _draw_text(canvas, text, x, y, scale, color, backdrop=None):
    """Draw text with the 3x5 bitmap font; (x, y) = top-left in pixels, y down."""
    height, width = canvas.shape[:2]
    if backdrop is not None:
        pad = scale
        y0 = max(y - pad, 0)
        x0 = max(x - pad, 0)
        canvas[y0:min(y + 5 * scale + pad, height), x0:min(x + _text_width(text, scale) + pad, width)] = backdrop
    for char in text.upper():
        bitmap = GLYPH_BITMAPS.get(char, GLYPH_BITMAPS[" "])
        block = np.kron(bitmap, np.ones((scale, scale), dtype=bool))
        y1 = min(y + block.shape[0], height)
        x1 = min(x + block.shape[1], width)
        if y1 > y and x1 > x and x >= 0 and y >= 0:
            region = canvas[y:y1, x:x1]
            region[block[: y1 - y, : x1 - x]] = color
        x += 4 * scale


def _draw_line(canvas, start, end, color, width=2):
    height, size_x = canvas.shape[:2]
    steps = int(max(abs(end[0] - start[0]), abs(end[1] - start[1]), 1))
    xs = np.round(np.linspace(start[0], end[0], steps + 1)).astype(int)
    ys = np.round(np.linspace(start[1], end[1], steps + 1)).astype(int)
    for offset_x in range(width):
        for offset_y in range(width):
            px = xs + offset_x - width // 2
            py = ys + offset_y - width // 2
            inside = (px >= 0) & (px < size_x) & (py >= 0) & (py < height)
            canvas[py[inside], px[inside]] = canvas[py[inside], px[inside]] * 0.35 + color * 0.65


def _draw_dot(canvas, center, radius, color):
    height, width = canvas.shape[:2]
    x, y = int(round(center[0])), int(round(center[1]))
    y0, y1 = max(y - radius, 0), min(y + radius + 1, height)
    x0, x1 = max(x - radius, 0), min(x + radius + 1, width)
    if y1 <= y0 or x1 <= x0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    disc = (yy - y) ** 2 + (xx - x) ** 2 <= radius * radius + radius
    canvas[y0:y1, x0:x1][disc] = color


def _downscale(image, factor):
    if factor <= 1:
        return image
    height, width = image.shape[:2]
    height -= height % factor
    width -= width % factor
    trimmed = image[:height, :width]
    return trimmed.reshape(height // factor, factor, width // factor, factor, -1).mean(axis=(1, 3))


def _save_png(pixels, path):
    """pixels: (h, w, 3) float, top row first."""
    height, width = pixels.shape[:2]
    rgba = np.concatenate([np.clip(pixels, 0, 1), np.ones((height, width, 1), np.float32)], axis=2)[::-1]
    image = bpy.data.images.new("_onion_out", width, height, alpha=True)
    try:
        image.pixels.foreach_set(rgba.astype(np.float32).ravel())
        image.filepath_raw = path
        image.file_format = "PNG"
        image.save()
    finally:
        bpy.data.images.remove(image)


def _load_render(path, size):
    image = bpy.data.images.load(path, check_existing=False)
    try:
        buffer = np.empty(size * size * 4, dtype=np.float32)
        image.pixels.foreach_get(buffer)
    finally:
        bpy.data.images.remove(image)
    return buffer.reshape(size, size, 4)[::-1]


# ---------------------------------------------------------------------------------------------------------------
# Camera framing


class ViewFrame:
    """An orthographic view: camera basis plus the in-plane window, used both to place the render camera and to
    project trail points onto the same pixels."""

    def __init__(self, name, points, size):
        self.name = name
        self.size = size
        self.look_from = VIEW_DIRECTIONS[name]
        if name == "top":
            self.rotation = Vector((0.0, 0.0, 0.0))
            self.right = Vector((1, 0, 0))
            self.up = Vector((0, 1, 0))
        else:
            quaternion = (-self.look_from).to_track_quat("-Z", "Y")
            self.rotation = quaternion.to_euler()
            matrix = quaternion.to_matrix()
            self.right = matrix.col[0].copy()
            self.up = matrix.col[1].copy()
        u = points @ np.array(self.right)
        v = points @ np.array(self.up)
        depth = points @ np.array(self.look_from)
        self.center_u = (u.min() + u.max()) / 2
        self.center_v = (v.min() + v.max()) / 2
        extent = max(u.max() - u.min(), v.max() - v.min(), 1e-3)
        self.scale = extent * 1.12
        self.depth_near = depth.max()
        self.depth_range = max(depth.max() - depth.min(), 1e-3)

    def place_camera(self, camera):
        margin = self.depth_range + self.scale
        camera.location = (
            self.right * self.center_u + self.up * self.center_v + self.look_from * (self.depth_near + margin)
        )
        camera.rotation_euler = self.rotation
        camera.data.ortho_scale = self.scale
        camera.data.clip_start = margin * 0.01
        camera.data.clip_end = margin * 2 + self.depth_range * 2

    def project(self, point):
        x = ((point.dot(self.right) - self.center_u) / self.scale + 0.5) * self.size
        y = (0.5 - (point.dot(self.up) - self.center_v) / self.scale) * self.size
        return x, y


# ---------------------------------------------------------------------------------------------------------------
# Image composition


def _edges(mask, line_pixels):
    """Silhouette boundary of mask plus the renderer's object-outline lines inside it."""
    inner = mask.copy()
    inner[1:-1, 1:-1] = mask[1:-1, 1:-1] & mask[:-2, 1:-1] & mask[2:, 1:-1] & mask[1:-1, :-2] & mask[1:-1, 2:]
    return (mask & ~inner) | (mask & line_pixels)


def _thicken(mask):
    return mask | np.roll(mask, 1, 0) | np.roll(mask, 1, 1)


def _compose_onion(layers, frames, key_frames, ghost_alpha, key_alpha, draw_onion, size):
    """layers: [(frame, alpha, shade)] in time order. Returns an (h, w, 3) panel on white.

    Plain over-compositing turns any area covered by many samples into the colour of the last frame, so fills are a
    weighted average of the covering samples' time colours with capped opacity, area covered in every sample is
    grey, and the poses themselves read from per-sample outlines (key poses thick and dark, in-betweens thin)."""
    canvas = np.ones((size, size, 3), dtype=np.float32)
    if not layers:
        return canvas
    span = max(frames[-1] - frames[0], 1)
    alphas = np.stack([alpha for _, alpha, _ in layers])
    shades = np.stack([shade for _, _, shade in layers])
    masks = alphas > 0.5
    always_covered = masks.all(axis=0)
    if not draw_onion:
        first_alpha = layers[0][1][..., None] * 0.25
        return canvas * (1 - first_alpha) + 0.55 * first_alpha

    colors = np.array([_time_color((frame - frames[0]) / span) for frame, _, _ in layers], dtype=np.float32)
    opacities = np.array([key_alpha if frame in key_frames else ghost_alpha for frame, _, _ in layers], np.float32)
    weights = alphas * opacities[:, None, None]
    weight_sum = weights.sum(axis=0)
    mean_color = np.einsum("kyx,kc->yxc", weights, colors) / np.maximum(weight_sum, 1e-6)[..., None]
    mean_shade = (weights * shades).sum(axis=0) / np.maximum(weight_sum, 1e-6)
    tinted = mean_color * (0.6 + 0.4 * mean_shade[..., None])
    coverage = 1 - np.prod(1 - weights, axis=0)
    fill = np.minimum(coverage * 1.4, 0.7)[..., None]
    canvas = canvas * (1 - fill) + tinted * fill
    canvas[always_covered] = (0.78 + 0.16 * shades[-1][always_covered])[..., None]

    line_pixels = shades < 0.12
    edges = [_edges(masks[k], line_pixels[k]) for k in range(len(layers))]
    static_edges = np.logical_and.reduce(edges)
    grey_line = np.array((0.45, 0.45, 0.45), np.float32)
    canvas[_thicken(static_edges)] = grey_line
    # Many in-betweens stacked at full strength bury the key outlines, so their edges fade as the sample count grows.
    in_between_blend = min(0.55, max(0.3, 8.0 / len(layers)))
    for k, (frame, _, _) in enumerate(layers):
        if frame not in key_frames:
            moving = edges[k] & ~static_edges
            canvas[moving] = canvas[moving] * (1 - in_between_blend) + colors[k] * in_between_blend
    for k, (frame, _, _) in enumerate(layers):
        if frame in key_frames:
            canvas[_thicken(edges[k] & ~static_edges)] = colors[k] * 0.7
    return canvas


def _draw_trails(canvas, view_frame, positions, all_frames):
    size = view_frame.size
    dot_radius = max(2, size // 220)
    span = max(len(all_frames) - 1, 1)
    for points in positions:
        previous = None
        for k, point in enumerate(points):
            if point is None:
                previous = None
                continue
            pixel = view_frame.project(point)
            color = np.array(_time_color(k / span), dtype=np.float32) * 0.85
            if previous is not None:
                _draw_line(canvas, previous, pixel, color, width=2)
            previous = pixel
        for point in points:
            if point is not None:
                _draw_dot(canvas, view_frame.project(point), dot_radius, np.array((0.08, 0.08, 0.1), np.float32))


def _legend(width, frames, key_frames, scale):
    """Time-colour bar with the first/last frame and ticks on key frames."""
    height = 12 * scale + 6
    strip = np.ones((height, width, 3), dtype=np.float32)
    span = max(frames[-1] - frames[0], 1)
    left_text = "F%d" % frames[0]
    right_text = "F%d" % frames[-1]
    bar_x0 = _text_width(left_text, scale) + 4 * scale
    bar_x1 = width - _text_width(right_text, scale) - 4 * scale
    bar_y0 = 3
    bar_y1 = 3 + 5 * scale
    for x in range(bar_x0, bar_x1):
        strip[bar_y0:bar_y1, x] = _time_color((x - bar_x0) / max(bar_x1 - bar_x0 - 1, 1))
    for frame in key_frames:
        x = bar_x0 + int((frame - frames[0]) / span * (bar_x1 - bar_x0 - 1))
        strip[bar_y1:bar_y1 + 2 * scale, max(x - 1, 0):x + 1] = 0.1
    _draw_text(strip, left_text, 2 * scale, bar_y0, scale, (0.1, 0.1, 0.1))
    _draw_text(strip, right_text, bar_x1 + 2 * scale, bar_y0, scale, (0.1, 0.1, 0.1))
    return strip


def _compose_sheet(renders, frames, key_frames, views, size):
    """Labelled grid: one cell per sampled frame, all views side by side, grey shading on white."""
    factor = 2 if len(views) > 1 or size >= 512 else 1
    if len(frames) > 30:
        factor *= 2
    cell_view = size // factor
    label_height = max(18, cell_view // 10)
    cell_width = cell_view * len(views)
    cell_height = cell_view + label_height
    columns = max(1, min(len(frames), round(math.sqrt(len(frames) * cell_height / cell_width * 1.4))))
    rows = math.ceil(len(frames) / columns)
    gap = 4
    sheet = np.full((rows * (cell_height + gap) + gap, columns * (cell_width + gap) + gap, 3), 0.86, dtype=np.float32)
    span = max(frames[-1] - frames[0], 1)
    text_scale = max(2, label_height // 8)
    for index, frame in enumerate(frames):
        row, column = divmod(index, columns)
        y0 = gap + row * (cell_height + gap)
        x0 = gap + column * (cell_width + gap)
        cell = np.ones((cell_height, cell_width, 3), dtype=np.float32)
        color = np.array(_time_color((frame - frames[0]) / span), np.float32)
        cell[:label_height] = color * 0.35 + 0.65
        cell[label_height - 3:label_height] = color
        for view_index, view in enumerate(views):
            rgba = renders.get((frame, view))
            if rgba is None:
                continue
            small = _downscale(rgba, factor)
            alpha = small[..., 3:4]
            shade = small[..., :3].mean(axis=2, keepdims=True) * 0.75 + 0.1
            pixels = 1.0 * (1 - alpha) + shade * alpha
            cell[label_height:, view_index * cell_view:(view_index + 1) * cell_view] = pixels[:cell_view, :cell_view]
            if view_index > 0:
                cell[label_height:, view_index * cell_view] = 0.8
        is_key = frame in key_frames
        label = "F%d" % frame + ("  KEY" if is_key else "")
        _draw_text(cell, label, text_scale * 2, (label_height - 3 - 5 * text_scale) // 2, text_scale, (0.05, 0.05, 0.05))
        if is_key:
            border = np.zeros(cell.shape[:2], dtype=bool)
            border[:3] = border[-3:] = True
            border[:, :3] = border[:, -3:] = True
            cell[border] = color * 0.6
        sheet[y0:y0 + cell_height, x0:x0 + cell_width] = cell
    return sheet


# ---------------------------------------------------------------------------------------------------------------
# Main


def _default_out(armatures, drawn):
    action_name = ""
    for obj in list(armatures) + list(drawn):
        anim = obj.animation_data
        if anim is not None and anim.action is not None:
            action_name = anim.action.name
            break
    if bpy.data.filepath:
        folder = bpy.path.abspath("//exports")
    else:
        folder = tempfile.gettempdir()
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "onion_%s.png" % (bpy.path.clean_name(action_name) or "anim"))


def build(
    target=None,
    frame_start=None,
    frame_end=None,
    count=12,
    step=None,
    frames=None,
    key_frames=None,
    modes=("onion", "trails"),
    views=("front", "right"),
    bones=None,
    trails=None,
    size=512,
    ghost_alpha=0.18,
    key_alpha=0.45,
    forward="-Y",
    plant_height=None,
    ground_speed=0.0,
    out=None,
):
    started = time.time()
    scene = bpy.context.scene
    modes = [modes] if isinstance(modes, str) else list(modes)
    views = [views] if isinstance(views, str) else list(views)
    unknown_views = [view for view in views if view not in VIEW_DIRECTIONS]
    if unknown_views:
        raise ValueError("Unknown views %s; use front, right, left, back or top." % unknown_views)
    if forward not in FORWARD_VECTORS:
        raise ValueError("forward must be one of -Y, +Y, -X, +X.")
    size = int(size)
    forward_vector = FORWARD_VECTORS[forward]

    armatures, drawn = _resolve_targets(target)

    # Effectors
    if trails:
        effectors = _explicit_effectors(trails)
    else:
        effectors = []
        for armature in armatures:
            effectors.extend(_armature_effectors(armature, bones))
        loose = [obj for obj in drawn if not _armature_driven(obj, armatures)]
        effectors.extend(_loose_part_effectors(loose))
    if len(armatures) > 1:
        for effector in effectors:
            if effector.bone_name is not None:
                effector.label = "%s:%s" % (effector.obj.name, effector.label)

    # Frames
    sampled = _choose_frames(scene, frame_start, frame_end, count, step, frames)
    keyed_ids = list(armatures) + [obj for obj in drawn if obj.animation_data]
    keyed, stepped = _keyed_frames(keyed_ids, sampled[0], sampled[-1])
    notes = []
    if key_frames:
        key_set = set(int(frame) for frame in key_frames)
    elif keyed and len(keyed) <= MAX_DEFAULT_KEY_FRAMES:
        key_set = set(keyed)
    else:
        key_set = {sampled[0], sampled[-1]}
        if keyed:
            notes.append(
                "Action has %d keyed frames in range (baked?): only first/last outlined; pass key_frames." % len(keyed)
            )
    sampled = _limit_samples(sorted(set(sampled) | key_set), key_set)
    all_frames = list(range(sampled[0], sampled[-1] + 1))

    saved_frame = (scene.frame_current, scene.frame_subframe)
    rotation_tracks = {}
    positions = [[] for _ in effectors]
    bound_points = []
    character_height = 1.0
    try:
        # Pass 1: every frame in range, for honest trail spacing, angular speeds and framing.
        depsgraph = bpy.context.evaluated_depsgraph_get()
        sampled_set = set(sampled)
        animated_objects = [obj for obj in drawn if not _armature_driven(obj, armatures)]
        for frame in all_frames:
            scene.frame_set(frame)
            for index, effector in enumerate(effectors):
                positions[index].append(effector.world_position())
            for armature in armatures:
                for bone_name, rotation in _bone_rotations(armature).items():
                    label = bone_name if len(armatures) == 1 else "%s:%s" % (armature.name, bone_name)
                    rotation_tracks.setdefault(label, []).append(rotation)
            for obj in animated_objects:
                rotation_tracks.setdefault(obj.name, []).append(_object_rotation(obj))
            if frame in sampled_set:
                for obj in drawn:
                    evaluated = obj.evaluated_get(depsgraph)
                    matrix = evaluated.matrix_world
                    for corner in evaluated.bound_box:
                        bound_points.append(tuple(matrix @ Vector(corner)))
                if frame == sampled[0] and bound_points:
                    heights = [point[2] for point in bound_points]
                    character_height = max(max(heights) - min(heights), 1e-3)
        for points in positions:
            bound_points.extend(tuple(point) for point in points if point is not None)
        if not bound_points:
            return "Nothing to draw: no drawable objects or trail points (target=%r)." % (target,)
        if not drawn:
            heights = [point[2] for point in bound_points]
            character_height = max(max(heights) - min(heights), 1e-3)
    finally:
        scene.frame_set(saved_frame[0], subframe=saved_frame[1])

    point_cloud = np.array(bound_points, dtype=np.float64)
    view_frames = [ViewFrame(view, point_cloud, size) for view in views]

    renders = {}
    need_renders = bool(drawn) and bool(set(modes) & {"onion", "trails", "sheet"})
    if need_renders:
        renders = _render_samples(scene, drawn, sampled, view_frames, size)

    image_paths = []
    out = out or _default_out(armatures, drawn)
    out = bpy.path.abspath(out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)

    if "onion" in modes or "trails" in modes:
        panels = []
        label_scale = max(2, size // 170)
        for view_frame in view_frames:
            layers = []
            for frame in sampled:
                rgba = renders.get((frame, view_frame.name))
                if rgba is not None:
                    layers.append((frame, rgba[..., 3].copy(), rgba[..., :3].mean(axis=2)))
            panel = _compose_onion(layers, sampled, key_set, ghost_alpha, key_alpha, "onion" in modes, size)
            if "trails" in modes:
                _draw_trails(panel, view_frame, positions, all_frames)
            _draw_text(panel, view_frame.name, 3 * label_scale, 3 * label_scale, label_scale, (0.2, 0.2, 0.2), backdrop=1.0)
            panel[:, :2] = panel[:, -2:] = 0.6
            panel[:2] = panel[-2:] = 0.6
            panels.append(panel)
        image = np.concatenate(panels, axis=1)
        legend = _legend(image.shape[1], sampled, sorted(key_set), max(2, size // 200))
        image = np.concatenate([image, legend], axis=0)
        _save_png(image, out)
        image_paths.append(out)

    if "sheet" in modes and renders:
        sheet = _compose_sheet(renders, sampled, key_set, views, size)
        sheet_path = out if not image_paths else os.path.splitext(out)[0] + "_sheet.png"
        _save_png(sheet, sheet_path)
        image_paths.append(sheet_path)

    # Summary
    lines = [
        "Onion skin: modes %s | views %s | frames f%d-f%d, sampled %d: %s"
        % (", ".join(modes), ", ".join(views), sampled[0], sampled[-1], len(sampled), sampled),
        "Key poses (outlined): %s" % sorted(key_set),
        "Colour = time: blue (f%d) -> cyan -> yellow -> red (f%d). Grey = never moves. Trail dots = one per frame: "
        "wide gaps fast, bunched slow." % (sampled[0], sampled[-1]),
    ]
    lines.extend(notes)
    if stepped:
        lines.append("Stepped (CONSTANT) keys present: spikes on key frames are expected while blocking.")
    if effectors:
        lines.append("Trails (abrupt = speed changes >3x in one frame; a pop unless an intended snap or impact):")
        lines.extend("  " + line for line in _trail_summary(effectors, positions, all_frames, character_height))
        drift_lines = _foot_drift(
            effectors, positions, all_frames, character_height, plant_height, float(ground_speed), forward_vector
        )
        lines.extend("  " + line for line in drift_lines)
    else:
        lines.append("No trail effectors found; pass bones or trails.")
    angular = _angular_summary(rotation_tracks, all_frames)
    if angular:
        lines.append("Angular speed vs parent (spike = >3x the neighbouring frame):")
        lines.extend(angular)
    lines.append("Took %.1f s." % (time.time() - started))
    lines.extend("IMAGE: %s" % path for path in image_paths)
    return "\n".join(lines)


def _render_samples(scene, drawn, sampled, view_frames, size):
    """Workbench renders of every sampled frame from every view, as {(frame, view): rgba (top row first)}."""
    render = scene.render
    image_settings = render.image_settings
    shading = scene.display.shading
    saved = []
    saved += _snapshot(scene, ["camera"])
    saved += _snapshot(render, [
        "engine", "resolution_x", "resolution_y", "resolution_percentage", "pixel_aspect_x", "pixel_aspect_y",
        "film_transparent", "filepath", "use_border", "use_compositing", "use_sequencer", "dither_intensity",
        "use_freestyle", "use_stamp",
    ])
    saved += _snapshot(image_settings, ["media_type", "file_format", "color_mode", "color_depth", "compression"])
    saved += _snapshot(shading, [
        "light", "studio_light", "color_type", "single_color", "show_object_outline", "object_outline_color",
        "show_cavity", "show_shadows", "show_xray", "show_backface_culling", "show_specular_highlight",
        "use_dof",
    ])
    saved += _snapshot(scene.display, ["render_aa"])
    saved += _snapshot(scene.view_settings, ["view_transform", "look", "exposure", "gamma"])
    saved += _snapshot(scene.display_settings, ["display_device"])
    drawn_names = {obj.name for obj in drawn}
    render_visibility = [(obj, obj.hide_render) for obj in scene.objects]
    saved_frame = (scene.frame_current, scene.frame_subframe)

    camera_data = bpy.data.cameras.new("_onion_cam")
    camera_data.type = "ORTHO"
    camera = bpy.data.objects.new("_onion_cam", camera_data)
    scene.collection.objects.link(camera)
    folder = tempfile.mkdtemp(prefix="onion_")
    renders = {}
    try:
        for obj, _ in render_visibility:
            if obj.type in DRAWABLE_TYPES:
                obj.hide_render = obj.name not in drawn_names
        render.engine = "BLENDER_WORKBENCH"
        render.resolution_x = size
        render.resolution_y = size
        render.resolution_percentage = 100
        render.pixel_aspect_x = 1
        render.pixel_aspect_y = 1
        render.film_transparent = True
        render.use_border = False
        for flag in ("use_compositing", "use_sequencer", "use_freestyle", "use_stamp"):
            if hasattr(render, flag):
                setattr(render, flag, False)
        if hasattr(render, "dither_intensity"):
            render.dither_intensity = 0
        if hasattr(image_settings, "media_type"):
            image_settings.media_type = "IMAGE"
        image_settings.file_format = "PNG"
        image_settings.color_mode = "RGBA"
        image_settings.color_depth = "8"
        image_settings.compression = 0
        shading.light = "STUDIO"
        shading.color_type = "SINGLE"
        shading.single_color = (0.9, 0.9, 0.9)
        shading.show_object_outline = True
        shading.object_outline_color = (0.0, 0.0, 0.0)
        shading.show_cavity = False
        shading.show_shadows = False
        shading.show_xray = False
        shading.show_backface_culling = False
        if hasattr(scene.display, "render_aa"):
            scene.display.render_aa = "FXAA"
        scene.view_settings.view_transform = "Standard"
        scene.view_settings.look = "None"
        scene.view_settings.exposure = 0
        scene.view_settings.gamma = 1
        scene.camera = camera

        for frame in sampled:
            scene.frame_set(frame)
            for view_frame in view_frames:
                view_frame.place_camera(camera)
                path = os.path.join(folder, "%s_%05d.png" % (view_frame.name, frame))
                render.filepath = path
                bpy.ops.render.render(write_still=True)
                renders[(frame, view_frame.name)] = _load_render(path, size)
                os.remove(path)
    finally:
        for obj, hidden in render_visibility:
            if obj.hide_render != hidden:
                obj.hide_render = hidden
        _restore(saved)
        bpy.data.objects.remove(camera)
        bpy.data.cameras.remove(camera_data)
        scene.frame_set(saved_frame[0], subframe=saved_frame[1])
        try:
            os.rmdir(folder)
        except OSError:
            pass
    return renders


def _params_from_argv():
    """blender -b file.blend -P onion_skin.py -- '{"count": 24}'"""
    if "--" not in sys.argv:
        return {}
    extra = sys.argv[sys.argv.index("--") + 1:]
    if not extra:
        return {}
    return json.loads(" ".join(extra))


if __name__ == "__main__":
    print(build(**_params_from_argv()))
