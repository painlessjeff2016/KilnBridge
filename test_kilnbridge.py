"""Offline tests. Place the three original G-code fixtures next to this file."""
import unittest
import tempfile
from pathlib import Path
import kilnbridge as k
ROOT=Path(__file__).parent
CUBE=ROOT/'Cube_PLA_21m55s.gcode'
EXT=ROOT/'Santa_Claus_Legos_brick_style_(optimized).gcode'
SANTA=ROOT/'Lego+Santa_AD5X_PLA_27m46s.gcode'

def read(p): return p.read_text().splitlines(keepends=True)
def e_moves(lines):
    return [k._code(l) for l in lines if (m:=k._move(k._code(l))) and 'E' in m]
def mock(colors, **opts):
    slots={i+1:('PLA',k.parse_color(c)) for i,c in enumerate(colors)}
    st=dict(connected=True,channel_count=4,error=None,map_mode='fixed',busy=False,tube_blocked=False,auto_refill=True,refill_match='exact',tool_map={str(i):i+1 for i in range(4)})
    st.update(opts)
    return lambda url,timeout:(slots,set(slots),st)
CFG={'printer_url':'http://mock'}
@unittest.skipUnless(all(p.is_file() for p in (CUBE, EXT, SANTA)), "private integration fixtures not available")
class BridgeTests(unittest.TestCase):
    def test_extended(self):
        src=read(EXT); out,msg=k.transform(src,CFG,mock(['C12E1F','000000']))
        self.assertEqual(k.used_tools(out),[0,1]); self.assertIn('PRINT_START BED=60 EXTRUDER=220 TOOL=1\n',out)
        self.assertEqual(e_moves(src),e_moves(out)); self.assertIn('IFS_MAP_TOOL TOOL=0 SLOT=1\n',out)
        self.assertIn('IFS_MAP_TOOL TOOL=1 SLOT=2\n',out)
        self.assertFalse(any(l.startswith('; MD5:') for l in out))
    def test_travel(self):
        # This historical fixture already has a compacted mapping header.
        # Remove the old map block for this isolated travel+mapping test.
        src=k.strip_previous(read(SANTA)); out,msg=k.transform(src,dict(CFG,optimize_post_purge_travel=True),mock(['C12E1F','000000','FFFFFF','F4EE2A']))
        self.assertIn('optimized 18',msg); self.assertEqual(e_moves(src),e_moves(out)); self.assertEqual(k.used_tools(src),k.used_tools(out))
    def test_travel_disabled(self):
        src=k.strip_previous(read(SANTA)); out,msg=k.transform(src,CFG,mock(['C12E1F','000000','FFFFFF','F4EE2A']))
        self.assertFalse(any(l.startswith(k._TRAVEL_MARK) for l in out))
    def test_ambiguous_travel(self):
        src=k.strip_previous(read(SANTA)); src=[l.replace('G1 X126.337 Y87.165 F30000','G1 X126.337 F30000') for l in src]; out,msg=k.transform(src,dict(CFG,optimize_post_purge_travel=True),mock(['C12E1F','000000','FFFFFF','F4EE2A']))
        self.assertIn('optimized 17',msg)
    def test_preview(self):
        plan=k.manual_swap_plan(read(CUBE)); self.assertEqual(len(plan['swaps']),1); self.assertEqual(plan['swaps'][0]['line'],8569); self.assertEqual(plan['swaps'][0]['slot'],3)
    def test_manual_off(self):
        with self.assertRaisesRegex(ValueError,'more than four'): k.transform(read(CUBE),CFG,mock(['FFFFFF','AE835B','C12E1F','F4EE2A']))
    def test_manual_beta(self):
        src=read(CUBE); out,msg=k.transform(src,dict(CFG,allow_manual_spool_swaps=True,optimize_post_purge_travel=True),mock(['FFFFFF','AE835B','C12E1F','F4EE2A']),lambda u,t:None)
        self.assertEqual(e_moves(src),e_moves(out)); self.assertEqual(sum(l.startswith('MANUAL_SWAP_PAUSE ') for l in out),1)
        self.assertIn('Manual exchanges required: 1',msg); self.assertIn('Travel optimization skipped',msg)
        self.assertFalse(any(k._code(l)=='T4' for l in out))
    def test_missing_macro(self):
        def missing(u,t): raise ValueError('manual swap beta macros are missing')
        with self.assertRaisesRegex(ValueError,'macros are missing'): k.transform(read(CUBE),dict(CFG,allow_manual_spool_swaps=True),mock(['FFFFFF','AE835B','C12E1F','F4EE2A']),missing)
    def test_missing_spool(self):
        with self.assertRaisesRegex(ValueError,'no exact loaded match'): k.transform(read(EXT),CFG,mock(['C12E1F']))
    def test_reprocess(self):
        with self.assertRaisesRegex(ValueError,'already transformed'): k.transform(read(SANTA),CFG,mock(['C12E1F','000000','FFFFFF','F4EE2A']))
        out,_=k.transform(read(EXT),CFG,mock(['C12E1F','000000']))
        with self.assertRaisesRegex(ValueError,'already processed'): k.transform(out,CFG)
    def test_offline_failure(self):
        def offline(u,t): raise OSError('offline')
        with self.assertRaisesRegex(ValueError,'cannot verify printer'): k.transform(read(EXT),CFG,offline)
    def test_cli_failure_preserves_source(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'job.gcode'; p.write_bytes(EXT.read_bytes()); c=Path(d)/'config.json'; c.write_text('{"printer_url":""}')
            before=p.read_bytes(); self.assertEqual(k.main(['--config',str(c),str(p)]),1); self.assertEqual(p.read_bytes(),before)
if __name__=='__main__': unittest.main()
