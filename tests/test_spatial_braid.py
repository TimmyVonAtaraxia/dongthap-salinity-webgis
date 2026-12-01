"""Tests for braid (parallel channel) membership in scripts/spatial/routes.py (B1-ExtendedNetwork)."""
import unittest

from scripts.spatial import routes as rt


def line(gid, up, down, km, width=400.0, name="Main"):
    return dict(gid=gid, up=up, down=down, length_km=km, geo_km=km, pts=[(0, 0), (1, 0)], name=name, width=width)


# outlet O <- n1 <- (route channel R: n2->n1, 10 km) / (braid: n2->a->n1 via 4 + 6.5 km) <- n2 <- T (terminus)
LINES = [
    line(1, "n1", "O", 5.0),            # 0 outlet reach
    line(2, "n2", "n1", 10.0),          # 1 route channel
    line(3, "n2", "a", 4.0),            # 2 braid part 1
    line(4, "a", "n1", 6.5),            # 3 braid part 2
    line(5, "T", "n2", 3.0),            # 4 upstream reach
    line(6, "a", "c", 2.0, width=50.0),  # 5 narrow canal leaving the braid
    line(7, "n1", "x", 3.0),            # 6 side distributary that never returns
]
ROUTE = {"lines": {0: (5.0, 0.0), 1: (15.0, 5.0), 4: (18.0, 15.0)}}


class BraidTests(unittest.TestCase):
    def test_finds_braid_and_projects_chainage(self):
        braids = rt.braid_channels(LINES, ROUTE)
        self.assertEqual(len(braids), 1)
        b = braids[0]
        self.assertEqual((b["from_node"], b["to_node"]), ("n2", "n1"))
        self.assertAlmostEqual(b["channel_km"], 10.5)
        self.assertEqual(sorted(b["lines"]), [2, 3])
        # 2 km into line 3 (from n2): fraction 2/10.5 of the braid, route span 15 -> 5
        self.assertAlmostEqual(rt.braid_position(b, 2, 2.0), 15.0 - 10.0 * 2.0 / 10.5)
        # line 4 starts 4 km from n2
        self.assertAlmostEqual(rt.braid_position(b, 3, 6.5), 5.0)
        self.assertIsNone(rt.braid_position(b, 5, 1.0))

    def test_rejects_narrow_or_too_long_channels(self):
        narrow = [dict(ln) for ln in LINES]
        narrow[3]["width"] = 150.0
        self.assertEqual(rt.braid_channels(narrow, ROUTE), [])
        long_ = [dict(ln) for ln in LINES]
        long_[3]["length_km"] = 20.0  # 24 km against a 10 km route span: ratio > 1.5
        self.assertEqual(rt.braid_channels(long_, ROUTE), [])

    def test_extended_positions_keep_route_points(self):
        snaps = {"ON": dict(line=1, along_km=5.0), "BR": dict(line=2, along_km=2.0), "OFF": dict(line=6, along_km=1.0)}
        pos = rt.positions_extended({"R": ROUTE}, {"R": rt.braid_channels(LINES, ROUTE)}, snaps)
        self.assertAlmostEqual(pos["R"]["ON"], 10.0)
        self.assertAlmostEqual(pos["R"]["BR"], 15.0 - 10.0 * 2.0 / 10.5)
        self.assertNotIn("OFF", pos["R"])


if __name__ == "__main__":
    unittest.main()
