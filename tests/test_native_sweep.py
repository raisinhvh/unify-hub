import importlib.util
import pathlib
import unittest


script_path = pathlib.Path(__file__).resolve().parents[1] / "packs" / "blender" / "native_sweep.py"
spec = importlib.util.spec_from_file_location("native_sweep", script_path)
native_sweep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native_sweep)


class SweepTests(unittest.TestCase):
    def test_valid(self):
        points = [[0, 0, 0], [1, 0, 0]]
        expected = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]
        self.assertEqual(native_sweep.validate_path(points, 0.1, 2, False), expected)

    def test_duplicate(self):
        points = [[0, 0, 0], [0, 0, 0]]
        with self.assertRaises(ValueError):
            native_sweep.validate_path(points, 0.1, 2, False)

    def test_closed(self):
        points = [[0, 0, 0], [1, 0, 0], [0, 0, 0]]
        with self.assertRaises(ValueError):
            native_sweep.validate_path(points, 0.1, 2, True)

    def test_invalid_radius(self):
        points = [[0, 0, 0], [1, 0, 0]]
        with self.assertRaises(ValueError):
            native_sweep.validate_path(points, float("nan"), 2, False)

    def test_path_resolution_bounds(self):
        points = [[0, 0, 0], [1, 0, 0]]
        for resolution in (1, 64):
            with self.subTest(resolution=resolution):
                self.assertEqual(len(native_sweep.validate_path(points, 0.1, 2, False, resolution)), 2)

    def test_invalid_path_resolution(self):
        points = [[0, 0, 0], [1, 0, 0]]
        for resolution in (0, 65, True, 1.5):
            with self.subTest(resolution=resolution):
                with self.assertRaises(ValueError):
                    native_sweep.validate_path(points, 0.1, 2, False, resolution)


if __name__ == "__main__":
    unittest.main()
