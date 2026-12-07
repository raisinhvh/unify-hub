"""
scene_insight — compact scene change detection and AABB overlap checks.

description: Fingerprints object fields without listing the scene. Each call
  returns a short snapshot_id (snapshots are kept in Blender memory, last 20);
  pass it as previous on a later call to get added and changed names, which
  fields changed (matrix, bounds, materials, parent, ...), and removed names.
  Use it to verify that an edit touched only what it should. Optional overlap
  checks report coarse AABB candidates. At most 2000 objects are inspected;
  output lists are truncated to fit the response budget.
tags: [inspection, scene, diff, bounds, validation]
params:
  objects:       list[str] or null, named scene objects (default null)
  collection:    str or null, collection whose scene objects are inspected (default null)
  previous:      str or null, snapshot_id from an earlier call (default null)
  check_overlap: bool, report overlapping AABB pairs (default False)
  limit:         int, maximum entries per reported list (default 100)
  epsilon:       float, minimum overlap on every axis (default 0.00001)
"""
import hashlib
import json
import math


SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "objects": {"type": ["array", "null"], "items": {"type": "string"}, "default": None},
        "collection": {"type": ["string", "null"], "default": None},
        "previous": {"type": ["string", "null"], "default": None},
        "check_overlap": {"type": "boolean", "default": False},
        "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 100},
        "epsilon": {"type": "number", "minimum": 0, "default": 0.00001},
    },
}


FIELDS = ("name", "type", "parent", "matrix", "bounds", "materials", "collections", "modifiers")
MAX_OBJECTS = 2000
MAX_OUTPUT = 45000
MAX_STORED_SNAPSHOTS = 20
SNAPSHOT_STORE_KEY = "unify_scene_insight_snapshots"


def fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf8")).hexdigest()[:12]


def make_snapshot(records):
    """Per-object, per-field fingerprints, keyed by the record id."""
    snapshot = {}
    for record in records:
        fields = {"_name": record["name"]}
        for field in FIELDS:
            fields[field] = fingerprint(record.get(field))
        snapshot[record["id"]] = fields
    return snapshot


def compare(records, previous_snapshot=None, limit=100):
    """Return a compact report plus the new snapshot under "snapshot" (stored by the caller, not printed)."""
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    selected = records[:MAX_OBJECTS]
    snapshot = make_snapshot(selected)
    result = {
        "count": len(selected),
        "total": len(records),
        "truncated": len(selected) < len(records),
        "snapshot": snapshot,
    }
    old = previous_snapshot
    if old is not None:
        changes = []
        for record in selected:
            current_fields = snapshot[record["id"]]
            previous_fields = old.get(record["id"])
            if previous_fields is None:
                changes.append({"name": record["name"], "status": "added"})
            else:
                fields = [field for field in FIELDS if current_fields[field] != previous_fields.get(field)]
                if fields:
                    changes.append({"name": record["name"], "status": "changed", "fields": fields})
        removed = sorted(old[identifier]["_name"] for identifier in set(old) - set(snapshot)) if not result["truncated"] else []
        result["changes"] = changes[:limit]
        result["removed"] = removed[:limit]
        result["change_total"] = len(changes)
        result["removed_total"] = len(removed)
        result["truncated"] = result["truncated"] or len(changes) > limit or len(removed) > limit
    return result


def overlap_pairs(records, epsilon=1e-5, limit=100):
    if not math.isfinite(epsilon) or epsilon < 0:
        raise ValueError("epsilon must be finite and nonnegative")
    items = sorted(
        (record for record in records if record.get("bounds") is not None),
        key=lambda record: record["bounds"][0][0],
    )
    active = []
    pairs = []
    count = 0
    for record in items:
        low, high = record["bounds"]
        active = [candidate for candidate in active if candidate["bounds"][1][0] > low[0] + epsilon]
        for candidate in active:
            candidate_low, candidate_high = candidate["bounds"]
            if all(
                min(candidate_high[axis], high[axis]) - max(candidate_low[axis], low[axis]) > epsilon
                for axis in range(3)
            ):
                count += 1
                if len(pairs) < limit:
                    pairs.append([candidate["name"], record["name"]])
        active.append(record)
    return {"pairs": pairs, "total": count, "truncated": count > len(pairs)}


def fit_output(result):
    while True:
        text = json.dumps(result, separators=(",", ":"), allow_nan=False)
        if len(text) <= MAX_OUTPUT:
            return text
        lists = [result.get("changes"), result.get("removed")]
        overlap = result.get("aabb_overlap_candidates")
        if overlap is not None:
            lists.append(overlap["pairs"])
        largest = max((entries for entries in lists if entries), key=len, default=None)
        if largest is None:
            raise ValueError("scope metadata exceeds output budget")
        del largest[max(0, len(largest) // 2):]
        result["truncated"] = True
        if overlap is not None and largest is overlap["pairs"]:
            overlap["truncated"] = True


def build(**params):
    import bpy
    from mathutils import Vector

    scene = bpy.context.scene
    limit = params.get("limit", 100)
    if type(limit) is not int or not 1 <= limit <= 2000:
        raise ValueError("limit must be 1–2000")
    names = params.get("objects")
    collection_name = params.get("collection")
    if names is not None and collection_name is not None:
        raise ValueError("Choose either objects or collection")
    if names is not None:
        if len(names) != len(set(names)):
            raise ValueError("Duplicate object names")
        objects = [scene.objects.get(name) for name in names]
        if any(obj is None for obj in objects):
            raise ValueError("An object was not found in the scene")
    elif collection_name is not None:
        collection = bpy.data.collections.get(collection_name)
        if collection is None:
            raise ValueError("Collection not found")
        objects = [obj for obj in collection.all_objects if scene.objects.get(obj.name) == obj]
    else:
        objects = list(scene.objects)
    objects = sorted(objects, key=lambda obj: obj.name)
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    records = []

    def vector_components(vector):
        return [round(float(component), 5) for component in vector]

    for obj in objects[:MAX_OBJECTS]:
        evaluated = obj.evaluated_get(depsgraph)
        uid = getattr(obj, "session_uid", None)
        identifier = "uid:%s" % uid if uid else "name:%s" % obj.name
        bounds = None
        if obj.type in {"MESH", "CURVE", "SURFACE", "FONT", "META"}:
            corners = [evaluated.matrix_world @ Vector(point) for point in evaluated.bound_box]
            bounds = [
                vector_components(min(point[axis] for point in corners) for axis in range(3)),
                vector_components(max(point[axis] for point in corners) for axis in range(3)),
            ]
        records.append({
            "id": identifier,
            "name": obj.name,
            "type": obj.type,
            "parent": obj.parent.name if obj.parent else None,
            "matrix": [vector_components(row) for row in evaluated.matrix_world],
            "bounds": bounds,
            "materials": [slot.material.name if slot.material else None for slot in obj.material_slots],
            "collections": sorted(collection.name for collection in obj.users_collection),
            "modifiers": [modifier.type for modifier in obj.modifiers],
        })
    # Snapshots stay in Blender memory (not the .blend) so the reply only carries a short id.
    store = bpy.app.driver_namespace.setdefault(SNAPSHOT_STORE_KEY, {})
    previous_id = params.get("previous")
    previous_snapshot = None
    if previous_id is not None:
        previous_snapshot = store.get(previous_id)
        if previous_snapshot is None:
            raise ValueError("Unknown or expired snapshot id (Blender restarted?); call again without previous")
    result = compare(records, previous_snapshot, limit)
    snapshot = result.pop("snapshot")
    snapshot_id = "snap_" + fingerprint(snapshot)
    store.pop(snapshot_id, None)
    store[snapshot_id] = snapshot
    while len(store) > MAX_STORED_SNAPSHOTS:
        del store[next(iter(store))]
    result["snapshot_id"] = snapshot_id
    result["total"] = len(objects)
    result["truncated"] = result["truncated"] or len(objects) > len(records)
    result["scene"] = scene.name
    result["frame"] = scene.frame_current
    if params.get("check_overlap", False):
        result["aabb_overlap_candidates"] = overlap_pairs(
            records[:result["count"]], params.get("epsilon", 1e-5), limit
        )
        result["truncated"] = result["truncated"] or result["aabb_overlap_candidates"]["truncated"]
    return fit_output(result)
