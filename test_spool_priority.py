import unittest
from kilnbridge import prefer_spool


class SpoolPriorityTests(unittest.TestCase):
    def setUp(self):
        identity = ("PLA", (0, 0, 0), "bambu lab", "black")
        self.weights = {
            1: {"weight": 950, "spool_id": 101, "identity": identity},
            2: {"weight": 35, "spool_id": 102, "identity": identity},
        }

    def test_lowest_weight(self):
        self.assertEqual(prefer_spool(0, [1, 2], self.weights), 2)

    def test_missing_weight(self):
        self.assertEqual(prefer_spool(0, [1, 2], {}), 1)

    def test_tie(self):
        self.weights[2]["weight"] = 950
        self.assertEqual(prefer_spool(0, [1, 2], self.weights), 1)

    def test_different_identity(self):
        self.weights[2]["identity"] = ("PLA", (0, 0, 0), "elegoo", "black")
        self.assertEqual(prefer_spool(0, [1, 2], self.weights), 1)

    def test_duplicate_id(self):
        self.weights[2]["spool_id"] = 101
        self.assertEqual(prefer_spool(0, [1, 2], self.weights), 1)

    def test_single_match(self):
        self.assertEqual(prefer_spool(0, [2], self.weights), 2)


if __name__ == "__main__":
    unittest.main()
