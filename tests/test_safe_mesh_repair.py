import importlib.util
import pathlib
import unittest
spec=importlib.util.spec_from_file_location("safe_mesh_repair",pathlib.Path(__file__).resolve().parents[1]/"packs/blender/safe_mesh_repair.py")
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
class RepairTests(unittest.TestCase):
    def test_allowed(self):
        m.check_budget(100,95,.05)
    def test_rejected(self):
        with self.assertRaises(ValueError):
            m.check_budget(100,94,.05)
    def test_invalid(self):
        with self.assertRaises(ValueError):
            m.check_budget(100,100,float("nan"))
if __name__=="__main__":
    unittest.main()
