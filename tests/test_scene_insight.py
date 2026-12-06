import importlib.util
import pathlib
import unittest


script_path = pathlib.Path(__file__).resolve().parents[1] / "packs/blender/scene_insight.py"
specification = importlib.util.spec_from_file_location("scene_insight", script_path)
scene_insight = importlib.util.module_from_spec(specification)
specification.loader.exec_module(scene_insight)


def object_record(name, low, high, materials=None):
    return {
        "id": "uid:" + name,
        "name": name,
        "type": "MESH",
        "parent": None,
        "matrix": [1, 0, 0],
        "bounds": [low, high],
        "materials": materials or [],
        "collections": [],
        "modifiers": [],
    }


class InsightTests(unittest.TestCase):
    def test_fingerprint_deterministic(self):
        first = scene_insight.fingerprint({"a": 1, "b": 2})
        second = scene_insight.fingerprint({"b": 2, "a": 1})
        self.assertEqual(first, second)

    def test_initial_snapshot_and_per_field_change(self):
        original = object_record("cube", [0, 0, 0], [1, 1, 1])
        first = scene_insight.compare([original])
        self.assertEqual(first["count"], 1)
        self.assertNotIn("changes", first)
        unchanged = scene_insight.compare([original], first["snapshot"])
        self.assertEqual(unchanged["changes"], [])
        changed = object_record("cube", [0, 0, 0], [1, 1, 1], ["Red"])
        changed["matrix"] = [2, 0, 0]
        second = scene_insight.compare([changed], first["snapshot"])
        self.assertEqual(second["changes"], [
            {"name": "cube", "status": "changed", "fields": ["matrix", "materials"]}
        ])

    def test_added_and_removed_names(self):
        first = scene_insight.compare([object_record("old", [0, 0, 0], [1, 1, 1])])
        new = object_record("new", [0, 0, 0], [1, 1, 1])
        second = scene_insight.compare([new], first["snapshot"])
        self.assertEqual(second["removed"], ["old"])
        self.assertEqual(second["changes"][0]["name"], "new")
        self.assertEqual(second["changes"][0]["status"], "added")

    def test_report_list_truncation(self):
        records = [object_record(str(index), [0, 0, 0], [1, 1, 1]) for index in range(4)]
        previous = scene_insight.compare([])["snapshot"]
        result = scene_insight.compare(records, previous, limit=2)
        self.assertEqual(result["change_total"], 4)
        self.assertEqual(len(result["changes"]), 2)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["count"], 4)

    def test_hard_cap_does_not_raise(self):
        records = [object_record(str(index), None, None) for index in range(2001)]
        result = scene_insight.compare(records)
        self.assertLessEqual(result["count"], 2000)
        self.assertEqual(result["total"], 2001)
        self.assertTrue(result["truncated"])

    def test_overlap_not_contact(self):
        first = object_record("a", [0, 0, 0], [1, 1, 1])
        touching = object_record("b", [1, 0, 0], [2, 1, 1])
        overlapping = object_record("c", [.5, .5, .5], [.9, .9, .9])
        result = scene_insight.overlap_pairs([first, touching, overlapping])
        self.assertEqual(result["pairs"], [["a", "c"]])

    def test_overlap_truncation(self):
        records = [object_record(str(index), [0, 0, 0], [1, 1, 1]) for index in range(4)]
        result = scene_insight.overlap_pairs(records, limit=2)
        self.assertEqual(result["total"], 6)
        self.assertTrue(result["truncated"])


if __name__ == "__main__":
    unittest.main()
