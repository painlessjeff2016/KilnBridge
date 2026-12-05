"""Self-contained interactive integration tests; no display or printer needed."""
import unittest
import kilnbridge as k
import kilnbridge_gui as gui
from test_kilnbridge import mock, CFG

def sample(n=2):
    colors = ['000000','FFFFFF','C12E1F','F4EE2A','EE851B'][:n]
    return (['SAVE_VARIABLE VARIABLE=use_trash_on_print VALUE=1\n',
             'PRINT_START BED=60 EXTRUDER=220 TOOL=0\n',
             'SAVE_VARIABLE VARIABLE=use_trash_on_print VALUE=2\n']
            + [f'T{i}\n' for i in range(n)]
            + ['; filament_type = '+';'.join(['PLA']*n)+'\n',
               '; filament_colour = '+';'.join('#'+c for c in colors)+'\n'])

class Dialog:
    def __init__(self, mapping=None, cancel=False):
        self.mapping = mapping
        self.cancel = cancel
        self.calls = []
    def select_mapping(self,*args):
        self.calls.append('mapping')
        if self.cancel: raise ValueError('cancelled')
        return self.mapping
    def select_initial(self,*args):
        self.calls.append('initial')
        return {1:0,2:1,3:2,4:3}
    def confirm_plan(self, plan):
        self.calls.append('confirm')
        if self.cancel: raise ValueError('cancelled')
        assert 'Manual exchanges required: 1' in plan

class InteractiveTests(unittest.TestCase):
    def test_auto_success_silent(self):
        d=Dialog()
        k.transform(sample(),dict(CFG,mapping_mode='interactive'),mock(['000000','FFFFFF']),dialog=d)
        self.assertEqual(d.calls,[])
    def test_always_manual(self):
        d=Dialog({0:2,1:1})
        out,_=k.transform(sample(),dict(CFG,mapping_mode='always'),mock(['000000','FFFFFF']),dialog=d)
        self.assertIn('IFS_MAP_TOOL TOOL=0 SLOT=2\n',out)
        self.assertEqual(d.calls,['mapping'])
    def test_mismatch_prompt(self):
        d=Dialog({0:1,1:2})
        out,_=k.transform(sample(),dict(CFG,mapping_mode='interactive'),mock(['000000','EE851B']),dialog=d)
        self.assertIn('IFS_MAP_TOOL TOOL=1 SLOT=2\n',out)
    def test_cancel(self):
        src=sample(); before=src[:]
        with self.assertRaisesRegex(ValueError,'cancelled'):
            k.transform(src,dict(CFG,mapping_mode='always'),mock(['000000','FFFFFF']),dialog=Dialog(cancel=True))
        self.assertEqual(src,before)
    def test_duplicate(self):
        with self.assertRaisesRegex(ValueError,'distinct'):
            k.transform(sample(),dict(CFG,mapping_mode='always'),mock(['000000','FFFFFF']),dialog=Dialog({0:1,1:1}))
    def test_unloaded(self):
        with self.assertRaisesRegex(ValueError,'not loaded'):
            k.transform(sample(),dict(CFG,mapping_mode='always'),mock(['000000','FFFFFF']),dialog=Dialog({0:1,1:4}))
    def test_material_mismatch(self):
        with self.assertRaisesRegex(ValueError,'material'):
            gui.validate_mapping({0:('PLA',(0,0,0))},{1:('PETG',(0,0,0))},{1},{0:1})
    def test_extended_colour(self):
        with self.assertRaisesRegex(ValueError,'exact colours'):
            gui.validate_mapping({4:('PLA',(0,0,0))},{1:('PLA',(1,1,1))},{1},{4:1},True)
    def test_manual_preview(self):
        d=Dialog()
        out,_=k.transform(sample(5),dict(CFG,mapping_mode='interactive',allow_manual_spool_swaps=True),mock(['000000','FFFFFF','C12E1F','F4EE2A']),lambda u,t:None,dialog=d)
        self.assertEqual(d.calls,['initial','confirm'])
        self.assertEqual(sum(l.startswith('MANUAL_SWAP_PAUSE ') for l in out),1)
    def test_manual_cancel(self):
        with self.assertRaisesRegex(ValueError,'cancelled'):
            k.transform(sample(5),dict(CFG,mapping_mode='interactive',allow_manual_spool_swaps=True),mock(['000000','FFFFFF','C12E1F','F4EE2A']),lambda u,t:None,dialog=Dialog(cancel=True))
    def test_offline_interactive_fails(self):
        def offline(*args): raise OSError('offline')
        with self.assertRaisesRegex(ValueError,'cannot verify printer'):
            k.transform(sample(),dict(CFG,mapping_mode='always',if_offline='skip'),offline,dialog=Dialog())

if __name__=='__main__': unittest.main()
