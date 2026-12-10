"""功能完善度改造（P0 断线闭环 + P1 日常能力补齐）全量回归测试（仅依赖标准库 unittest）。"""

from __future__ import annotations

import http.client
import json
import math
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
import xml.etree.ElementTree as ET
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

import studio_server
from pipeline import (
    beat_sync,
    config,
    episode_store,
    inspector,
    orchestrator,
    qa_publish,
    renderer,
    telemetry,
    vertical_export,
    voiceover,
)


class _TestServer:
    def __init__(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), studio_server.StudioRequestHandler)
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "_TestServer":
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
        raw: bytes | None = None
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers["Content-Type"] = "application/json; charset=utf-8"
            req_headers["Content-Length"] = str(len(raw))
        if headers:
            req_headers.update(headers)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10.0)
        try:
            conn.request(method, path, body=raw, headers=req_headers)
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


def _write_wav(path: Path, duration_sec: float = 5.0, sr: int = 22050) -> None:
    n = int(round(duration_sec * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = 0.4 * np.sin(2.0 * math.pi * 440.0 * t)
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _make_clip(path: Path, duration_sec: float = 4.0, width: int = 320, height: int = 180, fps: int = 24) -> None:
    cmd = [
        config.FFMPEG_BIN,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_sec:.3f}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=48000:duration={duration_sec:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-shortest",
        str(path),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0 or not path.is_file():
        raise RuntimeError(f"ffmpeg synthetic clip failed: {proc.stderr}")


def _synth_beats(file_path: str = "test.wav") -> dict[str, Any]:
    return {
        "track": "Test Track",
        "artist": "Test Artist",
        "license": "CC0",
        "file": file_path,
        "duration_sec": 60.0,
        "bpm": 150.0,
        "beat_interval_sec": 0.4,
        "strong_beat_interval_sec": 0.8,
        "phase_sec": 0.0,
        "selected_bgm_start_sec": 0.0,
        "drop_points": [{"time_sec": 12.0, "quantized_sec": 12.0, "delta_db": 5.0}],
        "rms_1s_db": [-14.0] * 60,
        "beats": [],
        "breakdowns": [],
        "silent_pauses": [],
        "natural_outro_sec": None,
    }


def _motion(duration: int, score: float = 30.0) -> list[dict[str, Any]]:
    return [{"t_prev": float(t), "t_curr": float(t + 1), "motion_score": score} for t in range(max(1, duration - 1))]


class CompletenessSandboxTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="velocut_completeness_")
        self.root = Path(self._tmp.name)
        self.episodes_dir = self.root / "episodes"
        self.episodes_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir = self.root / "external_raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir_alt = self.root / "external_raw_alt"
        self.raw_dir_alt.mkdir(parents=True, exist_ok=True)
        self.bgm_dir = self.root / "bgm"
        self.bgm_dir.mkdir(parents=True, exist_ok=True)
        self.catalog_path = self.bgm_dir / "catalog.json"
        self.trash_dir = self.root / "Trash"
        self.trash_dir.mkdir(parents=True, exist_ok=True)

        self._patches = [
            mock.patch.object(config, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(episode_store, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(config, "BGM_DIR", self.bgm_dir),
            mock.patch.object(beat_sync, "BGM_DIR", self.bgm_dir),
            mock.patch.object(beat_sync, "CATALOG_PATH", self.catalog_path),
            mock.patch.object(renderer, "BGM_DIR", self.bgm_dir),
            mock.patch.object(vertical_export, "BGM_DIR", self.bgm_dir),
            mock.patch.object(qa_publish, "BGM_DIR", self.bgm_dir),
            mock.patch.object(qa_publish, "TRASH_DIR", self.trash_dir),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    # ------------------------------------------------------------------
    # 1. FreeFrame 策略与 Stage 1 解锁
    # ------------------------------------------------------------------
    def test_freeframe_policy_unblocks_stage1_and_filters_clips(self) -> None:
        ep_name = "2026-12-10_gopro_8x7"
        episode_store.create_episode(ep_name, str(self.raw_dir))
        analysis = self.episodes_dir / ep_name / "01_analysis"

        inv = {
            "episode_config": {
                "episode_name": ep_name,
                "raw_dir": str(self.raw_dir),
                "freeframe_detected": True,
                "freeframe_clips": ["GX010001_8x7.mp4"],
            },
            "clips": [
                {
                    "id": "001",
                    "filename": "GX010001_8x7.mp4",
                    "abs_path": str(self.raw_dir / "GX010001_8x7.mp4"),
                    "duration_sec": 24.0,
                    "width": 3840,
                    "height": 3360,
                    "fps": 24.0,
                    "is_360_insv": False,
                    "freeframe_suspected": True,
                },
                {
                    "id": "002",
                    "filename": "GX010002_16x9.mp4",
                    "abs_path": str(self.raw_dir / "GX010002_16x9.mp4"),
                    "duration_sec": 24.0,
                    "width": 2560,
                    "height": 1440,
                    "fps": 24.0,
                    "is_360_insv": False,
                    "freeframe_suspected": False,
                },
            ],
        }
        act = {
            "episode_name": ep_name,
            "clips": {
                "001": {"filename": "GX010001_8x7.mp4", "duration_sec": 24.0, "audio": {"windows": []}, "visual_motion": {"intervals": _motion(24, 34.0)}},
                "002": {"filename": "GX010002_16x9.mp4", "duration_sec": 24.0, "audio": {"windows": []}, "visual_motion": {"intervals": _motion(24, 28.0)}},
            },
        }
        config.save_json(analysis / "media_inventory.json", inv)
        config.save_json(analysis / "activity_metrics.json", act)
        config.save_json(analysis / "beats.json", _synth_beats())

        # (a) 默认 freeframe_policy=None 时 stage1 必须暂停且不调用 visual_director
        orch = orchestrator.MultiAgentOrchestrator()
        called_agents: list[str] = []

        def fake_exec(ep: str, run_id: str, aid: str, opts: dict[str, Any]) -> dict[str, Any]:
            called_agents.append(aid)
            if aid == "media_inspector":
                return {"inventory": inv}
            if aid == "music_architect":
                return {"beats": _synth_beats()}
            return {}

        with mock.patch.object(orch, "_execute_single_agent", side_effect=fake_exec):
            orch._run_worker(ep_name, "run-pause", "stage1", None, {})
        self.assertNotIn("visual_director", called_agents)

        # (b) 设置 freeframe_policy="continue_flat" 后 stage1 放行 visual_director + music_architect
        episode_store.update_episode_settings(ep_name, freeframe_policy="continue_flat")
        called_agents.clear()
        with mock.patch.object(orch, "_execute_single_agent", side_effect=fake_exec):
            orch._run_worker(ep_name, "run-flat", "stage1", None, {})
        self.assertIn("visual_director", called_agents)
        self.assertEqual(called_agents.count("music_architect"), 2)

        draft_flat = inspector.auto_draft_shotlist(ep_name, target_duration_sec=20.0)
        self.assertIn("GX010001_8x7.mp4", {s["filename"] for s in draft_flat["shots"]})

        # (c) 设置 freeframe_policy="skip_freeframe" 时过滤掉疑似 FreeFrame 片段
        episode_store.update_episode_settings(ep_name, freeframe_policy="skip_freeframe")
        draft_skip = inspector.auto_draft_shotlist(ep_name, target_duration_sec=20.0)
        used_skip = {s["filename"] for s in draft_skip["shots"]}
        self.assertNotIn("GX010001_8x7.mp4", used_skip)
        self.assertEqual(used_skip, {"GX010002_16x9.mp4"})
        self.assertEqual(draft_skip.get("skipped_freeframe_clips"), ["GX010001_8x7.mp4"])

        # 非法策略值抛 ValueError
        with self.assertRaises(ValueError):
            episode_store.update_episode_settings(ep_name, freeframe_policy="bad_policy")

    # ------------------------------------------------------------------
    # 2. touring_story 按真实 creation_time 排序与时间跨度分幕
    # ------------------------------------------------------------------
    def test_touring_story_sorts_by_creation_time_and_divides_acts_by_timespan(self) -> None:
        ep_name = "2026-12-10_touring_real_time"
        episode_store.create_episode(ep_name, str(self.raw_dir), video_mode="touring_story")
        analysis = self.episodes_dir / ep_name / "01_analysis"

        # 文件名字典序刻意与拍摄时间相反：Z 最早 (07:00)，A 也在早上 (07:15)，M 在中午 (11:30)，B 在落日 (17:00)
        clips_spec = [
            ("001", "A_early2.mp4", "2026-06-01T07:15:00Z"),
            ("002", "B_sunset.mp4", "2026-06-01T17:00:00Z"),
            ("003", "M_midday.mp4", "2026-06-01T11:30:00Z"),
            ("004", "Z_sunrise.mp4", "2026-06-01T07:00:00Z"),
        ]
        inv_clips = []
        act_clips = {}
        for cid, fname, ctime in clips_spec:
            inv_clips.append(
                {
                    "id": cid,
                    "filename": fname,
                    "abs_path": str(self.raw_dir / fname),
                    "duration_sec": 8.0,
                    "width": 1920,
                    "height": 1080,
                    "fps": 24.0,
                    "creation_time": ctime,
                    "is_360_insv": False,
                }
            )
            act_clips[cid] = {
                "filename": fname,
                "duration_sec": 8.0,
                "audio": {"windows": []},
                "visual_motion": {"intervals": _motion(8, 30.0)},
            }

        config.save_json(
            analysis / "media_inventory.json",
            {"episode_config": {"episode_name": ep_name, "raw_dir": str(self.raw_dir)}, "clips": inv_clips},
        )
        config.save_json(analysis / "activity_metrics.json", {"episode_name": ep_name, "clips": act_clips})
        config.save_json(analysis / "beats.json", _synth_beats())

        draft = inspector.auto_draft_shotlist(ep_name, target_duration_sec=28.0, video_mode="touring_story")
        self.assertEqual(draft.get("touring_timeline_ordering"), "creation_time")
        self.assertEqual(draft.get("touring_act_division"), "creation_time_span")

        # 首镜必为 07:00 的 Z_sunrise.mp4，末镜必为 17:00 的 B_sunset.mp4
        shots = draft["shots"]
        self.assertEqual(shots[0]["filename"], "Z_sunrise.mp4")
        self.assertEqual(shots[-1]["filename"], "B_sunset.mp4")

        # 07:00 与 07:15 同属「晨光出发」，17:00 属「落日归途」
        act_by_file = {s["filename"]: s["act"] for s in shots}
        self.assertEqual(act_by_file["Z_sunrise.mp4"], "晨光出发")
        self.assertEqual(act_by_file["A_early2.mp4"], "晨光出发")
        self.assertEqual(act_by_file["M_midday.mp4"], "正午攀爬")
        self.assertEqual(act_by_file["B_sunset.mp4"], "落日归途")

        # 无 creation_time 时安全回退文件名字典序与四等分
        for c in inv_clips:
            c["creation_time"] = None
        config.save_json(
            analysis / "media_inventory.json",
            {"episode_config": {"episode_name": ep_name, "raw_dir": str(self.raw_dir)}, "clips": inv_clips},
        )
        draft_fb = inspector.auto_draft_shotlist(ep_name, target_duration_sec=28.0, video_mode="touring_story")
        self.assertEqual(draft_fb.get("touring_timeline_ordering"), "filename_fallback")
        self.assertEqual(draft_fb.get("touring_act_division"), "equal_quarters_fallback")
        self.assertEqual(draft_fb["shots"][0]["filename"], "A_early2.mp4")

    # ------------------------------------------------------------------
    # 3. vertical_export: hud_scale/opacity 透传、disable_bgm、无硬编码品牌、闸门 2 闭环
    # ------------------------------------------------------------------
    def test_vertical_export_hud_scale_disable_bgm_generic_subline_and_gate2(self) -> None:
        ep_name = "2026-12-10_vertical_closure"
        episode_store.create_episode(ep_name, str(self.raw_dir), video_mode="vertical_sprint", use_hud=True)
        episode_store.update_episode_settings(ep_name, hud_scale=1.25, hud_opacity=0.8, disable_bgm=True)
        analysis = self.episodes_dir / ep_name / "01_analysis"

        clip_path = self.raw_dir / "clip_v1.mp4"
        _make_clip(clip_path, duration_sec=4.0, width=320, height=180, fps=24)
        bgm_path = self.bgm_dir / "track_v.wav"
        _write_wav(bgm_path, duration_sec=8.0)

        config.save_json(
            analysis / "media_inventory.json",
            {
                "episode_config": {"episode_name": ep_name, "raw_dir": str(self.raw_dir)},
                "clips": [
                    {
                        "id": "001",
                        "filename": "clip_v1.mp4",
                        "abs_path": str(clip_path),
                        "duration_sec": 4.0,
                        "width": 320,
                        "height": 180,
                        "fps": 24.0,
                        "acodec": "aac",
                    }
                ],
            },
        )
        config.save_json(
            analysis / "hud_sync_verified.json",
            {"verified": True, "offset_sec": 0.0, "events": [{"clip_filename": "clip_v1.mp4", "video_t_sec": 0.5}, {"clip_filename": "clip_v1.mp4", "video_t_sec": 2.0}]},
        )
        config.save_json(
            analysis / "telemetry_points.json",
            {"points": [{"t_rel_sec": float(i), "speed_kmh": 30.0, "lat": 30.2, "lon": 120.1} for i in range(10)]},
        )
        episode_store.save_shotlist(
            ep_name,
            {
                "episode_name": ep_name,
                "target_fps": 24,
                "bgm": {"track": "Test BGM", "file": str(bgm_path), "license": "CC0"},
                "shots": [
                    {
                        "shot_id": "C01",
                        "act": "Hook",
                        "clip_id": "001",
                        "filename": "clip_v1.mp4",
                        "start_sec": 0.0,
                        "end_sec": 3.0,
                        "speed": 1.0,
                        "digital_nd": False,
                    }
                ],
            },
        )

        captured_overlay_subline: list[str] = []
        captured_hud_kwargs: dict[str, Any] = {}
        orig_render_png = vertical_export._render_vertical_overlay_png

        def spy_overlay_png(headline: str, subline: str, footer_text: str, *args: Any, **kwargs: Any) -> Path:
            captured_overlay_subline.append(subline)
            return orig_render_png(headline, subline, footer_text, *args, **kwargs)

        def fake_hud_video(*args: Any, **kwargs: Any) -> Path:
            captured_hud_kwargs.update(kwargs)
            # 返回不存在文件以跳过复杂叠加，仅校验透传参数
            return Path(kwargs["out_mov"])

        with (
            mock.patch.object(vertical_export, "_render_vertical_overlay_png", side_effect=spy_overlay_png),
            mock.patch.object(vertical_export, "render_hud_overlay_video", side_effect=fake_hud_video),
        ):
            res = vertical_export.render_vertical_highlight(
                ep_name,
                options={"render_mode": "preview", "layout": "cinema_blur", "target_duration_sec": 12.0, "use_cache": False},
            )

        self.assertTrue(res["disable_bgm"])
        self.assertEqual(captured_hud_kwargs.get("hud_scale"), 1.25)
        self.assertEqual(captured_hud_kwargs.get("hud_opacity"), 0.8)
        self.assertEqual(captured_overlay_subline, ["CYCLING HIGHLIGHT · 24FPS HDR · 1.0x 原速"])
        self.assertNotIn("INSTA360", captured_overlay_subline[0].upper())

        # 验证 gate_2_preview 闭环更新（与 PR #2 record_preview_ready / record_export_music 对齐）
        st_after_preview = episode_store.get_episode_state(ep_name)
        g2 = st_after_preview["gates"]["gate_2_preview"]
        self.assertEqual(g2["status"], "pending_review")
        self.assertEqual(g2["version"], res["filename"])
        self.assertIn(res["filename"], g2.get("vertical_preview_versions", []))
        self.assertEqual(st_after_preview.get("preview_file"), res["filename"])
        self.assertEqual(st_after_preview.get("export_music", {}).get(res["filename"]), {})

        # 批准闸门 2 后，再次渲染新竖屏预览时保留历史已审批版本并将新预览重置为待审
        episode_store.update_gate_status(ep_name, "gate_2_preview", "approved", version=res["filename"])
        with mock.patch.object(vertical_export, "render_hud_overlay_video", side_effect=fake_hud_video):
            res_preview2 = vertical_export.render_vertical_highlight(
                ep_name,
                options={"render_mode": "preview", "layout": "cinema_blur", "target_duration_sec": 12.0, "use_cache": False},
            )
        g2_after_p2 = episode_store.get_episode_state(ep_name)["gates"]["gate_2_preview"]
        self.assertEqual(g2_after_p2["status"], "pending_review")
        self.assertEqual(g2_after_p2["version"], res_preview2["filename"])
        self.assertEqual(g2_after_p2.get("approved_versions"), [res["filename"]])

        # 批准最新竖屏预览后，终版渲染更新 final_status 与 latest_final 且保留配乐记录
        episode_store.update_gate_status(ep_name, "gate_2_preview", "approved", version=res_preview2["filename"])
        with mock.patch.object(vertical_export, "render_hud_overlay_video", side_effect=fake_hud_video):
            res_final = vertical_export.render_vertical_highlight(
                ep_name,
                options={"render_mode": "final", "layout": "crop_fill", "target_duration_sec": 12.0, "use_cache": False},
            )
        st_after_final = episode_store.get_episode_state(ep_name)
        self.assertEqual(st_after_final["final_status"], "pending_user_acceptance")
        self.assertEqual(st_after_final["latest_final"], res_final["filename"])
        self.assertEqual(st_after_final.get("export_music", {}).get(res_final["filename"]), {})

    # ------------------------------------------------------------------
    # 4. 期次 CRUD：修改 raw_dir / style_note、重命名、安全移至废纸篓（原片绝对安全）
    # ------------------------------------------------------------------
    def test_episode_crud_settings_rename_and_safe_trash_delete(self) -> None:
        raw_sentinel = self.raw_dir / "DO_NOT_DELETE_ORIGINAL.mp4"
        raw_sentinel.write_bytes(b"precious-cycling-footage")
        ep_name = "2026-12-10_crud_origin"
        episode_store.create_episode(ep_name, str(self.raw_dir), style_note="初始风格")
        episode_store.create_episode("2026-12-10_existing_target", str(self.raw_dir))

        with _TestServer() as srv:
            # 1) 更新 raw_dir / style_note / bgm_start_sec / freeframe_policy
            st, data = srv.request(
                "PUT",
                f"/api/episodes/{ep_name}/settings",
                {
                    "raw_dir": str(self.raw_dir_alt),
                    "style_note": "更新后风格",
                    "bgm_start_sec": 14.5,
                    "freeframe_policy": "continue_flat",
                },
            )
            self.assertEqual(st, 200)
            self.assertEqual(data["state"]["raw_dir"], str(self.raw_dir_alt.resolve()))
            self.assertEqual(data["state"]["style_note"], "更新后风格")
            self.assertEqual(data["state"]["bgm_start_sec"], 14.5)
            self.assertEqual(data["state"]["freeframe_policy"], "continue_flat")

            # 非法 raw_dir（不存在、指向期次自身、指向父目录）全部 400 拦截
            for bad_raw in (str(self.root / "no_such_dir"), str(self.episodes_dir / ep_name), str(self.episodes_dir)):
                st_bad, _ = srv.request("PUT", f"/api/episodes/{ep_name}/settings", {"raw_dir": bad_raw})
                self.assertEqual(st_bad, 400, f"应拦截非法 raw_dir: {bad_raw}")

            # 改回 self.raw_dir 验证后续删除不碰它
            st_back, _ = srv.request("PUT", f"/api/episodes/{ep_name}/settings", {"raw_dir": str(self.raw_dir)})
            self.assertEqual(st_back, 200)

            # 2) 重命名：重名 409、非法名 400、在途任务 409、正常重命名 200
            st_dup, _ = srv.request("POST", f"/api/episodes/{ep_name}/rename", {"new_name": "2026-12-10_existing_target"})
            self.assertEqual(st_dup, 409)

            st_inv, _ = srv.request("POST", f"/api/episodes/{ep_name}/rename", {"new_name": "../escape"})
            self.assertEqual(st_inv, 400)

            with mock.patch.object(orchestrator.ORCHESTRATOR, "is_episode_running", return_value=True):
                st_busy, _ = srv.request("POST", f"/api/episodes/{ep_name}/rename", {"new_name": "2026-12-10_renamed"})
                self.assertEqual(st_busy, 409)
                st_del_busy, _ = srv.request("DELETE", f"/api/episodes/{ep_name}")
                self.assertEqual(st_del_busy, 409)

            st_ren, ren_body = srv.request("POST", f"/api/episodes/{ep_name}/rename", {"new_name": "2026-12-10_renamed"})
            self.assertEqual(st_ren, 200)
            self.assertEqual(ren_body["new_name"], "2026-12-10_renamed")
            self.assertFalse((self.episodes_dir / ep_name).exists())
            self.assertTrue((self.episodes_dir / "2026-12-10_renamed").is_dir())
            self.assertEqual(episode_store.get_episode_state("2026-12-10_renamed")["name"], "2026-12-10_renamed")

            # 3) 跨源 DELETE 403 拦截
            st_csrf, _ = srv.request(
                "DELETE",
                "/api/episodes/2026-12-10_renamed",
                headers={"Origin": "https://evil.example.com"},
            )
            self.assertEqual(st_csrf, 403)

            # 4) 正常 DELETE 只移期次目录到废纸篓，外部 raw_dir 与原片 100% 完好
            st_del, del_body = srv.request("DELETE", "/api/episodes/2026-12-10_renamed")
            self.assertEqual(st_del, 200)
            self.assertTrue(del_body["moved_to_trash"])
            self.assertFalse((self.episodes_dir / "2026-12-10_renamed").exists())
            self.assertTrue((self.trash_dir / "2026-12-10_renamed").is_dir())
            self.assertTrue(raw_sentinel.is_file(), "红线：删除期次绝不允许删除外部 raw_dir 原片！")
            self.assertEqual(raw_sentinel.read_bytes(), b"precious-cycling-footage")

    # ------------------------------------------------------------------
    # 5. SRT 字幕 GET/PUT + Windows .venv 路径辅助函数
    # ------------------------------------------------------------------
    def test_subtitles_get_put_and_cross_platform_venv_helpers(self) -> None:
        ep_name = "2026-12-10_srt_test"
        episode_store.create_episode(ep_name, str(self.raw_dir))
        sample_srt = "1\n00:00:01,000 --> 00:00:03,500\n晨光出发爬坡！\n\n2\n00:00:05,000 --> 00:00:07,200\n稳住踏频 90 rpm。\n"

        with _TestServer() as srv:
            st0, d0 = srv.request("GET", f"/api/episodes/{ep_name}/subtitles")
            self.assertEqual(st0, 200)
            self.assertFalse(d0["exists"])
            self.assertEqual(d0["cue_count"], 0)

            st1, d1 = srv.request("PUT", f"/api/episodes/{ep_name}/subtitles", {"content": sample_srt})
            self.assertEqual(st1, 200)
            self.assertEqual(d1["cue_count"], 2)
            self.assertTrue((self.episodes_dir / ep_name / "01_analysis" / "subtitles.srt").is_file())

            st2, d2 = srv.request("GET", f"/api/episodes/{ep_name}/subtitles")
            self.assertEqual(st2, 200)
            self.assertTrue(d2["exists"])
            self.assertEqual(d2["cue_count"], 2)
            self.assertIn("晨光出发爬坡", d2["content"])

            # 超大字幕拒绝（> 2MB）
            st_big, _ = srv.request("PUT", f"/api/episodes/{ep_name}/subtitles", {"content": "x" * (2 * 1024 * 1024 + 16)})
            self.assertEqual(st_big, 400)

        # Windows / Unix .venv 路径辅助函数
        fake_win_venv = self.root / "win_venv"
        (fake_win_venv / "Scripts").mkdir(parents=True)
        (fake_win_venv / "Scripts" / "python.exe").write_bytes(b"")
        (fake_win_venv / "Lib" / "site-packages").mkdir(parents=True)
        self.assertEqual(config.venv_bin_dir(fake_win_venv, is_windows=True), fake_win_venv / "Scripts")
        self.assertEqual(config.venv_python_path(fake_win_venv, is_windows=True), fake_win_venv / "Scripts" / "python.exe")
        self.assertEqual(
            config.venv_site_packages_dirs(fake_win_venv, is_windows=True),
            [fake_win_venv / "Lib" / "site-packages"],
        )

        fake_unix_venv = self.root / "unix_venv"
        (fake_unix_venv / "bin").mkdir(parents=True)
        (fake_unix_venv / "bin" / "python").write_bytes(b"")
        (fake_unix_venv / "lib" / "python3.12" / "site-packages").mkdir(parents=True)
        self.assertEqual(config.venv_python_path(fake_unix_venv, is_windows=False), fake_unix_venv / "bin" / "python")
        self.assertEqual(
            config.venv_site_packages_dirs(fake_unix_venv, is_windows=False),
            [fake_unix_venv / "lib" / "python3.12" / "site-packages"],
        )

    # ------------------------------------------------------------------
    # 6. 自定义 BGM 删除（内置禁删）+ bgm_start_sec 贯通
    # ------------------------------------------------------------------
    def test_custom_bgm_delete_protects_builtin_and_bgm_start_sec_flows(self) -> None:
        builtin_file = self.bgm_dir / "Elektronomia_-_Sky_High_NCS.mp3"
        custom_file = self.bgm_dir / "my_upload.wav"
        _write_wav(builtin_file, duration_sec=3.0)
        _write_wav(custom_file, duration_sec=3.0)
        config.save_json(
            self.catalog_path,
            {
                "schema_version": 1,
                "tracks": [
                    {
                        "scene_id": "china_hot_ncs",
                        "scene_name": "热门骑行破风",
                        "filename": builtin_file.name,
                        "title": "Sky High",
                        "artist": "Elektronomia",
                        "license": "NCS Free for Creators",
                        "is_preexisting": False,
                    },
                    {
                        "scene_id": "user_local",
                        "scene_name": "本地导入",
                        "filename": custom_file.name,
                        "title": "My Upload",
                        "artist": "Rider",
                        "license": "User Local",
                        "is_local_upload": True,
                    },
                ],
            },
        )

        with _TestServer() as srv:
            # 内置曲目严格禁止删除 -> 403
            st_builtin, _ = srv.request("DELETE", f"/api/bgm/{builtin_file.name}")
            self.assertEqual(st_builtin, 403)
            self.assertTrue(builtin_file.is_file())

            # 路径穿越拒绝 -> 400
            st_trav, _ = srv.request("DELETE", "/api/bgm/..%2Fevil.mp3")
            self.assertEqual(st_trav, 400)

            # 用户上传的自定义 BGM 允许删除 -> 200
            st_del, d_del = srv.request("DELETE", f"/api/bgm/{custom_file.name}")
            self.assertEqual(st_del, 200)
            self.assertEqual(d_del["deleted"], custom_file.name)
            self.assertFalse(custom_file.exists())
            remaining_names = [t["filename"] for t in d_del["catalog"]["tracks"]]
            self.assertEqual(remaining_names, [builtin_file.name])

    def test_bgm_start_sec_flows_to_renderer_and_remux(self) -> None:
        ep_name = "2026-12-10_bgm_start_flow"
        episode_store.create_episode(ep_name, str(self.raw_dir))
        episode_store.update_episode_settings(ep_name, bgm_start_sec=2.5)
        analysis = self.episodes_dir / ep_name / "01_analysis"

        clip_path = self.raw_dir / "c_start.mp4"
        _make_clip(clip_path, duration_sec=3.0, width=320, height=180, fps=24)
        bgm_path = self.bgm_dir / "start_bgm.wav"
        _write_wav(bgm_path, duration_sec=8.0)

        config.save_json(
            analysis / "media_inventory.json",
            {
                "episode_config": {"episode_name": ep_name, "raw_dir": str(self.raw_dir)},
                "clips": [
                    {
                        "id": "001",
                        "filename": "c_start.mp4",
                        "abs_path": str(clip_path),
                        "duration_sec": 3.0,
                        "width": 320,
                        "height": 180,
                        "fps": 24.0,
                        "acodec": "aac",
                    }
                ],
            },
        )
        episode_store.save_shotlist(
            ep_name,
            {
                "episode_name": ep_name,
                "target_fps": 24,
                "bgm": {"track": "StartBGM", "file": str(bgm_path), "bgm_start_sec": 0.0, "license": "CC0"},
                "shots": [
                    {
                        "shot_id": "C01",
                        "act": "Act1",
                        "clip_id": "001",
                        "filename": "c_start.mp4",
                        "start_sec": 0.0,
                        "end_sec": 2.0,
                        "n_frames": 48,
                        "speed": 1.0,
                        "digital_nd": False,
                    }
                ],
            },
        )

        # 1) 验证 render_episode 读取 episode_state.bgm_start_sec=2.5 并传入 atrim=start=2.500
        seen_filters: list[str] = []
        orig_run_ffmpeg = renderer._run_ffmpeg

        def spy_ffmpeg(cmd: list[str], err_prefix: str, **kwargs: Any) -> Any:
            if "-filter_complex" in cmd:
                seen_filters.append(cmd[cmd.index("-filter_complex") + 1])
            return orig_run_ffmpeg(cmd, err_prefix, **kwargs)

        with mock.patch.object(renderer, "_run_ffmpeg", side_effect=spy_ffmpeg):
            ren_res = renderer.render_episode(ep_name, mode="preview", options={"use_cache": False, "bgm_auto_level": False})
        self.assertTrue(any("atrim=start=2.500:" in fc for fc in seen_filters), f"未在混音滤镜中见到 bgm_start_sec=2.5: {seen_filters}")

        # 2) 验证 remux_episode_audio 沿用 episode_state.bgm_start_sec=2.5，且显式参数可覆盖为 3.2
        remux1 = renderer.remux_episode_audio(ep_name, source_export=ren_res["filename"], bgm_auto_level=False)
        self.assertAlmostEqual(remux1["bgm_start_sec"], 2.5, places=3)
        remux2 = renderer.remux_episode_audio(ep_name, source_export=ren_res["filename"], bgm_start_sec=3.2, bgm_auto_level=False)
        self.assertAlmostEqual(remux2["bgm_start_sec"], 3.2, places=3)

    # ------------------------------------------------------------------
    # 7. FCPXML 修复（disable_bgm / dissolve 扣重叠帧 / ffprobe 真实 BGM 时长）& Publish Kit 去硬编码
    # ------------------------------------------------------------------
    def test_fcpxml_disable_bgm_dissolve_overlap_real_bgm_dur_and_publish_kit(self) -> None:
        ep_name = "2026-12-10_fcpxml_kit"
        episode_store.create_episode(ep_name, str(self.raw_dir))
        episode_store.update_episode_settings(ep_name, bgm_start_sec=1.0)
        analysis = self.episodes_dir / ep_name / "01_analysis"

        bgm_wav = self.bgm_dir / "real_5s_bgm.wav"
        _write_wav(bgm_wav, duration_sec=5.0)
        config.save_json(self.catalog_path, {"schema_version": 1, "tracks": []})

        config.save_json(
            analysis / "media_inventory.json",
            {
                "episode_config": {"episode_name": ep_name, "raw_dir": str(self.raw_dir)},
                "clips": [
                    {
                        "id": "001",
                        "filename": "c1.mp4",
                        "abs_path": str(self.raw_dir / "c1.mp4"),
                        "duration_sec": 10.0,
                        "acodec": "aac",
                    },
                    {
                        "id": "002",
                        "filename": "c2.mp4",
                        "abs_path": str(self.raw_dir / "c2.mp4"),
                        "duration_sec": 10.0,
                        "acodec": "aac",
                    },
                ],
            },
        )
        shotlist = {
            "episode_name": ep_name,
            "target_fps": 24,
            "target_resolution_final": "1920x1080",
            "bgm": {"track": "Real5s", "file": str(bgm_wav), "bgm_start_sec": 0.0, "license": "CC0"},
            "shots": [
                {
                    "shot_id": "C01",
                    "act": "Act1",
                    "clip_id": "001",
                    "filename": "c1.mp4",
                    "start_sec": 0.0,
                    "end_sec": 4.0,
                    "n_frames": 96,
                    "transition_in": "fade_in_black_0.5s",
                },
                {
                    "shot_id": "C02",
                    "act": "Act2",
                    "clip_id": "002",
                    "filename": "c2.mp4",
                    "start_sec": 0.0,
                    "end_sec": 4.0,
                    "n_frames": 96,
                    "transition_in": "dissolve_0.25s",
                },
            ],
        }
        episode_store.save_shotlist(ep_name, shotlist)

        # (a) 启用 BGM：验证 dissolve_0.25s（6 帧）重叠帧扣除 + 真实 BGM 时长（5.0s = 120 帧而非硬编码 120s=2880 帧）+ bgm_start_sec=1.0s
        fx = qa_publish.export_fcpxml(ep_name)
        self.assertAlmostEqual(fx["total_sec"], 7.75, places=3)  # (96 + 96 - 6) / 24 = 7.75s
        root = ET.fromstring(Path(fx["abs_path"]).read_text(encoding="utf-8"))
        seq = root.find(".//sequence")
        assert seq is not None
        self.assertEqual(seq.attrib["duration"], "186/24s")
        trans = root.find(".//spine/transition")
        assert trans is not None
        self.assertEqual(trans.attrib["offset"], "90/24s")
        self.assertEqual(trans.attrib["duration"], "6/24s")
        clips = root.findall("./library/event/project/sequence/spine/asset-clip")
        self.assertEqual(clips[1].attrib["offset"], "90/24s")

        music_clip = root.find(".//asset-clip[@role='music']")
        assert music_clip is not None
        self.assertEqual(music_clip.attrib["start"], "24/24s")  # 来自 episode_state.bgm_start_sec=1.0s
        bgm_asset_el = root.find(f"./resources/asset[@id='{music_clip.attrib['ref']}']")
        assert bgm_asset_el is not None
        self.assertEqual(bgm_asset_el.attrib["duration"], "120/24s")  # 真实 5.0s = 120 帧

        # (b) disable_bgm=True 时，FCPXML 不得输出 BGM 音轨
        episode_store.update_episode_settings(ep_name, disable_bgm=True)
        fx_no_bgm = qa_publish.export_fcpxml(ep_name)
        root_no_bgm = ET.fromstring(Path(fx_no_bgm["abs_path"]).read_text(encoding="utf-8"))
        self.assertIsNone(root_no_bgm.find(".//asset-clip[@role='music']"))

        # (c) publish_kit 去掉硬编码 Insta360 GO Ultra，并支持 markdown_content 预览
        kit = qa_publish.generate_publish_kit(ep_name)
        self.assertIn("markdown_content", kit)
        self.assertNotIn("Insta360 GO Ultra", kit["markdown_content"])
        self.assertIn("骑行第一视角纯享破风", kit["markdown_content"])
        detail = episode_store.get_episode_detail(ep_name)
        self.assertEqual(detail["publish_kit"]["markdown_content"], kit["markdown_content"])

        # 若素材 tags 含实测相机型号，则使用真实相机名称
        inv_with_cam = config.load_json(analysis / "media_inventory.json")
        inv_with_cam["clips"][0]["tags"] = {"com.apple.quicktime.make": "GoPro", "com.apple.quicktime.model": "HERO12 Black"}
        config.save_json(analysis / "media_inventory.json", inv_with_cam)
        kit_cam = qa_publish.generate_publish_kit(ep_name)
        self.assertIn("GoPro HERO12 Black", kit_cam["markdown_content"])


if __name__ == "__main__":
    unittest.main()
