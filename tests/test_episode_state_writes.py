"""期次状态并发写入回归测试（仅依赖标准库 unittest）。"""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import config, episode_store  # noqa: E402

EP = "2026-12-02_状态测试"


class _EpisodeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.episodes_dir = Path(self._tmp.name) / "episodes"
        self.episodes_dir.mkdir()
        raw_dir = Path(self._tmp.name) / "raw"
        raw_dir.mkdir()
        self._patches = [
            mock.patch.object(config, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(episode_store, "EPISODES_DIR", self.episodes_dir),
        ]
        for p in self._patches:
            p.start()
        episode_store.create_episode(name=EP, raw_dir=str(raw_dir))

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()


class UpdateEpisodeStateTest(_EpisodeTestCase):
    def test_update_reads_latest_state_instead_of_stale_snapshot(self) -> None:
        # 模拟长渲染：开头取了快照，期间用户改了设置并通过闸门 1
        stale = episode_store.get_episode_state(EP)
        episode_store.update_episode_settings(EP, telemetry_file="/rides/new.gpx")
        episode_store.update_gate_status(EP, "gate_1_shotlist", "approved")
        self.assertIsNone(stale.get("telemetry_file"))

        # 渲染结束只写自己的结果
        episode_store.update_episode_state(EP, lambda s: s.update(latest_final="final-v1.mp4"))

        latest = episode_store.get_episode_state(EP)
        self.assertEqual(latest["latest_final"], "final-v1.mp4")
        self.assertEqual(latest["telemetry_file"], "/rides/new.gpx")
        self.assertEqual(latest["gates"]["gate_1_shotlist"]["status"], "approved")

    def test_concurrent_updates_do_not_lose_writes(self) -> None:
        def bump(key: str) -> None:
            for _ in range(20):
                episode_store.update_episode_state(EP, lambda s: s.update({key: int(s.get(key, 0)) + 1}))

        threads = [threading.Thread(target=bump, args=(f"counter_{i}",)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        latest = episode_store.get_episode_state(EP)
        for i in range(4):
            self.assertEqual(latest[f"counter_{i}"], 20)

    def test_failed_mutation_does_not_save(self) -> None:
        def boom(state: dict[str, Any]) -> None:
            state["latest_final"] = "half-done.mp4"
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            episode_store.update_episode_state(EP, boom)
        self.assertNotEqual(episode_store.get_episode_state(EP).get("latest_final"), "half-done.mp4")


if __name__ == "__main__":
    unittest.main()
