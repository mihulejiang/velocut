"""导出版本管理（选定终版、清理建议、移到废纸篓）与单镜调色回归测试（仅依赖标准库 unittest）。"""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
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

    def test_old_approval_is_restored_from_log_after_a_later_preview_overwrote_it(self) -> None:
        state = episode_store.get_episode_state(self.ep)
        gate = state["gates"]["gate_2_preview"]
        del gate["approved_versions"]
        gate["version"] = "preview-v4.mp4"
        (self.export_dir / "preview-v4.mp4").touch()
        episode_store.save_episode_state(self.ep, state)

        restored = episode_store.get_episode_state(self.ep)["gates"]["gate_2_preview"]
        self.assertEqual(restored["status"], "pending_review")
        self.assertEqual(restored["approved_versions"], ["preview-v3.mp4"])
        with self.assertRaisesRegex(ValueError, "当前待审预览"):
            episode_store.update_gate_status(self.ep, "gate_2_preview", "approved", version="preview-v3.mp4")
        episode_store.update_gate_status(self.ep, "gate_2_preview", "approved", version="preview-v4.mp4")
        qa_publish.select_final(self.ep, "final-v2.mp4")
        self.assertTrue(self._plan()["preview-v3.mp4"]["protected"])
        self.assertTrue(self._plan()["preview-v4.mp4"]["protected"])
        with self.assertRaises(PermissionError):
            qa_publish.trash_exports(self.ep, ["preview-v3.mp4"])

    def test_returned_preview_loses_approval_and_remains_returned_after_legacy_recovery(self) -> None:
        version = "preview-v3.mp4"
        for status in ("revision_requested", "changes_requested", "rejected"):
            with self.subTest(status=status):
                episode_store.update_gate_status(self.ep, "preview", "approved", version=version)
                gate = episode_store.update_gate_status(self.ep, "preview", status, version=version)["gate_2_preview"]
                self.assertNotIn(version, gate["approved_versions"])
        (self.export_dir / "preview-v4.mp4").touch()
        episode_store.update_episode_state(self.ep, lambda state: episode_store.record_preview_ready(state, "preview-v4.mp4"))
        self.assertFalse(self._plan()[version]["protected"])
        state = episode_store.get_episode_state(self.ep)
        gate = state["gates"]["gate_2_preview"]
        gate.pop("review_history_version")
        gate["approved_versions"].append(version)  # Left behind by previous builds on a return.
        episode_store.save_episode_state(self.ep, state)
        self.assertNotIn(version, episode_store.get_episode_state(self.ep)["gates"]["gate_2_preview"]["approved_versions"])
        (self.export_dir.parent / "episode_state.json").unlink()
        self.assertNotIn(version, episode_store.get_episode_state(self.ep)["gates"]["gate_2_preview"]["approved_versions"])

    def test_new_gate_cannot_approve_a_standalone_vertical_or_stale_landscape_preview(self) -> None:
        ep = "new_gate"
        episode_store.create_episode(ep, str(self.episodes_dir.parent / "raw"))
        export = episode_store.get_episode_dir(ep) / "03_export"
        for filename in ("preview-v1.mp4", "preview-v2.mp4", "vertical-v1.mp4"):
            (export / filename).touch()
        for wrong in ("preview-v1.mp4", "vertical-v1.mp4"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                episode_store.update_gate_status(ep, "preview", "approved", version=wrong)
        gate = episode_store.update_gate_status(ep, "preview", "approved", version="preview-v2.mp4")["gate_2_preview"]
        self.assertEqual(gate["version"], "preview-v2.mp4")

    def test_legacy_final_gate_recovers_the_latest_real_preview(self) -> None:
        ep_dir = self.export_dir.parent
        log = ep_dir / "PRODUCTION_LOG.md"
        for prior_approved in (False, True):
            with self.subTest(prior_approved=prior_approved):
                log.write_text(
                    ("## 强制闸门 2（预览验收） — approved（日期）\n- **关联版本**：`preview-v1.mp4`\n" if prior_approved else "")
                    + "## 强制闸门 2（预览验收） — approved（日期）\n- **关联版本**：`final-v1.mp4`\n",
                    encoding="utf-8",
                )
                state = episode_store.get_episode_state(self.ep)
                state["gates"]["gate_2_preview"] = {"version": "final-v1.mp4", "status": "approved"}
                episode_store.save_episode_state(self.ep, state)
                gate = episode_store.get_episode_state(self.ep)["gates"]["gate_2_preview"]
                self.assertEqual((gate["status"], gate["version"]), ("pending_review", "preview-v3.mp4"))
                self.assertEqual(gate["approved_versions"], ["preview-v1.mp4"] if prior_approved else [])
                episode_store.update_gate_status(self.ep, "preview", "approved", version="preview-v3.mp4")

    def test_retired_and_parallel_exports_never_share_an_identity(self) -> None:
        qa_publish.trash_exports(self.ep, ["final-v3.mp4"])
        ep_dir = self.export_dir.parent
        work = ep_dir / "02_work"
        (work / "segments_final_v5").mkdir()
        # Older installations did not leave allocation receipts. Their cleanup log may
        # be the only evidence once both the MP4 and its segment directory have gone.
        episode_store.append_production_log(self.ep, "导出版本移到废纸篓", "- **已移到废纸篓**：`final-v7.mp4` (1 MB)")
        episode_store.update_episode_state(self.ep, lambda state: state.update(export_music={"final-v9.mp4": {}}))
        with ThreadPoolExecutor(max_workers=4) as pool:
            names = list(pool.map(lambda _: episode_store.reserve_export_path(ep_dir, "final").name, range(4)))
        self.assertEqual(set(names), {f"final-v{i}.mp4" for i in range(10, 14)})
        self.assertEqual(episode_store.reserve_export_path(ep_dir, "preview").name, "preview-v4.mp4")

    def test_missing_state_only_recovers_versioned_historical_approval(self) -> None:
        ep_dir = self.export_dir.parent
        (ep_dir / "episode_state.json").unlink()
        log = ep_dir / "PRODUCTION_LOG.md"
        log.write_text(
            "## Phase 4 预览\n- **预览版 v1（当前最新版）**：早期样片\n"
            "  - **用户验收结论**：**已通过**，继续制作。\n"
            "## Phase 4：渲染输出 `preview-v3.mp4`\n- 闸门 2 待验收\n", encoding="utf-8"
        )
        gate = episode_store.get_episode_state(self.ep)["gates"]["gate_2_preview"]
        self.assertEqual((gate["version"], gate["status"]), ("preview-v3.mp4", "pending_review"))
        self.assertEqual(gate["approved_versions"], ["preview-v1.mp4"])
        self.assertTrue(self._plan()["preview-v1.mp4"]["protected"])
        self.assertEqual(self._plan()["preview-v3.mp4"]["reason"], "当前待审预览")
        self.assertFalse((ep_dir / "episode_state.json").exists())
        log.write_text("## 最终验收已通过\n", encoding="utf-8")
        gate = episode_store.get_episode_state(self.ep)["gates"]["gate_2_preview"]
        self.assertEqual((gate["status"], gate["approved_versions"]), ("pending_review", []))

    def test_missing_state_keeps_newer_vertical_pending(self) -> None:
        ep_dir = self.export_dir.parent
        for file in self.export_dir.glob("preview-v*.mp4"):
            file.unlink()
        (ep_dir / "episode_state.json").unlink()
        for name in ("vertical-v1.mp4", "vertical-v2.mp4"):
            (self.export_dir / name).touch()
        (ep_dir / "PRODUCTION_LOG.md").write_text(
            "## 强制闸门 2（预览验收） — approved（2026-12-01）\n- **关联版本**：`vertical-v1.mp4`\n",
            encoding="utf-8",
        )
        gate = episode_store.get_episode_state(self.ep)["gates"]["gate_2_preview"]
        self.assertEqual((gate["version"], gate["status"]), ("vertical-v2.mp4", "pending_review"))
        self.assertEqual(gate["approved_versions"], ["vertical-v1.mp4"])

    def test_draft_and_stale_decisions_leave_pending_preview_unchanged(self) -> None:
        current = "preview-v3.mp4"
        episode_store.update_episode_state(self.ep, lambda state: episode_store.record_preview_ready(state, current))
        before = episode_store.get_episode_state(self.ep)["gates"]["gate_2_preview"]
        for status in ("approved", "revision_requested", "changes_requested"):
            for name in ("", "preview-v1.mp4", "preview-v17.mp4", "final-v1.mp4"):
                with self.subTest(status=status, name=name), self.assertRaises(ValueError):
                    episode_store.update_gate_status(self.ep, "preview", status, version=name)
        self.assertEqual(episode_store.get_episode_state(self.ep)["gates"]["gate_2_preview"], before)
        result = episode_store.update_gate_status(self.ep, "preview", "revision_requested", version=current)
        self.assertEqual(result["gate_2_preview"]["status"], "revision_requested")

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
