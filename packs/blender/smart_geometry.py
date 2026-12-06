"""smart_geometry - Computed vertices for revolved and lofted shapes.
description: Create editable meshes from profiles with a radial chord-error tolerance, triangle budget and optional caps. No guessed vertex lists.
tags: modeling, geometry, revolve, loft, adaptive, mesh
"""
import math

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["name", "kind", "profiles"],
    "properties": {
        "name": {"type": "string"},
        "kind": {"type": "string", "enum": ["revolve", "loft", "bezier_revolve"]},
        "profiles": {"type": "array"},
        "tolerance": {"type": "number", "minimum": 0.000001},
        "max_triangles": {"type": "integer", "minimum": 4, "maximum": 200000},
        "cap": {"type": "boolean"},
    },
}


def point(value, size):
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ValueError("Expected a coordinate of length %d" % size)
    result = tuple(float(x) for x in value)
    if not all(math.isfinite(x) for x in result):
        raise ValueError("Coordinates must be finite")
    return result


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
    points = [point(p, 2) for p in profile]
    if len(points) < 2 or any(r < 0 for r, z in points):
        raise ValueError("Supply at least two [radius, z] points with nonnegative radius")
    if any(a[1] >= b[1] for a, b in zip(points, points[1:])):
        raise ValueError("Profile heights must increase")
    if any(r == 0 for r, z in points[1:-1]):
        raise ValueError("Axis points are supported only at the ends")
    n = ring_segments(max(r for r, z in points), tolerance)
    sides = sum(1 if a[0] == 0 or b[0] == 0 else 2 for a, b in zip(points, points[1:]))
    caps = sum(p[0] > 0 for p in (points[0], points[-1])) * (n - 2) if cap else 0
    if n * sides + caps > max_triangles:
        raise ValueError("Tolerance and triangle budget conflict; increase tolerance or budget")
    verts, rings, faces = [], [], []
    for r, z in points:
        start = len(verts)
        if r == 0:
            verts.append((0, 0, z))
            rings.append([start])
        else:
            verts.extend((r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n), z) for i in range(n))
            rings.append(list(range(start, start + n)))
    for a, b in zip(rings, rings[1:]):
        for i in range(n):
            j = (i + 1) % n
            if len(a) == 1:
                faces.append((a[0], b[j], b[i]))
            elif len(b) == 1:
                faces.append((a[i], a[j], b[0]))
            else:
                faces.append((a[i], a[j], b[j], b[i]))
    if cap:
        if len(rings[0]) > 1:
            faces.append(tuple(reversed(rings[0])))
        if len(rings[-1]) > 1:
            faces.append(tuple(rings[-1]))
    return verts, faces


def loft(sections, max_triangles=20000, cap=True):
    """Connect corresponding convex XY profiles; caller specifies alignment."""
    if len(sections) < 2:
        raise ValueError("At least two sections required")
    rings = [[point(p, 3) for p in section] for section in sections]
    n = len(rings[0])
    if not 3 <= n <= 256 or any(len(r) != n for r in rings):
        raise ValueError("Sections need equal counts of 3–256 corresponding vertices")
    if 2*n*(len(rings)-1) + (2*(n-2) if cap else 0) > max_triangles:
        raise ValueError("Triangle budget exceeded")
    for ring in rings:
        if len(set(ring)) != n or any(abs(p[2]-ring[0][2]) > 1e-8 for p in ring):
            raise ValueError("Sections must have distinct XY points at a common Z")
        # Every non-edge vertex must be strictly left of every directed edge.
        # This excludes nonconvex, self-intersecting and clockwise sections.
        for i, a in enumerate(ring):
            b = ring[(i+1)%n]
            for j, p in enumerate(ring):
                if j in (i, (i+1)%n):
                    continue
                if (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0]) <= 0:
                    raise ValueError("Sections must be strictly convex and counterclockwise")
    if any(a[0][2] >= b[0][2] for a,b in zip(rings,rings[1:])):
        raise ValueError("Section heights must increase")
    verts = [p for r in rings for p in r]
    faces = []
    for k in range(len(rings)-1):
        a,b = k*n,(k+1)*n
        faces.extend((a+i,a+(i+1)%n,b+(i+1)%n,b+i) for i in range(n))
    if cap:
        faces.extend([tuple(reversed(range(n))), tuple(range(len(verts)-n,len(verts)))])
    return verts, faces



def _distance_to_segment(p, a, b):
    delta = (b[0]-a[0], b[1]-a[1])
    length = math.hypot(*delta)
    if not length:
        return math.hypot(p[0]-a[0], p[1]-a[1])
    unit = (delta[0]/length, delta[1]/length)
    t = max(0.0, min(length, (p[0]-a[0])*unit[0]+(p[1]-a[1])*unit[1]))
    return math.hypot(p[0]-a[0]-t*unit[0], p[1]-a[1]-t*unit[1])


def _mid(a, b):
    return tuple(x/2+y/2 for x,y in zip(a,b))


def bezier_profile(segments, tolerance, max_points=4096):
    """Adaptive de Casteljau subdivision of cubic [radius,z] profiles."""
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Positive finite tolerance required")
    if not isinstance(segments, (list, tuple)) or not segments or len(segments) >= max_points:
        raise ValueError("Supply cubic segments within the point budget")
    result = []
    for segment in segments:
        if len(segment) != 4:
            raise ValueError("Each cubic needs four [radius,z] control points")
        a,b,c,d = [point(p,2) for p in segment]
        if any(p[0] < 0 for p in (a,b,c,d)) or not a[1] <= b[1] <= c[1] <= d[1] or a[1] == d[1]:
            raise ValueError("Control heights must be monotone, with positive segment height and nonnegative radii")
        if result and a != result[-1]:
            raise ValueError("Consecutive cubic segments must share endpoints")
        if not result:
            result.append(a)
        stack = [(a,b,c,d,0)]
        while stack:
            a,b,c,d,depth = stack.pop()
            if max(_distance_to_segment(b,a,d),_distance_to_segment(c,a,d)) <= tolerance:
                if d[1] <= result[-1][1]:
                    raise ValueError("Profile resolution exceeds floating-point precision")
                if len(result) >= max_points:
                    raise ValueError("Curve point budget exceeded; increase tolerance")
                result.append(d)
                continue
            if depth >= 24:
                raise ValueError("Curve subdivision limit reached; increase tolerance")
            ab,bc,cd = _mid(a,b),_mid(b,c),_mid(c,d)
            abc,bcd = _mid(ab,bc),_mid(bc,cd)
            m = _mid(abc,bcd)
            stack.append((m,bcd,cd,d,depth+1))
            stack.append((a,ab,abc,m,depth+1))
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
    kind = params["kind"]
    if kind == "revolve":
        verts, faces = revolve(params["profiles"], params.get("tolerance", 0.002), budget, params.get("cap", True))
    elif kind == "bezier_revolve":
        tolerance = params.get("tolerance", 0.002)
        profile = bezier_profile(params["profiles"], tolerance / 2, min(4096, budget // 3 + 1))
        verts, faces = revolve(profile, tolerance / 2, budget, params.get("cap", True))
    elif kind == "loft":
        verts, faces = loft(params["profiles"], budget, params.get("cap", True))
    else:
        raise ValueError("Unknown geometry kind")
    mesh = bpy.data.meshes.new(name)
    obj = None
    try:
        mesh.from_pydata(verts, [], faces)
        if mesh.validate(verbose=False):
            raise ValueError("Generated invalid mesh")
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
    except BaseException:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        raise
    return "Created %s: %d vertices, %d faces, %d triangles" % (obj.name, len(verts), len(faces), triangles(faces))
