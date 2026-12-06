import importlib.util
import math
import pathlib
import unittest
from collections import Counter


script_path = pathlib.Path(__file__).resolve().parents[1] / "packs/blender/smart_geometry.py"
specification = importlib.util.spec_from_file_location("smart_geometry", script_path)
geometry = importlib.util.module_from_spec(specification)
specification.loader.exec_module(geometry)


class GeometryTests(unittest.TestCase):
    def test_sagitta(self):
        for radius in (0.001, 1, 100):
            for tolerance in (0.1, 0.01, 0.001):
                segment_count = geometry.ring_segments(radius, tolerance)
                sagitta = radius * (1 - math.cos(math.pi / segment_count))
                self.assertLessEqual(sagitta, tolerance + 1e-12)

    def test_closed_revolve(self):
        profiles = ([(0, 0), (1, 1), (0, 2)], [(1, 0), (1, 1)])
        for profile in profiles:
            vertices, faces = geometry.revolve(profile)
            edges = Counter(
                tuple(sorted((start, end)))
                for face in faces
                for start, end in zip(face, face[1:] + face[:1])
            )
            self.assertTrue(all(count == 2 for count in edges.values()))
            self.assertTrue(all(len(set(face)) == len(face) for face in faces))
            self.assertTrue(all(0 <= index < len(vertices) for face in faces for index in face))

    def test_budget(self):
        with self.assertRaises(ValueError):
            geometry.revolve([(1, 0), (1, 1)], 0.000001, 10)

    def test_loft(self):
        square = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
        upper_square = [(coordinate[0], coordinate[1], 1) for coordinate in square]
        vertices, faces = geometry.loft([square, upper_square])
        self.assertEqual((len(vertices), geometry.triangles(faces)), (8, 12))

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            geometry.revolve([(1, 0), (0, 0)])
        with self.assertRaises(ValueError):
            geometry.loft([[(0, 0, 0), (1, 0, 0), (0, 0, 0)]] * 2)
        with self.assertRaises(ValueError):
            geometry.revolve([(0, 0), (0, 1)])

    def test_nonfinite_location(self):
        for invalid in (float("nan"), float("inf"), -float("inf")):
            with self.subTest(value=invalid):
                with self.assertRaises(ValueError):
                    geometry.point([0, invalid, 0], 3)

    def test_straight_curve(self):
        segment = [(1, 0), (1, 1), (1, 2), (1, 3)]
        self.assertEqual(len(geometry.bezier_profile([segment], 0.01)), 2)

    def test_curved_profile(self):
        curve = [[(1, 0), (3, 1), (3, 2), (1, 3)]]
        coarse = geometry.bezier_profile(curve, 0.1)
        fine = geometry.bezier_profile(curve, 0.001)
        self.assertGreater(len(fine), len(coarse))
        self.assertEqual(fine[0], (1, 0))
        self.assertEqual(fine[-1], (1, 3))

    def test_curve_budget(self):
        segment = [(1, 0), (3, 1), (3, 2), (1, 3)]
        with self.assertRaises(ValueError):
            geometry.bezier_profile([segment], 0.00001, max_points=3)


if __name__ == "__main__":
    unittest.main()
