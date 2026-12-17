import unittest
import numpy as np
from core import route,Intent,WakeGate
from wake import features,distance,calibrate,matches,Segmenter
from orb import frame_index,CELL,FRAMES,COLS,ROWS
from pathlib import Path
from PIL import Image

class NewFeatures(unittest.TestCase):
    def test_sites(self):
        for query in ('открой ютуб','открыть youtube','зайди на ютьюб','ютюб','Нокс, открой сайт ютуб','открой ютубчик'):
            self.assertEqual(route(query),Intent('app','youtube'),query)
    def test_aliases(self):
        gate=WakeGate();self.assertEqual(gate.accept('нок',100),('armed',''));self.assertEqual(gate.accept('открой ютуб',101),('command','открой ютуб'))
    def test_keyword_templates(self):
        r=16000;t=np.arange(int(r*.45))/r;env=np.sin(np.pi*t/t[-1])**2
        # Synthetic signals test numerical pipeline, not the reliability of real human speech.
        def make(hz,offset=0):
            sig=(np.sin(2*np.pi*hz*t+offset)+.5*np.sin(2*np.pi*(hz*2.7)*t))*env*.28
            return features((sig*32767).astype(np.int16),r)
        a,b,c=make(240),make(245,.2),make(236,.3);self.assertIsNotNone(a);self.assertLess(distance(a,a),.001)
        profile=calibrate([a,b,c]);self.assertIsNotNone(profile);self.assertTrue(matches(profile,make(243,.1)));self.assertFalse(matches(profile,make(1800)))
    def test_vad(self):
        seg=Segmenter(16000);quiet=np.zeros(1200,dtype=np.int16);loud=np.ones(1200,dtype=np.int16)*1500
        self.assertIsNone(seg.feed(quiet,0))
        for _ in range(5):self.assertIsNone(seg.feed(loud,.04))
        for _ in range(3):self.assertIsNone(seg.feed(quiet,0))
        self.assertIsNotNone(seg.feed(quiet,0))
    def test_atlas(self):
        self.assertEqual(frame_index(0),0);self.assertEqual(frame_index(2),0);self.assertEqual(frame_index(.5),30)
        with Image.open(Path(__file__).parent.parent/'assets'/'orb-atlas.png') as im:self.assertEqual(im.size,(CELL*COLS,CELL*ROWS));im.verify()
if __name__=='__main__':unittest.main()
