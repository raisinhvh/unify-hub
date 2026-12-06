import importlib.util
import math
import pathlib
import unittest
from collections import Counter
spec = importlib.util.spec_from_file_location('smart_geometry', pathlib.Path(__file__).resolve().parents[1] / 'packs/blender/smart_geometry.py')
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

class GeometryTests(unittest.TestCase):
    def test_sagitta(self):
        for radius in (0.001, 1, 100):
            for tolerance in (0.1, 0.01, 0.001):
                n = g.ring_segments(radius, tolerance)
                self.assertLessEqual(radius * (1 - math.cos(math.pi/n)), tolerance + 1e-12)
    def test_closed_revolve(self):
        for profile in ([(0,0),(1,1),(0,2)], [(1,0),(1,1)]):
            v, f = g.revolve(profile)
            edges = Counter(tuple(sorted((a,b))) for face in f for a,b in zip(face,face[1:]+face[:1]))
            self.assertTrue(all(n == 2 for n in edges.values()))
            self.assertTrue(all(len(set(face)) == len(face) for face in f))
            self.assertTrue(all(0 <= i < len(v) for face in f for i in face))
    def test_budget(self):
        with self.assertRaises(ValueError):
            g.revolve([(1,0),(1,1)], 0.000001, 10)
    def test_loft(self):
        square = [(0,0,0),(1,0,0),(1,1,0),(0,1,0)]
        v,f = g.loft([square, [(x,y,1) for x,y,z in square]])
        self.assertEqual((len(v),g.triangles(f)), (8,12))
    def test_bad_input(self):
        with self.assertRaises(ValueError):
            g.revolve([(1,0),(0,0)])
        with self.assertRaises(ValueError):
            g.loft([[(0,0,0),(1,0,0),(0,0,0)]]*2)
        with self.assertRaises(ValueError):
            g.revolve([(0,0),(0,1)])

    def test_straight_curve(self):
        self.assertEqual(len(g.bezier_profile([[(1,0),(1,1),(1,2),(1,3)]], .01)),2)
    def test_curved_profile(self):
        curve = [[(1,0),(3,1),(3,2),(1,3)]]
        coarse = g.bezier_profile(curve,.1)
        fine = g.bezier_profile(curve,.001)
        self.assertGreater(len(fine),len(coarse))
        self.assertEqual(fine[0],(1,0))
        self.assertEqual(fine[-1],(1,3))
    def test_curve_budget(self):
        with self.assertRaises(ValueError):
            g.bezier_profile([[(1,0),(3,1),(3,2),(1,3)]], .00001, max_points=3)

if __name__ == '__main__':
    unittest.main()
