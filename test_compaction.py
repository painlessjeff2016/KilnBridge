"""Self-contained regression tests for legacy Orca wiping vectors."""
import unittest
import kilnbridge as k
from test_kilnbridge import mock, CFG, e_moves

COLORS = '#F55A74;#00AE42;#5E43B7;#FFFFFF;#C8C8C8;#AE835B;#6F5034;#000000'
DEFAULT = ','.join(['70'] * 10)


def sample(wiping=DEFAULT, flush=None, matrix=None):
    if flush is None:
        flush = ','.join(str(i) for i in range(16))
    if matrix is None:
        matrix = ','.join(str(i) for i in range(64))
    return f'''PRINT_START BED=60 EXTRUDER=220 TOOL=7
T7
G1 E12 F300
T5
G1 E34 F300
; filament_colour = {COLORS}
; filament_type = PLA;PLA;PLA;PLA;PLA;PLA;PLA;PLA
; flush_volumes_vector = {flush}
; flush_volumes_matrix = {matrix}
; wiping_volumes_extruders = {wiping}
'''.splitlines(keepends=True)


class CompactionTests(unittest.TestCase):
    def test_eight_filaments(self):
        src = sample()
        out, _ = k.transform(src, CFG, mock(['AE835B', '000000']))
        self.assertEqual(k.used_tools(out), [0, 1])
        self.assertIn('PRINT_START BED=60 EXTRUDER=220 TOOL=1\n', out)
        self.assertIn('IFS_MAP_TOOL TOOL=0 SLOT=1\n', out)
        self.assertIn('IFS_MAP_TOOL TOOL=1 SLOT=2\n', out)
        self.assertIn('; wiping_volumes_extruders = ' + DEFAULT + '\n', out)
        self.assertIn('; flush_volumes_vector = 10,11,14,15\n', out)
        self.assertIn('; flush_volumes_matrix = 45,47,61,63\n', out)
        self.assertEqual(e_moves(src), e_moves(out))

    def test_decimal_default(self):
        wiping = ','.join(['70.0'] * 10)
        out, _ = k.compact(sample(wiping), [5, 7], 8)
        self.assertIn('; wiping_volumes_extruders = ' + wiping + '\n', out)

    def test_correctly_sized_wiping_vector(self):
        out, _ = k.compact(sample(','.join(map(str, range(16)))), [5, 7], 8)
        self.assertIn('; wiping_volumes_extruders = 10,11,14,15\n', out)

    def test_custom_mismatched_wiping_vector(self):
        with self.assertRaisesRegex(ValueError, 'unexpected wiping_volumes_extruders size'):
            k.compact(sample('71,' + ','.join(['70'] * 9)), [5, 7], 8)

    def test_flush_vector_stays_strict(self):
        with self.assertRaisesRegex(ValueError, 'unexpected flush_volumes_vector size'):
            k.compact(sample(flush=DEFAULT), [5, 7], 8)

    def test_flush_matrix_stays_strict(self):
        with self.assertRaisesRegex(ValueError, 'unexpected flush_volumes_matrix size'):
            k.compact(sample(matrix=DEFAULT), [5, 7], 8)


if __name__ == '__main__':
    unittest.main()
