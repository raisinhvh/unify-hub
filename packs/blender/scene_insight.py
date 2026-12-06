"""scene_insight - Compact scene state and coarse spatial checks.
description: Report evaluated world bounds, transforms, materials, hierarchy and optional bounding-box overlap. Pass prior fingerprints to return changed objects only.
tags: inspection, scene, diff, bounds, validation
"""
import hashlib
import json
import math

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "objects": {"type": "array", "items": {"type": "string"}},
        "collection": {"type": "string"},
        "previous": {"type": "object"},
        "check_overlap": {"type": "boolean"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 200},
        "epsilon": {"type": "number", "minimum": 0},
    },
}


def fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(encoded.encode('utf8')).hexdigest()[:24]


def compare(records, previous):
    current = {record['id']: fingerprint(record) for record in records}
    return {'fingerprints': current,
            'objects': [record for record in records if previous.get(record['id']) != current[record['id']]],
            'removed': sorted(set(previous) - set(current))}


def overlap_pairs(records, epsilon=1e-5, limit=100):
    if not math.isfinite(epsilon) or epsilon < 0:
        raise ValueError('epsilon must be finite and nonnegative')
    items = sorted((r for r in records if r.get('bounds') is not None), key=lambda r: r['bounds'][0][0])
    active, pairs, count = [], [], 0
    for r in items:
        low,high = r['bounds']
        active = [a for a in active if a['bounds'][1][0] > low[0] + epsilon]
        for a in active:
            al,ah = a['bounds']
            if all(min(ah[i],high[i])-max(al[i],low[i]) > epsilon for i in range(3)):
                count += 1
                if len(pairs) < limit:
                    pairs.append([a['name'],r['name']])
        active.append(r)
    return {'pairs': pairs, 'total': count, 'truncated': count > len(pairs)}


def build(**params):
    import bpy
    from mathutils import Vector
    scene = bpy.context.scene
    limit = params.get('limit', 100)
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('limit must be 1–200')
    names = params.get('objects')
    collection_name = params.get('collection')
    if names is not None and collection_name is not None:
        raise ValueError('Choose either objects or collection')
    if names is not None:
        if len(names) != len(set(names)):
            raise ValueError('Duplicate object names')
        objects = [scene.objects.get(name) for name in names]
        if any(obj is None for obj in objects):
            raise ValueError('An object was not found in the scene')
    elif collection_name is not None:
        collection = bpy.data.collections.get(collection_name)
        if collection is None:
            raise ValueError('Collection not found')
        objects = [obj for obj in collection.all_objects if scene.objects.get(obj.name) == obj]
    else:
        objects = list(scene.objects)
    if len(objects) > limit:
        raise ValueError('Scope contains %d objects; narrow it or raise limit (max 200)' % len(objects))
    previous = params.get('previous', {})
    if not isinstance(previous, dict) or len(previous) > 200 or not all(isinstance(k,str) and isinstance(v,str) for k,v in previous.items()):
        raise ValueError('previous must be a mapping of at most 200 object IDs to fingerprints')
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    records = []
    def vec(v):
        return [round(float(x), 5) for x in v]
    for obj in sorted(objects, key=lambda o: o.name):
        ev = obj.evaluated_get(depsgraph)
        uid = getattr(obj, 'session_uid', None)
        key = ('uid:%s' % uid) if uid else ('name:%s' % obj.name)
        bounds = None
        if obj.type in {'MESH','CURVE','SURFACE','FONT','META'}:
            corners = [ev.matrix_world @ Vector(p) for p in ev.bound_box]
            bounds = [vec(min(p[i] for p in corners) for i in range(3)), vec(max(p[i] for p in corners) for i in range(3))]
        records.append({'id': key, 'name': obj.name, 'type': obj.type,
                        'parent': obj.parent.name if obj.parent else None,
                        'matrix': [vec(row) for row in ev.matrix_world], 'bounds': bounds,
                        'materials': [slot.material.name if slot.material else None for slot in obj.material_slots],
                        'collections': sorted(c.name for c in obj.users_collection),
                        'modifiers': [m.type for m in obj.modifiers]})
    result = compare(records, previous)
    result['scope'] = {'scene': scene.name, 'objects': names, 'collection': collection_name}
    result['frame'] = scene.frame_current
    result['revision'] = fingerprint([result['scope'],result['frame'],result['fingerprints']])
    if params.get('check_overlap', False):
        result['aabb_overlap_candidates'] = overlap_pairs(records, params.get('epsilon', 1e-5))
    text = json.dumps(result, separators=(',', ':'), allow_nan=False)
    if len(text) > 45000:
        raise ValueError('Scene report exceeds output budget; use a smaller scope')
    return text
