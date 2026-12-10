"""VeloCut 核心契约、红线安全护栏与服务端边界回归测试（仅依赖标准库 unittest）。"""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

import studio_server
from pipeline import beat_sync, config, episode_store, renderer


class _LocalTestServer:
    """运行在临时随机端口（0）上的轻量 StudioRequestHandler 测试服务。"""

    def __init__(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), studio_server.StudioRequestHandler)
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "_LocalTestServer":
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2.0)

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any] | str]:
        req_headers = {"Connection": "close"}
        raw_body: bytes | None = None
        if body is not None:
            raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers["Content-Type"] = "application/json; charset=utf-8"
            req_headers["Content-Length"] = str(len(raw_body))
        if headers:
            req_headers.update(headers)

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        try:
            conn.request(method, path, body=raw_body, headers=req_headers)
            resp = conn.getresponse()
            data = resp.read()
            status = resp.status
        finally:
            conn.close()

        text = data.decode("utf-8", errors="replace")
        try:
            return status, json.loads(text) if text else {}
        except json.JSONDecodeError:
            return status, text


class ContractsAndSafetyTests(unittest.TestCase):
    """覆盖红线写保护、并发原子写、闸门状态、分镜重算、活动指标契约、设置更新、拍点越界与服务端安全。"""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="velocut_test_safety_")
        self.sandbox = Path(self._tmpdir.name)
        self.episodes_dir = self.sandbox / "episodes"
        self.episodes_dir.mkdir(parents=True, exist_ok=True)
        self.external_raw_dir = self.sandbox / "external_raw_media"
        self.external_raw_dir.mkdir(parents=True, exist_ok=True)

        # 严格隔离 EPISODES_DIR，绝不触碰真实 episodes/ 目录
        self._patch_cfg_ep = mock.patch.object(config, "EPISODES_DIR", self.episodes_dir)
        self._patch_store_ep = mock.patch.object(episode_store, "EPISODES_DIR", self.episodes_dir)
        self._patch_cfg_ep.start()
        self._patch_store_ep.start()

    def tearDown(self) -> None:
        self._patch_store_ep.stop()
        self._patch_cfg_ep.stop()
        self._tmpdir.cleanup()

    def test_assert_not_raw_write_blocks_00_raw_and_external_raw_dir(self) -> None:
        raw_inside_ep = self.episodes_dir / "ep_guard" / "00_raw" / "video" / "clip.mp4"
        with self.assertRaises(PermissionError):
            config.assert_not_raw_write(raw_inside_ep)

        raw_tel_inside_ep = self.episodes_dir / "ep_guard" / "00_raw" / "telemetry" / "ride.fit"
        with self.assertRaises(PermissionError):
            config.save_json(raw_tel_inside_ep, {"should_block": True})
        self.assertFalse(raw_tel_inside_ep.exists())

        ext_target = self.external_raw_dir / "nested" / "VID_001.mp4"
        with self.assertRaises(PermissionError):
            config.assert_not_raw_write(self.external_raw_dir, raw_dirs=[self.external_raw_dir])
        with self.assertRaises(PermissionError):
            config.assert_not_raw_write(ext_target, raw_dirs=[self.external_raw_dir])
        with self.assertRaises(PermissionError):
            config.save_json(
                self.external_raw_dir / "blocked.json",
                {"blocked": True},
                raw_dirs=[self.external_raw_dir],
            )
        self.assertFalse((self.external_raw_dir / "blocked.json").exists())

        safe_target = self.episodes_dir / "ep_guard" / "01_analysis" / "safe.json"
        config.assert_not_raw_write(safe_target, raw_dirs=[self.external_raw_dir])
        config.save_json(safe_target, {"ok": True}, raw_dirs=[self.external_raw_dir])
        self.assertEqual(config.load_json(safe_target), {"ok": True})

    def test_save_json_concurrent_threads_no_tmp_collision(self) -> None:
        target = self.sandbox / "concurrent" / "state.json"
        n_threads = 8
        iterations = 12
        barrier = threading.Barrier(n_threads)
        errors: list[BaseException] = []
        err_lock = threading.Lock()

        def _worker(tid: int) -> None:
            try:
                barrier.wait(timeout=5.0)
                for step in range(iterations):
                    config.save_json(
                        target,
                        {"thread": tid, "step": step, "payload": [tid, step, "VeloCut"]},
                    )
            except BaseException as exc:  # pragma: no cover
                with err_lock:
                    errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15.0)

        self.assertEqual(errors, [], f"并发 save_json 发生异常: {errors!r}")
        self.assertTrue(target.is_file())
        parsed = json.loads(target.read_text(encoding="utf-8"))
        self.assertIsInstance(parsed, dict)
        self.assertIn("thread", parsed)
        self.assertIn("step", parsed)
        leftover_tmps = [p.name for p in target.parent.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftover_tmps, [], f"残留临时文件未清理: {leftover_tmps}")

    def test_gate_status_accepts_revision_requested_and_changes_requested(self) -> None:
        ep_name = "2026-11-26_gate_test"
        episode_store.create_episode(ep_name, str(self.external_raw_dir))

        g1_res = episode_store.update_gate_status(
            ep_name,
            "gate_1_shotlist",
            "revision_requested",
            comment="请把第二幕切得更紧凑",
        )
        self.assertIn(
            g1_res["gate_1_shotlist"]["status"],
            ("revision_requested", "changes_requested"),
        )
        self.assertEqual(g1_res["gate_1_shotlist"]["comment"], "请把第二幕切得更紧凑")

        (self.episodes_dir / ep_name / "03_export" / "preview-v1.mp4").touch()
        g2_res = episode_store.update_gate_status(
            ep_name,
            "gate_2_preview",
            "changes_requested",
            comment="落日段曝光再提亮一点",
            version="preview-v1.mp4",
        )
        self.assertEqual(g2_res["gate_2_preview"]["status"], "changes_requested")
        self.assertEqual(g2_res["gate_2_preview"]["version"], "preview-v1.mp4")

        with self.assertRaises(ValueError):
            episode_store.update_gate_status(ep_name, "gate_1_shotlist", "totally_invalid_state")

        log_text = (self.episodes_dir / ep_name / "PRODUCTION_LOG.md").read_text(encoding="utf-8")
        self.assertIn("请把第二幕切得更紧凑", log_text)
        self.assertIn("落日段曝光再提亮一点", log_text)

    def test_save_shotlist_recomputes_n_frames_when_start_end_edited(self) -> None:
        ep_name = "2026-11-26_shot_recompute"
        episode_store.create_episode(ep_name, str(self.external_raw_dir))

        initial = {
            "episode_name": ep_name,
            "target_fps": 24,
            "shots": [
                {
                    "shot_id": "C01",
                    "act": "Act1",
                    "clip_id": "001",
                    "filename": "clip_01.mp4",
                    "start_sec": 0.0,
                    "end_sec": 4.0,
                    "n_frames": 96,
                    "out_dur_sec": 4.0,
                    "speed": 1.0,
                    "digital_nd": False,
                    "transition_in": "fade_in_black_0.5s",
                    "audio_group": "wind",
                },
                {
                    "shot_id": "C02",
                    "act": "Act2",
                    "clip_id": "002",
                    "filename": "clip_02.mp4",
                    "start_sec": 10.0,
                    "end_sec": 13.0,
                    "n_frames": 72,
                    "out_dur_sec": 3.0,
                    "speed": 1.0,
                    "digital_nd": False,
                    "transition_in": "beat_cut",
                    "audio_group": "wind",
                },
            ],
        }
        episode_store.save_shotlist(ep_name, initial)

        # 模拟用户在前端修改了 start_sec / end_sec（变为 6.0s = 144 帧），但 payload 里仍带有旧 n_frames=96
        edited = json.loads(json.dumps(initial))
        edited["shots"][0]["start_sec"] = 1.0
        edited["shots"][0]["end_sec"] = 7.0
        edited["shots"][0]["speed"] = 2.0  # 同时验证红线强制回 1.0x
        edited["shots"][0]["digital_nd"] = True  # 同时验证红线强制回 False

        saved = episode_store.save_shotlist(ep_name, edited)
        shots = saved["shotlist"]["shots"]
        self.assertEqual(shots[0]["n_frames"], 144)
        self.assertAlmostEqual(shots[0]["out_dur_sec"], 6.0, places=3)
        self.assertEqual(shots[0]["speed"], 1.0)
        self.assertIs(shots[0]["digital_nd"], False)
        self.assertAlmostEqual(shots[1]["timeline_in_sec"], 6.0, places=3)
        self.assertAlmostEqual(saved["shotlist"]["actual_total_sec"], 9.0, places=3)

        reloaded, _ = episode_store.load_shotlist(ep_name)
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded["shots"][0]["n_frames"], 144)

    def test_activity_summary_exposes_per_clip_map_and_clean_ratio(self) -> None:
        ep_name = "2026-11-26_activity_map"
        episode_store.create_episode(ep_name, str(self.external_raw_dir))

        activity_raw = {
            "episode_name": ep_name,
            "clips": {
                "233": {
                    "filename": "VID_233.mp4",
                    "duration_sec": 16.0,
                    "audio": {
                        "summary": {
                            "window_count": 4,
                            "avg_rms_db": -22.5,
                            "avg_low_freq_ratio": 0.25,
                            "heavy_wind_windows": 1,
                            "clean_audio_windows": 3,
                        }
                    },
                    "visual_motion": {
                        "summary": {
                            "mean_visual_diff": 26.4,
                            "max_visual_diff": 44.1,
                            "low_motion_intervals_lt12": [],
                        }
                    },
                },
                "234": {
                    "filename": "VID_234.mp4",
                    "duration_sec": 12.0,
                    "audio": {
                        "summary": {
                            "window_count": 4,
                            "avg_rms_db": -18.0,
                            "avg_low_freq_ratio": 0.72,
                            "heavy_wind_windows": 4,
                            "clean_audio_windows": 0,
                        }
                    },
                    "visual_motion": {
                        "summary": {
                            "mean_visual_diff": 9.8,
                            "max_visual_diff": 15.0,
                            "low_motion_intervals_lt12": ["0.0->1.0s (4.2)"],
                        }
                    },
                },
            },
        }
        config.save_json(self.episodes_dir / ep_name / "01_analysis" / "activity_metrics.json", activity_raw)

        detail = episode_store.get_episode_detail(ep_name)
        summary = detail.get("activity_summary")
        self.assertIsInstance(summary, dict)
        per_clip_map = summary.get("per_clip_map")
        self.assertIsInstance(per_clip_map, dict, "activity_summary.per_clip_map 必须为以 clip_id 为键的字典映射")
        self.assertIn("233", per_clip_map)
        self.assertIn("234", per_clip_map)

        c233 = per_clip_map["233"]
        c234 = per_clip_map["234"]
        self.assertAlmostEqual(float(c233["clean_ratio"]), 0.75, places=3)
        self.assertAlmostEqual(float(c234["clean_ratio"]), 0.0, places=3)
        self.assertIn("233", summary["clean_audio_clips"])
        self.assertIn("234", summary["static_warning_clips"])

    def test_episode_settings_updates_use_hud_and_custom_hud_mov(self) -> None:
        ep_name = "2026-11-26_settings_test"
        episode_store.create_episode(ep_name, str(self.external_raw_dir), use_hud=False)

        custom_mov = self.sandbox / "external_telemetry_hud.mov"
        custom_mov.write_bytes(b"fake-prores-4444-alpha-mov")

        with _LocalTestServer() as srv:
            status, payload = srv.request(
                "PUT",
                f"/api/episodes/{ep_name}/settings",
                body={
                    "use_hud": True,
                    "custom_hud_mov": str(custom_mov),
                    "style_note": "环法播报透明 HUD 叠层",
                },
            )
            self.assertEqual(status, 200, f"PUT /settings 返回异常: {status} {payload}")
            self.assertIsInstance(payload, dict)
            self.assertTrue(payload.get("ok"))

            state = episode_store.get_episode_state(ep_name)
            detail = episode_store.get_episode_detail(ep_name)
            self.assertTrue(state.get("use_hud"))
            self.assertTrue(detail.get("use_hud"))
            self.assertEqual(Path(str(state.get("custom_hud_mov"))).resolve(), custom_mov.resolve())
            self.assertEqual(Path(str(detail.get("custom_hud_mov"))).resolve(), custom_mov.resolve())

            status2, payload2 = srv.request(
                "PUT",
                f"/api/episodes/{ep_name}/settings",
                body={"use_hud": False, "custom_hud_mov": ""},
            )
            self.assertEqual(status2, 200, f"清空 settings 失败: {status2} {payload2}")
            state2 = episode_store.get_episode_state(ep_name)
            self.assertFalse(state2.get("use_hud"))
            self.assertFalse(state2.get("custom_hud_mov"))

    def test_beat_sync_clamps_end_sec_to_clip_duration(self) -> None:
        media_inv = {
            "clips": [
                {"id": "001", "filename": "short_a.mp4", "duration_sec": 10.0},
                {"id": "002", "filename": "short_b.mp4", "duration_sec": 12.0},
                {"id": "003", "filename": "short_c.mp4", "duration_sec": 9.5},
            ]
        }
        clip_durs = {c["filename"]: c["duration_sec"] for c in media_inv["clips"]}

        shotlist = {
            "episode_name": "ep_clamp",
            "target_fps": 24,
            "shots": [
                {
                    "shot_id": "C01",
                    "act": "Act1",
                    "clip_id": "001",
                    "filename": "short_a.mp4",
                    "start_sec": 6.1,
                    "end_sec": 9.95,  # 原始 3.85s 若向上量化到 5*0.8=4.0s 会越过 10.0s
                    "transition_in": "fade_in_black_0.5s",
                },
                {
                    "shot_id": "C02",
                    "act": "Act2",
                    "clip_id": "002",
                    "filename": "short_b.mp4",
                    "start_sec": 8.2,
                    "end_sec": 11.9,  # 原始 3.7s 若向上量化到 4.0s 会越过 12.0s
                    "transition_in": "beat_cut",
                    "notes": "高潮大左弯冲刺",
                },
                {
                    "shot_id": "C03",
                    "act": "Act4",
                    "clip_id": "003",
                    "filename": "short_c.mp4",
                    "start_sec": 5.8,
                    "end_sec": 9.45,
                    "transition_in": "beat_cut",
                },
            ],
        }
        beats = {
            "bpm": 150.0,
            "strong_beat_interval_sec": 0.8,
            "phase_sec": 0.0,
            "selected_bgm_start_sec": 0.0,
            "duration_sec": 60.0,
            "drop_points": [{"time_sec": 5.0, "quantized_sec": 4.8, "delta_db": 6.5}],
        }

        for lock_drop in (False, True):
            aligned = beat_sync.align_shotlist_to_beats(
                shotlist,
                beats,
                lock_climax_to_drop=lock_drop,
                media_inventory=media_inv,
            )
            for s in aligned["shots"]:
                max_dur = clip_durs[s["filename"]]
                self.assertGreaterEqual(s["start_sec"], 0.0)
                self.assertGreater(s["end_sec"], s["start_sec"])
                self.assertLessEqual(
                    s["end_sec"],
                    max_dur + 1e-6,
                    f"lock_drop={lock_drop} 时镜头 {s['shot_id']} end_sec={s['end_sec']} 超过原片时长 {max_dur}",
                )
                self.assertLessEqual(
                    s["start_sec"] + s["n_frames"] / 24.0,
                    max_dur + 1e-3,
                    f"lock_drop={lock_drop} 时镜头 {s['shot_id']} 帧时长越界原片尾",
                )

    def test_forbidden_filters_blocked_in_hdr_and_color_presets(self) -> None:
        color_bundle = config.load_color_presets()
        policy = color_bundle.get("policy", {})
        self.assertIs(policy.get("digital_nd_allowed"), False)
        self.assertIs(policy.get("allow_step_speed_ramp"), False)
        self.assertEqual(policy.get("default_speed"), 1.0)

        presets = color_bundle.get("presets", {})
        self.assertGreaterEqual(len(presets), 1)
        for name, preset in presets.items():
            vf = renderer.build_hdr_vf(preset, 2688, 1520, 1280, 720, 24)
            self.assertIn("crop=2688:1512:0:4", vf, f"预设 {name} 应含 2688x1512 精确 16:9 裁切")
            for bad in renderer.FORBIDDEN_FILTERS:
                self.assertNotIn(bad, vf.lower(), f"预设 {name} 滤镜链混入禁用滤镜 {bad}")

        base_preset = dict(next(iter(presets.values())))
        for bad in renderer.FORBIDDEN_FILTERS:
            tampered = dict(base_preset)
            tampered["curves"] = f"m='0/0 1/1',{bad}"
            with self.assertRaises(ValueError, msg=f"禁用滤镜 {bad} 未被 build_hdr_vf 拦截"):
                renderer.build_hdr_vf(tampered, 1920, 1080, 1280, 720, 24)

        # 验证 save_color_presets 即使收到外部恶意放开请求也会强制锁死红线（写入沙盒副本，不动真实 presets）
        tmp_preset_path = self.sandbox / "color_grades_test.json"
        with mock.patch.object(config, "COLOR_PRESETS_PATH", tmp_preset_path):
            saved = config.save_color_presets(
                {
                    "policy": {
                        "digital_nd_allowed": True,
                        "allow_step_speed_ramp": True,
                        "default_speed": 2.5,
                    },
                    "default_preset": "safa_hdr_daylight",
                    "presets": presets,
                }
            )
            self.assertIs(saved["policy"]["digital_nd_allowed"], False)
            self.assertIs(saved["policy"]["allow_step_speed_ramp"], False)
            self.assertEqual(saved["policy"]["default_speed"], 1.0)

    def test_studio_server_origin_guard_and_media_allowlist(self) -> None:
        with _LocalTestServer() as srv:
            st_git, _ = srv.request("GET", "/media/workspace/.git/HEAD")
            self.assertEqual(st_git, 403, "应拦截 /media/workspace/.git/HEAD 读取")

            st_py, _ = srv.request("GET", "/media/workspace/studio_server.py")
            self.assertEqual(st_py, 403, "应拦截 /media/workspace/studio_server.py 源码读取")

            st_trav, _ = srv.request("GET", "/media/workspace/episodes/../studio_server.py")
            self.assertEqual(st_trav, 403, "应拦截路径穿越读取工作区源码")

            st_post_evil, _ = srv.request(
                "POST",
                "/api/episodes",
                body={"name": "evil_ep", "raw_dir": str(self.external_raw_dir)},
                headers={"Origin": "https://evil.example"},
            )
            self.assertEqual(st_post_evil, 403, "应拦截跨站 Origin POST 写请求")

            st_put_evil, _ = srv.request(
                "PUT",
                "/api/presets/color",
                body={"policy": {"digital_nd_allowed": True}},
                headers={"Origin": "https://evil.example"},
            )
            self.assertEqual(st_put_evil, 403, "应拦截跨站 Origin PUT 写请求")

            st_modes, modes_body = srv.request("GET", "/api/modes")
            self.assertEqual(st_modes, 200)
            self.assertIsInstance(modes_body, dict)
            self.assertEqual(len(modes_body.get("modes", [])), 6)

            st_themes, themes_body = srv.request("GET", "/api/hud/themes")
            self.assertEqual(st_themes, 200)
            self.assertIsInstance(themes_body, dict)
            self.assertEqual(len(themes_body.get("themes", [])), 5)

    def test_extended_episode_settings_and_hud_preview_scale_opacity(self) -> None:
        ep_name = "ep_ext_settings"
        episode_store.create_episode(ep_name, str(self.external_raw_dir), use_hud=True)

        with _LocalTestServer() as srv:
            st, body = srv.request(
                "PUT",
                f"/api/episodes/{ep_name}/settings",
                body={
                    "hud_style": "safa_minimal",
                    "hud_scale": 1.48,
                    "hud_opacity": 0.75,
                    "route_intro_sec": 7.5,
                    "summary_position": "after_intro",
                    "outro_fade_sec": 2.4,
                    "disable_bgm": True,
                },
            )
            self.assertEqual(st, 200, f"应成功保存扩展渲染设置，实际：{st} {body}")

            st_get, detail = srv.request("GET", f"/api/episodes/{ep_name}")
            self.assertEqual(st_get, 200)
            self.assertIsInstance(detail, dict)
            self.assertEqual(detail.get("hud_style"), "safa_minimal")
            self.assertAlmostEqual(float(detail.get("hud_scale", 0)), 1.48, places=2)
            self.assertAlmostEqual(float(detail.get("hud_opacity", 0)), 0.75, places=2)
            self.assertAlmostEqual(float(detail.get("route_intro_sec", 0)), 7.5, places=1)
            self.assertEqual(detail.get("summary_position"), "after_intro")
            self.assertAlmostEqual(float(detail.get("outro_fade_sec", 0)), 2.4, places=1)
            self.assertTrue(detail.get("disable_bgm"))

            # 非法 summary_position 应返回 400
            st_bad, _ = srv.request(
                "PUT",
                f"/api/episodes/{ep_name}/settings",
                body={"summary_position": "invalid_pos"},
            )
            self.assertEqual(st_bad, 400)

            # HUD 预览 API 应透传并应用 hud_scale / hud_opacity
            st_prev, prev_body = srv.request(
                "POST",
                f"/api/episodes/{ep_name}/hud/preview",
                body={"hud_style": "safa_minimal", "hud_scale": 1.48, "hud_opacity": 0.75},
            )
            self.assertEqual(st_prev, 200, f"HUD 预览应成功：{st_prev} {prev_body}")
            prev_info = prev_body.get("preview", {})
            self.assertAlmostEqual(float(prev_info.get("hud_scale", 0)), 1.48, places=2)
            self.assertAlmostEqual(float(prev_info.get("hud_opacity", 0)), 0.75, places=2)

    def test_local_bgm_upload_and_validation(self) -> None:
        import io
        import math
        import struct
        import wave

        def _make_wav_bytes(duration_sec: float = 2.0, amp: float = 0.25) -> bytes:
            sr = 22050
            n = int(sr * duration_sec)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                frames = bytearray()
                for i in range(n):
                    v = int(32767 * amp * math.sin(2.0 * math.pi * 440.0 * (i / sr)))
                    frames.extend(struct.pack("<hh", v, v))
                wf.writeframes(bytes(frames))
            return buf.getvalue()

        tmp_bgm = self.sandbox / "bgm_uploads"
        tmp_bgm.mkdir(parents=True, exist_ok=True)
        tmp_cat = tmp_bgm / "catalog.json"
        tmp_cat.write_text(json.dumps({"schema_version": 1, "tracks": []}), encoding="utf-8")

        wav_bytes = _make_wav_bytes(2.2, 0.3)

        with (
            mock.patch.object(config, "BGM_DIR", tmp_bgm),
            mock.patch.object(beat_sync, "BGM_DIR", tmp_bgm),
            mock.patch.object(beat_sync, "CATALOG_PATH", tmp_cat),
            _LocalTestServer() as srv,
        ):
            # 1. 跨站 Origin 应被拦截 403
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5.0)
            conn.request(
                "POST",
                "/api/bgm/upload?filename=evil.wav",
                body=wav_bytes,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(wav_bytes)),
                    "Origin": "https://evil.example",
                    "Connection": "close",
                },
            )
            self.assertEqual(conn.getresponse().status, 403)
            conn.close()

            # 2. 不支持扩展名应拒绝 400
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5.0)
            conn.request(
                "POST",
                "/api/bgm/upload?filename=malware.exe",
                body=b"not audio",
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": "9",
                    "Connection": "close",
                },
            )
            self.assertEqual(conn.getresponse().status, 400)
            conn.close()

            # 3. 合法 WAV 上传应成功入库并返回 201
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10.0)
            conn.request(
                "POST",
                "/api/bgm/upload?filename=ride_test.wav&title=RideTest&artist=Tester",
                body=wav_bytes,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(wav_bytes)),
                    "Connection": "close",
                },
            )
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            conn.close()
            self.assertEqual(resp.status, 201, f"合法本地 WAV 上传应成功：{resp.status} {raw}")
            payload = json.loads(raw)
            self.assertTrue(payload.get("ok"))
            self.assertEqual(payload["track"]["title"], "RideTest")
            self.assertEqual(payload["track"]["artist"], "Tester")
            self.assertEqual(payload["track"]["scene_id"], "user_local")
            self.assertTrue((tmp_bgm / payload["track"]["filename"]).is_file())

    def test_bgm_loudness_pre_balance_levels_loud_and_quiet_tracks(self) -> None:
        import math
        import struct
        import wave

        def _write_tone(path: Path, amp: float) -> None:
            sr = 44100
            n = sr * 3
            with wave.open(str(path), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                data = bytearray()
                for i in range(n):
                    v = int(32767 * amp * math.sin(2.0 * math.pi * 220.0 * (i / sr)))
                    data.extend(struct.pack("<hh", v, v))
                wf.writeframes(bytes(data))

        loud_wav = self.sandbox / "loud.wav"
        quiet_wav = self.sandbox / "quiet.wav"
        _write_tone(loud_wav, 0.70)
        _write_tone(quiet_wav, 0.06)

        loud_i, loud_gain = renderer._measure_bgm_slice_lufs(loud_wav, 0.0, 3.0, target_lufs=-14.0)
        quiet_i, quiet_gain = renderer._measure_bgm_slice_lufs(quiet_wav, 0.0, 3.0, target_lufs=-14.0)
        self.assertIsNotNone(loud_i)
        self.assertIsNotNone(quiet_i)
        assert loud_i is not None and quiet_i is not None
        self.assertGreater(loud_i, -10.0)
        self.assertLess(loud_gain, -4.0, "高响度曲目应获得负向预平衡增益")
        self.assertLess(quiet_i, -20.0)
        self.assertGreater(quiet_gain, 4.0, "低响度曲目应获得正向预平衡增益")

    def test_hud_scale_and_opacity_adjust_alpha_layer(self) -> None:
        import numpy as np
        from pipeline import hud_renderer

        sample, coords, pr, elev = hud_renderer._demo_route_and_sample()
        img_full = hud_renderer.render_hud_frame_image(
            sample, coords, pr, 640, 360, hud_style="safa_minimal", elev_series=elev, hud_scale=1.0, hud_opacity=1.0
        )
        img_75 = hud_renderer.render_hud_frame_image(
            sample, coords, pr, 640, 360, hud_style="safa_minimal", elev_series=elev, hud_scale=1.48, hud_opacity=0.75
        )
        max_a_full = int(np.array(img_full)[:, :, 3].max())
        max_a_75 = int(np.array(img_75)[:, :, 3].max())
        self.assertGreaterEqual(max_a_full, 240)
        self.assertLessEqual(max_a_75, 196)
        self.assertGreaterEqual(max_a_75, 175)

    def test_sse_shutdown_does_not_block(self) -> None:
        import time

        srv = studio_server.create_server("127.0.0.1", 0)
        self.assertTrue(srv.daemon_threads)
        self.assertFalse(srv.block_on_close)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        connected = threading.Event()
        sse_done = threading.Event()

        def _client() -> None:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            try:
                conn.request("GET", "/api/events")
                resp = conn.getresponse()
                line = resp.fp.readline()
                if line:
                    connected.set()
                resp.read()
            except Exception:
                pass
            finally:
                conn.close()
                sse_done.set()

        ct = threading.Thread(target=_client, daemon=True)
        ct.start()
        self.assertTrue(connected.wait(3.0), "SSE 客户端应在 3 秒内建立连接")

        t0 = time.monotonic()
        srv.shutdown()
        srv.server_close()
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 2.0, f"含活跃 SSE 连接时 shutdown 不应阻塞 15s，实测 {elapsed:.2f}s")
        self.assertTrue(sse_done.wait(2.0), "SSE 处理线程应在 shutdown 后立即退出")

    def test_bgm_filename_traversal_rejected_in_api_and_beat_sync(self) -> None:
        ep_name = "2026-11-26_bgm_traversal"
        episode_store.create_episode(ep_name, str(self.external_raw_dir))

        with self.assertRaises(ValueError):
            beat_sync._resolve_bgm_path("../outside.mp3", restrict_to_bgm_dir=True)
        with self.assertRaises(ValueError):
            beat_sync._resolve_bgm_path("/tmp/outside.mp3", restrict_to_bgm_dir=True)
        with self.assertRaises(ValueError):
            beat_sync._resolve_bgm_path("catalog.json", restrict_to_bgm_dir=False)

        with _LocalTestServer() as srv:
            for bad in ("../../etc/passwd", "/tmp/evil.mp3", "sub/../track.mp3"):
                status, payload = srv.request(
                    "POST",
                    f"/api/episodes/{ep_name}/agents/run",
                    body={
                        "mode": "single",
                        "agent_id": "music_architect",
                        "options": {"bgm_filename": bad},
                    },
                )
                self.assertEqual(status, 400, f"非法 bgm_filename={bad!r} 应返回 400，实际 {status} {payload}")

    def test_create_episode_duplicate_returns_409_and_negative_length_400(self) -> None:
        ep_name = "2026-11-26_dup_ep"
        with _LocalTestServer() as srv:
            s1, p1 = srv.request("POST", "/api/episodes", body={"name": ep_name, "raw_dir": str(self.external_raw_dir)})
            self.assertEqual(s1, 201, f"首次创建应返回 201: {s1} {p1}")
            s2, p2 = srv.request("POST", "/api/episodes", body={"name": ep_name, "raw_dir": str(self.external_raw_dir)})
            self.assertEqual(s2, 409, f"重复创建应返回 409 Conflict: {s2} {p2}")

            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5.0)
            conn.request(
                "POST",
                "/api/episodes",
                body=b"",
                headers={"Content-Type": "application/json", "Content-Length": "-10", "Connection": "close"},
            )
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 400)

    def test_render_settings_persist_route_intro_subtitles_and_title_card(self) -> None:
        ep_name = "2026-11-26_render_pack_persist"
        episode_store.create_episode(ep_name, str(self.external_raw_dir))
        with _LocalTestServer() as srv:
            status, payload = srv.request(
                "PUT",
                f"/api/episodes/{ep_name}/settings",
                body={
                    "enable_route_intro": True,
                    "burn_subtitles": True,
                    "title_card": {"enabled": True, "title": "流溪河拉练", "subtitle": "80KM"},
                },
            )
            self.assertEqual(status, 200, f"PUT /settings 失败: {status} {payload}")
            g_status, detail = srv.request("GET", f"/api/episodes/{ep_name}")
            self.assertEqual(g_status, 200)
            self.assertIs(detail.get("enable_route_intro"), True)
            self.assertIs(detail.get("burn_subtitles"), True)
            self.assertEqual(detail.get("title_card"), {"enabled": True, "title": "流溪河拉练", "subtitle": "80KM"})

    def test_cancellable_subprocess_and_pipe_drainer(self) -> None:
        import subprocess
        import time

        # 1. Pipe drainer handles >128KB output without deadlocking on 64KB pipe buffer
        proc = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stderr.write('x' * 200000); sys.stderr.flush()"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        th, chunks = config.start_pipe_drainer(proc.stderr)
        proc.wait(timeout=5)
        th.join(timeout=2)
        self.assertGreater(sum(len(c) for c in chunks), 65536)

        # 2. Cancellable subprocess terminates promptly when episode cancel flag is set
        ep_cancel = "2026-11-26_cancel_subproc"
        config.reset_cancel_flag(ep_cancel)

        def _trigger_cancel() -> None:
            time.sleep(0.25)
            config.request_cancel(ep_cancel)

        t = threading.Thread(target=_trigger_cancel, daemon=True)
        t.start()
        t0 = time.monotonic()
        with self.assertRaises(RuntimeError):
            config.run_cancellable_subprocess(
                [sys.executable, "-c", "import time; time.sleep(15)"],
                episode_name=ep_cancel,
                timeout=15.0,
            )
        elapsed = time.monotonic() - t0
        config.reset_cancel_flag(ep_cancel)
        self.assertLess(elapsed, 3.0, f"取消子进程耗时过长: {elapsed:.2f}s")


if __name__ == "__main__":
    unittest.main()
