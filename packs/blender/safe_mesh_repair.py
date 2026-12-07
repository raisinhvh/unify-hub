"""safe_mesh_repair - Preview bounded mesh cleanup before applying.
description: Use native BMesh to weld nearby vertices and recalculate face winding on a local mesh copy. Dry run by default; report topology changes and refuse excessive vertex loss.
tags: mesh, repair, topology, validation, cleanup
"""
import math
import json

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["object"],
    "properties": {
        "object": {"type": "string"},
        "weld_distance": {"type": "number", "minimum": 0, "maximum": 0.01},
        "recalculate_normals": {"type": "boolean"},
        "max_vertex_loss_fraction": {"type": "number", "minimum": 0, "maximum": 1},
        "dry_run": {"type": "boolean"},
    },
}

def check_budget(before, after, fraction):
    if not math.isfinite(fraction) or not 0 <= fraction <= 1:
        raise ValueError("Vertex loss fraction must be in [0,1]")
    if after < before * (1-fraction)-1e-9:
        raise ValueError("Cleanup exceeds permitted vertex loss")

def build(**params):
    import bpy
    import bmesh
    if bpy.context.mode != "OBJECT":
        raise ValueError("Repair requires Object Mode")
    obj = bpy.context.scene.objects.get(params["object"])
    if obj is None or obj.type != "MESH" or obj.library or obj.override_library:
        raise ValueError("Target must be a local mesh")
    mesh = obj.data
    if mesh.library or mesh.users != 1 or mesh.shape_keys or obj.vertex_groups or obj.modifiers or obj.animation_data or mesh.animation_data:
        raise ValueError("Only unshared static meshes without shape keys, groups or modifiers are supported")
    if mesh.uv_layers or mesh.color_attributes or mesh.has_custom_normals:
        raise ValueError("Mesh contains UVs, colors or custom normals; cleanup would risk losing authored data")
    # Refuse custom attributes (including authored edge/face metadata).
    allowed = {"position", ".edge_verts", ".corner_vert", ".corner_edge", ".select_vert", ".select_edge", ".select_poly", "material_index"}
    if any(a.name not in allowed for a in mesh.attributes):
        raise ValueError("Mesh contains attributes not supported by this repair")
    distance = float(params.get("weld_distance",0))
    fraction = float(params.get("max_vertex_loss_fraction",.05))
    if not math.isfinite(distance) or not 0 <= distance <= .01:
        raise ValueError("Weld distance must be in [0,.01] local units")
    check_budget(0,0,fraction)
    bm = bmesh.new()
    copy = None
    try:
        bm.from_mesh(mesh)
        def stats():
            return {"vertices":len(bm.verts),"edges":len(bm.edges),"faces":len(bm.faces),
                    "boundary_edges":sum(e.is_boundary for e in bm.edges),
                    "nonmanifold_edges":sum(not e.is_manifold for e in bm.edges)}
        before = stats()
        if distance:
            bmesh.ops.remove_doubles(bm,verts=list(bm.verts),dist=distance)
        if params.get("recalculate_normals",True):
            bmesh.ops.recalc_face_normals(bm,faces=list(bm.faces))
        after = stats()
        check_budget(before["vertices"],after["vertices"],fraction)
        if after["faces"] < before["faces"]:
            raise ValueError("Cleanup would remove faces; inspect manually")
        dry = params.get("dry_run",True)
        if not dry:
            copy = mesh.copy()
            bm.to_mesh(copy)
            if copy.validate(verbose=False):
                raise ValueError("Cleanup produced invalid mesh")
            copy.update()
            obj.data = copy
            copy = None
        return json.dumps({"applied":not dry,"before":before,"after":after,
                           "note":"Normals on open surfaces are not guaranteed outward; original mesh retained after apply."})
    finally:
        bm.free()
        if copy is not None and copy.users == 0:
            bpy.data.meshes.remove(copy)
