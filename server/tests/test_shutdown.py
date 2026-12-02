"""Shutdown helpers (earthd.Server.shutdown_pools, blockworker.ignore_sigint)."""
import signal
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import blockworker  # noqa: E402
import earthd  # noqa: E402


class _FakePool:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def shutdown(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise RuntimeError("boom")


class ShutdownTest(unittest.TestCase):
    def test_shutdown_pools_shuts_every_pool(self):
        p1, p2, p3, p4 = _FakePool(), _FakePool(), _FakePool(), _FakePool()
        srv = SimpleNamespace(
            road_pool=p1,
            far_pool=p2,
            tile_pool=p3,
            block_pools=[p4],
        )
        earthd.Server.shutdown_pools(srv)
        for p in (p1, p2, p3, p4):
            self.assertEqual(p.calls, [{"wait": False, "cancel_futures": True}])

    def test_shutdown_pools_dedupes_and_survives_failures(self):
        shared = _FakePool()
        failing = _FakePool(fail=True)
        srv = SimpleNamespace(
            road_pool=shared,
            sign_pool=shared,
            far_bld_pool=shared,
            tile_pool=failing,
            block_pools=[(shared, object())],
            connections=[SimpleNamespace(close=lambda: (_ for _ in ()).throw(RuntimeError("conn")))],
        )
        earthd.Server.shutdown_pools(srv)
        self.assertEqual(shared.calls, [{"wait": False, "cancel_futures": True}])
        self.assertEqual(failing.calls, [{"wait": False, "cancel_futures": True}])

    def test_worker_ignores_sigint(self):
        prev = signal.getsignal(signal.SIGINT)
        self.addCleanup(signal.signal, signal.SIGINT, prev)
        blockworker.ignore_sigint()
        self.assertIs(signal.getsignal(signal.SIGINT), signal.SIG_IGN)


if __name__ == "__main__":
    unittest.main()
