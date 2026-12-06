import importlib.util
import pathlib
import unittest


script_path = pathlib.Path(__file__).resolve().parents[1] / "packs/blender/spatial_layout.py"
spec = importlib.util.spec_from_file_location("spatial_layout", script_path)
spatial_layout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spatial_layout)


class LayoutTests(unittest.TestCase):
    def test_ground(self):
        bounds = {"a": ((0, 0, 3), (1, 1, 4))}
        self.assertEqual(spatial_layout.plan(bounds, "ground", gap=0.25), {"a": (0, 0, -2.75)})

    def test_center(self):
        bounds = {"a": ((0, 0, 3), (2, 2, 4))}
        support = ((3, 3, 0), (7, 7, 1))
        self.assertEqual(spatial_layout.plan(bounds, "on_top", support), {"a": (4, 4, -2)})

    def test_reject_oversize(self):
        bounds = {"a": ((0, 0, 0), (3, 2, 1))}
        support = ((0, 0, 0), (1, 2, 1))
        with self.assertRaises(ValueError):
            spatial_layout.plan(bounds, "on_top", support)

    def test_row(self):
        bounds = {
            "a": ((2, 0, 0), (4, 1, 1)),
            "b": ((0, 0, 0), (1, 1, 1)),
        }
        expected = {"a": (0, 0, 0), "b": (4.5, 0, 0)}
        self.assertEqual(spatial_layout.plan(bounds, "row", gap=0.5), expected)

    def test_nonfinite(self):
        bounds = {"a": ((0, 0, 0), (1, 1, 1))}
        with self.assertRaises(ValueError):
            spatial_layout.plan(bounds, "row", gap=float("nan"))

    def test_union_bounds_with_separated_descendants(self):
        boxes = [
            ((2, -3, 1), (4, -1, 5)),
            ((-6, 2, -2), (-4, 8, 3)),
        ]
        self.assertEqual(spatial_layout.union_bounds(boxes), ((-6, -3, -2), (4, 8, 5)))

    def test_union_bounds_single_geometry(self):
        box = ((-1, 0, 2), (3, 4, 6))
        self.assertEqual(spatial_layout.union_bounds([box]), box)

    def test_union_bounds_without_geometry(self):
        with self.assertRaisesRegex(ValueError, "no geometry"):
            spatial_layout.union_bounds([])

    def test_plan_with_union_bounds(self):
        bounds = {"hierarchy": spatial_layout.union_bounds([
            ((0, 0, 3), (1, 1, 4)),
            ((5, -2, 7), (7, 2, 9)),
        ])}
        self.assertEqual(spatial_layout.plan(bounds, "ground"), {"hierarchy": (0, 0, -3)})


if __name__ == "__main__":
    unittest.main()
