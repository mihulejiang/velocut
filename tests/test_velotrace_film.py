"""骑迹实况进 VeloCut 回归测试：导入、开场来源切换、渲染时替代轨迹开场、文件缺失报错（需要 ffmpeg）。"""

from __future__ import annotations

import io
import subprocess
import sys
import unittest
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import config, episode_store, renderer, velotrace_film  # noqa: E402
from tests import test_render_cache as _rc  # noqa: E402


def _make_film(path: Path, *, width: int = 180, height: int = 320, duration: float = 3.0) -> bytes:
    """合成一段竖屏、带配乐的“骑迹实况”。"""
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


@unittest.skipUnless(_rc.HAS_FFMPEG, "需要 ffmpeg")
class VelotraceFilmTests(unittest.TestCase):
    setUp = _rc.RenderCacheTests.setUp
    tearDown = _rc.RenderCacheTests.tearDown
    _save_shots = _rc.RenderCacheTests._save_shots
    _render = _rc.RenderCacheTests._render

    def _import(self, data: bytes, name: str = "velotrace-trip-30s.mp4") -> dict:
        return velotrace_film.import_film(self.ep, name, io.BytesIO(data), len(data))

    def _duration(self, res: dict) -> float:
        out = self.episodes_dir / self.ep / "03_export" / res["filename"]
        return renderer._probe_media_duration_and_audio(out)[0]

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
        with self.assertRaisesRegex(ValueError, "还没有导入骑迹实况"):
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
        self.assertIn("骑迹实况开场", log)
        self.assertEqual(self._render(hud_scale=1.0)["cache_stats"]["card_hits"], 1)

        episode_store.update_episode_settings(self.ep, intro_source="route")
        self.assertAlmostEqual(self._duration(self._render(hud_scale=1.0)), plain, delta=0.1)

    def test_missing_film_fails_instead_of_falling_back(self) -> None:
        film = self._import(_make_film(Path(self._tmp.name) / "film.mp4"))
        Path(film["file"]).unlink()
        with self.assertRaisesRegex(FileNotFoundError, "找不到导入的实况文件"):
            self._render(hud_scale=1.0)


if __name__ == "__main__":
    unittest.main()
