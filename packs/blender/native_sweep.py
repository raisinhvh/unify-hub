"""
native_sweep — create a beveled tube along a path.

description: Builds an editable Blender curve through path points with a manually
  selected bevel resolution and radius. Optionally rounds the path with automatic
  Bezier handles or converts the finished tube to a mesh for export.
tags: [modeling, curve, sweep, pipe, cable, procedural]
params:
  name:              str, unique object name
  points:            list[list[float]], path coordinates (2–2048 points)
  radius:            float, positive tube radius
  bevel_resolution:  int, radial bevel resolution from 0 to 8 (default 2)
  closed:            bool, connect the last point to the first (default False)
  caps:              bool, fill the ends of an open tube (default True)
  smooth:            bool, use automatic Bezier handles instead of straight segments (default False)
  path_resolution:   int, curve samples per Bezier segment from 1 to 64 (default 12)
  to_mesh:           bool, convert the finished curve to a mesh (default False)
"""

import math


SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "points", "radius"],
    "properties": {
        "name": {"type": "string"},
        "points": {"type": "array"},
        "radius": {"type": "number", "minimum": 0.000001},
        "bevel_resolution": {"type": "integer", "minimum": 0, "maximum": 8, "default": 2},
        "closed": {"type": "boolean", "default": False},
        "caps": {"type": "boolean", "default": True},
        "smooth": {"type": "boolean", "default": False},
        "path_resolution": {"type": "integer", "minimum": 1, "maximum": 64, "default": 12},
        "to_mesh": {"type": "boolean", "default": False},
    },
}


def validate_path(points, radius, bevel_resolution, closed, path_resolution=12):
    if not isinstance(points, (list, tuple)) or not 2 <= len(points) <= 2048:
        raise ValueError("Supply 2–2048 path points")
    if not math.isfinite(radius) or radius <= 0:
        raise ValueError("Radius must be positive and finite")
    if type(bevel_resolution) is not int or not 0 <= bevel_resolution <= 8:
        raise ValueError("Bevel resolution must be 0–8")
    if type(path_resolution) is not int or not 1 <= path_resolution <= 64:
        raise ValueError("Path resolution must be 1–64")

    path = []
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 3:
            raise ValueError("Each point needs three coordinates")
        coordinates = tuple(float(coordinate) for coordinate in point)
        if not all(math.isfinite(coordinate) for coordinate in coordinates):
            raise ValueError("Nonfinite path coordinate")
        if path and math.dist(coordinates, path[-1]) <= 1e-9:
            raise ValueError("Consecutive path points must be distinct")
        path.append(coordinates)

    if closed and (len(path) < 3 or math.dist(path[0], path[-1]) <= 1e-9):
        raise ValueError("Closed path needs at least three points; do not repeat the first point")
    return path


def build(**params):
    import bpy

    name = params["name"]
    if not isinstance(name, str) or not name.strip() or bpy.data.objects.get(name):
        raise ValueError("Supply a unique nonempty object name")

    radius = float(params["radius"])
    bevel_resolution = params.get("bevel_resolution", 2)
    path_resolution = params.get("path_resolution", 12)
    closed = params.get("closed", False)
    smooth = params.get("smooth", False)
    to_mesh = params.get("to_mesh", False)
    path = validate_path(params["points"], radius, bevel_resolution, closed, path_resolution)

    curve = None
    curve_object = None
    mesh = None
    mesh_object = None
    try:
        curve = bpy.data.curves.new(name, type="CURVE")
        curve.dimensions = "3D"
        curve.bevel_depth = radius
        curve.bevel_resolution = bevel_resolution
        curve.resolution_u = path_resolution
        curve.use_fill_caps = bool(params.get("caps", True)) and not closed

        spline = curve.splines.new("BEZIER" if smooth else "POLY")
        if smooth:
            spline.bezier_points.add(len(path) - 1)
            for bezier_point, coordinates in zip(spline.bezier_points, path):
                bezier_point.co = coordinates
                bezier_point.handle_left_type = "AUTO"
                bezier_point.handle_right_type = "AUTO"
        else:
            spline.points.add(len(path) - 1)
            for spline_point, coordinates in zip(spline.points, path):
                spline_point.co = (*coordinates, 1.0)
        spline.use_cyclic_u = closed

        curve_object = bpy.data.objects.new(name, curve)
        active_layer = getattr(bpy.context.view_layer, "active_layer_collection", None)
        collection = active_layer.collection if active_layer is not None else bpy.context.scene.collection
        collection.objects.link(curve_object)

        if to_mesh:
            depsgraph = bpy.context.evaluated_depsgraph_get()
            evaluated_object = curve_object.evaluated_get(depsgraph)
            mesh = bpy.data.meshes.new_from_object(evaluated_object)
            mesh_object = bpy.data.objects.new(name, mesh)
            collection.objects.link(mesh_object)
            vertex_count = len(mesh.vertices)
            triangle_count = sum(max(len(polygon.vertices) - 2, 0) for polygon in mesh.polygons)
            bpy.data.objects.remove(curve_object, do_unlink=True)
            curve_object = None
            bpy.data.curves.remove(curve)
            curve = None
            mesh_object.name = name
            return (
                "Created mesh %s with %d path points and radius %g; "
                "%d vertices, %d triangles. Check tight bends for self-intersections."
                % (mesh_object.name, len(path), radius, vertex_count, triangle_count)
            )

        return (
            "Created editable curve %s with %d path points and radius %g; "
            "bevel resolution %d. Check tight bends for self-intersections."
            % (curve_object.name, len(path), radius, bevel_resolution)
        )
    except BaseException:
        if mesh_object is not None:
            bpy.data.objects.remove(mesh_object, do_unlink=True)
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        if curve_object is not None:
            bpy.data.objects.remove(curve_object, do_unlink=True)
        if curve is not None and curve.users == 0:
            bpy.data.curves.remove(curve)
        raise
