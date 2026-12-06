import importlib.util
import pathlib
import unittest
spec=importlib.util.spec_from_file_location("native_sweep",pathlib.Path(__file__).resolve().parents[1]/"packs/blender/native_sweep.py")
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
class SweepTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(m.validate_path([[0,0,0],[1,0,0]],.1,2,False),[(0,0,0),(1,0,0)])
    def test_duplicate(self):
        with self.assertRaises(ValueError):
            m.validate_path([[0,0,0],[0,0,0]],.1,2,False)
    def test_closed(self):
        with self.assertRaises(ValueError):
            m.validate_path([[0,0,0],[1,0,0],[0,0,0]],.1,2,True)
    def test_invalid_radius(self):
        with self.assertRaises(ValueError):
            m.validate_path([[0,0,0],[1,0,0]],float("nan"),2,False)
if __name__=="__main__":
    unittest.main()
