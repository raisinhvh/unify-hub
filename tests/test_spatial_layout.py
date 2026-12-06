import importlib.util
import pathlib
import unittest
spec = importlib.util.spec_from_file_location('spatial_layout', pathlib.Path(__file__).resolve().parents[1] / 'packs/blender/spatial_layout.py')
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)

class LayoutTests(unittest.TestCase):
    def test_ground(self):
        self.assertEqual(s.plan({'a':((0,0,3),(1,1,4))}, 'ground', gap=.25), {'a':(0,0,-2.75)})
    def test_center(self):
        self.assertEqual(s.plan({'a':((0,0,3),(2,2,4))}, 'on_top', ((3,3,0),(7,7,1))), {'a':(4,4,-2)})
    def test_reject_oversize(self):
        with self.assertRaises(ValueError):
            s.plan({'a':((0,0,0),(3,2,1))}, 'on_top', ((0,0,0),(1,2,1)))
    def test_row(self):
        self.assertEqual(s.plan({'a':((2,0,0),(4,1,1)), 'b':((0,0,0),(1,1,1))}, 'row', gap=.5), {'a':(0,0,0), 'b':(4.5,0,0)})
    def test_nonfinite(self):
        with self.assertRaises(ValueError):
            s.plan({'a':((0,0,0),(1,1,1))}, 'row', gap=float('nan'))
if __name__ == '__main__':
    unittest.main()
