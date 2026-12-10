"""VeloCut 6 大模式、5 套 HUD、多机位同步、口播字幕映射、QA 阈值与编排器闸门/取消回归测试。"""

from __future__ import annotations

import inspect
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from PIL import Image

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import (
    config,
    episode_store,
    hud_renderer,
    inspector,
    orchestrator,
    qa_publish,
    vertical_export,
    voiceover,
)


def _make_synthetic_beats(strong_grid: float = 0.8) -> dict[str, Any]:
    return {
        "track": "Test Synthwave Ride",
        "artist": "Test Artist",
        "license": "CC0",
        "file": "test_bgm.mp3",
        "filename": "test_bgm.mp3",
        "duration_sec": 120.0,
        "bpm": 150.0,
        "half_time_strong_bpm": 75.0,
        "beat_interval_sec": 0.4,
        "strong_beat_interval_sec": strong_grid,
        "phase_sec": 0.0,
        "selected_bgm_start_sec": 0.0,
        "selected_bgm_duration_sec": 90.0,
        "drop_points": [{"time_sec": 12.0, "quantized_sec": 12.0, "delta_db": 5.2}],
        "rms_1s_db": [-18.0] * 12 + [-12.0] * 48,
        "beats": [],
    }


def _make_motion_intervals(duration_sec: int, score: float = 28.0) -> list[dict[str, Any]]:
    return [
        {"t_prev": float(t), "t_curr": float(t + 1), "visual_diff": score, "motion_score": score}
        for t in range(max(1, duration_sec - 1))
    ]


class ModesAndPipelinesTests(unittest.TestCase):
    """覆盖模式/皮肤注册、自动分镜覆盖备份、多机位偏移对齐、口播 SRT 映射、HUD 平滑、QA 真峰值与编排器闸门/取消。"""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="velocut_test_modes_")
        self.sandbox = Path(self._tmpdir.name)
        self.episodes_dir = self.sandbox / "episodes"
        self.episodes_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir = self.sandbox / "raw_video"
        self.raw_dir.mkdir(parents=True, exist_ok=True)

        self._patch_cfg_ep = mock.patch.object(config, "EPISODES_DIR", self.episodes_dir)
        self._patch_store_ep = mock.patch.object(episode_store, "EPISODES_DIR", self.episodes_dir)
        self._patch_cfg_ep.start()
        self._patch_store_ep.start()

    def tearDown(self) -> None:
        self._patch_store_ep.stop()
        self._patch_cfg_ep.stop()
        self._tmpdir.cleanup()

    def test_all_6_modes_and_5_hud_themes_registered(self) -> None:
        modes_bundle = config.load_video_modes()
        mode_ids = [m["id"] for m in modes_bundle.get("modes", [])]
        expected_modes = {
            "safa_cinema",
            "kom_descent",
            "voiceover_guide",
            "vertical_sprint",
            "group_multicam",
            "touring_story",
        }
        self.assertEqual(set(mode_ids), expected_modes)
        self.assertEqual(len(mode_ids), 6)
        for mid in expected_modes:
            self.assertEqual(config.get_video_mode(mid)["id"], mid)
        self.assertEqual(config.get_video_mode("nonexistent_mode")["id"], "safa_cinema")

        themes = hud_renderer.list_hud_themes()
        theme_ids = [t["id"] for t in themes]
        expected_themes = {
            "safa_minimal",
            "velon_peloton",
            "norcal_crit",
            "alpine_arc",
            "vertical_pill",
        }
        self.assertEqual(set(theme_ids), expected_themes)
        self.assertEqual(len(theme_ids), 5)
        self.assertEqual(hud_renderer.normalize_hud_theme("kom_race"), "velon_peloton")
        self.assertEqual(hud_renderer.normalize_hud_theme("unknown_skin"), "safa_minimal")

    def test_auto_draft_shotlist_overwrites_active_and_creates_backup(self) -> None:
        ep_name = "2026-11-26_autodraft_overwrite"
        episode_store.create_episode(ep_name, str(self.raw_dir), video_mode="safa_cinema")
        analysis_dir = self.episodes_dir / ep_name / "01_analysis"

        config.save_json(
            analysis_dir / "media_inventory.json",
            {
                "episode_config": {"episode_name": ep_name, "raw_dir": str(self.raw_dir)},
                "clips": [
                    {
                        "id": "001",
                        "filename": "VID_001.mp4",
                        "abs_path": str(self.raw_dir / "VID_001.mp4"),
                        "duration_sec": 24.0,
                        "width": 2688,
                        "height": 1520,
                        "fps": 24.0,
                        "is_360_insv": False,
                    },
                    {
                        "id": "002",
                        "filename": "VID_002.mp4",
                        "abs_path": str(self.raw_dir / "VID_002.mp4"),
                        "duration_sec": 24.0,
                        "width": 2688,
                        "height": 1520,
                        "fps": 24.0,
                        "is_360_insv": False,
                    },
                ],
            },
        )
        config.save_json(
            analysis_dir / "activity_metrics.json",
            {
                "episode_name": ep_name,
                "clips": {
                    "001": {
                        "filename": "VID_001.mp4",
                        "duration_sec": 24.0,
                        "audio": {"windows": []},
                        "visual_motion": {"intervals": _make_motion_intervals(24, 26.0)},
                    },
                    "002": {
                        "filename": "VID_002.mp4",
                        "duration_sec": 24.0,
                        "audio": {"windows": []},
                        "visual_motion": {"intervals": _make_motion_intervals(24, 30.0)},
                    },
                },
            },
        )
        config.save_json(analysis_dir / "beats.json", _make_synthetic_beats())

        # 先写入一份旧版 shotlist_active.json
        old_active = {
            "episode_name": ep_name,
            "variant": "manual_legacy_v0",
            "target_fps": 24,
            "shots": [
                {
                    "shot_id": "OLD01",
                    "act": "OldAct",
                    "clip_id": "001",
                    "filename": "VID_001.mp4",
                    "start_sec": 0.0,
                    "end_sec": 5.0,
                }
            ],
        }
        episode_store.save_shotlist(ep_name, old_active)

        res = inspector.auto_draft_shotlist(ep_name, target_duration_sec=20.0, video_mode="safa_cinema")
        self.assertTrue(res.get("active_initialized"))
        self.assertTrue(res.get("active_overwritten"))

        backups = sorted(analysis_dir.glob("shotlist_backup_*.json"))
        self.assertGreaterEqual(len(backups), 1, "覆盖 shotlist_active.json 前应生成备份 shotlist_backup_*.json")
        backup_data = config.load_json(backups[-1])
        self.assertEqual(backup_data.get("variant"), "manual_legacy_v0")
        self.assertEqual(backup_data["shots"][0]["shot_id"], "OLD01")

        active_now, active_fn = episode_store.load_shotlist(ep_name)
        self.assertEqual(active_fn, "shotlist_active.json")
        self.assertEqual(active_now.get("variant"), "auto_draft_safa_cinema")
        self.assertNotIn("OLD01", [s["shot_id"] for s in active_now.get("shots", [])])

    def test_multicam_shotlist_uses_sync_offset_sec(self) -> None:
        ep_name = "2026-11-26_multicam_offset"
        episode_store.create_episode(ep_name, str(self.raw_dir), video_mode="group_multicam")
        analysis_dir = self.episodes_dir / ep_name / "01_analysis"

        config.save_json(
            analysis_dir / "media_inventory.json",
            {
                "episode_config": {"episode_name": ep_name, "raw_dir": str(self.raw_dir)},
                "clips": [
                    {
                        "id": "001",
                        "filename": "VID_main_001.mp4",
                        "abs_path": str(self.raw_dir / "VID_main_001.mp4"),
                        "duration_sec": 30.0,
                        "width": 1920,
                        "height": 1080,
                        "fps": 24.0,
                        "is_360_insv": False,
                    },
                    {
                        "id": "002",
                        "filename": "rear_cam_002.mp4",
                        "abs_path": str(self.raw_dir / "rear_cam_002.mp4"),
                        "duration_sec": 30.0,
                        "width": 1920,
                        "height": 1080,
                        "fps": 24.0,
                        "is_360_insv": False,
                    },
                ],
            },
        )
        config.save_json(
            analysis_dir / "activity_metrics.json",
            {
                "episode_name": ep_name,
                "clips": {
                    "001": {
                        "filename": "VID_main_001.mp4",
                        "duration_sec": 30.0,
                        "audio": {"windows": []},
                        "visual_motion": {"intervals": _make_motion_intervals(30, 29.0)},
                    },
                    "002": {
                        "filename": "rear_cam_002.mp4",
                        "duration_sec": 30.0,
                        "audio": {"windows": []},
                        "visual_motion": {"intervals": _make_motion_intervals(30, 27.0)},
                    },
                },
            },
        )
        config.save_json(analysis_dir / "beats.json", _make_synthetic_beats())
        config.save_json(
            analysis_dir / "multicam_sync.json",
            {
                "episode_name": ep_name,
                "angle_count": 2,
                "is_true_multicam": True,
                "clip_angle_map": {
                    "VID_main_001.mp4": "cam_a",
                    "rear_cam_002.mp4": "cam_b",
                },
                "sync_pairs": [
                    {
                        "main_filename": "VID_main_001.mp4",
                        "secondary_filename": "rear_cam_002.mp4",
                        "secondary_angle": "cam_b",
                        "offset_sec": 1.5,
                        "confidence": 0.91,
                        "method": "fft_audio_xcorr_100hz",
                    }
                ],
            },
        )

        res = inspector.auto_draft_shotlist(
            ep_name,
            target_duration_sec=24.0,
            video_mode="group_multicam",
        )
        shots = res.get("shots", [])
        self.assertGreaterEqual(len(shots), 2)

        sec_indices = [i for i, s in enumerate(shots) if s.get("filename") == "rear_cam_002.mp4"]
        self.assertTrue(sec_indices, "多机位分镜中应包含副机位 rear_cam_002.mp4")

        first_sec_idx = sec_indices[0]
        sec_shot = shots[first_sec_idx]
        self.assertTrue(sec_shot.get("multicam_synced"), "副机位镜头应标记 multicam_synced=True")
        self.assertAlmostEqual(float(sec_shot.get("sync_offset_sec", 0.0)), 1.5, places=3)

        # 验证时间对齐：紧邻主机位 C01 起自 1.0s、窗口 6.4s -> 约 7.4s 结束，减去 offset_sec=1.5 应落在 ~5.9s
        self.assertGreater(first_sec_idx, 0)
        prev_main = shots[first_sec_idx - 1]
        self.assertEqual(prev_main["filename"], "VID_main_001.mp4")
        expected_aligned = max(0.0, float(prev_main["end_sec"]) - 1.5)
        self.assertLessEqual(
            abs(float(sec_shot["start_sec"]) - expected_aligned),
            1.0,
            f"副机位 start_sec={sec_shot['start_sec']} 应贴合主机位出点-offset ({expected_aligned:.2f}s)",
        )
        self.assertGreater(float(sec_shot["start_sec"]), 3.5)

    def test_voiceover_build_timeline_srt_remaps_clip_cues(self) -> None:
        self.assertTrue(
            hasattr(voiceover, "build_timeline_srt"),
            "pipeline.voiceover 缺少 build_timeline_srt 函数（P1 #5c）",
        )

        ep_name = "2026-11-26_vo_timeline_srt"
        episode_store.create_episode(ep_name, str(self.raw_dir), video_mode="voiceover_guide")
        ep_dir = self.episodes_dir / ep_name
        analysis_dir = ep_dir / "01_analysis"

        vo_report = {
            "episode_name": ep_name,
            "clip_count": 2,
            "speech_clip_count": 2,
            "per_clip": {
                "001": {
                    "clip_id": "001",
                    "filename": "clip_a.mp4",
                    "has_speech": True,
                    "segments": [{"start_sec": 1.0, "end_sec": 3.5, "duration_sec": 2.5}],
                    "whisper_cues": [
                        {"start_sec": 1.0, "end_sec": 3.5, "text": "第一段路口出发讲解"},
                        {"start_sec": 8.0, "end_sec": 9.5, "text": "镜头外应被裁剪掉的旁白"},
                    ],
                },
                "002": {
                    "clip_id": "002",
                    "filename": "clip_b.mp4",
                    "has_speech": True,
                    "segments": [{"start_sec": 2.0, "end_sec": 4.5, "duration_sec": 2.5}],
                    "whisper_cues": [
                        {"start_sec": 2.0, "end_sec": 4.5, "text": "第二段坡顶冲刺总结"},
                    ],
                },
            },
        }
        shotlist = {
            "episode_name": ep_name,
            "target_fps": 24,
            "shots": [
                {
                    "shot_id": "C01",
                    "act": "章节1",
                    "clip_id": "001",
                    "filename": "clip_a.mp4",
                    "start_sec": 0.0,
                    "end_sec": 5.0,
                    "n_frames": 120,
                    "out_dur_sec": 5.0,
                    "timeline_in_sec": 0.0,
                    "timeline_out_sec": 5.0,
                },
                {
                    "shot_id": "C02",
                    "act": "章节2",
                    "clip_id": "002",
                    "filename": "clip_b.mp4",
                    "start_sec": 1.0,
                    "end_sec": 6.0,
                    "n_frames": 120,
                    "out_dur_sec": 5.0,
                    "timeline_in_sec": 5.0,
                    "timeline_out_sec": 10.0,
                },
            ],
        }
        config.save_json(analysis_dir / "voiceover_analysis.json", vo_report)
        episode_store.save_shotlist(ep_name, shotlist)

        out_srt = analysis_dir / "subtitles_timeline.srt"
        fn = voiceover.build_timeline_srt
        sig = inspect.signature(fn)
        params = list(sig.parameters.keys())

        kwargs: dict[str, Any] = {}
        for pname in params:
            if pname in ("episode_name", "ep_name"):
                kwargs[pname] = ep_name
            elif pname in ("shotlist", "shotlist_data"):
                kwargs[pname] = shotlist
            elif pname == "shots":
                kwargs[pname] = shotlist["shots"]
            elif pname in ("voiceover_analysis", "vo_analysis", "voiceover_report", "vo_report"):
                kwargs[pname] = vo_report
            elif pname in ("out_srt", "out_path", "output_srt", "srt_path"):
                kwargs[pname] = out_srt
            elif pname == "raw_dirs":
                kwargs[pname] = [self.raw_dir]

        result = fn(**kwargs)

        cues: list[dict[str, Any]] = []
        srt_candidate: Path | None = None
        if isinstance(result, Path):
            srt_candidate = result
        elif isinstance(result, str) and Path(result).is_file():
            srt_candidate = Path(result)
        elif isinstance(result, dict):
            if isinstance(result.get("cues"), list):
                cues = result["cues"]
            for key in ("srt_path", "path", "abs_path", "out_srt"):
                val = result.get(key)
                if val and Path(str(val)).is_file():
                    srt_candidate = Path(str(val))
                    break
        elif isinstance(result, list):
            cues = result

        if srt_candidate is None and out_srt.is_file():
            srt_candidate = out_srt

        if srt_candidate is not None and srt_candidate.is_file():
            parsed_cues = voiceover.parse_srt_file(srt_candidate)
            self.assertGreaterEqual(len(parsed_cues), 2)
            cues = parsed_cues

        self.assertEqual(len(cues), 2, f"应精确映射 2 条镜头内口播字幕并剔除窗口外字幕，实际: {cues}")
        self.assertIn("第一段", cues[0]["text"])
        self.assertAlmostEqual(float(cues[0]["start_sec"]), 1.0, places=2)
        self.assertAlmostEqual(float(cues[0]["end_sec"]), 3.5, places=2)

        self.assertIn("第二段", cues[1]["text"])
        self.assertAlmostEqual(float(cues[1]["start_sec"]), 6.0, places=2)
        self.assertAlmostEqual(float(cues[1]["end_sec"]), 8.5, places=2)
        self.assertLessEqual(float(cues[0]["end_sec"]), float(cues[1]["start_sec"]), "时间线字幕不得重叠")

    def test_hud_3s_smoothing_reduces_jitter(self) -> None:
        hud_fps = 4
        raw_samples: list[dict[str, Any]] = []
        for idx in range(32):
            hi = idx % 2 == 0
            raw_samples.append(
                {
                    "hud_enabled": True,
                    "sample": {
                        "speed_kmh": 45.0 if hi else 25.0,
                        "grade_pct": 8.0 if hi else 2.0,
                        "power": 320 if hi else 180,
                        "hr": 168 if hi else 152,
                        "cadence": 96 if hi else 84,
                        "elevation_m": 120.0 + idx * 0.2,
                    },
                }
            )

        smoothed = hud_renderer.smooth_timeline_samples(raw_samples, hud_fps=hud_fps, window_sec=3.0)
        self.assertEqual(len(smoothed), len(raw_samples))

        raw_speeds = [s["sample"]["speed_kmh"] for s in raw_samples[12:]]
        smooth_speeds = [s["sample"]["speed_kmh"] for s in smoothed[12:]]
        raw_jitter = sum(abs(raw_speeds[i] - raw_speeds[i - 1]) for i in range(1, len(raw_speeds))) / (len(raw_speeds) - 1)
        smooth_jitter = sum(abs(smooth_speeds[i] - smooth_speeds[i - 1]) for i in range(1, len(smooth_speeds))) / (len(smooth_speeds) - 1)

        self.assertGreater(raw_jitter, 15.0)
        self.assertLess(smooth_jitter, raw_jitter * 0.25, f"3s 平滑后速度抖动应显著降低: raw={raw_jitter}, smooth={smooth_jitter}")
        for spd in smooth_speeds:
            self.assertGreaterEqual(spd, 32.0)
            self.assertLessEqual(spd, 38.0)

        raw_grades = [s["sample"]["grade_pct"] for s in raw_samples[12:]]
        smooth_grades = [s["sample"]["grade_pct"] for s in smoothed[12:]]
        raw_g_jit = sum(abs(raw_grades[i] - raw_grades[i - 1]) for i in range(1, len(raw_grades))) / (len(raw_grades) - 1)
        smooth_g_jit = sum(abs(smooth_grades[i] - smooth_grades[i - 1]) for i in range(1, len(smooth_grades))) / (len(smooth_grades) - 1)
        self.assertLess(smooth_g_jit, raw_g_jit * 0.25)
        self.assertIn("peak_speed_kmh", smoothed[-1]["sample"])

    def test_qa_true_peak_threshold_strict_minus_1_0(self) -> None:
        ep_name = "2026-11-26_qa_tp_strict"
        episode_store.create_episode(ep_name, str(self.raw_dir))
        export_dir = self.episodes_dir / ep_name / "03_export"
        dummy_video = export_dir / "preview-v1.mp4"
        dummy_video.write_bytes(b"synthetic-mp4-placeholder")

        probe_json = json.dumps(
            {
                "format": {"duration": "10.0", "bit_rate": "8000000"},
                "streams": [
                    {
                        "codec_type": "video",
                        "codec_name": "h264",
                        "profile": "High",
                        "width": 1280,
                        "height": 720,
                        "avg_frame_rate": "24/1",
                        "r_frame_rate": "24/1",
                        "pix_fmt": "yuv420p",
                        "color_space": "bt709",
                        "color_transfer": "bt709",
                        "color_primaries": "bt709",
                        "duration": "10.0",
                        "nb_frames": "240",
                        "bit_rate": "7800000",
                    },
                    {
                        "codec_type": "audio",
                        "codec_name": "aac",
                        "sample_rate": "48000",
                        "channels": 2,
                        "duration": "10.0",
                    },
                ],
            }
        )

        def _run_case(tp_dbfs: float) -> dict[str, Any]:
            ebur_stderr = (
                "Summary:\n"
                "  Integrated loudness:\n"
                "    I:         -14.0 LUFS\n"
                "  Loudness range:\n"
                "    LRA:         6.5 LU\n"
                "  True peak:\n"
                f"    Peak:       {tp_dbfs:.2f} dBFS\n"
            )

            def _fake_run(cmd: list[str], **kwargs: Any) -> mock.MagicMock:
                proc = mock.MagicMock()
                proc.returncode = 0
                if str(cmd[0]).endswith("ffprobe"):
                    proc.stdout = probe_json
                    proc.stderr = ""
                elif "ebur128=peak=true" in cmd:
                    proc.stdout = ""
                    proc.stderr = ebur_stderr
                else:
                    out_jpg = Path(cmd[-1])
                    out_jpg.parent.mkdir(parents=True, exist_ok=True)
                    Image.new("RGB", (64, 36), (120, 128, 136)).save(out_jpg, format="JPEG")
                    proc.stdout = ""
                    proc.stderr = ""
                return proc

            with mock.patch.object(qa_publish.subprocess, "run", side_effect=_fake_run):
                return qa_publish.run_video_qa(ep_name, "preview-v1.mp4")

        # -0.95 dBFS 超过严格阈值 -1.0 dBTP，必须不通过 QA
        rep_fail = _run_case(-0.95)
        self.assertFalse(rep_fail["passed"], "True Peak -0.95 dBFS 必须触发 QA 不通过（阈值 <= -1.0）")
        self.assertTrue(
            any("真峰值" in w or "-1.0" in w for w in rep_fail.get("warnings", [])),
            f"应输出真峰值超标告警，实际 warnings: {rep_fail.get('warnings')}",
        )

        # -1.00 dBFS 满足 <= -1.0 dBTP 边界，应通过
        rep_boundary = _run_case(-1.00)
        self.assertTrue(rep_boundary["passed"], f"True Peak -1.00 dBFS 应通过 QA，warnings: {rep_boundary.get('warnings')}")

        # -1.25 dBFS 安全余量，应通过
        rep_ok = _run_case(-1.25)
        self.assertTrue(rep_ok["passed"])

    def test_vertical_qa_failure_is_the_workflow_result(self) -> None:
        name = "vertical_qa"
        episode_store.create_episode(name, str(self.raw_dir))
        orch = orchestrator.MultiAgentOrchestrator()
        export = {"filename": "vertical-v1.mp4", "layout": "cinema_blur", "size_mb": 2, "elapsed_sec": 1}
        for passed in (False, True):
            report = {"passed": passed, "warnings": [] if passed else ["黑帧"]}
            with mock.patch.object(vertical_export, "render_vertical_highlight", return_value=export), mock.patch.object(
                qa_publish, "run_video_qa", return_value=report
            ):
                orch._run_worker(name, "run-qa", "vertical", None, {})
            result = config.load_json(self.episodes_dir / name / "01_analysis" / "workflow_runs.json")[-1]
            self.assertEqual(result["status"], "completed" if passed else "failed")
            self.assertEqual("已通过自动 QA" in result["summary"], passed)
            if not passed:
                self.assertIn("黑帧", result["summary"])

    def test_single_vertical_render_passes_the_effective_preview_mode(self) -> None:
        ep = "single_vertical"
        episode_store.create_episode(ep, str(self.raw_dir), video_mode="vertical_sprint")
        episode_store.update_gate_status(ep, "shotlist", "approved")
        with mock.patch.object(vertical_export, "render_vertical_highlight", return_value={}) as render:
            orchestrator.MultiAgentOrchestrator()._execute_single_agent(ep, "single", "render_engineer", {})
        self.assertEqual(render.call_args.kwargs["options"]["render_mode"], "preview")

    def test_orchestrator_blocks_vertical_final_without_gate2_and_supports_cancel(self) -> None:
        ep_name = "2026-11-26_orch_gate_cancel"
        episode_store.create_episode(ep_name, str(self.raw_dir), video_mode="vertical_sprint")
        # 仅批准闸门 1，闸门 2 保持未审批
        episode_store.update_gate_status(ep_name, "gate_1_shotlist", "approved", comment="闸门 1 通过")

        orch = orchestrator.MultiAgentOrchestrator()

        # 1. 验证 vertical_sprint 模式下 render_mode='final' 未过闸门 2 必须被阻断（P1 #5a）
        with mock.patch.object(
            vertical_export,
            "render_vertical_highlight",
            side_effect=AssertionError("未过闸门 2 不得调用 render_vertical_highlight"),
        ):
            block_res = orch._execute_single_agent(
                ep_name,
                "run-test-gate2",
                "render_engineer",
                {"render_mode": "final", "video_mode": "vertical_sprint"},
            )
        self.assertTrue(block_res.get("blocked"), "未过闸门 2 时竖屏终版渲染必须返回 blocked=True")
        self.assertEqual(block_res.get("gate"), "gate_2_preview")

        # 2. 验证编排器支持取消在途任务（P1 #6）
        cancel_fn = (
            getattr(orch, "cancel_run", None)
            or getattr(orch, "cancel_episode", None)
            or getattr(orch, "cancel", None)
        )
        self.assertIsNotNone(cancel_fn, "MultiAgentOrchestrator 必须提供取消方法（cancel_run）")

        started = threading.Event()
        cancel_sent = threading.Event()

        def _slow_inspect(
            episode_name: str,
            raw_dir: str | None = None,
            generate_sheets: bool = True,
            progress_cb: Any = None,
        ) -> dict[str, Any]:
            started.set()
            cancel_sent.wait(timeout=3.0)
            if progress_cb is not None:
                progress_cb(50, "检查取消信号")
            return {"clips": [], "episode_config": {}}

        with mock.patch.object(inspector, "inspect_episode_media", side_effect=_slow_inspect):
            start_info = orch.start_run(ep_name, mode="single", agent_id="media_inspector")
            self.assertTrue(start_info.get("ok"))
            self.assertTrue(started.wait(timeout=3.0), "后台工作流线程未能及时启动")

            cancel_res = cancel_fn(ep_name)
            cancel_sent.set()
            self.assertIsInstance(cancel_res, dict)
            self.assertTrue(
                cancel_res.get("ok") or cancel_res.get("cancelled"),
                f"取消在途任务应返回成功标记，实际: {cancel_res}",
            )

            deadline = time.time() + 3.0
            while time.time() < deadline:
                snap = orch.get_agents_snapshot(ep_name)
                if snap.get("active_run_id") is None:
                    break
                time.sleep(0.05)

            final_snap = orch.get_agents_snapshot(ep_name)
            self.assertIsNone(final_snap.get("active_run_id"), "取消后 active_run_id 应及时清空")


if __name__ == "__main__":
    unittest.main()
