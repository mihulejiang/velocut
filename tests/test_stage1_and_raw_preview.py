"""Stage 1 自动粗筛接入、分镜读取粗筛与乐段结构、受控原片预览回归测试（仅依赖标准库 unittest）。"""

from __future__ import annotations

import http.client
import shutil
import subprocess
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
from pipeline import config, episode_store, inspector, orchestrator, raw_preview, telemetry


def _beats(**extra: Any) -> dict[str, Any]:
    data = {
        "track": "Test Ride",
        "file": "not-a-real-file.mp3",
        "duration_sec": 120.0,
        "bpm": 150.0,
        "beat_interval_sec": 0.4,
        "strong_beat_interval_sec": 0.8,
        "phase_sec": 0.0,
        "selected_bgm_start_sec": 0.0,
        "drop_points": [],
        "sections": {"climax_drops": []},
        "rms_1s_db": [-14.0] * 120,
        "beats": [],
        "breakdowns": [],
        "silent_pauses": [],
        "natural_outro_sec": None,
    }
    data.update(extra)
    return data


def _motion(duration: int, score: float) -> list[dict[str, Any]]:
    return [{"t_prev": float(t), "t_curr": float(t + 1), "motion_score": score} for t in range(duration - 1)]


class _Sandbox(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="velocut_stage1_")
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

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def _episode(self, name: str, clips: list[tuple[str, float, float]]) -> Path:
        """建期次并写入素材清单与动态指标；clips 为 (文件名, 时长, 动态分)。"""
        episode_store.create_episode(name, str(self.raw_dir), video_mode="safa_cinema")
        analysis = self.episodes_dir / name / "01_analysis"
        inventory = []
        metrics = {}
        for i, (fname, dur, motion) in enumerate(clips):
            cid = f"{i:03d}"
            inventory.append(
                {
                    "id": cid,
                    "filename": fname,
                    "abs_path": str(self.raw_dir / fname),
                    "duration_sec": dur,
                    "width": 2688,
                    "height": 1520,
                    "fps": 24.0,
                    "is_360_insv": False,
                }
            )
            metrics[cid] = {
                "filename": fname,
                "duration_sec": dur,
                "audio": {"windows": []},
                "visual_motion": {"intervals": _motion(int(dur), motion)},
            }
        config.save_json(
            analysis / "media_inventory.json",
            {"episode_config": {"episode_name": name, "raw_dir": str(self.raw_dir)}, "clips": inventory},
        )
        config.save_json(analysis / "activity_metrics.json", {"episode_name": name, "clips": metrics})
        return analysis


class DraftUsesCurationAndMusicTests(_Sandbox):
    def test_draft_skips_suggested_waste_clips_and_marks_tiers(self) -> None:
        clips = [(f"VID_{i}.mp4", 24.0, 30.0) for i in range(5)]
        analysis = self._episode("ep_curation", clips)
        config.save_json(analysis / "beats.json", _beats())
        tiers = ["skip_suggested", "highlight", "candidate", "candidate", "highlight"]
        config.save_json(
            analysis / "clip_curation.json",
            {
                "clips": [
                    {"filename": f, "curation_tier": t, "score": 80 if t == "highlight" else (55 if t == "candidate" else 20)}
                    for (f, _, _), t in zip(clips, tiers)
                ]
            },
        )
        draft = inspector.auto_draft_shotlist("ep_curation", target_duration_sec=30.0)
        used = {s["filename"] for s in draft["shots"]}
        self.assertNotIn("VID_0.mp4", used)
        self.assertEqual(draft["curation_report"]["skipped_files"], ["VID_0.mp4"])
        self.assertTrue(any("粗筛 高光" in s["notes"] for s in draft["shots"]))

    def test_draft_keeps_skip_suggested_when_too_few_clips_remain(self) -> None:
        clips = [(f"VID_{i}.mp4", 24.0, 30.0) for i in range(3)]
        analysis = self._episode("ep_few", clips)
        config.save_json(analysis / "beats.json", _beats())
        config.save_json(
            analysis / "clip_curation.json",
            {"clips": [{"filename": f, "curation_tier": "skip_suggested", "score": 10} for f, _, _ in clips]},
        )
        draft = inspector.auto_draft_shotlist("ep_few", target_duration_sec=20.0)
        self.assertTrue(draft["shots"])
        self.assertTrue(draft["curation_report"]["kept_skip_suggested"])

    def test_draft_breathes_in_breakdowns_and_ends_near_the_natural_outro(self) -> None:
        clips = [(f"VID_{i}.mp4", 30.0, 30.0) for i in range(6)]
        analysis = self._episode("ep_music", clips)
        config.save_json(
            analysis / "beats.json",
            _beats(
                breakdowns=[{"start_sec": 8.0, "end_sec": 18.0, "duration_sec": 10.0}],
                silent_pauses=[{"start_sec": 24.0, "end_sec": 24.75}],
                natural_outro_sec=33.6,
            ),
        )
        draft = inspector.auto_draft_shotlist("ep_music", target_duration_sec=30.0)
        report = draft["music_structure_report"]
        self.assertEqual(report["natural_outro_target_sec"], 33.6)
        self.assertLessEqual(abs(float(draft["actual_total_sec"]) - 33.6), 0.8 + 1e-6)
        self.assertTrue(report["breathing_shots"])
        for shot in draft["shots"]:
            if shot["shot_id"] in report["breathing_shots"]:
                self.assertEqual(shot["audio_group"], "clean_239")
        self.assertNotIn(draft["shots"][-1]["shot_id"], report["breathing_shots"])


class Stage1ChainTests(_Sandbox):
    def _run_inspector(self, use_hud: bool, curation_side_effect: Any = None) -> tuple[dict[str, Any], mock.Mock, mock.Mock]:
        episode_store.create_episode("ep_chain", str(self.raw_dir), use_hud=use_hud)
        tele = self.root / "ride.gpx"
        tele.write_text("<gpx/>", encoding="utf-8")
        orch = orchestrator.MultiAgentOrchestrator()
        curation = mock.Mock(
            return_value={"highlight_count": 2, "skip_suggested_count": 1},
            side_effect=curation_side_effect,
        )
        offset = mock.Mock(return_value={"suggested_offset_sec": -1.5})
        with (
            mock.patch.object(inspector, "inspect_episode_media", return_value={"clips": [{}] * 3, "episode_config": {}}),
            mock.patch.object(telemetry, "analyze_episode_telemetry", return_value={"summary": {}}),
            mock.patch.object(inspector, "build_clip_curation_scores", curation),
            mock.patch.object(telemetry, "auto_estimate_hud_offset", offset),
        ):
            res = orch._execute_single_agent("ep_chain", "run-1", "media_inspector", {"telemetry_file": str(tele)})
        return res, curation, offset

    def test_stage1_runs_curation_and_offset_estimate_when_hud_is_on(self) -> None:
        res, curation, offset = self._run_inspector(use_hud=True)
        curation.assert_called_once_with("ep_chain")
        offset.assert_called_once_with("ep_chain")
        self.assertEqual(res["hud_sync_assist"]["suggested_offset_sec"], -1.5)
        verified = self.episodes_dir / "ep_chain" / "01_analysis" / "hud_sync_verified.json"
        self.assertFalse(verified.exists(), "预估偏移不能写成已核验")

    def test_stage1_skips_offset_without_hud_and_survives_curation_failure(self) -> None:
        res, curation, offset = self._run_inspector(use_hud=False, curation_side_effect=RuntimeError("boom"))
        curation.assert_called_once()
        offset.assert_not_called()
        self.assertIsNone(res["clip_curation"])
        self.assertEqual(len(res["inventory"]["clips"]), 3)


class RawPreviewTests(_Sandbox):
    def setUp(self) -> None:
        super().setUp()
        self.analysis = self._episode("ep_raw", [("VID_A.mp4", 10.0, 30.0)])
        (self.raw_dir / "VID_A.mp4").write_bytes(b"0123456789" * 100)

    def test_resolves_only_registered_clips_inside_raw_dir(self) -> None:
        self.assertEqual(raw_preview.resolve_raw_clip("ep_raw", "VID_A.mp4"), (self.raw_dir / "VID_A.mp4").resolve())
        with self.assertRaises(FileNotFoundError):
            raw_preview.resolve_raw_clip("ep_raw", "VID_B.mp4")
        for bad in ("", "../VID_A.mp4", ".hidden.mp4"):
            with self.assertRaises(ValueError):
                raw_preview.resolve_raw_clip("ep_raw", bad)
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"x")
        inv = config.load_json(self.analysis / "media_inventory.json")
        inv["clips"].append({"id": "009", "filename": "outside.mp4", "abs_path": str(outside), "duration_sec": 3.0})
        config.save_json(self.analysis / "media_inventory.json", inv)
        with self.assertRaises(PermissionError):
            raw_preview.resolve_raw_clip("ep_raw", "outside.mp4")

    def test_server_streams_a_registered_clip_with_range(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), studio_server.StudioRequestHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]

            def get(path: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
                resp = conn.getresponse()
                body = resp.read()
                conn.close()
                return resp.status, body

            status, body = get("/api/episodes/ep_raw/raw-clip?file=VID_A.mp4", {"Range": "bytes=10-19"})
            self.assertEqual((status, body), (206, b"0123456789"))
            status, _ = get("/api/episodes/ep_raw/raw-clip?file=VID_B.mp4")
            self.assertEqual(status, 404)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)

    @unittest.skipUnless(shutil.which(config.FFMPEG_BIN) or Path(config.FFMPEG_BIN).is_file(), "需要 ffmpeg")
    def test_proxy_is_written_to_work_dir_and_reused(self) -> None:
        src = self.raw_dir / "VID_A.mp4"
        subprocess.run(
            [config.FFMPEG_BIN, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=24",
             "-t", "1", "-pix_fmt", "yuv420p", str(src)],
            check=True,
        )
        out = raw_preview.ensure_preview_proxy("ep_raw", "VID_A.mp4")
        self.assertEqual(out.parent, (self.episodes_dir / "ep_raw" / "02_work" / "preview_proxy").resolve())
        self.assertTrue(out.is_file())
        mtime = out.stat().st_mtime
        self.assertEqual(raw_preview.ensure_preview_proxy("ep_raw", "VID_A.mp4"), out)
        self.assertEqual(out.stat().st_mtime, mtime)
        self.assertEqual(src.read_bytes()[:4] != b"", True)


if __name__ == "__main__":
    unittest.main()
