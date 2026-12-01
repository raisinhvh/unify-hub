"""
game_ready_cleanup — audit and clean meshes for Roblox export.

description: Applies scale/rotation, merges duplicate vertices, removes loose
  geometry, recalculates normals outward, drops unused material slots and
  optionally triangulates the named meshes. Always reports per object:
  triangles (against max_tris), n-gons, non-manifold edges, UV presence and
  count, unused/removed material slots, and origin location. Use report_only
  to inspect a model without changing it, then run it again for the real
  cleanup. Names in, names out; nothing depends on the selection.
tags: [roblox, cleanup, export, audit, optimization]
params:
  objects:        list[str], mesh object names
  merge_distance: float, merge-by-distance threshold in object units (default 0.0001)
  apply_transforms: bool, apply scale and rotation (default True)
  triangulate:    bool, triangulate all faces (default False)
  max_tris:       int or null, per-object triangle budget to report against (default null)
  fix_normals:    bool, recalculate face normals outward (default True)
  remove_unused_materials: bool, drop material slots no face uses (default True)
  report_only:    bool, change nothing; only report (default False)
"""
SCHEMA = {
    "type": "object",
    "properties": {
        "objects": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        "merge_distance": {"type": "number", "minimum": 0, "default": 0.0001},
        "apply_transforms": {"type": "boolean", "default": True},
        "triangulate": {"type": "boolean", "default": False},
        "max_tris": {"type": ["integer", "null"], "minimum": 0},
        "fix_normals": {"type": "boolean", "default": True},
        "remove_unused_materials": {"type": "boolean", "default": True},
        "report_only": {"type": "boolean", "default": False},
    },
    "required": ["objects"],
}

import bmesh
import bpy
from mathutils import Matrix, Vector


def _basis_is_identity(obj):
    m = obj.matrix_basis.to_3x3()
    return all(abs(m[i][j] - (1.0 if i == j else 0.0)) < 1e-7 for i in range(3) for j in range(3))


def _apply_scale_rotation(obj):
    """Apply the object's local rotation and scale into the mesh, keep location."""
    if _basis_is_identity(obj):
        return False
    mb = obj.matrix_basis
    loc, rot, scale = mb.decompose()
    rs = Matrix.LocRotScale(Vector((0.0, 0.0, 0.0)), rot, scale).to_3x3()
    mirrored = rs.determinant() < 0
    obj.data.transform(rs.to_4x4())
    if mirrored:
        obj.data.flip_normals()
    obj.matrix_basis = Matrix.Translation(mb.translation)
    return True


def _bm_stats(bm):
    tris = sum(max(len(f.verts) - 2, 0) for f in bm.faces)
    ngons = sum(1 for f in bm.faces if len(f.verts) > 4)
    nonmanifold = sum(1 for e in bm.edges if len(e.link_faces) != 2)
    boundary = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    loose_v = sum(1 for v in bm.verts if not v.link_edges)
    loose_e = sum(1 for e in bm.edges if not e.link_faces)
    return {"verts": len(bm.verts), "edges": len(bm.edges), "faces": len(bm.faces),
            "tris": tris, "ngons": ngons, "nonmanifold": nonmanifold, "boundary": boundary,
            "loose_v": loose_v, "loose_e": loose_e}


def _mesh_stats(mesh):
    bm = bmesh.new()
    bm.from_mesh(mesh)
    stats = _bm_stats(bm)
    bm.free()
    return stats


def _unused_materials(mesh):
    used = {p.material_index for p in mesh.polygons}
    return sum(1 for i, mat in enumerate(mesh.materials) if mat is None or i not in used)


def _remove_unused_materials(mesh):
    used = {p.material_index for p in mesh.polygons}
    keep, remap = [], {}
    for i, mat in enumerate(mesh.materials):
        if mat is not None and i in used:
            remap[i] = len(keep)
            keep.append(mat)
    removed = len(mesh.materials) - len(keep)
    if not removed:
        return 0
    old_indices = [p.material_index for p in mesh.polygons]
    mesh.materials.clear()
    for mat in keep:
        mesh.materials.append(mat)
    for poly, old in zip(mesh.polygons, old_indices):
        poly.material_index = remap.get(old, 0)
    return removed


def _fmt_tuple(vec):
    return "(%g, %g, %g)" % (round(vec.x, 4), round(vec.y, 4), round(vec.z, 4))


def _clean_bmesh(bm, merge_distance, fix_normals, triangulate):
    merged = 0
    removed_v = removed_e = 0
    if merge_distance is not None and merge_distance >= 0:
        before = len(bm.verts)
        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=merge_distance)
        merged = max(0, before - len(bm.verts))
    loose_verts = [v for v in bm.verts if not v.link_edges]
    if loose_verts:
        removed_v = len(loose_verts)
        bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
    loose_edges = [e for e in bm.edges if not e.link_faces]
    if loose_edges:
        removed_e = len(loose_edges)
        bmesh.ops.delete(bm, geom=loose_edges, context="EDGES")
    if fix_normals and bm.faces:
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    if triangulate and bm.faces:
        bmesh.ops.triangulate(bm, faces=list(bm.faces), quad_method="BEAUTY", ngon_method="BEAUTY")
    return merged, removed_v, removed_e


def build(objects=None, merge_distance=0.0001, apply_transforms=True, triangulate=False,
          max_tris=None, fix_normals=True, remove_unused_materials=True, report_only=False):
    if not objects:
        return "game_ready_cleanup: pass objects=[mesh names]."
    if isinstance(objects, str):
        objects = [objects]
    seen = set()
    objects = [n for n in objects if not (n in seen or seen.add(n))]
    try:
        merge_distance = float(merge_distance)
    except (TypeError, ValueError):
        return "game_ready_cleanup: merge_distance must be a number."
    if merge_distance < 0:
        return "game_ready_cleanup: merge_distance must be >= 0."
    try:
        tri_budget = int(max_tris) if max_tris is not None else None
    except (TypeError, ValueError):
        return "game_ready_cleanup: max_tris must be an integer or null."

    report_only = bool(report_only)
    lines, warnings = [], []
    missing = []
    total_tris = 0
    processed = 0
    header = "Game-ready cleanup: %s" % ("REPORT ONLY (nothing changed)" if report_only else "applied")
    header += " | merge %g | transforms %s | triangulate %s | normals %s | unused mats %s" % (
        merge_distance, "on" if apply_transforms else "off", "on" if triangulate else "off",
        "fix" if fix_normals else "keep", "remove" if remove_unused_materials else "keep")

    for name in objects:
        obj = bpy.data.objects.get(name)
        if obj is None:
            missing.append(name)
            continue
        if obj.type != "MESH":
            lines.append("%s: skipped (not a mesh, type %s)" % (name, obj.type))
            continue
        mesh = obj.data
        processed += 1

        before = _mesh_stats(mesh)
        if before["verts"] == 0:
            lines.append("%s: empty mesh, skipped" % name)
            continue

        transforms_applied = False
        merged = removed_v = removed_e = 0
        mats_removed = 0
        unused_before = _unused_materials(mesh)
        uv_before = len(mesh.uv_layers)
        origin = obj.matrix_world.translation.copy()
        needs_transform = not _basis_is_identity(obj)

        if not report_only:
            if mesh.users > 1:
                obj.data = mesh = mesh.copy()
            if apply_transforms:
                transforms_applied = _apply_scale_rotation(obj)
            bm = bmesh.new()
            bm.from_mesh(mesh)
            merged, removed_v, removed_e = _clean_bmesh(
                bm, merge_distance, bool(fix_normals), bool(triangulate))
            bm.to_mesh(mesh)
            bm.free()
            mesh.update()
            if remove_unused_materials:
                mats_removed = _remove_unused_materials(mesh)
            after = _mesh_stats(mesh)
        else:
            after = before

        total_tris += after["tris"]
        parts = []
        if report_only:
            parts.append("verts %d, tris %d" % (after["verts"], after["tris"]))
        else:
            parts.append("verts %d->%d, tris %d->%d" % (
                before["verts"], after["verts"], before["tris"], after["tris"]))
            changes = []
            if transforms_applied:
                changes.append("scale/rot applied")
            elif needs_transform and not apply_transforms:
                changes.append("scale/rot NOT applied")
            if merged:
                changes.append("merged %d" % merged)
            if removed_v or removed_e:
                changes.append("loose %dV/%dE removed" % (removed_v, removed_e))
            if mats_removed:
                changes.append("%d unused mat(s) removed" % mats_removed)
            if changes:
                parts.append("; ".join(changes))
        if needs_transform and (report_only or not apply_transforms):
            parts.append("scale/rot pending")
        if after["ngons"]:
            parts.append("%d n-gon(s)" % after["ngons"])
        if after["nonmanifold"]:
            parts.append("non-manifold %d (boundary %d)" % (
                after["nonmanifold"], after["boundary"]))
        if after["loose_v"] or after["loose_e"]:
            parts.append("loose %dV/%dE" % (after["loose_v"], after["loose_e"]))
        if uv_before == 0:
            parts.append("NO UVs")
        elif uv_before > 1:
            parts.append("UV maps %d [%s]" % (uv_before, ", ".join(l.name for l in mesh.uv_layers)))
        else:
            parts.append("UV 1")
        if report_only and unused_before:
            parts.append("%d unused mat(s) present" % unused_before)
        parts.append("origin %s%s" % (_fmt_tuple(origin),
                                      "" if origin.length <= 1e-4 else " off-origin"))
        if tri_budget is not None:
            if after["tris"] > tri_budget:
                parts.append("OVER max_tris %d by %d" % (tri_budget, after["tris"] - tri_budget))
                warnings.append("%s over tri budget" % name)
            else:
                parts.append("tris %d/%d" % (after["tris"], tri_budget))
        else:
            parts.append("tris %d" % after["tris"])
        if uv_before == 0:
            warnings.append("%s has no UVs" % name)
        if after["ngons"]:
            warnings.append("%s has %d n-gon(s)" % (name, after["ngons"]))
        if after["nonmanifold"]:
            warnings.append("%s has %d non-manifold edge(s)" % (name, after["nonmanifold"]))
        if origin.length > 1e-4:
            warnings.append("%s origin is off world zero" % name)

        lines.append("%s: %s" % (name, " | ".join(parts)))

    if missing:
        lines.append("Not found: " + ", ".join(missing))
    if processed:
        header += " | %d object(s), %d tris" % (processed, total_tris)
    result = [header] + lines
    if warnings:
        result.append("Warnings: " + "; ".join(warnings[:12]) +
                      (" (+%d more)" % (len(warnings) - 12) if len(warnings) > 12 else ""))
    if not processed:
        result.append("No mesh objects processed.")
    return "\n".join(result)


if __name__ == "__main__":  # blender -b file.blend -P game_ready_cleanup.py -- Cube
    import sys
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    print(build(objects=args or None))
