"""Phase 2 生态联动与剪辑工作流全功能沙箱测试（仅依赖标准库 unittest + 合成 FFmpeg 媒体）。"""

from __future__ import annotations

import http.client
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

from PIL import Image

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

import studio_server
from pipeline import (
    config,
    episode_store,
    inspector,
    multicam,
    qa_publish,
    raw_preview,
    renderer,
    telemetry,
    velotrace_link,
    vertical_export,
)


def _make_synthetic_mp4(path: Path, *, duration_sec: float = 2.0, width: int = 320, height: int = 180, fps: int = 24, freq_hz: int = 440) -> None:
    """用 FFmpeg 生成极小合成测试视频（含音轨，耗时 <0.3s）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        config.FFMPEG_BIN,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={freq_hz}:sample_rate=48000:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-shortest",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"生成测试视频失败：{proc.stderr}")


def _ffprobe_video_stream(path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [
            config.FFPROBE_BIN,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate,avg_frame_rate",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)
    return (data.get("streams") or [{}])[0]


class _StudioSandbox(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="velocut_phase2_")
        self.root = Path(self._tmp.name)
        self.episodes_dir = self.root / "episodes"
        self.episodes_dir.mkdir()
        self.raw_dir = self.root / "raw"
        self.raw_dir.mkdir()
        self._patches = [
            mock.patch.object(config, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(episode_store, "EPISODES_DIR", self.episodes_dir),
        ]
        for p in self._patches:
            p.start()
        self._server: ThreadingHTTPServer | None = None
        self._server_thread: threading.Thread | None = None
        self._port: int = 0

    def tearDown(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            if self._server_thread is not None:
                self._server_thread.join(timeout=2.0)
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def _start_studio_http(self) -> int:
        if self._server is None:
            self._server = ThreadingHTTPServer(("127.0.0.1", 0), studio_server.StudioRequestHandler)
            self._port = int(self._server.server_address[1])
            self._server_thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._server_thread.start()
        return self._port

    def _http_json(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        port = self._start_studio_http()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            headers = {}
            payload = None
            if body is not None:
                payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw)
        finally:
            conn.close()


class VelotraceRecentActivitiesTests(_StudioSandbox):
    def test_list_recent_activities_and_http_route(self) -> None:
        captured_paths: list[str] = []
        captured_keys: list[str | None] = []

        class _FakeVT(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                captured_paths.append(self.path)
                captured_keys.append(self.headers.get("X-API-Key"))
                payload = {
                    "items": [
                        {
                            "id": "act-001",
                            "name": "龙井爬坡晨骑",
                            "start_time": "2026-12-09T06:30:00Z",
                            "distance": 42850.4,
                            "total_elevation_gain": 780.2,
                            "moving_time": 5420,
                            "activity_type": "ride",
                        },
                        {
                            "id": "act-002",
                            "title": "千岛湖绕湖",
                            "start_date": "2026-12-08T07:00:00Z",
                            "distance_m": 125000,
                            "elevation_gain_m": 1120.5,
                            "moving_time_s": 14400,
                            "sport_type": "gravel",
                        },
                    ],
                    "total": 2,
                }
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        vt_srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeVT)
        vt_port = int(vt_srv.server_address[1])
        vt_thread = threading.Thread(target=vt_srv.serve_forever, daemon=True)
        vt_thread.start()
        try:
            vt_url = f"http://127.0.0.1:{vt_port}"
            with mock.patch.dict("os.environ", {"VELOTRACE_URL": vt_url, "VELOTRACE_API_KEY": "vt_test_key"}, clear=False):
                items = velotrace_link.list_recent_activities(limit=10)
                self.assertEqual(len(items), 2)
                self.assertEqual(captured_paths[-1], "/api/v1/activities?page_number=1&num_records=10")
                self.assertEqual(captured_keys[-1], "vt_test_key")
                self.assertEqual(items[0]["id"], "act-001")
                self.assertEqual(items[0]["name"], "龙井爬坡晨骑")
                self.assertAlmostEqual(items[0]["distance_m"], 42850.4, places=1)
                self.assertAlmostEqual(items[0]["elevation_gain_m"], 780.2, places=1)
                self.assertEqual(items[0]["moving_time_s"], 5420)
                self.assertEqual(items[1]["id"], "act-002")
                self.assertEqual(items[1]["activity_type"], "gravel")

                # 非 loopback 显式 base_url 必须被拦截
                with self.assertRaises(velotrace_link.VeloTraceError):
                    velotrace_link.list_recent_activities(limit=5, base_url="http://192.168.1.99:8000")

                # Studio HTTP 路由正常返回 200
                status, data = self._http_json("GET", "/api/velotrace/activities?limit=12")
                self.assertEqual(status, 200)
                self.assertTrue(data["ok"])
                self.assertEqual(len(data["activities"]), 2)
                self.assertEqual(captured_paths[-1], "/api/v1/activities?page_number=1&num_records=12")
        finally:
            vt_srv.shutdown()
            vt_srv.server_close()
            vt_thread.join(timeout=2.0)

        # VeloTrace 不可达时返回清晰 502 错误 JSON，而非 500 栈跟踪
        with mock.patch.dict("os.environ", {"VELOTRACE_URL": f"http://127.0.0.1:{vt_port}", "VELOTRACE_API_KEY": "vt_test_key"}, clear=False):
            status, data = self._http_json("GET", "/api/velotrace/activities?limit=5")
            self.assertEqual(status, 502)
            self.assertFalse(data["ok"])
            self.assertEqual(data["activities"], [])
            self.assertIn("error", data)


class PerShotAudioAndRenderSpecTests(_StudioSandbox):
    def test_audio_filter_and_cache_fingerprints_for_mute_and_volume_db(self) -> None:
        clip_path = self.raw_dir / "tone.mp4"
        _make_synthetic_mp4(clip_path, duration_sec=2.0)
        groups = {"wind": {"highpass_hz": 240, "lowpass_hz": 12000, "ambient_gain_db": -12.0}}

        af_base, m0, v0 = renderer._build_shot_audio_filter({"audio_group": "wind"}, groups, 1.5)
        self.assertFalse(m0)
        self.assertEqual(v0, 0.0)
        self.assertIn("volume=-12.00dB", af_base)

        af_boost, m1, v1 = renderer._build_shot_audio_filter(
            {"audio_group": "wind", "volume_db": 6.0}, groups, 1.5
        )
        self.assertFalse(m1)
        self.assertEqual(v1, 6.0)
        self.assertIn("volume=+6.00dB", af_boost)

        af_mute, m2, v2 = renderer._build_shot_audio_filter(
            {"audio_group": "wind", "mute": True, "volume_db": 6.0}, groups, 1.5
        )
        self.assertTrue(m2)
        self.assertEqual(v2, 6.0)
        self.assertIn("volume=0", af_mute)

        # 横屏与竖屏分段指纹在 mute / volume_db 变化时必须立即变化
        fp_base = renderer._compute_segment_fingerprint(
            src_path=clip_path, start_sec=0.0, n_frames=24, fps=24, out_w=1280, out_h=720,
            vf="scale=1280:720", af=af_base, has_audio=True, vcodec="libx264", seg_bitrate="18M", use_vt=False,
            mute=False, volume_db=0.0,
        )
        fp_boost = renderer._compute_segment_fingerprint(
            src_path=clip_path, start_sec=0.0, n_frames=24, fps=24, out_w=1280, out_h=720,
            vf="scale=1280:720", af=af_boost, has_audio=True, vcodec="libx264", seg_bitrate="18M", use_vt=False,
            mute=False, volume_db=6.0,
        )
        fp_mute = renderer._compute_segment_fingerprint(
            src_path=clip_path, start_sec=0.0, n_frames=24, fps=24, out_w=1280, out_h=720,
            vf="scale=1280:720", af=af_mute, has_audio=True, vcodec="libx264", seg_bitrate="18M", use_vt=False,
            mute=True, volume_db=6.0,
        )
        self.assertEqual(len({fp_base, fp_boost, fp_mute}), 3)

        vfp_base = vertical_export._compute_vertical_segment_fingerprint(
            src_path=clip_path, start_sec=0.0, n_frames=24, fps=24, out_w=1080, out_h=1920,
            layout="cinema_blur", fc="null", af=af_base, has_audio=True, vcodec="libx264", use_vt=False,
            mute=False, volume_db=0.0,
        )
        vfp_mute = vertical_export._compute_vertical_segment_fingerprint(
            src_path=clip_path, start_sec=0.0, n_frames=24, fps=24, out_w=1080, out_h=1920,
            layout="cinema_blur", fc="null", af=af_mute, has_audio=True, vcodec="libx264", use_vt=False,
            mute=True, volume_db=0.0,
        )
        self.assertNotEqual(vfp_base, vfp_mute)

    def test_resolve_render_spec_and_synthetic_render_passthrough(self) -> None:
        sl_stub = {"target_fps": 24, "target_resolution_preview": "1280x720", "target_resolution_final": "2560x1440"}
        self.assertEqual(renderer._resolve_render_spec("preview", sl_stub, {}), (1280, 720, 24, "8M", "18M"))
        self.assertEqual(renderer._resolve_render_spec("final", sl_stub, {}), (2560, 1440, 24, "30M", "45M"))
        self.assertEqual(
            renderer._resolve_render_spec("final", sl_stub, {"resolution": "4k", "fps": 60, "bitrate": "ultra"}),
            (3840, 2160, 60, "85M", "115M"),
        )
        self.assertEqual(
            renderer._resolve_render_spec("final", sl_stub, {"resolution": "1080p", "fps": 30, "bitrate": "22"}),
            (1920, 1080, 30, "22M", "45M"),
        )
        with self.assertRaises(ValueError):
            renderer._resolve_render_spec("final", sl_stub, {"fps": 5})
        with self.assertRaises(ValueError):
            renderer._resolve_render_spec("final", sl_stub, {"bitrate": "999M"})

        # 端到端合成渲染验证：自定义分辨率/帧率/码率 + 单镜 volume_db/mute 缓存失效（含全静音音轨不崩）
        clip_path = self.raw_dir / "ride_shot.mp4"
        _make_synthetic_mp4(clip_path, duration_sec=4.0, width=320, height=180, fps=24)
        ep = "ep_render_spec"
        episode_store.create_episode(ep, str(self.raw_dir), video_mode="safa_cinema")
        episode_store.update_episode_settings(
            ep,
            use_hud=False,
            disable_bgm=True,
            enable_route_intro=False,
            summary_position="none",
        )
        analysis = self.episodes_dir / ep / "01_analysis"
        config.save_json(
            analysis / "media_inventory.json",
            {
                "episode_config": {"episode_name": ep, "raw_dir": str(self.raw_dir)},
                "clips": [
                    {
                        "id": "001",
                        "filename": "ride_shot.mp4",
                        "rel_path": "ride_shot.mp4",
                        "abs_path": str(clip_path),
                        "duration_sec": 4.0,
                        "width": 320,
                        "height": 180,
                        "fps": 24.0,
                        "is_360_insv": False,
                    }
                ],
            },
        )
        base_shotlist = {
            "episode_name": ep,
            "target_fps": 24,
            "shots": [
                {
                    "shot_id": "C01",
                    "act": "Act1",
                    "filename": "ride_shot.mp4",
                    "start_sec": 0.2,
                    "end_sec": 3.4,
                    "speed": 1.0,
                    "digital_nd": False,
                    "transition_in": "beat_cut",
                    "audio_group": "wind",
                    "mute": False,
                    "volume_db": 0.0,
                }
            ],
        }
        episode_store.save_shotlist(ep, base_shotlist)

        render_opts = {
            "resolution": "1080p",
            "fps": 30,
            "bitrate": "high",
            "use_hud": False,
            "disable_bgm": True,
            "enable_route_intro": False,
            "enable_summary_outro": False,
            "outro_fade_sec": 0.0,
        }
        # 校验 P0-1：24fps 保存的 shotlist（含 24fps 预存 n_frames）在自定义 30fps / 60fps 渲染时，时长不缩水！
        res1 = renderer.render_episode(ep, mode="preview", options=render_opts)
        self.assertEqual(res1["width"], 1920)
        self.assertEqual(res1["height"], 1080)
        self.assertEqual(res1["fps"], 30)
        self.assertEqual(res1["bitrate"], "14M")
        self.assertAlmostEqual(res1["duration_sec"], 3.2, delta=0.08)
        vs = _ffprobe_video_stream(Path(res1["abs_path"]))
        self.assertEqual(int(vs["width"]), 1920)
        self.assertEqual(int(vs["height"]), 1080)
        self.assertEqual(vs["r_frame_rate"], "30/1")

        # 60fps 覆盖同样精确保持 3.2s 时长（绝不退化为 77/60=1.28s）
        res_60 = renderer.render_episode(ep, mode="preview", options={**render_opts, "fps": 60})
        self.assertEqual(res_60["fps"], 60)
        self.assertAlmostEqual(res_60["duration_sec"], 3.2, delta=0.08)
        vs60 = _ffprobe_video_stream(Path(res_60["abs_path"]))
        self.assertEqual(vs60["r_frame_rate"], "60/1")

        # 相同参数二次渲染命中分段缓存
        res2 = renderer.render_episode(ep, mode="preview", options=render_opts)
        self.assertEqual(res2["cache_stats"]["hits"], 1)
        self.assertEqual(res2["cache_stats"]["misses"], 0)
        self.assertNotEqual(res1["filename"], res2["filename"])  # 版本递增不覆盖

        # 修改单镜 mute / volume_db 后缓存立即失效重算，且全静音音轨不会触发 loudnorm 崩溃
        mutated = json.loads(json.dumps(base_shotlist))
        mutated["shots"][0]["mute"] = True
        mutated["shots"][0]["volume_db"] = -6.0
        saved = episode_store.save_shotlist(ep, mutated)
        saved_shots = (saved.get("shotlist") or saved).get("shots") or []
        self.assertTrue(saved_shots[0]["mute"])
        self.assertEqual(saved_shots[0]["volume_db"], -6.0)
        res3 = renderer.render_episode(ep, mode="preview", options=render_opts)
        self.assertEqual(res3["cache_stats"]["hits"], 0)
        self.assertEqual(res3["cache_stats"]["misses"], 1)
        self.assertEqual(res3["loudnorm_measured"].get("loudnorm_bypassed"), "silent_or_below_gate")

        # 修改 fps 也会让缓存失效并输出目标帧率
        res4 = renderer.render_episode(ep, mode="preview", options={**render_opts, "fps": 24})
        self.assertEqual(res4["fps"], 24)
        self.assertEqual(res4["cache_stats"]["misses"], 1)
        vs4 = _ffprobe_video_stream(Path(res4["abs_path"]))
        self.assertEqual(vs4["r_frame_rate"], "24/1")


class RecursiveScanExcludedAndMulticamTests(_StudioSandbox):
    def test_recursive_scan_excluded_clips_and_multicam_overrides(self) -> None:
        # 构造嵌套子目录素材（包含同名冲突、隐藏目录、.lrv、02_work 忽略目录）
        _make_synthetic_mp4(self.raw_dir / "cam_a" / "VID_01.mp4", duration_sec=3.0)
        _make_synthetic_mp4(self.raw_dir / "cam_b" / "VID_01.mp4", duration_sec=3.0)
        _make_synthetic_mp4(self.raw_dir / "sub" / "deep" / "VID_02.mp4", duration_sec=3.0)
        _make_synthetic_mp4(self.raw_dir / ".hidden_dir" / "secret.mp4", duration_sec=2.0)
        (self.raw_dir / "cam_a" / "VID_01.lrv").write_bytes(b"fake lrv proxy")
        _make_synthetic_mp4(self.raw_dir / "02_work" / "temp_ignore.mp4", duration_sec=2.0)

        ep = "ep_nested"
        episode_store.create_episode(ep, str(self.raw_dir), video_mode="safa_cinema")
        inv = inspector.inspect_episode_media(ep, generate_sheets=False)
        clips = inv["clips"]
        rel_paths = sorted(c["rel_path"] for c in clips)
        self.assertEqual(rel_paths, ["cam_a/VID_01.mp4", "cam_b/VID_01.mp4", "sub/deep/VID_02.mp4"])
        # 同名文件使用 rel_path 去歧义，避免 filename 碰撞
        filenames = {c["filename"] for c in clips}
        self.assertIn("cam_a/VID_01.mp4", filenames)
        self.assertIn("cam_b/VID_01.mp4", filenames)

        # raw_preview 支持子目录 rel_path 并持续拦截路径穿越与隐藏目录
        resolved = raw_preview.resolve_raw_clip(ep, "cam_a/VID_01.mp4")
        self.assertEqual(resolved, (self.raw_dir / "cam_a" / "VID_01.mp4").resolve())
        resolved_deep = raw_preview.resolve_raw_clip(ep, "sub/deep/VID_02.mp4")
        self.assertEqual(resolved_deep, (self.raw_dir / "sub" / "deep" / "VID_02.mp4").resolve())
        for bad in ("", "../VID_01.mp4", "cam_a/../VID_01.mp4", ".hidden_dir/secret.mp4", "/etc/passwd"):
            with self.assertRaises(ValueError):
                raw_preview.resolve_raw_clip(ep, bad)

        # 通过 HTTP settings 屏蔽单条素材，验证 auto_draft_shotlist 严格跳过
        status, resp = self._http_json(
            "PUT",
            f"/api/episodes/{ep}/settings",
            {"excluded_clips": ["cam_b/VID_01.mp4"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(resp["state"]["excluded_clips"], ["cam_b/VID_01.mp4"])

        analysis = self.episodes_dir / ep / "01_analysis"
        config.save_json(
            analysis / "activity_metrics.json",
            {
                "episode_name": ep,
                "clips": {
                    c["id"]: {
                        "filename": c["filename"],
                        "duration_sec": 3.0,
                        "audio": {"windows": []},
                        "visual_motion": {"intervals": [{"t_prev": 0.0, "t_curr": 1.0, "motion_score": 25.0}]},
                    }
                    for c in clips
                },
            },
        )
        config.save_json(
            analysis / "beats.json",
            {
                "track": "Test Beat",
                "file": "none.mp3",
                "duration_sec": 60.0,
                "bpm": 120.0,
                "beat_interval_sec": 0.5,
                "strong_beat_interval_sec": 1.0,
                "phase_sec": 0.0,
                "selected_bgm_start_sec": 0.0,
                "drop_points": [],
                "sections": {"climax_drops": []},
                "rms_1s_db": [-14.0] * 60,
                "beats": [],
                "breakdowns": [],
                "silent_pauses": [],
                "natural_outro_sec": None,
            },
        )
        draft = inspector.auto_draft_shotlist(ep, target_duration_sec=10.0)
        used = {s["filename"] for s in draft["shots"]}
        self.assertNotIn("cam_b/VID_01.mp4", used)
        self.assertEqual(draft["excluded_clips_skipped"], ["cam_b/VID_01.mp4"])

        # 多机位人工角色与偏移覆盖
        status, mc_resp = self._http_json(
            "PUT",
            f"/api/episodes/{ep}/multicam/overrides",
            {
                "overrides": [
                    {"filename": "cam_a/VID_01.mp4", "angle": "cam_a", "offset_sec": 0.0},
                    {"filename": "cam_b/VID_01.mp4", "angle": "rear", "offset_sec": 1.35},
                    {"filename": "sub/deep/VID_02.mp4", "angle": "drone", "offset_sec": -0.5},
                ]
            },
        )
        self.assertEqual(status, 200)
        mc = mc_resp["multicam"]
        self.assertTrue(mc["is_true_multicam"])
        self.assertEqual(mc["clip_angle_map"]["cam_a/VID_01.mp4"], "cam_a")
        self.assertEqual(mc["clip_angle_map"]["cam_b/VID_01.mp4"], "rear")
        # 无重名的子目录片段保持扁平 canonical filename，同时接受 rel_path 作为入参映射
        self.assertEqual(mc["clip_angle_map"]["VID_02.mp4"], "drone")
        self.assertAlmostEqual(mc["clip_overrides"]["cam_b/VID_01.mp4"]["offset_sec"], 1.35, places=3)
        self.assertAlmostEqual(mc["clip_overrides"]["VID_02.mp4"]["offset_sec"], -0.5, places=3)
        self.assertTrue((analysis / "multicam_sync.json").is_file())
        loaded_mc = config.load_json(analysis / "multicam_sync.json")
        self.assertEqual(loaded_mc["clip_angle_map"]["cam_b/VID_01.mp4"], "rear")
        self.assertGreaterEqual(len(loaded_mc["sync_pairs"]), 2)


class CustomCoverAndSpeedSeriesTests(_StudioSandbox):
    def test_custom_cover_generation_and_speed_series_endpoint(self) -> None:
        ep = "ep_cover_and_hud"
        episode_store.create_episode(ep, str(self.raw_dir), video_mode="safa_cinema")
        ep_dir = self.episodes_dir / ep
        export_mp4 = ep_dir / "03_export" / "preview-v1.mp4"
        _make_synthetic_mp4(export_mp4, duration_sec=2.0, width=640, height=360, fps=24)

        # 准备合成遥测摘要和 500 个轨迹点（含起步加速与刹停拐点）
        analysis = ep_dir / "01_analysis"
        config.save_json(
            analysis / "telemetry_summary.json",
            {
                "total_distance_km": 58.6,
                "avg_speed_kmh": 27.4,
                "elevation_gain_m": 845,
            },
        )
        base_epoch = 1765260000.0
        pts = []
        for i in range(500):
            if i < 20:
                spd = 0.0
            elif i < 40:
                spd = (i - 19) * 1.4  # 起步加速拐点
            elif i < 250:
                spd = 28.0 + (i % 5) * 0.3
            elif i < 265:
                spd = max(0.0, 28.0 - (i - 249) * 2.2)  # 刹停低速拐点
            else:
                spd = 22.0
            pts.append(
                {
                    "t_rel_sec": float(i),
                    "epoch_sec": base_epoch + float(i),
                    "utc_iso": f"2026-12-09T06:{(i // 60):02d}:{(i % 60):02d}Z",
                    "speed_kmh": round(spd, 2),
                    "grade_pct": round(3.5 if 100 <= i <= 200 else 0.5, 2),
                    "elevation_m": round(100.0 + i * 0.2, 1),
                    "distance_km": round(i * 0.008, 3),
                }
            )
        config.save_json(analysis / "telemetry_points.json", {"points": pts})

        # 1. 速度曲线接口
        status, s_data = self._http_json("GET", f"/api/episodes/{ep}/telemetry/speed-series?max_points=80")
        self.assertEqual(status, 200)
        self.assertTrue(s_data["ok"])
        self.assertEqual(s_data["total_points"], 500)
        self.assertLessEqual(s_data["returned_points"], 81)
        self.assertGreater(len(s_data["series"]), 50)
        self.assertIn("t_rel_sec", s_data["series"][0])
        self.assertIn("speed_kmh", s_data["series"][0])
        self.assertIn("grade_pct", s_data["series"][0])
        self.assertTrue(len(s_data["sync_candidates"]) >= 1)

        # 2. 自定义帧封面 + 叠字 + 骑行数据，版本递增不覆盖
        status1, c1 = self._http_json(
            "POST",
            f"/api/episodes/{ep}/covers/custom",
            {
                "video_filename": "preview-v1.mp4",
                "time_sec": 0.6,
                "title": "龙井晨骑",
                "subtitle": "清晨盘山爬坡 · 58.6km",
                "show_metrics": True,
            },
        )
        self.assertEqual(status1, 201)
        self.assertTrue(c1["ok"])
        cover1 = c1["cover"]
        self.assertEqual(cover1["filename"], "custom_cover-v1.jpg")
        self.assertIn("58.6 KM", cover1["metrics_text"])
        self.assertIn("+845 M", cover1["metrics_text"])
        jpg1 = ep_dir / "03_export" / "covers" / "custom_cover-v1.jpg"
        self.assertTrue(jpg1.is_file())
        with Image.open(jpg1) as im:
            self.assertEqual(im.size, (640, 360))

        # 第二次生成必须递增为 v2，绝不覆盖 v1
        status2, c2 = self._http_json(
            "POST",
            f"/api/episodes/{ep}/covers/custom",
            {
                "video_filename": "preview-v1.mp4",
                "time_sec": 1.2,
                "title": "第二版封面",
                "show_metrics": False,
            },
        )
        self.assertEqual(status2, 201)
        self.assertEqual(c2["cover"]["filename"], "custom_cover-v2.jpg")
        self.assertTrue(jpg1.is_file())
        self.assertTrue((ep_dir / "03_export" / "covers" / "custom_cover-v2.jpg").is_file())

        detail = episode_store.get_episode_detail(ep)
        cover_names = [c["name"] for c in detail["custom_covers"]]
        self.assertEqual(cover_names, ["custom_cover-v2.jpg", "custom_cover-v1.jpg"])


class ReviewP0P1P2RegressionTests(_StudioSandbox):
    def test_p0_2_recursive_scan_skips_external_and_internal_symlinks(self) -> None:
        outside_mp4 = self.root / "outside_secret.mp4"
        _make_synthetic_mp4(outside_mp4, duration_sec=2.0)
        outside_dir = self.root / "outside_dir"
        _make_synthetic_mp4(outside_dir / "escape.mp4", duration_sec=2.0)

        inside_mp4 = self.raw_dir / "cam_a" / "VID_01.mp4"
        _make_synthetic_mp4(inside_mp4, duration_sec=2.0)

        # 外部文件软链、外部目录软链、以及指向内部文件的重复软链均应安全跳过，不得崩溃或重复入库
        (self.raw_dir / "ext_link.mp4").symlink_to(outside_mp4)
        (self.raw_dir / "ext_dir_link").symlink_to(outside_dir)
        (self.raw_dir / "dup_internal.mp4").symlink_to(inside_mp4)

        ep = "ep_symlink_guard"
        episode_store.create_episode(ep, str(self.raw_dir), video_mode="safa_cinema")
        inv = inspector.inspect_episode_media(ep, generate_sheets=False)
        rel_paths = [c["rel_path"] for c in inv["clips"]]
        self.assertEqual(rel_paths, ["cam_a/VID_01.mp4"])

    def test_p0_3_verify_hud_sync_rejects_path_traversal(self) -> None:
        outside_mp4 = self.root / "outside_sync.mp4"
        _make_synthetic_mp4(outside_mp4, duration_sec=2.0)
        inside_mp4 = self.raw_dir / "VID_SAFE.mp4"
        _make_synthetic_mp4(inside_mp4, duration_sec=2.0)

        ep = "ep_hud_traversal"
        episode_store.create_episode(ep, str(self.raw_dir), video_mode="safa_cinema")
        analysis = self.episodes_dir / ep / "01_analysis"
        config.save_json(
            analysis / "media_inventory.json",
            {
                "episode_config": {"episode_name": ep, "raw_dir": str(self.raw_dir)},
                "clips": [
                    {
                        "id": "001",
                        "filename": "VID_SAFE.mp4",
                        "rel_path": "VID_SAFE.mp4",
                        "abs_path": str(inside_mp4),
                        "duration_sec": 2.0,
                        "width": 320,
                        "height": 180,
                        "fps": 24.0,
                    }
                ],
            },
        )
        config.save_json(
            analysis / "telemetry_points.json",
            {
                "points": [
                    {"t_rel_sec": 0.0, "epoch_sec": 1765260000.0, "speed_kmh": 0.0, "grade_pct": 0.0},
                    {"t_rel_sec": 10.0, "epoch_sec": 1765260010.0, "speed_kmh": 30.0, "grade_pct": 1.0},
                ]
            },
        )
        for bad_name in ("../outside_sync.mp4", "/etc/passwd", ".hidden.mp4", "sub/../VID_SAFE.mp4"):
            with self.assertRaises(ValueError):
                telemetry.verify_hud_sync_events(
                    ep,
                    offset_sec=0.0,
                    events=[{"clip_filename": bad_name, "video_t_sec": 0.5}],
                )

    def test_p1_4_and_p1_9_validation_portrait_cover_and_short_split_shot(self) -> None:
        ep = "ep_validation_and_split"
        episode_store.create_episode(ep, str(self.raw_dir), video_mode="safa_cinema")
        ep_dir = self.episodes_dir / ep
        clip_path = self.raw_dir / "short_test.mp4"
        _make_synthetic_mp4(clip_path, duration_sec=3.0, width=320, height=180, fps=24)

        # 非有限数值与 bool 必须被拒绝
        for bad_vol in (float("nan"), float("inf"), float("-inf"), True):
            with self.assertRaises(ValueError):
                renderer._build_shot_audio_filter({"volume_db": bad_vol}, {}, 2.0)
            with self.assertRaises(ValueError):
                episode_store.save_shotlist(
                    ep,
                    {
                        "episode_name": ep,
                        "target_fps": 24,
                        "shots": [{"shot_id": "C01", "filename": "short_test.mp4", "start_sec": 0.0, "end_sec": 2.0, "volume_db": bad_vol}],
                    },
                )
        for bad_fps in (float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                renderer._resolve_render_spec("final", {"target_fps": 24}, {"fps": bad_fps})
        with self.assertRaises(ValueError):
            renderer._resolve_render_spec("final", {"target_fps": 24}, {"bitrate": True})

        # P1-9: 0.6s 拆分短镜头保存与渲染保持精确时长（不被静默拉长到 1.0s）
        saved = episode_store.save_shotlist(
            ep,
            {
                "episode_name": ep,
                "target_fps": 24,
                "shots": [
                    {"shot_id": "C01", "filename": "short_test.mp4", "start_sec": 0.2, "end_sec": 0.8},
                    {"shot_id": "C02", "filename": "short_test.mp4", "start_sec": 0.8, "end_sec": 1.4},
                ],
            },
        )
        sl = saved["shotlist"]
        self.assertAlmostEqual(sl["shots"][0]["out_dur_sec"], 0.6, delta=0.05)
        self.assertAlmostEqual(sl["shots"][1]["out_dur_sec"], 0.6, delta=0.05)
        self.assertAlmostEqual(sl["actual_total_sec"], 1.2, delta=0.08)

        # P1-4: 9:16 竖屏超长换行标题 + 超出时长的 time_sec 钳制 + bool/负值拦截
        portrait_mp4 = ep_dir / "03_export" / "vertical-v1.mp4"
        _make_synthetic_mp4(portrait_mp4, duration_sec=2.0, width=360, height=640, fps=24)
        config.save_json(
            ep_dir / "01_analysis" / "telemetry_summary.json",
            {"total_distance_km": 128.4, "avg_speed_kmh": 31.2, "total_ascent_m": 2150},
        )
        for bad_ts in (True, -2.0, "NaN"):
            st_bad, _ = self._http_json(
                "POST",
                f"/api/episodes/{ep}/covers/custom",
                {"video_filename": "vertical-v1.mp4", "time_sec": bad_ts},
            )
            self.assertEqual(st_bad, 400)

        st_ok, resp_ok = self._http_json(
            "POST",
            f"/api/episodes/{ep}/covers/custom",
            {
                "video_filename": "vertical-v1.mp4",
                "time_sec": 999.0,
                "title": "超长竖屏骑行主标题测试\n包含换行符与超多文字以验证自适应缩字与截断" * 3,
                "subtitle": "副标题同样测试换行\n以及竖屏窄宽度防越界能力" * 3,
                "show_metrics": True,
            },
        )
        self.assertEqual(st_ok, 201)
        cov = resp_ok["cover"]
        self.assertLessEqual(cov["time_sec"], 2.0)
        self.assertNotIn("\n", cov["title"])
        self.assertNotIn("\n", cov["subtitle"])
        jpg_path = ep_dir / "03_export" / "covers" / cov["filename"]
        with Image.open(jpg_path) as im:
            self.assertEqual(im.size, (360, 640))

    def test_p1_6_multicam_preserves_fft_confidence_and_avoids_self_pair_without_cam_a(self) -> None:
        ep = "ep_mc_non_cama"
        episode_store.create_episode(ep, str(self.raw_dir), video_mode="group_multicam")
        analysis = self.episodes_dir / ep / "01_analysis"
        clips = []
        for idx, fn in enumerate(["A.mp4", "B.mp4", "C.mp4"], start=1):
            p = self.raw_dir / fn
            _make_synthetic_mp4(p, duration_sec=3.0)
            clips.append(
                {
                    "id": f"00{idx}",
                    "filename": fn,
                    "rel_path": fn,
                    "abs_path": str(p),
                    "duration_sec": 3.0,
                    "width": 320,
                    "height": 180,
                    "fps": 24.0,
                }
            )
        config.save_json(
            analysis / "media_inventory.json",
            {"episode_config": {"episode_name": ep, "raw_dir": str(self.raw_dir)}, "clips": clips},
        )
        # 预置 FFT 同步结果：B.mp4 具备 FFT 置信度 0.87
        config.save_json(
            analysis / "multicam_sync.json",
            {
                "episode_name": ep,
                "clip_angle_map": {"A.mp4": "cam_a", "B.mp4": "rear", "C.mp4": "drone"},
                "sync_pairs": [
                    {
                        "main_filename": "A.mp4",
                        "secondary_filename": "B.mp4",
                        "secondary_angle": "rear",
                        "offset_sec": 0.42,
                        "confidence": 0.87,
                        "method": "fft_xcorr",
                    }
                ],
            },
        )
        # 仅微调 C.mp4：B.mp4 的 FFT 置信度与方法必须原样保留
        mc1 = multicam.update_multicam_overrides(ep, [{"filename": "C.mp4", "offset_sec": -1.25}])
        pair_b = next(p for p in mc1["sync_pairs"] if p["secondary_filename"] == "B.mp4")
        self.assertAlmostEqual(pair_b["confidence"], 0.87, places=3)
        self.assertEqual(pair_b["method"], "fft_xcorr")

        # 全部片段均为非 cam_a（cam_b + rear）：不得自配对，且记录 main_angle
        mc2 = multicam.update_multicam_overrides(
            ep,
            [
                {"filename": "A.mp4", "angle": "cam_b"},
                {"filename": "B.mp4", "angle": "rear", "offset_sec": 0.5},
                {"filename": "C.mp4", "angle": "rear", "offset_sec": 1.0},
            ],
        )
        self.assertEqual(mc2["main_angle"], "cam_b")
        for pair in mc2["sync_pairs"]:
            self.assertNotEqual(pair["main_filename"], pair["secondary_filename"])
            self.assertNotEqual(pair["secondary_angle"], mc2["main_angle"])

    def test_p1_7_loudnorm_dynamic_fallback_for_clipping_and_bypass_for_silence(self) -> None:
        wav_in = self.root / "dummy.wav"
        wav_in.write_bytes(b"RIFF0000WAVE")
        out_m4a = self.root / "out.m4a"

        # 1. 过载削波（input_i > 0, input_tp > 0）：绝不旁路，必须走单遍动态 loudnorm
        seen_cmds: list[list[str]] = []

        def _fake_clipping_ffmpeg(cmd: list[str], err_prefix: str, episode_name: str | None = None) -> str:
            seen_cmds.append(cmd)
            if len(seen_cmds) == 1:
                return json.dumps(
                    {
                        "input_i": "1.50",
                        "input_tp": "3.20",
                        "input_lra": "4.00",
                        "input_thresh": "-8.50",
                        "target_offset": "0.10",
                    }
                )
            return ""

        with mock.patch.object(renderer, "_run_ffmpeg", side_effect=_fake_clipping_ffmpeg):
            m_clip = renderer._two_pass_loudnorm(wav_in, out_m4a, -14.0, -1.0, 9.0)
        self.assertNotIn("loudnorm_bypassed", m_clip)
        self.assertEqual(m_clip.get("loudnorm_mode"), "dynamic_fallback")
        self.assertIn("loudnorm=I=-14.0:TP=-1.0:LRA=9.0", " ".join(seen_cmds[1]))

        # 2. 真正静音（input_i = -inf）：走静音直通旁路
        seen_cmds.clear()

        def _fake_silent_ffmpeg(cmd: list[str], err_prefix: str, episode_name: str | None = None) -> str:
            seen_cmds.append(cmd)
            if len(seen_cmds) == 1:
                return json.dumps(
                    {
                        "input_i": "-inf",
                        "input_tp": "-inf",
                        "input_lra": "0.00",
                        "input_thresh": "-inf",
                        "target_offset": "inf",
                    }
                )
            return ""

        with mock.patch.object(renderer, "_run_ffmpeg", side_effect=_fake_silent_ffmpeg):
            m_sil = renderer._two_pass_loudnorm(wav_in, out_m4a, -14.0, -1.0, 9.0)
        self.assertEqual(m_sil.get("loudnorm_bypassed"), "silent_or_below_gate")
        self.assertNotIn("loudnorm=", " ".join(seen_cmds[1]))

    def test_p2_1_velotrace_blocks_302_redirect_and_protects_api_key(self) -> None:
        leaked: list[str] = []

        class _RedirectVT(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.path.startswith("/leak"):
                    leaked.append(self.headers.get("X-API-Key") or "")
                    self.send_response(200)
                    self.end_headers()
                    return
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/leak")
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectVT)
        port = int(srv.server_address[1])
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with mock.patch.dict(
                "os.environ",
                {"VELOTRACE_URL": f"http://127.0.0.1:{port}", "VELOTRACE_API_KEY": "secret_key_123"},
                clear=False,
            ):
                with self.assertRaises(velotrace_link.VeloTraceError):
                    velotrace_link.list_recent_activities(limit=5)
            self.assertEqual(leaked, [])
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
