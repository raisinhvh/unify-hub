"""
smart_geometry — Compute meshes from revolved and lofted profiles.

description: Creates editable meshes with radial chord-error tolerance, a
  triangle budget, and optional caps. Revolve profiles are piecewise linear
  [radius, z] points with strictly increasing heights, so hollow vessels are
  not supported. Bezier profiles are adaptively sampled before revolving;
  the resulting mesh is also piecewise linear. Loft sections must be strictly
  convex counterclockwise XY polygons at increasing Z, with matching vertex
  order across sections. This is not a self-intersection or retopology tool.
tags: [modeling, geometry, revolve, loft, adaptive, mesh]
params:
  name:          str, nonempty new object name (required)
  kind:          str, revolve, bezier_revolve, or loft (required)
  profiles:      list, revolve [radius, z] points; loft sections of [x, y, z]
                 points; bezier_revolve list of cubic segments, each with four
                 [radius, z] control points; consecutive segments share endpoints (required)
  tolerance:     float, radial chord-error tolerance (default 0.002)
  max_triangles: int, triangle budget (default 20000)
  cap:           bool, cap open ends (default True)
  location:      list[float], world [x, y, z] position (default [0, 0, 0])
"""

import math

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "kind", "profiles"],
    "properties": {
        "name": {"type": "string"},
        "kind": {"type": "string", "enum": ["revolve", "loft", "bezier_revolve"]},
        "profiles": {"type": "array"},
        "tolerance": {"type": "number", "minimum": 0.000001, "default": 0.002},
        "max_triangles": {"type": "integer", "minimum": 4, "maximum": 200000, "default": 20000},
        "cap": {"type": "boolean", "default": True},
        "location": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3, "default": [0, 0, 0]},
    },
}


def point(value, size):
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ValueError("Expected a coordinate of length %d" % size)
    coordinates = tuple(float(coordinate) for coordinate in value)
    if not all(math.isfinite(coordinate) for coordinate in coordinates):
        raise ValueError("Coordinates must be finite")
    return coordinates


def ring_segments(radius, tolerance):
    """Smallest regular polygon (minimum 3 sides) satisfying radial sagitta."""
    if not math.isfinite(radius) or radius <= 0 or not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Positive finite radius and tolerance required")
    angle = 2 * math.asin(math.sqrt(min(1.0, tolerance / radius / 2)))
    if angle == 0:
        raise ValueError("Tolerance below numerical precision")
    return max(3, math.ceil(math.pi / angle))


def triangles(faces):
    return sum(len(face) - 2 for face in faces)


def revolve(profile, tolerance=0.002, max_triangles=20000, cap=True):
    profile_points = [point(coordinate, 2) for coordinate in profile]
    if len(profile_points) < 2 or any(coordinate[0] < 0 for coordinate in profile_points):
        raise ValueError("Supply at least two [radius, z] points with nonnegative radius")
    if any(first[1] >= second[1] for first, second in zip(profile_points, profile_points[1:])):
        raise ValueError("Profile heights must increase")
    if any(coordinate[0] == 0 for coordinate in profile_points[1:-1]):
        raise ValueError("Axis points are supported only at the ends")

    segment_count = ring_segments(max(coordinate[0] for coordinate in profile_points), tolerance)
    side_count = sum(
        1 if first[0] == 0 or second[0] == 0 else 2
        for first, second in zip(profile_points, profile_points[1:])
    )
    cap_triangles = (
        sum(coordinate[0] > 0 for coordinate in (profile_points[0], profile_points[-1]))
        * (segment_count - 2) if cap else 0
    )
    if segment_count * side_count + cap_triangles > max_triangles:
        raise ValueError("Tolerance and triangle budget conflict; increase tolerance or budget")

    vertices = []
    rings = []
    faces = []
    for radius, height in profile_points:
        start = len(vertices)
        if radius == 0:
            vertices.append((0, 0, height))
            rings.append([start])
        else:
            for i in range(segment_count):
                angle = 2 * math.pi * i / segment_count
                vertices.append((radius * math.cos(angle), radius * math.sin(angle), height))
            rings.append(list(range(start, start + segment_count)))

    for lower_ring, upper_ring in zip(rings, rings[1:]):
        for i in range(segment_count):
            j = (i + 1) % segment_count
            if len(lower_ring) == 1:
                faces.append((lower_ring[0], upper_ring[j], upper_ring[i]))
            elif len(upper_ring) == 1:
                faces.append((lower_ring[i], lower_ring[j], upper_ring[0]))
            else:
                faces.append((lower_ring[i], lower_ring[j], upper_ring[j], upper_ring[i]))
    if cap:
        if len(rings[0]) > 1:
            faces.append(tuple(reversed(rings[0])))
        if len(rings[-1]) > 1:
            faces.append(tuple(rings[-1]))
    return vertices, faces


def loft(sections, max_triangles=20000, cap=True):
    """Connect corresponding convex XY profiles; caller specifies alignment."""
    if len(sections) < 2:
        raise ValueError("At least two sections required")
    rings = [[point(coordinate, 3) for coordinate in section] for section in sections]
    segment_count = len(rings[0])
    if not 3 <= segment_count <= 256 or any(len(ring) != segment_count for ring in rings):
        raise ValueError("Sections need equal counts of 3–256 corresponding vertices")
    triangle_count = 2 * segment_count * (len(rings) - 1)
    triangle_count += 2 * (segment_count - 2) if cap else 0
    if triangle_count > max_triangles:
        raise ValueError("Triangle budget exceeded")
    for ring in rings:
        if len(set(ring)) != segment_count or any(abs(coordinate[2] - ring[0][2]) > 1e-8 for coordinate in ring):
            raise ValueError("Sections must have distinct XY points at a common Z")
        # Every non-edge vertex must be strictly left of every directed edge.
        for i, edge_start in enumerate(ring):
            edge_end = ring[(i + 1) % segment_count]
            for j, coordinate in enumerate(ring):
                if j in (i, (i + 1) % segment_count):
                    continue
                cross_product = (
                    (edge_end[0] - edge_start[0]) * (coordinate[1] - edge_start[1])
                    - (edge_end[1] - edge_start[1]) * (coordinate[0] - edge_start[0])
                )
                if cross_product <= 0:
                    raise ValueError("Sections must be strictly convex and counterclockwise")
    if any(lower[0][2] >= upper[0][2] for lower, upper in zip(rings, rings[1:])):
        raise ValueError("Section heights must increase")

    vertices = [coordinate for ring in rings for coordinate in ring]
    faces = []
    for ring_index in range(len(rings) - 1):
        lower_start = ring_index * segment_count
        upper_start = (ring_index + 1) * segment_count
        for i in range(segment_count):
            j = (i + 1) % segment_count
            faces.append((lower_start + i, lower_start + j, upper_start + j, upper_start + i))
    if cap:
        faces.append(tuple(reversed(range(segment_count))))
        faces.append(tuple(range(len(vertices) - segment_count, len(vertices))))
    return vertices, faces


def _distance_to_segment(coordinate, start, end):
    delta = (end[0] - start[0], end[1] - start[1])
    length = math.hypot(*delta)
    if not length:
        return math.hypot(coordinate[0] - start[0], coordinate[1] - start[1])
    unit = (delta[0] / length, delta[1] / length)
    projection = (coordinate[0] - start[0]) * unit[0] + (coordinate[1] - start[1]) * unit[1]
    distance = max(0.0, min(length, projection))
    return math.hypot(
        coordinate[0] - start[0] - distance * unit[0],
        coordinate[1] - start[1] - distance * unit[1],
    )


def _mid(first, second):
    return tuple(x / 2 + y / 2 for x, y in zip(first, second))


def bezier_profile(segments, tolerance, max_points=4096):
    """Adaptive de Casteljau subdivision of cubic [radius, z] profiles."""
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Positive finite tolerance required")
    if not isinstance(segments, (list, tuple)) or not segments or len(segments) >= max_points:
        raise ValueError("Supply cubic segments within the point budget")
    result = []
    for segment in segments:
        if len(segment) != 4:
            raise ValueError("Each cubic needs four [radius,z] control points")
        controls = [point(coordinate, 2) for coordinate in segment]
        first, second, third, last = controls
        heights_monotone = first[1] <= second[1] <= third[1] <= last[1]
        if any(coordinate[0] < 0 for coordinate in controls) or not heights_monotone or first[1] == last[1]:
            raise ValueError("Control heights must be monotone, with positive segment height and nonnegative radii")
        if result and first != result[-1]:
            raise ValueError("Consecutive cubic segments must share endpoints")
        if not result:
            result.append(first)
        stack = [(first, second, third, last, 0)]
        while stack:
            first, second, third, last, depth = stack.pop()
            if max(_distance_to_segment(second, first, last), _distance_to_segment(third, first, last)) <= tolerance:
                if last[1] <= result[-1][1]:
                    raise ValueError("Profile resolution exceeds floating-point precision")
                if len(result) >= max_points:
                    raise ValueError("Curve point budget exceeded; increase tolerance")
                result.append(last)
                continue
            if depth >= 24:
                raise ValueError("Curve subdivision limit reached; increase tolerance")
            first_mid = _mid(first, second)
            second_mid = _mid(second, third)
            third_mid = _mid(third, last)
            left_mid = _mid(first_mid, second_mid)
            right_mid = _mid(second_mid, third_mid)
            midpoint = _mid(left_mid, right_mid)
            stack.append((midpoint, right_mid, third_mid, last, depth + 1))
            stack.append((first, first_mid, left_mid, midpoint, depth + 1))
    return result


def build(**params):
    import bpy

    name = params["name"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("A nonempty name is required")
    if bpy.data.objects.get(name):
        raise ValueError("Object already exists; use a different name")
    budget = params.get("max_triangles", 20000)
    if type(budget) is not int or not 4 <= budget <= 200000:
        raise ValueError("Invalid triangle budget")
    location = point(params.get("location", [0, 0, 0]), 3)
    kind = params["kind"]
    cap = params.get("cap", True)
    if kind == "revolve":
        vertices, faces = revolve(params["profiles"], params.get("tolerance", 0.002), budget, cap)
    elif kind == "bezier_revolve":
        tolerance = params.get("tolerance", 0.002)
        profile = bezier_profile(params["profiles"], tolerance / 2, min(4096, budget // 3 + 1))
        vertices, faces = revolve(profile, tolerance / 2, budget, cap)
    elif kind == "loft":
        vertices, faces = loft(params["profiles"], budget, cap)
    else:
        raise ValueError("Unknown geometry kind")

    mesh = bpy.data.meshes.new(name)
    obj = None
    try:
        mesh.from_pydata(vertices, [], faces)
        if mesh.validate(verbose=False):
            raise ValueError("Generated invalid mesh")
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        active_layer = bpy.context.view_layer.active_layer_collection
        collection = active_layer.collection if active_layer is not None else bpy.context.scene.collection
        collection.objects.link(obj)
        obj.location = location
    except BaseException:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        raise
    return "Created %s: %d vertices, %d faces, %d triangles" % (
        obj.name, len(vertices), len(faces), triangles(faces)
    )
