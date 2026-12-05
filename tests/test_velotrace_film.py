"""VeloTrace 实况进 VeloCut 回归测试：导入、开场来源切换、开场/片尾位置、保留原声、竖屏导出、文件缺失报错（需要 ffmpeg）。"""

from __future__ import annotations

import io
import re
import subprocess
import sys
import unittest
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import config, episode_store, renderer, velotrace_film, vertical_export  # noqa: E402
from tests import test_render_cache as _rc  # noqa: E402


def _make_film(path: Path, *, width: int = 180, height: int = 320, duration: float = 3.0) -> bytes:
    """合成一段竖屏、带配乐的“VeloTrace 实况”。"""
    subprocess.run(
        [
            config.FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=30:duration={duration}",
            "-f", "lavfi", "-i", f"sine=frequency=880:duration={duration}",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
    )
    return path.read_bytes()


def _mean_volume(path: Path, start: float, duration: float) -> float:
    """取一段音频的平均音量（dB，ffmpeg volumedetect）；全静音约 -91 dB。"""
    proc = subprocess.run(
        [
            config.FFMPEG_BIN, "-hide_banner", "-nostats", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
            "-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    m = re.search(r"mean_volume:\s*(-?[0-9.]+|-inf) dB", proc.stderr)
    assert m, proc.stderr
    return -120.0 if m.group(1) == "-inf" else float(m.group(1))


def _frame_luma(path: Path, at: float, crop: str) -> float:
    """取某一时刻画面某区域的平均亮度（signalstats YAVG，0–255）。"""
    proc = subprocess.run(
        [
            config.FFMPEG_BIN, "-hide_banner", "-nostats", "-ss", f"{at:.3f}", "-i", str(path), "-frames:v", "1",
            "-vf", f"crop={crop},signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    m = re.search(r"YAVG=([0-9.]+)", proc.stderr)
    assert m, proc.stderr
    return float(m.group(1))


@unittest.skipUnless(_rc.HAS_FFMPEG, "需要 ffmpeg")
class VelotraceFilmTests(unittest.TestCase):
    setUp = _rc.RenderCacheTests.setUp
    tearDown = _rc.RenderCacheTests.tearDown
    _save_shots = _rc.RenderCacheTests._save_shots
    _render = _rc.RenderCacheTests._render

    def _import(self, data: bytes, name: str = "velotrace-trip-30s.mp4") -> dict:
        return velotrace_film.import_film(self.ep, name, io.BytesIO(data), len(data))

    def _out(self, res: dict) -> Path:
        return self.episodes_dir / self.ep / "03_export" / res["filename"]

    def _duration(self, res: dict) -> float:
        return renderer._probe_media_duration_and_audio(self._out(res))[0]

    def test_import_versions_file_and_switches_intro_source(self) -> None:
        data = _make_film(Path(self._tmp.name) / "film.mp4")
        first = self._import(data)
        self.assertTrue(first["file"].endswith("01_analysis/velotrace/film-v1.mp4"))
        self.assertEqual((first["width"], first["height"]), (180, 320))
        self.assertAlmostEqual(first["duration_sec"], 3.0, delta=0.1)
        detail = episode_store.get_episode_detail(self.ep)
        self.assertEqual(detail["intro_source"], "velotrace_film")
        self.assertEqual(detail["velotrace_film"]["source_name"], "velotrace-trip-30s.mp4")

        second = self._import(data)
        self.assertTrue(second["file"].endswith("film-v2.mp4"))
        self.assertTrue(Path(first["file"]).is_file())

    def test_import_rejects_bad_files_without_leaving_partials(self) -> None:
        with self.assertRaisesRegex(ValueError, "只支持"):
            self._import(b"hello", "notes.txt")
        with self.assertRaisesRegex(ValueError, "无法读取视频信息|没有视频画面"):
            self._import(b"not a video at all" * 100, "fake.mp4")
        with self.assertRaisesRegex(ValueError, "上传中断"):
            velotrace_film.import_film(self.ep, "cut.mp4", io.BytesIO(b"abc"), 10)
        film_dir = self.episodes_dir / self.ep / "01_analysis" / "velotrace"
        self.assertEqual([p.name for p in film_dir.iterdir()] if film_dir.exists() else [], [])
        self.assertNotEqual(episode_store.get_episode_state(self.ep).get("intro_source"), "velotrace_film")

    def test_switching_to_film_requires_an_import(self) -> None:
        with self.assertRaisesRegex(ValueError, "还没有导入 VeloTrace 实况"):
            episode_store.update_episode_settings(self.ep, intro_source="velotrace_film")
        with self.assertRaisesRegex(ValueError, "不支持的开场来源"):
            episode_store.update_episode_settings(self.ep, intro_source="other")

    def test_render_uses_film_as_intro_and_route_choice_restores_it(self) -> None:
        plain = self._duration(self._render(hud_scale=1.0))
        self._import(_make_film(Path(self._tmp.name) / "film.mp4"))

        with_film = self._render(hud_scale=1.0)
        # 实况 3 秒接在正片前（与第一镜之间有 0.5 秒叠化）
        self.assertAlmostEqual(self._duration(with_film) - plain, 2.5, delta=0.25)
        log = (self.episodes_dir / self.ep / "PRODUCTION_LOG.md").read_text(encoding="utf-8")
        self.assertIn("VeloTrace 实况开场", log)
        self.assertEqual(self._render(hud_scale=1.0)["cache_stats"]["card_hits"], 1)

        episode_store.update_episode_settings(self.ep, intro_source="route")
        self.assertAlmostEqual(self._duration(self._render(hud_scale=1.0)), plain, delta=0.1)

    def test_missing_film_fails_instead_of_falling_back(self) -> None:
        film = self._import(_make_film(Path(self._tmp.name) / "film.mp4"))
        Path(film["file"]).unlink()
        with self.assertRaisesRegex(FileNotFoundError, "找不到导入的实况文件"):
            self._render(hud_scale=1.0)

    def test_film_settings_validate_and_show_in_detail(self) -> None:
        detail = episode_store.get_episode_detail(self.ep)
        self.assertEqual((detail["film_position"], detail["film_keep_audio"]), ("intro", False))
        with self.assertRaisesRegex(ValueError, "不支持的 VeloTrace 实况位置"):
            episode_store.update_episode_settings(self.ep, film_position="middle")
        with self.assertRaisesRegex(ValueError, "保留实况原声只接受"):
            episode_store.update_episode_settings(self.ep, film_keep_audio="yes")  # type: ignore[arg-type]
        episode_store.update_episode_settings(self.ep, film_position="OUTRO", film_keep_audio=True)
        detail = episode_store.get_episode_detail(self.ep)
        self.assertEqual((detail["film_position"], detail["film_keep_audio"]), ("outro", True))
        log = (self.episodes_dir / self.ep / "PRODUCTION_LOG.md").read_text(encoding="utf-8")
        self.assertIn("VeloTrace 实况位置", log)
        self.assertIn("保留实况原声", log)

    def test_outro_film_goes_after_the_shots_and_keeps_route_intro_logic(self) -> None:
        plain = self._duration(self._render(hud_scale=1.0))
        self._import(_make_film(Path(self._tmp.name) / "film.mp4"))
        episode_store.update_episode_settings(self.ep, film_position="outro")

        res = self._render(hud_scale=1.0)
        out = self._out(res)
        dur = self._duration(res)
        # 实况 3 秒接在正片后（与最后一镜之间默认 0.5 秒叠化），开场不再是实况
        self.assertAlmostEqual(dur - plain, 2.5, delta=0.25)
        self.assertEqual(res["velotrace_film_position"], "outro")
        self.assertFalse(res["route_intro_included"])
        # 默认去掉原声：结尾实况段静音，开头正片有环境音
        self.assertLess(_mean_volume(out, dur - 2.2, 1.4), -70.0)
        self.assertGreater(_mean_volume(out, 0.3, 1.5), -50.0)
        log = (self.episodes_dir / self.ep / "PRODUCTION_LOG.md").read_text(encoding="utf-8")
        self.assertIn("VeloTrace 实况片尾", log)

    def test_keep_audio_uses_the_film_sound_instead_of_silence(self) -> None:
        self._import(_make_film(Path(self._tmp.name) / "film.mp4"))
        muted = self._render(hud_scale=1.0)
        self.assertLess(_mean_volume(self._out(muted), 0.3, 2.0), -70.0)

        episode_store.update_episode_settings(self.ep, film_keep_audio=True)
        kept = self._render(hud_scale=1.0)
        self.assertTrue(kept["velotrace_film_keep_audio"])
        self.assertGreater(_mean_volume(self._out(kept), 0.3, 2.0), -40.0)
        # 原声与静音是不同的片段缓存
        self.assertEqual(kept["cache_stats"]["card_misses"], 1)

    def test_keep_audio_falls_back_to_silence_when_film_has_no_audio(self) -> None:
        silent_src = Path(self._tmp.name) / "silent.mp4"
        subprocess.run(
            [
                config.FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=180x320:rate=30:duration=3",
                "-c:v", "libx264", "-preset", "ultrafast", str(silent_src),
            ],
            check=True,
        )
        self._import(silent_src.read_bytes())
        episode_store.update_episode_settings(self.ep, film_keep_audio=True)
        res = self._render(hud_scale=1.0)
        self.assertLess(_mean_volume(self._out(res), 0.3, 2.0), -70.0)

    def test_vertical_export_letterboxes_a_landscape_film_at_the_end(self) -> None:
        vopts = {"layout": "crop_fill", "use_hud": False, "target_duration_sec": 10}
        plain = vertical_export.render_vertical_highlight(self.ep, options=vopts)
        self.assertIsNone(plain["velotrace_film_position"])
        self._import(_make_film(Path(self._tmp.name) / "film.mp4", width=320, height=180))
        episode_store.update_episode_settings(self.ep, film_position="outro")

        res = vertical_export.render_vertical_highlight(self.ep, options=vopts)
        out = self._out(res)
        self.assertEqual((res["width"], res["height"]), (1080, 1920))
        self.assertEqual(res["velotrace_film_position"], "outro")
        self.assertAlmostEqual(res["duration_sec"] - plain["duration_sec"], 3.0, delta=0.1)
        self.assertAlmostEqual(self._duration(res), res["duration_sec"], delta=0.15)
        at = res["duration_sec"] - 1.5
        # 横屏实况在竖屏里上下补黑边，中间是画面
        self.assertLess(_frame_luma(out, at, "1080:300:0:0"), 20.0)
        self.assertGreater(_frame_luma(out, at, "1080:400:0:760"), 40.0)

        # 电影宽幅版式的标题文字层不压在实况上（实况段标题区仍是纯黑边）
        blur = vertical_export.render_vertical_highlight(
            self.ep, options={**vopts, "layout": "cinema_blur", "headline": "标题测试 TITLE"}
        )
        self.assertLess(_frame_luma(self._out(blur), blur["duration_sec"] - 1.5, "1080:100:0:350"), 17.0)

        Path(res["abs_path"]).unlink()
        film = episode_store.get_episode_state(self.ep)["velotrace_film"]
        Path(film["file"]).unlink()
        with self.assertRaisesRegex(FileNotFoundError, "找不到导入的实况文件"):
            vertical_export.render_vertical_highlight(self.ep, options=vopts)


if __name__ == "__main__":
    unittest.main()
