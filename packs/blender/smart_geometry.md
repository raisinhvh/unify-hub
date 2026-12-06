# Smart geometry recipe

Use existing blender_script (action run, name smart_geometry). Example parameters:

```json
{"name":"Pedestal","kind":"revolve","profiles":[[0,0],[0.4,0.1],[0.28,0.8],[0.32,1.0]],"tolerance":0.002,"max_triangles":20000}
```

Revolve chooses the smallest common ring count meeting radial chord-error tolerance. This preserves matching ring topology. Loft connects equal-count convex CCW XY profiles at increasing Z; callers must align corresponding vertices. Caps default to true. Profiles are piecewise linear, not spline-fitted. This is not a general self-intersection checker or retopology engine. A budget conflict is rejected before any Blender data is created.

Run python -m unittest discover -s tests -p test_smart_geometry.py. In Blender, verify the shape, manifold caps, correct object collection, and unchanged selection. Use existing blender_mesh_check and blender_capture_view.
