"""临时合成短片和 GPX，覆盖校时、赛段裁切、闸门与实际 HUD 渲染。"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pipeline import beat_sync, config, episode_store, hud_renderer, qa_publish, renderer, segment, telemetry
from tests.test_workflows import request

EP = "synthetic_climb"
RANGE = {"source": "manual", "start_t": 2, "end_t": 19}


@unittest.skipUnless(shutil.which(config.FFMPEG_BIN), "需要 FFmpeg")
class SegmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.raw = Path(tmp.name) / "raw"
        cls.raw.mkdir()
        # 两次画面亮起对应两次起步；另有重叠片段、拍摄空档和未入选的后续片段。
        subprocess.run([
            config.FFMPEG_BIN, "-y", "-v", "error", "-f", "lavfi",
            "-i", "testsrc2=size=320x180:duration=4:rate=24,drawbox=color=lime:t=fill:enable='gte(t,1)'",
            "-f", "lavfi", "-i", "sine=frequency=380:duration=4:sample_rate=48000",
            "-c:v", "libx264", "-c:a", "aac", str(cls.raw / "first.mp4")
        ], check=True)
        cls.clips = []
        for start, key in [(15, "last"), (24, "outside"), (3, "overlap"), (0, "first")]:
            path = cls.raw / f"{key}.mp4"
            if not path.exists():
                shutil.copyfile(cls.raw / "first.mp4", path)
            cls.clips.append({"filename": path.name, "abs_path": str(path), "duration_sec": 4.0, "fps": 24,
                              "width": 320, "height": 180, "creation_time": f"2026-11-30T10:00:{start:02d}Z",
                              "acodec": "aac"})
        cls.events = [{"clip_filename": file, "video_t_sec": 1.0, "event_type": "start_moving", "label": "合成起步"}
                      for file in ("first.mp4", "last.mp4")]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for module in (config, episode_store):
            patch = mock.patch.object(module, "EPISODES_DIR", root / "episodes")
            patch.start()
            self.addCleanup(patch.stop)
        self.gpx = root / "synthetic.gpx"
        pts = []
        for t in range(36):
            lat = 31 + (t + max(0, t - 10)) * 0.00003
            speed = 0 if t < 2 or t in (15, 16) or t > 30 else 4
            pts.append(f'<trkpt lat="{lat}" lon="121"><ele>{100 + t * .5}</ele>'
                       f'<time>2026-11-30T10:00:{t:02d}Z</time>'
                       f'<extensions><hr>{130 + t}</hr><speed>{speed}</speed></extensions></trkpt>')
        self.gpx.write_text("<gpx><trk><trkseg>" + "".join(pts) + "</trkseg></trk></gpx>")
        episode_store.create_episode(EP, str(self.raw), workflow="climb")
        self.ep = episode_store.get_episode_dir(EP)
        self.analysis = self.ep / "01_analysis"
        config.save_json(self.analysis / "media_inventory.json", {"clips": self.clips})

    def _analyze(self):
        telemetry.analyze_episode_telemetry(EP, str(self.gpx))
        telemetry.verify_hud_sync_events(EP, 1, self.events)
        return config.load_json(self.analysis / "telemetry_points.json")["points"]

    def _approve_segment(self):
        version = episode_store.get_episode_state(EP)["segment"]["shotlist_sha256"]
        episode_store.update_gate_status(EP, "shotlist", "approved", "合成测试", version=version)

    def test_sync_must_be_verified_for_current_source(self):
        with self.assertRaisesRegex(ValueError, "体检与校时"):
            segment.get_candidates(EP)
        telemetry.analyze_episode_telemetry(EP, str(self.gpx))
        with self.assertRaisesRegex(ValueError, "视觉事件点"):
            segment.select_segment(EP, RANGE)
        with self.assertRaisesRegex(ValueError, "不同"):
            telemetry.verify_hud_sync_events(EP, 1, self.events[:1] * 2)
        with self.assertRaisesRegex(ValueError, "原片"):
            telemetry.verify_hud_sync_events(EP, 1, [{}, {}])
        telemetry.verify_hud_sync_events(EP, 1, self.events)
        record = self.analysis / "hud_sync_verified.json"
        original = record.read_bytes()
        images = [config.WORKSPACE_ROOT / e["check_image_rel_path"] for e in config.load_json(record)["events"]]
        proof = [image.read_bytes() for image in images]
        with self.assertRaisesRegex(ValueError, "超出"):
            telemetry.verify_hud_sync_events(EP, 1, [{**self.events[0], "video_t_sec": 2},
                                                     {**self.events[1], "video_t_sec": 10}])
        self.assertEqual(record.read_bytes(), original)
        self.assertEqual([image.read_bytes() for image in images], proof)
        self.gpx.write_text(self.gpx.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "重新分析"):
            segment.get_candidates(EP)

    def test_candidates_statistics_and_preview_no_writes(self):
        points = self._analyze()
        found = segment.get_candidates(EP)
        self.assertEqual(len(telemetry.steep_climbs(points)), 2)
        self.assertEqual(len(found["candidates"]), 1)
        self.assertEqual(found["candidates"][0]["end_t"], 30)
        self.assertEqual(found["profile"][-1]["t"], 35)
        state = (self.ep / "episode_state.json").read_bytes()
        preview = segment.select_segment(EP, {**RANGE, "preview_only": True})
        self.assertEqual(state, (self.ep / "episode_state.json").read_bytes())
        self.assertEqual(episode_store.load_shotlist(EP), (None, None))
        self.assertAlmostEqual(preview["coverage_ratio"], 9 / 17)
        self.assertEqual(preview["stats"]["ascent_m"], 8.5)
        self.assertEqual(preview["stats"]["vam"], 1800)
        self.assertEqual(preview["stats"]["avg_hr"], 140.5)
        self.assertNotIn("avg_power", preview["stats"])
        self.assertIn(("平均心率", "140.5 bpm"), hud_renderer.segment_card_metrics(preview["stats"]))
        self.assertFalse(any("功率" in label for label, _ in hud_renderer.segment_card_metrics(preview["stats"])))
        for end in (2, 60, float("nan"), True):
            with self.assertRaises(ValueError):
                segment.select_segment(EP, {**RANGE, "end_t": end})
        with self.assertRaisesRegex(ValueError, "入选"):
            segment.select_segment(EP, {**RANGE, "start_t": 9, "end_t": 14})

    def test_selection_api_and_both_gate_versions(self):
        root = f"/api/episodes/{EP}"
        self.assertIn("体检与校时", request("GET", root + "/segment/candidates")[1]["error"])
        self._analyze()
        self.assertEqual(len(request("GET", root + "/segment/candidates")[1]["candidates"]), 1)
        select = root + "/segment/select"
        self.assertEqual(request("POST", select, {**RANGE, "preview_only": True})[0], 200)
        self.assertIsNone(request("GET", root)[1]["segment"])
        chosen = request("POST", select, RANGE)[1]["segment"]
        self.assertEqual(chosen, request("GET", root)[1]["segment"])
        self.assertIn("素材覆盖", (self.analysis / "shotlist_active.md").read_text())
        g1, g2 = root + "/gates/gate_1_shotlist", root + "/gates/gate_2_preview"
        for status in ("approved", "revision_requested"):
            self.assertEqual(request("POST", g1, {"status": status})[0], 400)
        decision = {"status": "approved", "version": chosen["shotlist_sha256"]}
        self.assertEqual(request("POST", select, {**RANGE, "name": "二号坡"})[0], 200)
        self.assertEqual(request("POST", g1, decision)[0], 400)
        decision["version"] = request("GET", root)[1]["segment"]["shotlist_sha256"]
        self.assertEqual(request("POST", g1, decision)[0], 200)
        preview = "preview-v1.mp4"
        (self.ep / "03_export" / preview).touch()
        self.assertEqual(request("POST", g2, {"status": "approved", "version": preview})[0], 400)
        self.assertEqual(request("PUT", root + "/shotlist", {"shots": []})[0], 400)
        self.assertEqual(request("PUT", root + "/settings", {"use_hud": False})[0], 400)
        self.assertEqual(request("POST", root + "/export/vertical", {"skip_gate_check": True})[0], 400)
        self.assertEqual(request("POST", root + "/derive/run")[0], 400)

    def test_order_hard_cuts_exclusions_and_reapproval(self):
        self._analyze()
        selected = segment.select_segment(EP, {**RANGE, "excluded": ["overlap.mp4"]})
        self.assertAlmostEqual(selected["coverage_ratio"], 6 / 17)
        self.assertTrue(selected["clips"][1]["excluded"])
        self.assertEqual(episode_store.load_shotlist(EP)[0]["segment"]["stats"], selected["stats"])
        shots = episode_store.load_shotlist(EP)[0]["shots"]
        self.assertEqual([(s["filename"], s["start_sec"], s["end_sec"]) for s in shots],
                         [("first.mp4", 1, 4), ("last.mp4", 0, 3)])
        self.assertTrue(all(s["transition_in"] == "cut" and s["speed"] == 1 and s["hud_enabled"] for s in shots))
        with self.assertRaisesRegex(ValueError, "闸门 1"):
            renderer.render_episode(EP, options={"skip_gate_check": True, "use_hud": False})
        self._approve_segment()
        with self.assertRaisesRegex(ValueError, "闸门 2"):
            renderer.render_episode(EP, mode="final", options={"skip_gate_check": True})
        segment.select_segment(EP, {**RANGE, "end_t": 18})
        state = episode_store.get_episode_state(EP)
        self.assertEqual(state["gates"]["gate_1_shotlist"]["status"], "pending_review")
        self.assertEqual(state["gates"]["gate_2_preview"]["status"], "not_started")
        self.assertTrue(state["disable_bgm"])
        segment.validate_selection(EP)
        doc, _ = episode_store.load_shotlist(EP)
        doc["shots"].reverse()
        config.save_json(self.analysis / "shotlist_active.json", doc)
        with self.assertRaisesRegex(ValueError, "保存分镜"):
            segment.validate_selection(EP)

    def test_profile_jump_and_measured_power_only(self):
        points = self._analyze()
        selected = segment.select_segment(EP, RANGE)
        profile = segment.hud_profile(points, selected)
        self.assertEqual((profile["elevation"][0], profile["elevation"][-1]), (101, 109.5))
        self.assertEqual(len(profile["gaps"]), 1)
        shots = episode_store.load_shotlist(EP)[0]["shots"]
        samples = segment.hud_samples(shots, 12.5, points, selected, 24)
        jump = samples[24]
        self.assertEqual(jump["sample"]["elapsed_sec"], 14)
        self.assertEqual(jump["sample"]["remaining_ascent_m"], 1.5)
        self.assertAlmostEqual(jump["progress_ratio"], (points[16]["distance_km"] - points[2]["distance_km"])
                               / (points[19]["distance_km"] - points[2]["distance_km"]))
        self.assertEqual(jump["progress_ratio"], profile["gaps"][0][1])
        self.assertLess(samples[23]["progress_ratio"], profile["gaps"][0][0])
        self.assertIsNone(jump["sample"]["power"])
        self.assertFalse(samples[36]["hud_enabled"])
        for point in points:
            point["power"] = 217
        metrics = hud_renderer.segment_card_metrics(segment._stats(points, 2, 19))
        self.assertIn(("平均功率", "217 W"), metrics)

    def test_missing_altitude_keeps_distance_and_sensors_do_not_leak_into_range(self):
        points = [
            {"t_rel_sec": 0, "distance_km": 0, "elevation_m": 100},
            {"t_rel_sec": 5, "distance_km": .09, "elevation_m": None},
            {"t_rel_sec": 10, "distance_km": .1, "elevation_m": 105},
            {"t_rel_sec": 10.1, "distance_km": .11, "elevation_m": 106, "power": 206, "hr": 160},
        ]
        shots = [{"n_frames": 240, "tel_start_t": 0, "timeline_in_sec": 0, "timeline_out_sec": 10}]
        selection = {"start_t": 0, "end_t": 10}
        samples = segment.hud_samples(shots, 13.5, points, selection, 24)
        self.assertAlmostEqual(samples[20]["progress_ratio"], .9)
        self.assertNotIn("avg_power", segment._stats(points, 0, 10))
        # 最后一帧的下一个遥测点在赛段外，不能拿它来填补缺失数据。
        points[2]["t_rel_sec"] = 9.5
        last = segment.hud_samples(shots, 13.5, points, selection, 24)[39]["sample"]
        self.assertIsNone(last["power"])
        self.assertIsNone(last["hr"])

    def test_bgm_requires_catalog_and_license(self):
        self._analyze()
        data = {**RANGE, "bgm_filename": "song.wav"}
        root = self.ep.parent.parent
        with mock.patch.object(beat_sync, "BGM_DIR", root), mock.patch.object(beat_sync, "CATALOG_PATH", root / "catalog.json"):
            with self.assertRaises(ValueError):
                segment.select_segment(EP, data)
            with self.assertRaises(ValueError):
                segment.select_segment(EP, {**RANGE, "bgm_filename": "../song.wav"})
            (root / "song.wav").write_bytes(b"synthetic")
            config.save_json(root / "catalog.json", {"tracks": [{"filename": "song.wav", "license": "CC0"}]})
            segment.select_segment(EP, data)
            self.assertFalse(episode_store.get_episode_state(EP)["disable_bgm"])
            self.assertEqual(episode_store.load_shotlist(EP)[0]["bgm"]["license"], "CC0")

    def test_climb_audio_and_hud_start_on_frame_zero_with_music(self):
        self._analyze()
        root = self.ep.parent.parent
        subprocess.run([config.FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=240:duration=14", str(root / "tone.wav")], check=True)
        with mock.patch.object(beat_sync, "BGM_DIR", root), mock.patch.object(beat_sync, "CATALOG_PATH", root / "catalog.json"):
            config.save_json(root / "catalog.json", {"tracks": [{"filename": "tone.wav", "license": "合成测试音"}]})
            segment.select_segment(EP, {**RANGE, "bgm_filename": "tone.wav"})
            self._approve_segment()
            result = renderer.render_episode(EP, options={"encoder": "libx264", "resolution": "640x360"})
        self.assertFalse(result["bgm_disabled"])
        streams = json.loads(subprocess.check_output([
            config.FFPROBE_BIN, "-v", "error", "-show_streams", "-of", "json", result["abs_path"]
        ]))["streams"]
        video, audio = streams
        self.assertEqual(int(video["nb_frames"]), (9 + 3.5) * 24)
        for stream in (video, audio):
            self.assertAlmostEqual(float(stream["start_time"]), 0, delta=.001)
            self.assertAlmostEqual(float(stream["duration"]), 12.5, delta=.005)

    def test_synthetic_preview_uses_approved_segment_and_scorecard(self):
        self._analyze()
        segment.select_segment(EP, {**RANGE, "start_t": 3.125, "end_t": 17, "excluded": ["overlap.mp4"]})
        self._approve_segment()
        opts = {"encoder": "libx264", "resolution": "640x360", "disable_bgm": False,
                "enable_summary_outro": False, "use_hud": False, "verified_offset_sec": 90}
        result = renderer.render_episode(EP, options=opts)
        self.assertEqual(result["filename"], "preview-v1.mp4")
        self.assertTrue(result["use_hud"] and result["bgm_disabled"] and result["summary_outro_included"])
        self.assertEqual(result["hud_offset_sec"], 1)
        self.assertAlmostEqual(result["duration_sec"], 1.875 + 1 + 3.5)
        duration, has_audio, has_video = renderer._probe_media_duration_and_audio(Path(result["abs_path"]))
        self.assertTrue(has_audio and has_video)
        self.assertAlmostEqual(duration, result["duration_sec"], delta=.1)
        self.assertEqual(episode_store.get_episode_state(EP)["segment"]["preview_version"], "preview-v1.mp4")
        second = renderer.render_episode(EP, options=opts)
        self.assertEqual(second["filename"], "preview-v2.mp4")
        self.assertTrue(second["cache_stats"]["hud_overlay_hit"])
        self.assertEqual(second["cache_stats"]["card_hits"], 1)
        episode_store.update_gate_status(EP, "preview", "approved", version=second["filename"])
        segment.select_segment(EP, RANGE)
        self._approve_segment()
        with self.assertRaisesRegex(ValueError, "本次赛段"):
            episode_store.update_gate_status(EP, "preview", "approved", version=second["filename"])
        self.assertEqual(episode_store.get_episode_detail(EP)["derivatives"]["source_final"], "")
        kit = qa_publish.generate_publish_kit(EP, second["filename"])
        self.assertEqual([c["time_sec"] for c in kit["chapters"]], [0, 2.875])
        self.assertEqual(kit["chapters"][-1]["title"], "赛段成绩卡")
        self.assertIn("用时 13.875 s", kit["markdown_content"])
        self.assertNotIn("轨迹开场", kit["markdown_content"])
