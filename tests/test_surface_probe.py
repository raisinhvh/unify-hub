import importlib.util
import pathlib
import unittest
spec = importlib.util.spec_from_file_location("surface_probe", pathlib.Path(__file__).resolve().parents[1] / "packs/blender/surface_probe.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
class ProbeTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(m.normalized([0,0,-5]),(0,0,-1))
    def test_invalid(self):
        for value in ([0,0,0],[1,2],[float("nan"),0,0]):
            with self.assertRaises(ValueError):
                m.normalized(value)
if __name__ == "__main__":
    unittest.main()
