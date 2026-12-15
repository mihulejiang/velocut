"""成片派生只使用临时目录中的合成输入。"""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pipeline import beat_sync, config, derive, episode_store, qa_publish, renderer


class DeriveTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for module, key, value in (
            (config, "WORKSPACE_ROOT", self.root),
            (config, "EPISODES_DIR", self.root / "episodes"),
            (episode_store, "EPISODES_DIR", self.root / "episodes"),
            (beat_sync, "CATALOG_PATH", self.root / "bgm" / "catalog.json"),
        ):
            patch = mock.patch.object(module, key, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.name = "合成示例"
        self.raw = self.root / "raw"
        self.raw.mkdir()
        episode_store.create_episode(self.name, str(self.raw))
        self.ep = episode_store.get_episode_dir(self.name)
        self.preview = self.ep / "03_export" / "preview-v1.mp4"
        self.beats = {
            "phase_sec": 0.13, "strong_beat_interval_sec": 0.5, "selected_bgm_start_sec": 1.1,
            "sections": {"primary_drop_sec": 14.13},
            "beats": [{"time_sec": 0.13 + k / 2} for k in range(60)],
        }
        config.save_json(self.ep / "01_analysis" / "beats.json", self.beats)
        self.sl = episode_store.save_shotlist(self.name, {
            "target_fps": 12,
            "shots": [{"start_sec": 0, "end_sec": 5.2, "filename": f"synthetic-{i}.mp4",
                       "is_climax": i == 2} for i in range(5)],
            "bgm": {"track": "Synthetic", "artist": "Test", "license": "Local", "bgm_start_sec": 1.1},
        })["shotlist"]

    def _approve(self):
        episode_store.update_gate_status(self.name, "shotlist", "approved")
        if not self.preview.exists():
            self.preview.touch()
        episode_store.update_gate_status(self.name, "preview", "approved", version=self.preview.name)

    def test_requires_approved_source_and_validates_batch(self):
        self.preview.touch()
        with self.assertRaisesRegex(ValueError, "闸门 2"):
            derive.validate_run(self.name, {})
        self._approve()
        for options in [{"kind": "bad"}, {"count": True}, {"duration_sec": float("nan")}, {"layouts": []},
                        {"layouts": ["scale=1"]}, {"count": 7}, {"item_id": "../a"}]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                derive.validate_run(self.name, options)
        self.assertFalse((self.preview.parent / "derivatives").exists())

    def test_frame_quantization_handles_music_offset_and_intro(self):
        plan = {"shotlist": self.sl, "intro_sec": 3.25, "beats": self.beats, "bgm_start_sec": 1.1}
        for fps in (24, 29.97, 60):
            window = derive.plan_teaser(plan, 30.0, fps)
            self.assertTrue(window["beat_aligned"])
            self.assertAlmostEqual(window["drop_sec"], 13.03)
            self.assertGreaterEqual(window["start_sec"], plan["intro_sec"])
            self.assertLess(window["start_sec"], window["drop_sec"])
            self.assertGreater(window["end_sec"], window["drop_sec"])
            for side in ("start", "end"):
                self.assertLessEqual(abs(window[f"{side}_error_ms"]), 500 / fps + 1e-6)
                index = (window[f"beat_{side}_sec"] - 0.03) / 0.5
                self.assertAlmostEqual(index, round(index), delta=1e-6)
            self.assertTrue(12 <= window["duration_sec"] <= 18)
        with self.assertRaisesRegex(ValueError, "12 秒"):
            derive.plan_teaser(plan, 11.0, 30)
        self.assertFalse(derive.plan_teaser({**plan, "beats": {}}, 30, 30)["beat_aligned"])

    def test_batch_render_and_review(self):
        episode_store.update_gate_status(self.name, "shotlist", "approved")
        subprocess.run([
            config.FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=12",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "26",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(self.preview),
        ], check=True)
        episode_store.update_gate_status(self.name, "preview", "approved", version=self.preview.name)
        existing = self.preview.parent / "publish_kit.md"
        existing.write_text("原发布包", encoding="utf-8")
        events = []
        items = derive.run_derivatives(self.name, {}, lambda n, _: events.append(n))["items"]
        self.assertEqual(events, sorted(events))
        self.assertEqual(events[-1], 100)
        self.assertEqual([i["kind"] for i in items], ["vertical", "vertical", "teaser", "cover", "cover", "cover", "copy"])
        self.assertTrue(all(i["status"] == "ready" and (self.root / i["file"]).stat().st_size > 0 for i in items))
        self.assertEqual([i["layout"] for i in items[:2]], ["cinema_blur", "crop_fill"])
        for i, item in enumerate(items[:3]):
            probe = subprocess.check_output([config.FFPROBE_BIN, "-v", "error", "-show_streams", "-of", "json",
                                             str(self.root / item["file"])])
            video, audio = json.loads(probe)["streams"]
            self.assertEqual((video["width"], video["height"]), (1080, 1920) if i < 2 else (1280, 720))
            self.assertAlmostEqual(float(video["duration"]), 25 if i < 2 else 15, delta=1 / 12)
            self.assertAlmostEqual(float(video["duration"]), float(audio["duration"]), delta=1 / 12)
        self.assertEqual(existing.read_text(encoding="utf-8"), "原发布包")
        copy = (self.root / items[-1]["file"]).read_text(encoding="utf-8")
        self.assertIn("Synthetic", copy)
        self.assertIn("Local", copy)
        self.assertNotIn("CC-BY", copy)
        self.assertNotIn("必须公开署名", copy)
        first = items[3]
        rejected = self.root / first["file"]
        old = rejected.read_bytes()
        derive.review_derivative(self.name, {"item_id": first["id"], "status": "rejected", "comment": "换帧"})
        derive.review_derivative(self.name, {"item_id": items[-1]["id"], "status": "approved", "comment": "可用"})
        with self.assertRaises(ValueError):
            derive.validate_run(self.name, {"item_id": items[-1]["id"]})
        self.assertEqual([f.name for f in derive.package_path(self.name).iterdir()], ["copy-v1.md"])
        derive.run_derivatives(self.name, {"item_id": first["id"]})
        detail = episode_store.get_episode_detail(self.name)
        updated = detail["derivatives"]["items"]
        self.assertEqual(len(updated), 8)
        self.assertEqual(Path(updated[-1]["file"]).name, "cover-v4.jpg")
        self.assertEqual(updated[3]["comment"], "换帧")
        self.assertEqual(updated[3]["status"], "rejected")
        self.assertEqual(updated[6]["status"], "approved")
        self.assertEqual(rejected.read_bytes(), old)
        self.assertEqual([e["filename"] for e in detail["exports"]], [self.preview.name])
        self.assertEqual(detail["gates"]["gate_2_preview"]["status"], "approved")
        self.assertFalse(list(self.raw.iterdir()))

    def test_failure_is_isolated_and_single_retry_gets_a_new_version(self):
        self._approve()
        with mock.patch.object(derive, "_generate", side_effect=RuntimeError("模拟失败")):
            with self.assertRaisesRegex(RuntimeError, "模拟失败"):
                derive.run_derivatives(self.name, {"kind": "copy"})
        failed = episode_store.get_episode_detail(self.name)["derivatives"]["items"][0]
        self.assertEqual(failed["status"], "failed")
        items = derive.run_derivatives(self.name, {"item_id": failed["id"]})["items"]
        self.assertEqual(Path(items[-1]["file"]).name, "copy-v2.md")
        self.assertEqual(items[-1]["status"], "ready")

    def test_reselection_keeps_old_items_and_uses_original_plan(self):
        self._approve()
        final = self.preview.parent / "final-v1.mp4"
        final.touch()
        qa_publish.select_final(self.name, final.name)
        episode_store.update_episode_state(self.name, lambda s: episode_store.record_export_plan(
            s, final.name, self.sl, self.beats, 1.1, 0.0))
        episode_store.save_shotlist(self.name, {"shots": []}, reset_gate_1=True)
        item = derive.run_derivatives(self.name, {"kind": "copy"})["items"][0]
        self.assertEqual(item["source_final"], final.name)
        self.assertIn("Synthetic", (self.root / item["file"]).read_text(encoding="utf-8"))
        (self.preview.parent / "final-v2.mp4").touch()
        qa_publish.select_final(self.name, "final-v2.mp4")
        current = episode_store.get_episode_detail(self.name)["derivatives"]
        self.assertTrue(current["items"][0]["stale"])
        with self.assertRaisesRegex(ValueError, "旧成片"):
            derive.review_derivative(self.name, {"item_id": item["id"], "status": "approved"})
        self.assertTrue((self.root / item["file"]).is_file())
        qa_publish.select_final(self.name, final.name)
        episode_store.rename_episode(self.name, "新期名")
        result = derive.review_derivative("新期名", {"item_id": item["id"], "status": "approved"})
        self.assertTrue((self.root / result["items"][0]["file"]).is_file())
        self.assertEqual(self.root / result["package_dir"], derive.package_path("新期名"))

    def test_remux_preserves_picture_plan_and_uses_actual_music_start(self):
        track = self.root / "pulse.wav"
        subprocess.run([config.FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=400:duration=5", str(track)], check=True)
        subprocess.run([config.FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i",
                        "color=size=320x180:duration=2:rate=12", "-c:v", "libx264", str(self.preview)], check=True)
        self._approve()
        episode_store.update_episode_state(self.name, lambda s: episode_store.record_export_plan(
            s, self.preview.name, self.sl, {**self.beats, "file": str(track)}, 1.1, 3.25))
        episode_store.save_shotlist(self.name, {"shots": []}, reset_gate_1=True)
        other = self.root / "other.wav"
        other.write_bytes(track.read_bytes())
        for song in (track, other):
            result = renderer.remux_episode_audio(self.name, self.preview.name,
                                                  bgm_filename=str(song), bgm_start_sec=0.25)
            filename = result["filename"]
            episode_store.update_gate_status(self.name, "preview", "approved", version=filename)
            _, plan, _ = derive._inputs(self.name, {}, episode_store.get_episode_state(self.name))
            self.assertEqual(plan["intro_sec"], 3.25)
            self.assertEqual(plan["bgm_start_sec"], 0.25)
            self.assertEqual(plan["shotlist"]["shots"], self.sl["shots"])
            self.assertEqual(bool(plan["beats"]), song == track)

    def test_rejects_redirect_to_raw_dir(self):
        self._approve()
        (self.preview.parent / "derivatives").symlink_to(self.raw)
        with self.assertRaises(PermissionError):
            derive.run_derivatives(self.name, {"kind": "copy"})
        self.assertFalse(list(self.raw.iterdir()))

    def test_copy_only_uses_recorded_music_and_does_not_invent_a_license(self):
        self._approve()
        for meta, expected in [
            ({}, "本版未添加背景音乐"),
            ({"track": "Demo"}, "请核实许可"),
            ({"track": "Track", "license": "CC BY 4.0", "attribution": "Credit line"}, "Credit line"),
        ]:
            with self.subTest(meta=meta):
                episode_store.update_episode_state(self.name, lambda s: s.update(export_music={self.preview.name: meta}))
                item = derive.run_derivatives(self.name, {"kind": "copy"})["items"][-1]
                copy = (self.root / item["file"]).read_text(encoding="utf-8")
                self.assertIn(expected, copy)
                self.assertNotIn("CC-BY 合规必贴", copy)
                self.assertNotIn("Synthetic", copy)
