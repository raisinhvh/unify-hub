"""pbr_material - Apply a predictable physically based material in one call.
description: Create a named material with base color, roughness, metalness and optional transmission. No generated shader graphs or external textures.
tags: material, shader, pbr, appearance, rendering
"""
import math
import json

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["name", "objects", "color"],
    "properties": {
        "name": {"type": "string"},
        "objects": {"type": "array", "items": {"type": "string"}},
        "color": {"type": "array", "items": {"type": "number"}},
        "roughness": {"type": "number", "minimum": 0, "maximum": 1},
        "metallic": {"type": "number", "minimum": 0, "maximum": 1},
        "transmission": {"type": "number", "minimum": 0, "maximum": 1},
    },
}

def unit(value):
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Expected a finite number in [0,1]")
    return value

def linear_channel(c):
    c = unit(c)
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

def settings(color, roughness=.5, metallic=0, transmission=0):
    if not isinstance(color,(tuple,list)) or len(color) != 3:
        raise ValueError("color must contain three sRGB channels")
    return tuple(linear_channel(c) for c in color)+(1.0,), unit(roughness),unit(metallic),unit(transmission)

def build(**params):
    import bpy
    if bpy.context.mode != "OBJECT":
        raise ValueError("Material assignment requires Object Mode")
    name = params["name"]
    if not isinstance(name,str) or not name.strip() or bpy.data.materials.get(name):
        raise ValueError("Choose a unique material name; existing materials are never overwritten")
    rgba,r,m,t = settings(params["color"],params.get("roughness",.5),params.get("metallic",0),params.get("transmission",0))
    names = params["objects"]
    if not isinstance(names,list) or not 1 <= len(names) <= 200 or len(set(names)) != len(names):
        raise ValueError("Supply 1–200 distinct mesh object names")
    objects = [bpy.context.scene.objects.get(n) for n in names]
    for obj in objects:
        if obj is None or obj.type != "MESH" or obj.library or obj.override_library or obj.data.library or obj.data.users != 1:
            raise ValueError("Only local single-user mesh objects supported")
        if len(obj.material_slots) > 1:
            raise ValueError("Multi-slot meshes are not supported; preserve existing face assignments")
        if len(obj.material_slots) and obj.material_slots[0].link != "DATA":
            raise ValueError("Object-linked material slots are not supported")
    mat = bpy.data.materials.new(name)
    changed = []
    try:
        mat.use_nodes = True
        mat.diffuse_color = rgba
        mat.roughness = r
        mat.metallic = m
        node = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        node.inputs["Base Color"].default_value = rgba
        node.inputs["Roughness"].default_value = r
        node.inputs["Metallic"].default_value = m
        socket = node.inputs.get("Transmission Weight")
        if socket is None:
            socket = node.inputs.get("Transmission")
        if socket is not None:
            socket.default_value = t
        elif t:
            raise ValueError("Transmission unsupported in this Blender version")
        for obj in objects:
            slots = obj.data.materials
            old = slots[0] if len(slots) else None
            had_slot = bool(len(slots))
            if had_slot:
                slots[0] = mat
            else:
                slots.append(mat)
            changed.append((obj,had_slot,old))
    except BaseException:
        for obj,had_slot,old in reversed(changed):
            if had_slot:
                obj.data.materials[0] = old
            else:
                obj.data.materials.pop(index=0)
        if mat.users == 0:
            bpy.data.materials.remove(mat)
        raise
    return json.dumps({"material":mat.name,"objects":names,"roughness":r,"metallic":m,"transmission":t})
