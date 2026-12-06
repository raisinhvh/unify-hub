import importlib.util
import pathlib
import unittest
spec = importlib.util.spec_from_file_location('scene_insight', pathlib.Path(__file__).resolve().parents[1] / 'packs/blender/scene_insight.py')
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)

def obj(name,low,high):
    return {'id':name,'name':name,'bounds':[low,high]}

class InsightTests(unittest.TestCase):
    def test_fingerprint_deterministic(self):
        self.assertEqual(s.fingerprint({'a':1,'b':2}),s.fingerprint({'b':2,'a':1}))
    def test_delta(self):
        a,b = obj('a',[0,0,0],[1,1,1]),obj('b',[0,0,0],[2,2,2])
        first = s.compare([a,b],{})
        self.assertEqual(s.compare([a,b],first['fingerprints'])['objects'],[])
        change = obj('a',[1,0,0],[2,1,1])
        second = s.compare([change],first['fingerprints'])
        self.assertEqual(second['objects'],[change])
        self.assertEqual(second['removed'],['b'])
    def test_overlap_not_contact(self):
        a = obj('a',[0,0,0],[1,1,1])
        b = obj('b',[1,0,0],[2,1,1])
        c = obj('c',[.5,.5,.5],[.9,.9,.9])
        self.assertEqual(s.overlap_pairs([a,b,c])['pairs'],[['a','c']])
    def test_cap(self):
        records = [obj(str(i),[0,0,0],[1,1,1]) for i in range(4)]
        result = s.overlap_pairs(records,limit=2)
        self.assertEqual(result['total'],6)
        self.assertTrue(result['truncated'])
if __name__ == '__main__':
    unittest.main()
