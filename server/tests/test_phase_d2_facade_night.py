"""Unit tests for Phase D2 residential window glow and sun-elevation modulation in facade_style.py."""

import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "de_street_enhancer")))

from de_street_enhancer import facade_style  # noqa: E402


class TestPhaseD2FacadeNight(unittest.TestCase):
    def test_is_residential_spec(self):
        res = SimpleNamespace(de_in=True, cls="house", windows=True, shop=False)
        res_yes = SimpleNamespace(de_in=True, cls="yes", windows=True, shop=False)
        shop = SimpleNamespace(de_in=True, cls="yes", windows=True, shop=True)
        garage = SimpleNamespace(de_in=True, cls="garage", windows=False, shop=False)
        outside = SimpleNamespace(de_in=False, cls="house", windows=True, shop=False)

        self.assertTrue(facade_style.is_residential_spec(res))
        self.assertTrue(facade_style.is_residential_spec(res_yes))
        self.assertFalse(facade_style.is_residential_spec(shop))
        self.assertFalse(facade_style.is_residential_spec(garage))
        self.assertFalse(facade_style.is_residential_spec(outside))

    def test_deterministic_residential_window_subset(self):
        m1 = facade_style.residential_window_glow_subset(4242, 120)
        m2 = facade_style.residential_window_glow_subset(4242, 120)
        m_other = facade_style.residential_window_glow_subset(9999, 120)

        self.assertEqual(m1, m2)
        self.assertNotEqual(m1, m_other)
        lit_count = sum(1 for v in m1 if v)
        self.assertGreaterEqual(lit_count, 25)
        self.assertLessEqual(lit_count, 65)

    def test_sun_elevation_emissive_scale_and_nits(self):
        self.assertEqual(facade_style.sun_elevation_emissive_scale(30.0), 0.0)
        self.assertEqual(facade_style.residential_window_emissive_nits(30.0), 0.0)

        dusk_scale = facade_style.sun_elevation_emissive_scale(0.0)
        self.assertAlmostEqual(dusk_scale, 0.5, places=4)
        self.assertAlmostEqual(facade_style.residential_window_emissive_nits(0.0), 8.0, places=3)

        self.assertEqual(facade_style.sun_elevation_emissive_scale(-10.0), 1.0)
        self.assertEqual(
            facade_style.residential_window_emissive_nits(-10.0),
            facade_style.DE_RESIDENTIAL_WIN_MAX_NITS,
        )


if __name__ == "__main__":
    unittest.main()
