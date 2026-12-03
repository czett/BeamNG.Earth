"""Unit tests for server/cdn.py optional mtrelease / overturepick / netfetch fallbacks."""
import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import cdn as cdn_mod  # noqa: E402


class CdnFallbackTest(unittest.TestCase):
    def test_imports_and_dem_release_without_mtrelease_or_overturepick(self):
        with mock.patch.dict(sys.modules, {"mtrelease": None, "overturepick": None}):
            cdn = importlib.reload(cdn_mod)
            with tempfile.TemporaryDirectory() as tmp:
                os.makedirs(os.path.join(tmp, "cdn"), exist_ok=True)
                sw_path = os.path.join(tmp, "cdn", "cdn.json")

                with open(sw_path, "w", encoding="utf-8") as fh:
                    json.dump({"dem": {"bngmt": {"enabled": True, "release": "0.0.13"}}}, fh)
                self.assertEqual(cdn.dem_release(None, tmp), "0.0.13")

                for bad in ("", "   ", "../evil", "a/b", "a\\b", None, 123):
                    with open(sw_path, "w", encoding="utf-8") as fh:
                        json.dump({"dem": {"bngmt": {"enabled": True, "release": bad}}}, fh)
                    self.assertIsNone(cdn.dem_release(None, tmp), f"expected None for {bad!r}")

    def test_uses_mtrelease_when_present(self):
        fake_mt = types.ModuleType("mtrelease")
        calls = []

        def fake_release_ok(rel):
            calls.append(rel)
            return rel == "0.0.99"

        fake_mt.release_ok = fake_release_ok
        with mock.patch.dict(sys.modules, {"mtrelease": fake_mt}):
            cdn = importlib.reload(cdn_mod)
            with tempfile.TemporaryDirectory() as tmp:
                os.makedirs(os.path.join(tmp, "cdn"), exist_ok=True)
                sw_path = os.path.join(tmp, "cdn", "cdn.json")
                with open(sw_path, "w", encoding="utf-8") as fh:
                    json.dump({"dem": {"bngmt": {"enabled": True, "release": "0.0.99"}}}, fh)
                self.assertEqual(cdn.dem_release(None, tmp), "0.0.99")
                self.assertEqual(calls, ["0.0.99"])

                with open(sw_path, "w", encoding="utf-8") as fh:
                    json.dump({"dem": {"bngmt": {"enabled": True, "release": "0.0.13"}}}, fh)
                self.assertIsNone(cdn.dem_release(None, tmp))

    def test_switch_fetch_and_clouds_on_without_overturepick(self):
        with mock.patch.dict(sys.modules, {"mtrelease": None, "overturepick": None}):
            cdn = importlib.reload(cdn_mod)

            class FakeFetcher:
                def get(self, url, *, kind="demand"):
                    return types.SimpleNamespace(body=json.dumps({"radar": {"clouds": True}}).encode("utf-8"))

            with tempfile.TemporaryDirectory() as tmp:
                doc = cdn.switch(FakeFetcher(), tmp)
                self.assertEqual(doc, {"radar": {"clouds": True}})
                self.assertTrue(cdn.clouds_on(tmp))


if __name__ == "__main__":
    unittest.main()
