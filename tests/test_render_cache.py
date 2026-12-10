"""改 HUD 样式快速重出片：时间线 / 混音 / HUD 叠层缓存命中与失效回归测试（需要 ffmpeg）。"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import config, episode_store, renderer
from tests.test_p1_p2_features import _generate_synthetic_clip, _video_stream_md5, _write_structured_wav

HAS_FFMPEG = bool(shutil.which(config.FFMPEG_BIN) or Path(config.FFMPEG_BIN).is_file())


@unittest.skipUnless(HAS_FFMPEG, "需要 ffmpeg")
class RenderCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="velocut_render_cache_")
        root = Path(self._tmp.name)
        self.episodes_dir = root / "episodes"
        self.episodes_dir.mkdir()
        self.raw = root / "raw"
        self.raw.mkdir()
        self._patches = [
            mock.patch.object(config, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(episode_store, "EPISODES_DIR", self.episodes_dir),
        ]
        for p in self._patches:
            p.start()

        self.ep = "ep_render_cache"
        episode_store.create_episode(self.ep, str(self.raw), use_hud=True)
        t0 = datetime(2026, 11, 28, 3, 20, 0, tzinfo=timezone.utc)
        clips = []
        for i in range(3):
            f = self.raw / f"clip_{i}.mp4"
            _generate_synthetic_clip(f, duration_sec=2.5, freq_hz=330 + i * 110)
            ct = (t0 + timedelta(seconds=10 * i)).isoformat().replace("+00:00", "Z")
            clips.append(
                {"id": f"{i:03d}", "filename": f.name, "abs_path": str(f), "duration_sec": 2.5,
                 "width": 320, "height": 180, "fps": 24.0, "creation_time": ct, "acodec": "aac",
                 "sample_rate": 48000, "channels": 2}
            )
        an = self.episodes_dir / self.ep / "01_analysis"
        config.save_json(an / "media_inventory.json", {"episode_config": {"raw_dir": str(self.raw)}, "clips": clips})
        pts = []
        for s in range(60):
            t = t0 + timedelta(seconds=s)
            pts.append(
                {"t_rel_sec": float(s), "utc_iso": t.isoformat().replace("+00:00", "Z"), "epoch_sec": t.timestamp(),
                 "lat": 23.2 + s * 1e-4, "lon": 113.3, "speed_kmh": 25.0 + s % 5, "elevation_m": 20.0,
                 "distance_km": s * 0.007, "grade_pct": 1.0, "hr": 140, "power": None, "cadence": None}
            )
        config.save_json(an / "telemetry_points.json", {"points": pts})
        config.save_json(an / "hud_sync_verified.json", {"verified": True, "offset_sec": 0.0, "events": [{}, {}]})
        self.shots = [
            {"shot_id": f"C0{i + 1}", "filename": f"clip_{i}.mp4", "act": "Act1", "start_sec": 0.0, "end_sec": 2.5,
             "transition_in": "dissolve_0.50s" if i == 2 else "cut", "audio_group": "wind", "hud_enabled": True}
            for i in range(3)
        ]
        self._save_shots()

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def _save_shots(self) -> None:
        episode_store.save_shotlist(
            self.ep,
            {"target_fps": 24, "target_resolution_preview": "320x180", "use_hud": True, "shots": self.shots},
        )

    def _render(self, **opts: object) -> dict:
        base = {"disable_bgm": True, "enable_route_intro": False, "enable_summary_outro": False, "encoder": "libx264"}
        return renderer.render_episode(self.ep, mode="preview", options={**base, **opts})

    def test_hud_only_change_reuses_timeline_and_audio(self) -> None:
        first = self._render(hud_scale=1.0)["cache_stats"]
        self.assertEqual((first["timeline_hit"], first["audio_mix_hit"], first["hud_overlay_hit"]), (False, False, False))

        episode_store.update_gate_status(self.ep, "gate_2_preview", "approved", version="preview-v1.mp4")
        same = self._render(hud_scale=1.0)
        state = episode_store.get_episode_state(self.ep)
        gate = state["gates"]["gate_2_preview"]
        self.assertEqual((gate["version"], gate["status"]), (same["filename"], "pending_review"))
        self.assertEqual(gate["approved_versions"], ["preview-v1.mp4"])
        self.assertEqual(state["export_music"][same["filename"]], {})
        stats = same["cache_stats"]
        self.assertEqual((stats["timeline_hit"], stats["audio_mix_hit"], stats["hud_overlay_hit"]), (True, True, True))
        self.assertEqual(same["loudnorm_measured"], self._render(hud_scale=1.0)["loudnorm_measured"])

        restyled = self._render(hud_scale=1.4, hud_opacity=0.75)["cache_stats"]
        self.assertEqual(
            (restyled["timeline_hit"], restyled["audio_mix_hit"], restyled["hud_overlay_hit"]), (True, True, False)
        )
        log = (self.episodes_dir / self.ep / "PRODUCTION_LOG.md").read_text(encoding="utf-8")
        self.assertIn("时间线复用 / 混音复用 / HUD重绘", log)

    def test_shared_timeline_dry_stem_is_bound_to_its_export_for_remux(self) -> None:
        ep_dir = self.episodes_dir / self.ep
        bgm = ep_dir / "synthetic_music.wav"
        _write_structured_wav(bgm, duration_sec=8)
        shots, _ = episode_store.load_shotlist(self.ep)
        shots["bgm"] = {"file": str(bgm), "track": "Synthetic"}
        episode_store.save_shotlist(self.ep, shots)
        self._render(disable_bgm=False, use_hud=False)
        second = self._render(disable_bgm=False, use_hud=False)
        self.assertTrue(second["cache_stats"]["timeline_hit"])
        self.assertTrue(second["cache_stats"]["audio_mix_hit"])
        name = second["filename"]
        state = episode_store.get_episode_state(self.ep)
        self.assertEqual(state["export_music"][name]["file"], bgm.name)
        key = state["export_timeline_keys"][name]
        work = ep_dir / "02_work"
        self.assertFalse((work / "segments_preview_v2" / "ambient_mix.wav").is_file())
        shared = work / "segment_cache" / f"timeline_{key}.wav"
        self.assertTrue(shared.is_file())
        result = renderer.remux_episode_audio(self.ep, name, disable_bgm=True)
        self.assertEqual(result["ambient_source"], "cached_ambient_stem")
        self.assertEqual(shared.read_bytes(), (work / "remux_preview_v3" / "ambient_mix.wav").read_bytes())
        self.assertEqual(_video_stream_md5(ep_dir / "03_export" / name), _video_stream_md5(Path(result["abs_path"])))
        self.assertEqual(episode_store.get_episode_state(self.ep)["export_music"][result["filename"]], {})
        shared.unlink()
        with self.assertRaisesRegex(ValueError, "干声"):
            renderer.remux_episode_audio(self.ep, name, disable_bgm=True)

    def test_editing_a_cut_rebuilds_the_timeline_and_the_mix(self) -> None:
        self._render(hud_scale=1.0)
        self.shots[1]["end_sec"] = 2.0
        self._save_shots()
        stats = self._render(hud_scale=1.0)["cache_stats"]
        self.assertEqual((stats["timeline_hit"], stats["audio_mix_hit"]), (False, False))

    def test_use_cache_false_renders_everything_fresh(self) -> None:
        self._render(hud_scale=1.0)
        stats = self._render(hud_scale=1.0, use_cache=False)["cache_stats"]
        self.assertEqual((stats["timeline_hit"], stats["audio_mix_hit"], stats["hud_overlay_hit"]), (False, False, False))


if __name__ == "__main__":
    unittest.main()
