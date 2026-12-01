"""
roblox_rig — build or check a Blender armature that matches a Roblox Motor6D rig (R6, R15 or custom).

description: action "build" creates an armature whose bones are named after each
  Motor6D's Part1 (root bone HumanoidRootPart), with every bone head at the joint
  pivot and every bone rest frame equal to the Motor6D C0 frame in world
  (Roblox (x, y, z) -> Blender (x, -z, y); 1 Blender unit = 1 stud), plus one
  block mesh per part, bone-parented and named after the part. A pose keyed on
  this rig exports with blender_export_animation and imports with
  roblox_import_animation space "bone" as the same Motor6D.Transform values, and
  library poses (Joints) map 1:1 onto the bones' pose. The character faces +Y
  (Roblox -Z) and character-right is +X, so Blender's front view shows its back.
  action "check" inspects an existing armature and reports, per expected joint,
  whether the bone exists, has the right parent, and how far its pivot (studs)
  and rest orientation (degrees) are from the Roblox joint frame, so you know if
  export with space "bone" is exact and what to fix if it is not.
  The joint tables are data: pass `joints` in the same shape to build or check
  any other Motor6D rig.
tags: [rig, roblox, r6, r15, animation, check, setup]
params:
  action:   "build" | "check" (default "build")
  kind:     "R6" | "R15" (default "R6"; check guesses from the bone names when omitted)
  name:     armature object name for build (default "<kind>Rig")
  location: [x, y, z] ground point under the rig, Blender units (default [0, 0, 0])
  armature: armature object to check (default: the only armature in the scene)
  joints:   custom rig table, same shape as R6_RIG / R15_RIG below:
            {"rig": str, "root": part name, "rootHeight": studs above ground,
             "parts": {part: [x, y, z] size},
             "joints": [{"joint": Motor6D name, "part0": str, "part1": str,
                         "c0": [12 CFrame components], "c1": [12 components]}]}
            A bare list of joint dicts also works (sizes default to 1x1x1).
  replace:  bool, build only: delete an existing object called `name` (and its
            bone-parented children) first (default false)
  face:     bool, build only: add a dark face plate on the Head's front (default true)
  tolerance_studs / tolerance_degrees: check thresholds (default 0.01 / 0.5)

CFrame components are Roblox's CFrame:GetComponents() order:
x, y, z, R00, R01, R02, R10, R11, R12, R20, R21, R22 (studs, row-major rotation).
Does not change scene settings (frame rate is only reported; author at 60 fps).
"""
import math

import bpy
from mathutils import Matrix, Vector

SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["build", "check"], "default": "build"},
        "kind": {"type": "string", "enum": ["R6", "R15"]},
        "name": {"type": "string"},
        "location": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
        "armature": {"type": "string"},
        "joints": {"type": ["object", "array"]},
        "replace": {"type": "boolean", "default": False},
        "face": {"type": "boolean", "default": True},
        "tolerance_studs": {"type": "number", "default": 0.01},
        "tolerance_degrees": {"type": "number", "default": 0.5},
    },
}

# ---------------------------------------------------------------- rig tables

_IDENTITY_ROTATION = [1, 0, 0, 0, 1, 0, 0, 0, 1]

# Default R6 rig (Roblox character model). C0/C1 carry the well-known 90 degree rotations.
_R6_ROOT_ROTATION = [-1, 0, 0, 0, 0, 1, 0, 1, 0]
_R6_RIGHT_ROTATION = [0, 0, 1, 0, 1, 0, -1, 0, 0]
_R6_LEFT_ROTATION = [0, 0, -1, 0, 1, 0, 1, 0, 0]

R6_RIG = {
    "rig": "R6",
    "root": "HumanoidRootPart",
    "rootHeight": 3.0,
    "parts": {
        "HumanoidRootPart": [2, 2, 1],
        "Torso": [2, 2, 1],
        "Head": [2, 1, 1],
        "Left Arm": [1, 2, 1],
        "Right Arm": [1, 2, 1],
        "Left Leg": [1, 2, 1],
        "Right Leg": [1, 2, 1],
    },
    "joints": [
        {"joint": "RootJoint", "part0": "HumanoidRootPart", "part1": "Torso",
         "c0": [0, 0, 0] + _R6_ROOT_ROTATION, "c1": [0, 0, 0] + _R6_ROOT_ROTATION},
        {"joint": "Neck", "part0": "Torso", "part1": "Head",
         "c0": [0, 1, 0] + _R6_ROOT_ROTATION, "c1": [0, -0.5, 0] + _R6_ROOT_ROTATION},
        {"joint": "Right Shoulder", "part0": "Torso", "part1": "Right Arm",
         "c0": [1, 0.5, 0] + _R6_RIGHT_ROTATION, "c1": [-0.5, 0.5, 0] + _R6_RIGHT_ROTATION},
        {"joint": "Left Shoulder", "part0": "Torso", "part1": "Left Arm",
         "c0": [-1, 0.5, 0] + _R6_LEFT_ROTATION, "c1": [0.5, 0.5, 0] + _R6_LEFT_ROTATION},
        {"joint": "Right Hip", "part0": "Torso", "part1": "Right Leg",
         "c0": [1, -1, 0] + _R6_RIGHT_ROTATION, "c1": [0.5, 1, 0] + _R6_RIGHT_ROTATION},
        {"joint": "Left Hip", "part0": "Torso", "part1": "Left Leg",
         "c0": [-1, -1, 0] + _R6_LEFT_ROTATION, "c1": [-0.5, 1, 0] + _R6_LEFT_ROTATION},
    ],
}


def _r15_joint(joint, part0, part1, c0_position, c1_position):
    return {
        "joint": joint,
        "part0": part0,
        "part1": part1,
        "c0": list(c0_position) + _IDENTITY_ROTATION,
        "c1": list(c1_position) + _IDENTITY_ROTATION,
    }


# Default blocky R15 rig (Rig Builder "Block"): unrotated C0/C1 at the rig attachments.
R15_RIG = {
    "rig": "R15",
    "root": "HumanoidRootPart",
    "rootHeight": 3.0,
    "parts": {
        "HumanoidRootPart": [2, 2, 1],
        "LowerTorso": [2, 0.4, 1],
        "UpperTorso": [2, 1.6, 1],
        "Head": [2, 1, 1],
        "LeftUpperArm": [1, 1.169, 1],
        "LeftLowerArm": [1, 1.052, 1],
        "LeftHand": [1, 0.3, 1],
        "RightUpperArm": [1, 1.169, 1],
        "RightLowerArm": [1, 1.052, 1],
        "RightHand": [1, 0.3, 1],
        "LeftUpperLeg": [1, 1.217, 1],
        "LeftLowerLeg": [1, 1.193, 1],
        "LeftFoot": [1, 0.3, 1],
        "RightUpperLeg": [1, 1.217, 1],
        "RightLowerLeg": [1, 1.193, 1],
        "RightFoot": [1, 0.3, 1],
    },
    "joints": [
        _r15_joint("Root", "HumanoidRootPart", "LowerTorso", (0, -1, 0), (0, -0.2, 0)),
        _r15_joint("Waist", "LowerTorso", "UpperTorso", (0, 0.2, 0), (0, -0.8, 0)),
        _r15_joint("Neck", "UpperTorso", "Head", (0, 0.8, 0), (0, -0.5, 0)),
        _r15_joint("LeftShoulder", "UpperTorso", "LeftUpperArm", (-1, 0.563, 0), (0.5, 0.392, 0)),
        _r15_joint("LeftElbow", "LeftUpperArm", "LeftLowerArm", (0, -0.334, 0), (0, 0.259, 0)),
        _r15_joint("LeftWrist", "LeftLowerArm", "LeftHand", (0, -0.501, 0), (0, 0.125, 0)),
        _r15_joint("RightShoulder", "UpperTorso", "RightUpperArm", (1, 0.563, 0), (-0.5, 0.392, 0)),
        _r15_joint("RightElbow", "RightUpperArm", "RightLowerArm", (0, -0.334, 0), (0, 0.259, 0)),
        _r15_joint("RightWrist", "RightLowerArm", "RightHand", (0, -0.501, 0), (0, 0.125, 0)),
        _r15_joint("LeftHip", "LowerTorso", "LeftUpperLeg", (-0.5, -0.2, 0), (0, 0.421, 0)),
        _r15_joint("LeftKnee", "LeftUpperLeg", "LeftLowerLeg", (0, -0.401, 0), (0, 0.379, 0)),
        _r15_joint("LeftAnkle", "LeftLowerLeg", "LeftFoot", (0, -0.547, 0), (0, 0.1, 0)),
        _r15_joint("RightHip", "LowerTorso", "RightUpperLeg", (0.5, -0.2, 0), (0, 0.421, 0)),
        _r15_joint("RightKnee", "RightUpperLeg", "RightLowerLeg", (0, -0.401, 0), (0, 0.379, 0)),
        _r15_joint("RightAnkle", "RightLowerLeg", "RightFoot", (0, -0.547, 0), (0, 0.1, 0)),
    ],
}

RIGS = {"R6": R6_RIG, "R15": R15_RIG}

# Roblox (x, y, z) -> Blender (x, -z, y). The inverse of the exporter's to_roblox.
ROBLOX_TO_BLENDER = Matrix((
    (1, 0, 0, 0),
    (0, 0, -1, 0),
    (0, 1, 0, 0),
    (0, 0, 0, 1),
))

# Viewport/workbench colours per part (RGBA), matched by substring of the part name.
_PART_COLOURS = [
    ("HumanoidRootPart", (0.6, 0.6, 0.6, 0.25)),
    ("Head", (0.96, 0.8, 0.3, 1.0)),
    ("Hand", (0.96, 0.8, 0.3, 1.0)),
    ("Arm", (0.96, 0.8, 0.3, 1.0)),
    ("Torso", (0.2, 0.45, 0.85, 1.0)),
    ("Leg", (0.35, 0.65, 0.3, 1.0)),
    ("Foot", (0.35, 0.65, 0.3, 1.0)),
]
_FACE_COLOUR = (0.08, 0.08, 0.1, 1.0)
_DEFAULT_COLOUR = (0.8, 0.8, 0.8, 1.0)


# ---------------------------------------------------------------- shared math (also used by pose_tools)

def cframe_to_matrix(components):
    """12 CFrame components (x, y, z, R00..R22) -> 4x4 Matrix in Roblox axes."""
    x, y, z = components[0], components[1], components[2]
    r = components[3:12]
    return Matrix((
        (r[0], r[1], r[2], x),
        (r[3], r[4], r[5], y),
        (r[6], r[7], r[8], z),
        (0, 0, 0, 1),
    ))


def matrix_to_cframe(matrix):
    """4x4 Matrix (rotation normalized) -> 12 CFrame components."""
    rotation = matrix.to_3x3().normalized()
    position = matrix.to_translation()
    components = [position.x, position.y, position.z]
    for row in range(3):
        for column in range(3):
            components.append(rotation[row][column])
    return components


def roblox_to_blender(matrix):
    """A Roblox-space frame (joint or part CFrame) -> the Blender armature-space matrix of C4."""
    return ROBLOX_TO_BLENDER @ matrix


def rotation_difference_degrees(matrix_a, matrix_b):
    """Angle in degrees of the rotation taking frame a to frame b."""
    rotation_a = matrix_a.to_3x3().normalized().to_quaternion()
    rotation_b = matrix_b.to_3x3().normalized().to_quaternion()
    return math.degrees(rotation_a.rotation_difference(rotation_b).angle)


def armature_meters(armature_object, scene=None):
    """Studs per armature data unit, exactly as the exporter computes it."""
    scene = scene or bpy.context.scene
    scale = armature_object.matrix_world.to_scale()
    return (abs(scale.x) + abs(scale.y) + abs(scale.z)) / 3.0 * scene.unit_settings.scale_length


# ---------------------------------------------------------------- rig table helpers

def normalize_rig(kind="R6", joints=None):
    """Return a full rig table from a kind name or a custom `joints` param."""
    if joints is None:
        if kind not in RIGS:
            raise ValueError("kind must be one of %s, or pass a joints table." % ", ".join(RIGS))
        return RIGS[kind]
    if isinstance(joints, list):
        joints = {"joints": joints}
    if not isinstance(joints, dict) or not isinstance(joints.get("joints"), list) or not joints["joints"]:
        raise ValueError("joints must be a rig table {rig, root, rootHeight, parts, joints: [...]} or a list of joint dicts.")
    part1_names = set()
    for joint in joints["joints"]:
        for field in ("part0", "part1", "c0", "c1"):
            if field not in joint:
                raise ValueError("joint %r is missing %r." % (joint.get("joint", joint.get("part1")), field))
        if len(joint["c0"]) != 12 or len(joint["c1"]) != 12:
            raise ValueError("joint %r: c0 and c1 need 12 CFrame components." % joint.get("part1"))
        part1_names.add(joint["part1"])
    roots = [joint["part0"] for joint in joints["joints"] if joint["part0"] not in part1_names]
    root = joints.get("root") or (roots[0] if roots else None)
    if root is None:
        raise ValueError("The joint table has a cycle; set root.")
    parts = dict(joints.get("parts") or {})
    for joint in joints["joints"]:
        parts.setdefault(joint["part0"], [1, 1, 1])
        parts.setdefault(joint["part1"], [1, 1, 1])
    return {
        "rig": joints.get("rig", "Custom"),
        "root": root,
        "rootHeight": float(joints.get("rootHeight", 0.0)),
        "parts": parts,
        "joints": joints["joints"],
    }


def ordered_joints(rig):
    """Joints sorted parent-first so every Part0 is placed before its Part1."""
    placed = {rig["root"]}
    remaining = list(rig["joints"])
    ordered = []
    while remaining:
        progress = False
        for joint in list(remaining):
            if joint["part0"] in placed:
                ordered.append(joint)
                placed.add(joint["part1"])
                remaining.remove(joint)
                progress = True
        if not progress:
            names = ", ".join(joint["part1"] for joint in remaining)
            raise ValueError("Joints not connected to root %s: %s" % (rig["root"], names))
    return ordered


def rig_frames(rig):
    """Rest frames in Roblox space with the root part at (0, rootHeight, 0).

    Returns (part_frames, joint_frames): part CFrames per part name, and per
    bone name (Part1, plus the root) the frame its bone must have: Part0 * C0
    for a joint, the part CFrame for the root.
    """
    root_frame = Matrix.Translation((0, rig["rootHeight"], 0))
    part_frames = {rig["root"]: root_frame}
    joint_frames = {rig["root"]: root_frame}
    for joint in ordered_joints(rig):
        c0 = cframe_to_matrix(joint["c0"])
        c1 = cframe_to_matrix(joint["c1"])
        joint_frame = part_frames[joint["part0"]] @ c0
        joint_frames[joint["part1"]] = joint_frame
        part_frames[joint["part1"]] = joint_frame @ c1.inverted()
    return part_frames, joint_frames


def guess_kind(bone_names):
    names = set(bone_names)
    if "UpperTorso" in names or "LowerTorso" in names:
        return "R15"
    return "R6"


# ---------------------------------------------------------------- build

def _colour_for(part_name):
    for key, colour in _PART_COLOURS:
        if key in part_name:
            return colour
    return _DEFAULT_COLOUR


def _material(name, colour):
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    material.diffuse_color = colour
    return material


def _box_mesh(mesh_name, size, center=(0.0, 0.0, 0.0)):
    """A box mesh with its vertices in part-local Roblox axes (the object matrix converts to Blender)."""
    half_x, half_y, half_z = size[0] / 2.0, size[1] / 2.0, size[2] / 2.0
    cx, cy, cz = center
    vertices = []
    for sign_x in (-1, 1):
        for sign_y in (-1, 1):
            for sign_z in (-1, 1):
                vertices.append((cx + sign_x * half_x, cy + sign_y * half_y, cz + sign_z * half_z))
    faces = [
        (0, 1, 3, 2),  # -X
        (4, 6, 7, 5),  # +X
        (0, 4, 5, 1),  # -Y
        (2, 3, 7, 6),  # +Y
        (0, 2, 6, 4),  # -Z
        (1, 5, 7, 3),  # +Z
    ]
    mesh = bpy.data.meshes.new(mesh_name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    return mesh


def _remove_object_tree(obj):
    for child in list(obj.children):
        _remove_object_tree(child)
    data = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if data is not None and data.users == 0:
        if isinstance(data, bpy.types.Mesh):
            bpy.data.meshes.remove(data)
        elif isinstance(data, bpy.types.Armature):
            bpy.data.armatures.remove(data)


def _parent_to_bone(obj, armature_object, bone_name, world_matrix):
    """Bone-parent obj and place it at world_matrix while the armature is at rest."""
    bone = armature_object.data.bones[bone_name]
    obj.parent = armature_object
    obj.parent_type = "BONE"
    obj.parent_bone = bone_name
    obj.matrix_parent_inverse = Matrix.Identity(4)
    # Bone parenting attaches to the bone tail.
    parent_matrix = armature_object.matrix_world @ bone.matrix_local @ Matrix.Translation((0, bone.length, 0))
    obj.matrix_basis = parent_matrix.inverted() @ world_matrix


def _build(kind, name, location, joints, replace, face):
    rig = normalize_rig(kind, joints)
    name = name or "%sRig" % rig["rig"]
    scene = bpy.context.scene
    existing = bpy.data.objects.get(name)
    if existing is not None:
        if not replace:
            return "An object named %r already exists. Pass replace=true to rebuild it, or another name." % name
        _remove_object_tree(existing)

    part_frames, joint_frames = rig_frames(rig)
    parent_of = {joint["part1"]: joint["part0"] for joint in rig["joints"]}
    joint_name_of = {joint["part1"]: joint.get("joint", joint["part1"]) for joint in rig["joints"]}

    collection = bpy.data.collections.get(name)
    if collection is None:
        collection = bpy.data.collections.new(name)
    if collection.name not in scene.collection.children:
        scene.collection.children.link(collection)

    armature_data = bpy.data.armatures.new(name)
    armature_data.display_type = "STICK"
    armature_object = bpy.data.objects.new(name, armature_data)
    armature_object.show_in_front = True
    armature_object.location = Vector(location)
    collection.objects.link(armature_object)
    armature_object["unify_rig"] = rig["rig"]
    armature_object["unify_forward"] = "+Y"

    view_layer = bpy.context.view_layer
    previous_active = view_layer.objects.active
    previous_selection = [obj for obj in view_layer.objects if obj.select_get()]
    previous_mode = bpy.context.object.mode if bpy.context.object else "OBJECT"
    if previous_mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    view_layer.objects.active = armature_object
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        edit_bones = armature_data.edit_bones
        bone_order = [rig["root"]] + [joint["part1"] for joint in ordered_joints(rig)]
        for bone_name in bone_order:
            edit_bone = edit_bones.new(bone_name)
            part_size = rig["parts"].get(bone_name, [1, 1, 1])
            edit_bone.head = (0.0, 0.0, 0.0)
            edit_bone.tail = (0.0, max(0.2, min(part_size) * 0.5), 0.0)
            edit_bone.matrix = roblox_to_blender(joint_frames[bone_name])
            parent_name = parent_of.get(bone_name)
            if parent_name:
                edit_bone.parent = edit_bones[parent_name]
                edit_bone.use_connect = False
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")

    for pose_bone in armature_object.pose.bones:
        pose_bone.rotation_mode = "QUATERNION"

    view_layer.update()
    for part_name, part_frame in part_frames.items():
        size = rig["parts"].get(part_name, [1, 1, 1])
        mesh = _box_mesh(part_name, size)
        mesh.materials.append(_material("Roblox " + part_name, _colour_for(part_name)))
        part_object = bpy.data.objects.new(part_name, mesh)
        part_object.color = _colour_for(part_name)
        collection.objects.link(part_object)
        _parent_to_bone(part_object, armature_object, part_name, armature_object.matrix_world @ roblox_to_blender(part_frame))
        if part_name == rig["root"]:
            part_object.display_type = "WIRE"
            part_object.hide_render = True

    if face and "Head" in part_frames:
        head_size = rig["parts"].get("Head", [2, 1, 1])
        # Roblox faces -Z: a thin dark plate just in front of the head's front face.
        plate_size = (head_size[0] * 0.5, head_size[1] * 0.35, 0.04)
        plate_center = (0.0, head_size[1] * 0.05, -head_size[2] / 2.0 - 0.02)
        face_mesh = _box_mesh("Head Face", plate_size, plate_center)
        face_mesh.materials.append(_material("Roblox Face", _FACE_COLOUR))
        face_object = bpy.data.objects.new("Head Face", face_mesh)
        face_object.color = _FACE_COLOUR
        collection.objects.link(face_object)
        _parent_to_bone(face_object, armature_object, "Head", armature_object.matrix_world @ roblox_to_blender(part_frames["Head"]))

    for obj in view_layer.objects:
        obj.select_set(obj in previous_selection)
    view_layer.objects.active = previous_active

    fps = scene.render.fps / scene.render.fps_base
    lines = [
        "Built %s rig %r: %d bones, %d part meshes in collection %r." % (rig["rig"], armature_object.name, len(armature_data.bones), len(part_frames), collection.name),
        "Root bone %s at %s (Blender), ground point %s. Character faces +Y (Roblox -Z), character-right is +X; front view (numpad 1) shows the back, use ctrl+numpad 1." % (
            rig["root"], tuple(round(v, 3) for v in armature_object.matrix_world @ armature_data.bones[rig["root"]].head_local), tuple(location)),
        "Bones = Motor6D Part1 names: %s." % ", ".join("%s (%s)" % (part, joint_name_of[part]) for part in bone_order[1:]),
        "Export with blender_export_animation, import with roblox_import_animation space \"bone\", studsPerMeter 1.",
        "Scene frame rate is %g fps%s." % (fps, "" if abs(fps - 60) < 1e-6 else " (Roblox work is usually authored at 60 fps; not changed)"),
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------- check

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


def _similar_bone(bones, wanted):
    """A bone whose name matches ignoring case, spaces, dots and underscores."""
    def squash(text):
        return "".join(ch for ch in text.lower() if ch.isalnum())
    target = squash(wanted)
    for bone in bones:
        if squash(bone.name) == target:
            return bone.name
    return None


def _check(armature_name, kind, joints, tolerance_studs, tolerance_degrees):
    armature_object = _find_armature(armature_name)
    bones = armature_object.data.bones
    if joints is None and kind is None:
        kind = armature_object.get("unify_rig") if armature_object.get("unify_rig") in RIGS else guess_kind(bone.name for bone in bones)
    rig = normalize_rig(kind or "R6", joints)
    meters = armature_meters(armature_object)
    _, joint_frames = rig_frames(rig)
    expected_parent = {joint["part1"]: joint["part0"] for joint in rig["joints"]}
    joint_name_of = {joint["part1"]: joint.get("joint", joint["part1"]) for joint in rig["joints"]}

    root_bone = bones.get(rig["root"])
    lines = ["Check %r against the %s rig (%d joints), %g studs per Blender unit:" % (armature_object.name, rig["rig"], len(rig["joints"]), meters)]
    problems = []
    orientation_problems = []
    pivot_problems = []

    def armature_frame(bone):
        matrix = bone.matrix_local.copy()
        matrix.translation = matrix.translation * meters
        return matrix

    if root_bone is None:
        problems.append("missing root bone %s" % rig["root"])
        lines.append("  %-18s MISSING root bone%s" % (rig["root"], _hint_similar(bones, rig["root"])))
    else:
        expected_root = roblox_to_blender(joint_frames[rig["root"]])
        world_rotation = armature_object.matrix_world.to_3x3().normalized() @ root_bone.matrix_local.to_3x3().normalized()
        facing_error = rotation_difference_degrees(expected_root, world_rotation.to_4x4())
        root_note = "ok" if facing_error <= tolerance_degrees else "rotated %.1f deg from the Roblox frame in world (affects only facing and space \"world\"; space \"bone\" is unaffected)" % facing_error
        lines.append("  %-18s root: %s" % (rig["root"], root_note))

    for joint in ordered_joints(rig):
        part = joint["part1"]
        bone = bones.get(part)
        label = "%s (%s)" % (part, joint_name_of[part])
        if bone is None:
            problems.append("missing bone %s" % part)
            lines.append("  %-30s MISSING%s" % (label, _hint_similar(bones, part)))
            continue
        status = []
        parent_name = bone.parent.name if bone.parent else None
        if parent_name != expected_parent[part]:
            problems.append("%s parent is %s, expected %s" % (part, parent_name, expected_parent[part]))
            status.append("parent %s (expected %s)" % (parent_name, expected_parent[part]))
        # Relative to the bone parent's expected frame: what export with space "bone" depends on.
        expected_parent_frame = joint_frames[expected_parent[part]]
        expected_relative = expected_parent_frame.inverted() @ joint_frames[part]
        if bone.parent is not None:
            actual_relative = armature_frame(bone.parent).inverted() @ armature_frame(bone)
        else:
            actual_relative = armature_frame(bone)
        # Relative to the root bone: where the pivot and frame sit in the character.
        expected_from_root = joint_frames[rig["root"]].inverted() @ joint_frames[part]
        actual_from_root = (armature_frame(root_bone).inverted() @ armature_frame(bone)) if root_bone else actual_relative
        orientation_error = rotation_difference_degrees(expected_relative, actual_relative)
        pivot_error = (expected_from_root.translation - actual_from_root.translation).length
        orientation_from_root = rotation_difference_degrees(expected_from_root, actual_from_root)
        if orientation_error > tolerance_degrees or orientation_from_root > tolerance_degrees:
            orientation_problems.append(part)
            status.append("rest orientation off %.2f deg (vs parent) / %.2f deg (vs root)" % (orientation_error, orientation_from_root))
        if pivot_error > tolerance_studs:
            pivot_problems.append(part)
            # Both frames are root-relative, so the Blender axis change cancels: these are Roblox studs.
            status.append("pivot off %.3f studs (at %s, expected %s, Roblox studs from the root)" % (
                pivot_error,
                _fmt_vector(actual_from_root.translation),
                _fmt_vector(expected_from_root.translation)))
        if not status:
            status.append("ok (%.3f deg, %.4f studs)" % (max(orientation_error, orientation_from_root), pivot_error))
        lines.append("  %-30s %s" % (label, "; ".join(status)))

    expected_names = {rig["root"]} | set(expected_parent)
    extra = [bone.name for bone in bones if bone.name not in expected_names]
    if extra:
        lines.append("  Extra bones (exported as Poses with no matching Motor6D; harmless unless you key them): %s" % ", ".join(extra))

    if not problems and not orientation_problems and not pivot_problems:
        lines.append("VERDICT: matches. Export with space \"bone\" (studsPerMeter %g) plays the same pose on a stock %s rig, and library poses load 1:1." % (1.0, rig["rig"]))
    else:
        lines.append("VERDICT: does not match.")
        if problems:
            lines.append("  Names/parents: rename bones to the Motor6D Part1 names and parent them as listed, or pass roblox_import_animation a rename map (bone -> Part1); Poses must nest Part0 > Part1.")
        if orientation_problems:
            lines.append("  Orientation (%s): space \"bone\" writes each bone's local rotation as Motor6D.Transform, so these joints will rotate about the wrong axes in Roblox. Fix: build a conformant rig (roblox_rig build) and transfer the motion (copy-rotation constraints + bake), or set each bad bone's edit matrix to the expected frame before animating." % ", ".join(orientation_problems))
        if pivot_problems and not orientation_problems:
            lines.append("  Pivots only (%s): rotations still export correctly (Transform is pivot-independent), but Blender previews these limbs swinging about a different point than Roblox does. Move the bone heads to the listed pivots to make the preview honest." % ", ".join(pivot_problems))
        elif pivot_problems:
            lines.append("  Pivots also off (%s): move the bone heads to the listed pivots." % ", ".join(pivot_problems))
    return "\n".join(lines)


def _fmt_vector(vector):
    return "(%.3f, %.3f, %.3f)" % (vector.x, vector.y, vector.z)


def _hint_similar(bones, wanted):
    similar = _similar_bone(bones, wanted)
    return " (found %r: rename it)" % similar if similar else ""


# ---------------------------------------------------------------- entry point

def build(action="build", kind=None, name=None, location=(0.0, 0.0, 0.0), armature=None, joints=None,
          replace=False, face=True, tolerance_studs=0.01, tolerance_degrees=0.5):
    if action == "build":
        return _build(kind or "R6", name, location, joints, replace, face)
    if action == "check":
        return _check(armature, kind, joints, tolerance_studs, tolerance_degrees)
    return "Unknown action %r; use build or check." % action


if __name__ == "__main__":
    print(build())
