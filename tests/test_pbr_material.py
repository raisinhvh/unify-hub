import importlib.util
import pathlib
import unittest
spec=importlib.util.spec_from_file_location("pbr_material",pathlib.Path(__file__).resolve().parents[1]/"packs/blender/pbr_material.py")
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
class MaterialTests(unittest.TestCase):
    def test_srgb(self):
        self.assertAlmostEqual(m.linear_channel(.5),.21404114)
        self.assertEqual(m.linear_channel(0),0)
        self.assertEqual(m.linear_channel(1),1)
    def test_invalid(self):
        for x in (-1,2,float("nan")):
            with self.assertRaises(ValueError):
                m.unit(x)
    def test_settings(self):
        self.assertEqual(m.settings([1,0,0],.2,1,0),((1,0,0,1),.2,1,0))
if __name__=="__main__":
    unittest.main()
