import importlib.util
import math
import pathlib
import unittest


script_path = pathlib.Path(__file__).resolve().parents[1] / "packs/blender/surface_probe.py"
specification = importlib.util.spec_from_file_location("surface_probe", script_path)
surface_probe = importlib.util.module_from_spec(specification)
specification.loader.exec_module(surface_probe)


class ProbeTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(surface_probe.normalized([0, 0, -5]), (0, 0, -1))

    def test_invalid(self):
        for value in ([0, 0, 0], [1, 2], [float("nan"), 0, 0]):
            with self.assertRaises(ValueError):
                surface_probe.normalized(value)

    def test_mirrored_world_normal_points_outward(self):
        inverse_transpose = ((-1, 0, 0), (0, 1, 0), (0, 0, 1))
        self.assertEqual(
            surface_probe.world_normal(inverse_transpose, (1, 0, 0)),
            (-1, 0, 0),
        )

    def test_nonuniform_world_normal_is_perpendicular_to_surface(self):
        inverse_transpose = ((0.5, 0, 0), (0, 1 / 3, 0), (0, 0, 1))
        normal = surface_probe.world_normal(inverse_transpose, (1, -1, 0))
        transformed_tangent = (2, 3, 0)
        dot_product = sum(
            normal[axis] * transformed_tangent[axis] for axis in range(3)
        )
        self.assertAlmostEqual(dot_product, 0, delta=1e-9)
        self.assertAlmostEqual(math.hypot(*normal), 1, delta=1e-9)

    def test_alignment_of_up_normal_is_identity(self):
        self.assertEqual(surface_probe.alignment_euler((0, 0, 1)), (0, 0, 0))

    def test_alignment_of_side_normal_rotates_up_to_side(self):
        rotation_x, rotation_y, rotation_z = surface_probe.alignment_euler((1, 0, 0))
        self.assertEqual(rotation_z, 0)
        rotated_up = (
            math.sin(rotation_y) * math.cos(rotation_x),
            -math.sin(rotation_x),
            math.cos(rotation_y) * math.cos(rotation_x),
        )
        for actual, expected in zip(rotated_up, (1, 0, 0)):
            self.assertAlmostEqual(actual, expected, delta=1e-9)


if __name__ == "__main__":
    unittest.main()
