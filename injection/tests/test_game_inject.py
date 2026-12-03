import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from injection.overlay import game_inject, ltk_data
from injection.overlay.game_inject import Injection


def _delivery(root: Path, digest: str, age_s: float = 0.0) -> Path:
    folder = root / game_inject.PATCHER_SUBDIR / digest
    folder.mkdir(parents=True)
    dll = folder / game_inject.PATCHER_DLL_NAME
    dll.write_bytes(b"dll")
    stamp = time.time() - age_s
    os.utime(dll, (stamp, stamp))
    return dll


class PatcherDllLookupTests(unittest.TestCase):
    def test_newest_delivery_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _delivery(root, "old", age_s=600)
            newest = _delivery(root, "new", age_s=0)
            with patch.object(ltk_data, "ltk_data_candidates", return_value=[root]):
                self.assertEqual(game_inject.latest_patcher_dll(), newest)
                self.assertEqual(len(game_inject.patcher_dll_paths()), 2)

    def test_no_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(ltk_data, "ltk_data_candidates", return_value=[Path(tmp)]):
                self.assertIsNone(game_inject.latest_patcher_dll())


class InjectTests(unittest.TestCase):
    def test_missing_dll(self):
        result = game_inject.inject_dll(os.getpid(), Path(tempfile.gettempdir()) / "nope.dll")
        self.assertFalse(result.ok)
        self.assertIn("does not exist", result.detail)

    def test_unknown_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            dll = Path(tmp) / "a.dll"
            dll.write_bytes(b"dll")
            result = game_inject.inject_dll(0x7FFFFFF0, dll)
        self.assertFalse(result.ok)
        self.assertIn("OpenProcess", result.detail)

    def test_no_pid_on_the_game(self):
        self.assertFalse(game_inject.inject_into_game(object()).ok)

    def test_defers_while_the_host_is_not_listening(self):
        game = MagicMock(pid=os.getpid())
        with patch.object(game_inject, "latest_patcher_dll", return_value=Path(__file__)), \
                patch.object(game_inject, "patcher_pipe_available", return_value=False), \
                patch.object(game_inject, "inject_dll") as inject:
            result = game_inject.inject_into_game(game)
        self.assertFalse(result.ok)
        self.assertIn("not listening", result.detail)
        inject.assert_not_called()


class OverlayManagerInjectionTests(unittest.TestCase):
    def setUp(self):
        from injection.overlay.overlay_manager import OverlayManager

        self.manager = OverlayManager(Path("tools"), Path("mods"), None)
        self.session = {}
        self.game = MagicMock(pid=4242)

    def _inject(self, result: Injection):
        with patch("injection.overlay.overlay_manager.inject_into_game", return_value=result) as inject:
            self.manager._inject_patcher_dll(self.session, self.game)
        return inject

    def test_loaded_once_per_game(self):
        inject = self._inject(Injection(True, False, "loaded"))
        self.assertEqual(inject.call_count, 1)
        self.assertIn(4242, self.session["injected_pids"])
        self._inject(Injection(True, False, "loaded"))
        self.assertEqual(inject.call_count, 1)

    def test_deferred_attempt_retries(self):
        self._inject(Injection(False, False, "the patcher host is not listening yet"))
        self.assertTrue(self.session["injected_pids"] == set())
        self._inject(Injection(True, False, "loaded"))
        self.assertIn(4242, self.session["injected_pids"])

    def test_the_periodic_retry_is_throttled(self):
        with patch.object(self.manager, "_running_game", return_value=self.game) as running, \
                patch.object(self.manager, "_inject_patcher_dll") as inject:
            self.manager._inject_patcher_dll_periodically(self.session)
            self.manager._inject_patcher_dll_periodically(self.session)
        self.assertEqual(inject.call_count, 1)
        self.assertEqual(running.call_count, 1)
        inject.assert_called_once_with(self.session, self.game)

    def test_a_late_game_is_injected_while_the_session_waits(self):
        import psutil

        game = MagicMock()
        game.wait.side_effect = [psutil.TimeoutExpired(1.0), psutil.Error()]
        session = {"ltf": MagicMock(ended=False), "error": None}
        with patch.object(self.manager, "_inject_patcher_dll") as inject, \
                patch.object(self.manager, "_check_patcher_verdict"), \
                patch.object(self.manager, "_check_bridge", return_value=True):
            self.manager._wait_for_game_exit(game, session)
        inject.assert_called_once_with(session, game)


if __name__ == "__main__":
    unittest.main()
