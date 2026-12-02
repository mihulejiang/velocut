"""导出版本管理（选定终版、清理建议、移到废纸篓）与单镜调色回归测试（仅依赖标准库 unittest）。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import config, episode_store, qa_publish, renderer


class ExportVersionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="velocut_exports_")
        root = Path(self._tmp.name)
        self.episodes_dir = root / "episodes"
        self.episodes_dir.mkdir()
        self.trash = root / "Trash"
        raw = root / "raw"
        raw.mkdir()
        self._patches = [
            mock.patch.object(config, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(episode_store, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(qa_publish, "TRASH_DIR", self.trash),
        ]
        for p in self._patches:
            p.start()
        self.ep = "ep_exports"
        episode_store.create_episode(self.ep, str(raw))
        self.export_dir = self.episodes_dir / self.ep / "03_export"
        for name in ("preview-v1.mp4", "preview-v2.mp4", "preview-v3.mp4", "final-v1.mp4", "final-v2.mp4", "final-v3.mp4"):
            (self.export_dir / name).write_bytes(b"x" * 2048)
        episode_store.update_gate_status(self.ep, "gate_2_preview", "approved", version="preview-v3.mp4")

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def _plan(self) -> dict[str, dict]:
        return {i["filename"]: i for i in qa_publish.plan_export_cleanup(self.ep)["items"]}

    def test_nothing_is_recommended_before_a_final_is_selected(self) -> None:
        plan = self._plan()
        self.assertFalse(any(i["recommended"] for i in plan.values()))
        self.assertTrue(plan["preview-v3.mp4"]["protected"])

    def test_selected_final_survives_a_later_render_and_drives_the_plan(self) -> None:
        qa_publish.select_final(self.ep, "final-v2.mp4", "用户回复可以")
        # 模拟之后又渲染了新终版：renderer 会改 latest_final 与 final_status
        state = episode_store.get_episode_state(self.ep)
        state.update(latest_final="final-v3.mp4", final_status="pending_user_acceptance")
        episode_store.save_episode_state(self.ep, state)

        detail = episode_store.get_episode_detail(self.ep)
        self.assertEqual(detail["selected_final"]["filename"], "final-v2.mp4")
        plan = self._plan()
        self.assertEqual(
            {n for n, i in plan.items() if i["recommended"]}, {"final-v1.mp4", "preview-v1.mp4", "preview-v2.mp4"}
        )
        self.assertEqual({n for n, i in plan.items() if i["protected"]}, {"final-v2.mp4", "preview-v3.mp4"})
        self.assertFalse(plan["final-v3.mp4"]["recommended"])

    def test_only_finals_can_be_selected(self) -> None:
        with self.assertRaises(ValueError):
            qa_publish.select_final(self.ep, "preview-v1.mp4")
        with self.assertRaises(PermissionError):
            qa_publish.select_final(self.ep, "../episode_state.json")
        with self.assertRaises(FileNotFoundError):
            qa_publish.select_final(self.ep, "final-v9.mp4")

    def test_trash_moves_old_versions_and_refuses_protected_ones(self) -> None:
        qa_publish.select_final(self.ep, "final-v2.mp4")
        with self.assertRaises(PermissionError):
            qa_publish.trash_exports(self.ep, ["preview-v1.mp4", "final-v2.mp4"])
        with self.assertRaises(PermissionError):
            qa_publish.trash_exports(self.ep, ["preview-v3.mp4"])
        self.assertTrue((self.export_dir / "preview-v1.mp4").exists(), "被拦截时不应移走任何文件")

        res = qa_publish.trash_exports(self.ep, ["preview-v1.mp4", "final-v1.mp4"])
        self.assertEqual({m["filename"] for m in res["moved"]}, {"preview-v1.mp4", "final-v1.mp4"})
        self.assertFalse((self.export_dir / "preview-v1.mp4").exists())
        self.assertTrue((self.trash / f"{self.ep}__preview-v1.mp4").is_file())
        self.assertTrue((self.export_dir / "final-v2.mp4").exists())
        log = (self.episodes_dir / self.ep / "PRODUCTION_LOG.md").read_text(encoding="utf-8")
        self.assertIn("导出版本移到废纸篓", log)

        # 同名再次移入废纸篓时不覆盖已有文件
        (self.export_dir / "preview-v2.mp4").write_bytes(b"y")
        (self.trash / f"{self.ep}__preview-v2.mp4").write_bytes(b"old")
        qa_publish.trash_exports(self.ep, ["preview-v2.mp4"])
        self.assertEqual((self.trash / f"{self.ep}__preview-v2.mp4").read_bytes(), b"old")


class ShotColorPresetTests(unittest.TestCase):
    def test_explicit_shot_preset_wins_over_keyword_auto(self) -> None:
        presets = {"safa_hdr_daylight": {}, "safa_hdr_golden_hour": {}, "safa_hdr_neutral": {}}
        auto, _ = renderer._pick_preset_for_shot(
            {"act": "Act4 落日"}, presets, "safa_hdr_daylight", "safa_hdr_golden_hour"
        )
        explicit, _ = renderer._pick_preset_for_shot(
            {"act": "Act4 落日", "color_preset": "safa_hdr_neutral"}, presets, "safa_hdr_daylight", "safa_hdr_golden_hour"
        )
        self.assertEqual((auto, explicit), ("safa_hdr_golden_hour", "safa_hdr_neutral"))

    def test_shotlist_markdown_lists_the_grade(self) -> None:
        md = episode_store.render_shotlist_markdown(
            {
                "target_fps": 24,
                "shots": [
                    {"shot_id": "C01", "act": "A", "filename": "a.mp4", "start_sec": 0, "end_sec": 3, "color_preset": "safa_hdr_neutral"},
                    {"shot_id": "C02", "act": "B", "filename": "b.mp4", "start_sec": 0, "end_sec": 3},
                ],
            }
        )
        self.assertIn("| 调色 |", md)
        self.assertIn("safa_hdr_neutral", md)
        self.assertIn("| 自动 |", md)


if __name__ == "__main__":
    unittest.main()
