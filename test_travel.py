"""Self-contained post-purge tests; no printer or private G-code required."""
import unittest
import kilnbridge as k

PROFILE = r'''G1 X{((x_after_toolchange + 22) % 264) - 22} Y{242 - ((242 - y_after_toolchange) % 264)} F18000\nG1 Z{z_after_toolchange}'''

def sample(lift='G1 X46.264 Y18.1 Z1.04 F30000', prior='G1 X46.264 Y18.1 Z.64 F12000', dest='G1 X55.62 Y42.245 F30000', z='G1 Z.64'):
    return f'''G90
G21
M83
SAVE_VARIABLE VARIABLE=use_trash_on_print VALUE=2
T0
SET_PRINT_STATS_INFO CURRENT_LAYER=7
{prior}
{lift}
SET_VELOCITY_LIMIT ACCEL=10000
T1
_GOTO_TRASH
SET_FAN_SPEED FAN=fanM106 SPEED=0
_DISABLE_SENSOR
; FLUSH_START
G1 E2 F149
G1 E46.9 F299
_SBROS_TRASH
G1 E-2 F299
; FLUSH_END
_ENABLE_SENSOR
SET_FAN_SPEED FAN=fanM106 SPEED=1
G1 X46.2641 Y18.0996 F18000
G1 Z0.64
M73 P47 R78
{dest}
{z}
G1 E5 F2700
G1 X55.7 Y42.2 E.01
; printer_model = Flashforge AD5X
; print_sequence = by layer
; gcode_flavor = klipper
; use_relative_e_distances = 1
; printable_height = 220
; change_filament_gcode = {PROFILE}
'''.splitlines(keepends=True)

class TravelTests(unittest.TestCase):
    def check_optimized(self, src):
        d=[]; out,n=k.optimize_post_purge_travel(src,d)
        self.assertEqual(n,1,d)
        self.assertIn('G1 Z6.04 F800\n',out)
        self.assertNotIn('G1 X46.2641 Y18.0996 F18000\n',out)
        def protected(ls):
            return [l for l in ls if k._code(l).startswith(('G2 ','G3 ')) or (k._move(k._code(l)) or {}).get('E') is not None]
        self.assertEqual(protected(src),protected(out))
        self.assertIn('tool changes detected: 1; optimized 1; skipped 0',d)
        self.assertEqual(k.optimize_post_purge_travel(out),(out,0))
    def check_skipped(self, src, reason):
        d=[]; out,n=k.optimize_post_purge_travel(src,d)
        self.assertEqual(n,0,d); self.assertEqual(src,out)
        self.assertTrue(any(reason in x for x in d),d)
    def test_full_xyz(self): self.check_optimized(sample())
    def test_vertical(self): self.check_optimized(sample('G1 Z1.04 F30000'))
    def test_linearized_spiral(self): self.check_optimized(sample('G1 X46.5 Y18.3 Z.8\nG1 X46.264 Y18.1 Z1.04 F30000'))
    def test_partial_linear(self): self.check_optimized(sample('G1 X46.264 Z1.04 F30000'))
    def test_clockwise(self): self.check_optimized(sample('G17\nG2 Z1.04 I1.217 J0 P1 F30000'))
    def test_counterclockwise(self): self.check_optimized(sample('G17\nG3 Z1.04 I1.217 J0 P1  F30000'))
    def test_known_intervening_macros(self): self.check_optimized(sample('G17\nG3 Z1.04 I1.217 J0 P1 F30000', 'G1 X46.264 Y18.1\nTIMELAPSE_TAKE_FRAME\nSET_PRINT_STATS_INFO CURRENT_LAYER=7\nG1 E-4.6 F2700'))
    def test_unknown_position(self): self.check_skipped(sample('G1 Z1.04 F30000','CUSTOM_MOVE'), 'unknown pre-swap')
    def test_unsupported_plane(self): self.check_skipped(sample('G18\nG3 Z1.04 I1.217 J0 P1 F30000'), 'unknown pre-swap')
    def test_partial_arc(self): self.check_skipped(sample('G17\nG3 X45 Z1.04 I1.217 J0 F30000'), 'unknown pre-swap')
    def test_multiturn(self): self.check_skipped(sample('G17\nG3 Z1.04 I1.217 J0 P2 F30000'), 'unknown pre-swap')
    def test_duplicate_arc_param(self): self.check_skipped(sample('G17\nG3 Z1.04 I1 J0 I2 P1 F30000'), 'unknown pre-swap')
    def test_arc_center_mode(self): self.check_skipped(sample('G90.1\nG17\nG3 Z1.04 I1.217 J0 P1 F30000'), 'coordinate-frame')
    def test_relative_xyz(self): self.check_skipped(sample('G91\nG1 Z1.04 F30000'), 'not absolute')
    def test_missing_dest_y(self): self.check_skipped(sample(dest='G1 X55.62 F30000'), 'destination lacks full XY')
    def test_missing_dest_z(self): self.check_skipped(sample(z='G1 E1 F2700'), 'destination Z')
    def test_wrong_return(self): self.check_skipped(sample('G1 X45 Y18.1 Z1.04 F30000'), 'return XY')
    def test_out_of_bounds(self): self.check_skipped(sample(dest='G1 X221 Y42.245 F30000'), 'bed bounds')
    def test_insufficient_headroom(self): self.check_skipped(sample('G1 X46.264 Y18.1 Z211 F30000'), 'Z clearance')
    def test_old_marker(self):
        with self.assertRaisesRegex(ValueError,'already processed'): k.transform(['; kilnbridge v0.1.0\n'],{})

if __name__=='__main__': unittest.main()
