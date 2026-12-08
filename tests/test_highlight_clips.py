"""高光片段导出回归测试：整秒对齐、偏移校正、写入拍摄时间、版本目录与闸门（需本机 ffmpeg）。"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import config, episode_store, highlight_clips  # noqa: E402
from pipeline.config import FFMPEG_BIN  # noqa: E402

EP = "2026-11-28_高光测试"
SOURCE = "VID_20261128_112000_001.mp4"
#: 合成原片的拍摄时间（UTC），带 0.4 秒小数，用来检验整秒对齐
SOURCE_CREATED = "2026-11-28T03:20:00.400000Z"
FFPROBE_BIN = shutil.which("ffprobe") or "ffprobe"


def _probe(path: Path) -> dict[str, Any]:
    out = subprocess.run(
        [FFPROBE_BIN, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which(FFMPEG_BIN) or Path(FFMPEG_BIN).is_file(), "需要 ffmpeg")
class HighlightClipsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.episodes_dir = root / "episodes"
        self.episodes_dir.mkdir()
        self.raw_dir = root / "raw"
        self.raw_dir.mkdir()
        self._patches = [
            mock.patch.object(config, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(episode_store, "EPISODES_DIR", self.episodes_dir),
            # 固定时区，文件名可预期
            mock.patch.object(highlight_clips, "_ride_timezone", lambda state: __import__("zoneinfo").ZoneInfo("Asia/Shanghai")),
        ]
        for p in self._patches:
            p.start()

        src = self.raw_dir / SOURCE
        subprocess.run(
            [
                FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=10",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=10",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                "-metadata", f"creation_time={SOURCE_CREATED}", str(src),
            ],
            check=True,
        )
        episode_store.create_episode(name=EP, raw_dir=str(self.raw_dir))
        self.ep_dir = (self.episodes_dir / EP).resolve()
        analysis = self.ep_dir / "01_analysis"
        analysis.mkdir(exist_ok=True)
        (analysis / "media_inventory.json").write_text(
            json.dumps(
                {
                    "clips": [
                        {
                            "id": "001",
                            "filename": SOURCE,
                            "abs_path": str(src),
                            "width": 640,
                            "height": 360,
                            "acodec": "aac",
                            "creation_time": SOURCE_CREATED,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        (analysis / "shotlist_active.json").write_text(
            json.dumps(
                {
                    "target_fps": 24,
                    "shots": [
                        {"shot_id": "C01", "filename": SOURCE, "start_sec": 2.0, "end_sec": 5.0, "notes": "起步"},
                        {"shot_id": "C02", "filename": SOURCE, "start_sec": 6.0, "end_sec": 6.8, "notes": "太短"},
                        {"shot_id": "C03", "filename": "missing.mp4", "start_sec": 0.0, "end_sec": 3.0},
                    ],
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def _verify_offset(self, offset: float) -> None:
        (self.ep_dir / "01_analysis" / "hud_sync_verified.json").write_text(
            json.dumps({"verified": True, "offset_sec": offset, "events": [{}, {}]}), encoding="utf-8"
        )

    def test_plan_aligns_to_whole_second_and_applies_verified_offset(self) -> None:
        self._verify_offset(1.3)
        plan = highlight_clips.plan_highlight_clips(EP)
        self.assertTrue(plan["offset_verified"])
        [clip] = plan["clips"]
        # 03:20:00.4 + 2.0 + 1.3 = 03:20:03.7 -> 整秒 03:20:04，入点后移 0.3 秒
        self.assertEqual(clip["recorded_at"], "2026-11-28T03:20:04Z")
        self.assertAlmostEqual(clip["source_in_sec"], 2.3, places=3)
        self.assertEqual(clip["n_frames"], int((5.0 - 2.3) * 24))
        self.assertEqual(clip["filename"], "VID_20261128_112004_C01.mp4")
        reasons = {s["shot_id"]: s["reason"] for s in plan["skipped"]}
        self.assertIn("太短", reasons["C02"])
        self.assertIn("找不到原片", reasons["C03"])

    def test_filename_zone_falls_back_to_camera_filename_not_system(self) -> None:
        # 没关联 VeloTrace：按原片名（相机本地 11:20:00）与 UTC 03:20:00.4 推出 +08:00，不用本机时区
        with mock.patch.object(highlight_clips, "_ride_timezone", lambda state: None):
            plan = highlight_clips.plan_highlight_clips(EP)
        self.assertEqual(plan["timezone_sources"], ["camera_filename"])
        self.assertEqual(plan["clips"][0]["filename"], "VID_20261128_112003_C01.mp4")
        self.assertTrue(plan["clips"][0]["recorded_local"].endswith("+08:00"))

    def test_unverified_offset_is_zero(self) -> None:
        plan = highlight_clips.plan_highlight_clips(EP)
        self.assertFalse(plan["offset_verified"])
        self.assertEqual(plan["clips"][0]["recorded_at"], "2026-11-28T03:20:03Z")

    def test_export_writes_creation_time_manifest_and_new_version_each_time(self) -> None:
        self._verify_offset(1.3)
        src_hash = hashlib.sha256((self.raw_dir / SOURCE).read_bytes()).hexdigest()
        first = highlight_clips.export_highlight_clips(EP, {"resolution": "1280x720", "force_software": True})
        out_dir = Path(first["abs_dir"])
        self.assertEqual(out_dir.name, "highlights-v1")
        clip_path = out_dir / "VID_20261128_112004_C01.mp4"
        info = _probe(clip_path)
        self.assertEqual(info["format"]["tags"]["creation_time"][:19], "2026-11-28T03:20:04")
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        self.assertEqual((video["codec_name"], video["width"], video["height"]), ("h264", 1280, 720))
        self.assertTrue(any(s["codec_type"] == "audio" for s in info["streams"]))
        self.assertAlmostEqual(float(info["format"]["duration"]), 2.7, delta=0.1)

        manifest = json.loads((out_dir / "highlights.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["format"], "velocut.highlight-clips")
        self.assertEqual([c["shot_id"] for c in manifest["clips"]], ["C01"])
        self.assertEqual(len(manifest["skipped"]), 2)
        # 原片未被改动
        self.assertEqual(hashlib.sha256((self.raw_dir / SOURCE).read_bytes()).hexdigest(), src_hash)

        second = highlight_clips.export_highlight_clips(EP, {"resolution": "1280x720", "force_software": True})
        self.assertEqual(Path(second["abs_dir"]).name, "highlights-v2")
        self.assertTrue(clip_path.is_file())
        detail = episode_store.get_episode_detail(EP)
        self.assertEqual([h["name"] for h in detail["highlight_exports"]], ["highlights-v2", "highlights-v1"])
        self.assertEqual(episode_store.get_episode_state(EP)["last_highlight_export"]["count"], 1)

    def _run_and_wait(self) -> dict[str, Any]:
        from pipeline.orchestrator import ORCHESTRATOR

        res = ORCHESTRATOR.start_run(EP, mode="highlights", options={"resolution": "1280x720", "force_software": True})
        deadline = time.time() + 60
        while time.time() < deadline and ORCHESTRATOR.get_agents_snapshot(EP)["active_run_id"] == res["run_id"]:
            time.sleep(0.1)
        runs = json.loads((self.ep_dir / "01_analysis" / "workflow_runs.json").read_text(encoding="utf-8"))
        return next(r for r in runs if r["run_id"] == res["run_id"])

    def test_orchestrator_blocks_until_gate_1_then_exports(self) -> None:
        blocked = self._run_and_wait()
        self.assertEqual(blocked["status"], "waiting_gate")
        self.assertFalse((self.ep_dir / "03_export" / "highlights-v1").exists())

        episode_store.update_gate_status(EP, "gate_1_shotlist", "approved")
        done = self._run_and_wait()
        self.assertEqual(done["status"], "completed", done.get("summary"))
        self.assertTrue((self.ep_dir / "03_export" / "highlights-v1" / "highlights.json").is_file())

    def test_nothing_exportable_raises(self) -> None:
        with self.assertRaisesRegex(ValueError, "没有可导出的高光片段"):
            highlight_clips.export_highlight_clips(EP, {"shot_ids": ["C03"]})

    def test_failed_export_cleans_up_staging_dir_atomically(self) -> None:
        with mock.patch.object(highlight_clips, "_run_ffmpeg", side_effect=RuntimeError("ffmpeg failed")):
            with self.assertRaises(RuntimeError):
                highlight_clips.export_highlight_clips(EP, {"resolution": "1280x720", "force_software": True})
        export_root = self.ep_dir / "03_export"
        leftovers = list(export_root.iterdir()) if export_root.exists() else []
        self.assertEqual(leftovers, [], f"失败的高光导出不应残留版本目录或暂存目录: {leftovers}")

    def test_export_retries_on_enotempty_rename_collision(self) -> None:
        import errno

        real_rename = highlight_clips.os.rename
        calls = {"n": 0}

        def _flaky_rename(src: Any, dst: Any) -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                # 模拟并发进程在重命名前抢先创建并写入了非空 highlights-v1
                dst_p = Path(dst)
                dst_p.mkdir(parents=True, exist_ok=True)
                (dst_p / "other.mp4").write_bytes(b"occupied")
                raise OSError(errno.ENOTEMPTY, "Directory not empty")
            real_rename(src, dst)

        with mock.patch.object(highlight_clips.os, "rename", side_effect=_flaky_rename):
            res = highlight_clips.export_highlight_clips(EP, {"resolution": "1280x720", "force_software": True})
        self.assertEqual(Path(res["abs_dir"]).name, "highlights-v2")
        self.assertTrue((Path(res["abs_dir"]) / "highlights.json").is_file())
        self.assertEqual(calls["n"], 2)


if __name__ == "__main__":
    unittest.main()
