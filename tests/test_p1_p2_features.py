"""P1/P2 核心质量保障回归测试：地图缺瓦片回退、多段 xfade 防截断、片头章节偏移与 QA 视觉异常自动检测。"""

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
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

import studio_server
from pipeline import (
    beat_sync,
    config,
    episode_store,
    hud_renderer,
    inspector,
    qa_publish,
    renderer,
    route_intro,
    telemetry,
)


class _LocalTestServer:
    """隔离沙箱内测 HTTP 服务，监听 127.0.0.1 随机空闲端口。"""

    def __init__(self) -> None:
        self.server = studio_server.ThreadingHTTPServer(("127.0.0.1", 0), studio_server.StudioRequestHandler)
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
    ) -> tuple[int, dict[str, Any] | str]:
        headers = {"Connection": "close"}
        raw: bytes | None = None
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
            headers["Content-Length"] = str(len(raw))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20.0)
        try:
            conn.request(method, path, body=raw, headers=headers)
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


def _write_structured_wav(out_path: Path, duration_sec: float = 40.0, sr: int = 22050) -> None:
    """生成含强拍、抒情低谷 (10-15s)、蓄力静默停顿 (22-23.4s)、爆发 (23.4-34s) 与收尾回落 (35-40s) 的合成 WAV。"""
    n = int(duration_sec * sr)
    t = np.arange(n, dtype=np.float32) / float(sr)
    # 120 BPM 脉冲底鼓 + 440Hz/220Hz 音色
    beat_env = 0.55 + 0.45 * np.maximum(0.0, np.sin(2.0 * math.pi * 2.0 * t)) ** 6
    sig = (0.65 * np.sin(2.0 * math.pi * 220.0 * t) + 0.35 * np.sin(2.0 * math.pi * 440.0 * t)) * beat_env
    amp = np.full(n, 0.45, dtype=np.float32)
    amp[(t >= 10.0) & (t < 15.0)] = 0.14  # breakdown (~-10 dB below median)
    amp[(t >= 22.0) & (t < 23.4)] = 0.02  # silent pause (~-27 dB)
    amp[(t >= 23.4) & (t < 34.0)] = 0.85  # high-energy drop burst
    amp[(t >= 35.0)] = 0.16               # natural outro energy drop
    pcm = np.clip(sig * amp * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _video_stream_md5(mp4_path: Path) -> str:
    proc = subprocess.run(
        [config.FFMPEG_BIN, "-v", "error", "-i", str(mp4_path), "-map", "0:v:0", "-c", "copy", "-f", "md5", "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"计算视频流 MD5 失败：{proc.stderr}")
    return proc.stdout.strip()


def _make_textured_dark_basemap(width: int = 320, height: int = 180) -> Image.Image:
    """构造带微妙水系/路网/山体纹理的正常暗色底图，用于视觉 QA 回归测试。"""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    wave = (
        np.sin(xx * 0.09 + yy * 0.04) * 6.5
        + np.cos(xx * 0.045 - yy * 0.11) * 5.0
        + np.sin((xx + yy) * 0.17) * 3.5
    )
    r = np.clip(20.0 + wave * 0.8, 8.0, 58.0)
    g = np.clip(26.0 + wave * 1.0, 10.0, 68.0)
    b = np.clip(36.0 + wave * 1.2, 14.0, 84.0)
    rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
    img = Image.fromarray(rgb)
    draw = ImageDraw.Draw(img)
    for gx in range(24, width, 32):
        draw.line([(gx, 0), (gx, height)], fill=(46, 58, 76), width=1)
    for gy in range(20, height, 28):
        draw.line([(0, gy), (width, gy)], fill=(42, 54, 70), width=1)
    draw.line([(20, height - 30), (width - 25, 28)], fill=(235, 130, 48), width=3)
    return img


def _generate_synthetic_clip(
    out_path: Path,
    *,
    duration_sec: float,
    width: int = 320,
    height: int = 180,
    fps: int = 24,
    freq_hz: int = 440,
) -> None:
    """使用 FFmpeg 在临时沙箱目录生成极轻量合成 MP4（视频 + 48kHz 立体声音轨）。"""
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
        f"sine=frequency={freq_hz}:sample_rate=48000:duration={duration_sec:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "-color_range",
        "tv",
        "-c:a",
        "aac",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-b:a",
        "96k",
        "-shortest",
        str(out_path),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0 or not out_path.is_file():
        raise RuntimeError(f"生成合成视频失败（rc={proc.returncode}）: {proc.stderr}")


def _probe_video(video_path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [
            config.FFPROBE_BIN,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(video_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"ffprobe 检测失败: {video_path}")
    return json.loads(proc.stdout)


class P1P2FeaturesTests(unittest.TestCase):
    """覆盖 P1/P2 新增回归测试，全部隔离在 TemporaryDirectory 沙箱中执行。"""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="velocut_test_p1p2_")
        self.sandbox = Path(self._tmpdir.name)
        self.episodes_dir = self.sandbox / "episodes"
        self.episodes_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir = self.sandbox / "raw_video"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.bgm_dir = self.sandbox / "bgm"
        self.bgm_dir.mkdir(parents=True, exist_ok=True)
        self.bgm_catalog_path = self.bgm_dir / "catalog.json"
        self.bgm_catalog_path.write_text(json.dumps({"tracks": []}, ensure_ascii=False), encoding="utf-8")

        self._patches = [
            mock.patch.object(config, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(episode_store, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(config, "BGM_DIR", self.bgm_dir),
            mock.patch.object(beat_sync, "BGM_DIR", self.bgm_dir),
            mock.patch.object(beat_sync, "CATALOG_PATH", self.bgm_catalog_path),
            mock.patch.object(renderer, "BGM_DIR", self.bgm_dir),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmpdir.cleanup()

    def test_route_intro_partial_tile_fallback_prevents_black_hole(self) -> None:
        """半数底图瓦片拉取失败时必须干净回退至离线等高线底图（basemap_used=False），绝不拼出半黑缺口。"""
        points = [
            {"lat": 30.2400 + i * 0.0022, "lon": 120.1300 + i * 0.0028}
            for i in range(24)
        ]
        tile_cache_dir = self.sandbox / "tile_cache"
        stats = {"none_count": 0, "rgb_count": 0}

        def _half_missing_tile(
            layer: str,
            tmpl: str,
            z: int,
            tx: int,
            ty: int,
            cache_dir: Path,
            **kwargs: Any,
        ) -> Image.Image | None:
            if (tx + ty) % 2 == 0:
                stats["none_count"] += 1
                return None
            stats["rgb_count"] += 1
            return Image.new("RGB", (256, 256), (48, 56, 68))

        with mock.patch.object(route_intro, "_fetch_single_tile", side_effect=_half_missing_tile):
            canvas, coords, basemap_used = route_intro._build_route_basemap(
                points,
                width=640,
                height=360,
                tile_cache_dir=tile_cache_dir,
                use_basemap=True,
            )

        self.assertGreater(stats["none_count"], 0, "测试应实际触发缺失瓦片分支")
        self.assertGreater(stats["rgb_count"], 0, "测试应同时包含成功返回的 RGB 瓦片")
        self.assertFalse(
            basemap_used,
            "部分瓦片缺失时必须回退至 fallback topo canvas（basemap_used=False），严禁输出带黑块的残缺拼接图",
        )
        self.assertEqual(canvas.size, (640, 360))
        self.assertEqual(canvas.mode, "RGB")
        self.assertEqual(len(coords), len(points))

        # 验证回退画布左右均衡且无纯黑缺块
        gray = np.asarray(canvas.convert("L"), dtype=np.float32)
        self.assertGreater(float(np.mean(gray[:, :320])), 8.0)
        self.assertGreater(float(np.mean(gray[:, 320:])), 8.0)
        fallback_jpg = self.sandbox / "fallback_basemap.jpg"
        canvas.save(fallback_jpg, format="JPEG", quality=90)
        self.assertEqual(
            qa_publish.detect_frame_visual_anomalies(
                fallback_jpg, time_sec=2.5, total_duration_sec=60.0
            ),
            [],
        )

    def test_xfade_multi_segment_no_truncation(self) -> None:
        """3 段 2.5s 合成素材经 smoothleft_0.55s + dissolve_0.50s + outro_fade_sec=0.8 拼接后无截断，时长准确约 6.45s。"""
        ep_name = "2026-11-30_xfade_regression"
        episode_store.create_episode(ep_name, str(self.raw_dir))

        clip_names = ["clip_01.mp4", "clip_02.mp4", "clip_03.mp4"]
        for idx, cname in enumerate(clip_names):
            _generate_synthetic_clip(
                self.raw_dir / cname,
                duration_sec=2.5,
                width=320,
                height=180,
                fps=24,
                freq_hz=330 + idx * 110,
            )

        shotlist = {
            "episode_name": ep_name,
            "target_fps": 24,
            "target_resolution_preview": "320x180",
            "use_hud": False,
            "shots": [
                {
                    "shot_id": "C01",
                    "filename": "clip_01.mp4",
                    "act": "Act1",
                    "start_sec": 0.0,
                    "end_sec": 2.5,
                    "n_frames": 60,
                    "transition_in": "cut",
                    "audio_group": "wind",
                },
                {
                    "shot_id": "C02",
                    "filename": "clip_02.mp4",
                    "act": "Act2",
                    "start_sec": 0.0,
                    "end_sec": 2.5,
                    "n_frames": 60,
                    "transition_in": "smoothleft_0.55s",
                    "audio_group": "wind",
                },
                {
                    "shot_id": "C03",
                    "filename": "clip_03.mp4",
                    "act": "Act3",
                    "start_sec": 0.0,
                    "end_sec": 2.5,
                    "n_frames": 60,
                    "transition_in": "dissolve_0.50s",
                    "audio_group": "wind",
                },
            ],
        }
        episode_store.save_shotlist(ep_name, shotlist)

        result = renderer.render_episode(
            ep_name,
            mode="preview",
            options={
                "use_hud": False,
                "disable_bgm": True,
                "enable_route_intro": False,
                "enable_summary_outro": False,
                "outro_fade_sec": 0.8,
                "use_cache": False,
                "encoder": "libx264",
            },
        )

        out_mp4 = Path(result["abs_path"])
        self.assertTrue(out_mp4.is_file(), f"输出成片不存在：{out_mp4}")
        self.assertGreater(out_mp4.stat().st_size, 1024)

        info = _probe_video(out_mp4)
        streams = info.get("streams", []) or []
        vs = next((s for s in streams if s.get("codec_type") == "video"), None)
        as_ = next((s for s in streams if s.get("codec_type") == "audio"), None)
        self.assertIsNotNone(vs, "输出 MP4 缺少视频流")
        self.assertIsNotNone(as_, "输出 MP4 缺少音频流")

        expected_dur = 2.5 + 2.5 + 2.5 - 0.55 - 0.50  # 6.45s
        v_dur = float(vs.get("duration") or info.get("format", {}).get("duration") or 0.0)
        a_dur = float(as_.get("duration") or 0.0)
        self.assertAlmostEqual(
            v_dur,
            expected_dur,
            delta=0.15,
            msg=f"多段 xfade 输出视频时长异常（疑似截断）：实测 {v_dur:.3f}s，期望 {expected_dur:.2f}s ± 0.15s",
        )
        self.assertAlmostEqual(
            a_dur,
            expected_dur,
            delta=0.15,
            msg=f"多段 acrossfade 输出音频时长异常：实测 {a_dur:.3f}s，期望 {expected_dur:.2f}s ± 0.15s",
        )

        # 全流解码验证：确保无损坏帧或异常截断
        dec_proc = subprocess.run(
            [config.FFMPEG_BIN, "-v", "error", "-i", str(out_mp4), "-f", "null", "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        self.assertEqual(dec_proc.returncode, 0, f"成片全流解码失败：{dec_proc.stderr}")
        self.assertEqual(dec_proc.stderr.strip(), "", f"成片解码产生错误日志：{dec_proc.stderr}")

    def test_publish_kit_offsets_chapters_for_intro_cards(self) -> None:
        """20s 成片匹配 10s 分镜（C01 Act1 0..5s, C02 Act2 5..10s）时，章节自动插入片头并偏移正片各幕时间戳。"""
        ep_name = "2026-11-30_publish_kit_offset"
        episode_store.create_episode(ep_name, str(self.raw_dir))

        shotlist = {
            "episode_name": ep_name,
            "target_fps": 24,
            "shots": [
                {
                    "shot_id": "C01",
                    "filename": "clip_a.mp4",
                    "act": "Act1",
                    "start_sec": 0.0,
                    "end_sec": 5.0,
                    "n_frames": 120,
                    "transition_in": "cut",
                },
                {
                    "shot_id": "C02",
                    "filename": "clip_b.mp4",
                    "act": "Act2",
                    "start_sec": 0.0,
                    "end_sec": 5.0,
                    "n_frames": 120,
                    "transition_in": "beat_cut",
                },
            ],
        }
        episode_store.save_shotlist(ep_name, shotlist)

        export_dir = self.episodes_dir / ep_name / "03_export"
        export_dir.mkdir(parents=True, exist_ok=True)
        dummy_mp4 = export_dir / "final-v1.mp4"
        _generate_synthetic_clip(
            dummy_mp4,
            duration_sec=20.0,
            width=160,
            height=90,
            fps=4,
            freq_hz=440,
        )

        kit = qa_publish.generate_publish_kit(ep_name, export_filename="final-v1.mp4")
        chapters = kit.get("chapters", [])
        self.assertEqual(len(chapters), 3, f"应生成 3 个章节（片头 + Act1 + Act2），实际：{chapters}")

        self.assertEqual(chapters[0]["timestamp"], "00:00")
        self.assertEqual(chapters[0]["title"], "轨迹开场与行程概览")

        self.assertEqual(chapters[1]["title"], "Act1")
        self.assertAlmostEqual(float(chapters[1]["time_sec"]), 10.0, delta=0.5)
        self.assertEqual(chapters[1]["timestamp"], "00:10")

        self.assertEqual(chapters[2]["title"], "Act2")
        self.assertAlmostEqual(float(chapters[2]["time_sec"]), 15.0, delta=0.5)
        self.assertEqual(chapters[2]["timestamp"], "00:15")

        kit_md = (export_dir / "publish_kit.md").read_text(encoding="utf-8")
        self.assertIn("`00:00` 轨迹开场与行程概览", kit_md)
        self.assertIn("`00:10` Act1", kit_md)
        self.assertIn("`00:15` Act2", kit_md)

    def test_qa_visual_anomaly_detects_missing_tile_black_block_and_black_dropout(self) -> None:
        """合成 JPEG 帧测试：正常暗底图通过；左侧 35% 纯黑缺瓦片块与中段纯黑掉帧均被精准检出。"""
        # 1. 正常带细微纹理的暗色底图 -> 零异常
        clean_img = _make_textured_dark_basemap(320, 180)
        clean_jpg = self.sandbox / "clean_dark_basemap.jpg"
        clean_img.save(clean_jpg, format="JPEG", quality=88)

        clean_anoms = qa_publish.detect_frame_visual_anomalies(
            clean_jpg, time_sec=2.5, total_duration_sec=60.0
        )
        self.assertEqual(clean_anoms, [], f"正常暗色底图不应误报异常：{clean_anoms}")

        # 2. 左侧 35% 纯黑矩形缺块 + 右侧 65% 正常纹理底图 -> 检出 missing_tile_or_black_block (error)
        broken_arr = np.asarray(clean_img, dtype=np.uint8).copy()
        cutout_w = int(round(320 * 0.35))
        broken_arr[:, :cutout_w, :] = 0
        broken_jpg = self.sandbox / "missing_tile_left35.jpg"
        Image.fromarray(broken_arr).save(broken_jpg, format="JPEG", quality=88)

        broken_anoms = qa_publish.detect_frame_visual_anomalies(
            broken_jpg, time_sec=2.5, total_duration_sec=60.0
        )
        tile_hits = [a for a in broken_anoms if a.get("type") == "missing_tile_or_black_block"]
        self.assertEqual(len(tile_hits), 1, f"应检出 1 条缺瓦片黑块异常，实际：{broken_anoms}")
        self.assertEqual(tile_hits[0]["severity"], "error")
        self.assertGreaterEqual(tile_hits[0]["metrics"]["black_area_ratio"], 0.20)
        self.assertTrue(tile_hits[0]["metrics"]["sharp_discontinuity"])

        # 中段（t > 10.0s）不触发片头地图缺瓦片检测
        mid_shadow_anoms = qa_publish.detect_frame_visual_anomalies(
            broken_jpg, time_sec=25.0, total_duration_sec=60.0
        )
        self.assertFalse(
            any(a.get("type") == "missing_tile_or_black_block" for a in mid_shadow_anoms),
            f"t > 10.0s 不应触发片头缺瓦片告警：{mid_shadow_anoms}",
        )

        # 左侧 17% 窄纯黑竖条（15% <= 宽 < 20%） -> 检出 missing_tile_or_black_block (warning)
        strip_arr = np.asarray(clean_img, dtype=np.uint8).copy()
        strip_arr[:, : int(round(320 * 0.17)), :] = 0
        strip_jpg = self.sandbox / "missing_tile_left17.jpg"
        Image.fromarray(strip_arr).save(strip_jpg, format="JPEG", quality=92)
        strip_anoms = qa_publish.detect_frame_visual_anomalies(
            strip_jpg, time_sec=2.5, total_duration_sec=60.0
        )
        strip_hits = [a for a in strip_anoms if a.get("type") == "missing_tile_or_black_block"]
        self.assertEqual(len(strip_hits), 1, f"应检出 17% 窄黑条告警：{strip_anoms}")
        self.assertEqual(strip_hits[0]["severity"], "warning")

        # 右上角 2x2（25% 面积）纯黑缺块 -> 经 4x4 网格检出 missing_tile_or_black_block (error)
        corner_arr = np.asarray(clean_img, dtype=np.uint8).copy()
        corner_arr[:90, 160:, :] = 0
        corner_jpg = self.sandbox / "missing_tile_corner25.jpg"
        Image.fromarray(corner_arr).save(corner_jpg, format="JPEG", quality=92)
        corner_anoms = qa_publish.detect_frame_visual_anomalies(
            corner_jpg, time_sec=2.5, total_duration_sec=60.0
        )
        corner_hits = [a for a in corner_anoms if a.get("type") == "missing_tile_or_black_block"]
        self.assertEqual(len(corner_hits), 1, f"应检出右上角 25% 缺瓦片黑块：{corner_anoms}")
        self.assertEqual(corner_hits[0]["severity"], "error")

        # 3. 中段纯黑掉帧（t=30s / dur=60s） -> 检出 black_frame_dropout (error)
        black_jpg = self.sandbox / "mid_black_dropout.jpg"
        Image.new("RGB", (320, 180), (0, 0, 0)).save(black_jpg, format="JPEG", quality=88)

        dropout_anoms = qa_publish.detect_frame_visual_anomalies(
            black_jpg, time_sec=30.0, total_duration_sec=60.0
        )
        dropout_hits = [a for a in dropout_anoms if a.get("type") == "black_frame_dropout"]
        self.assertEqual(len(dropout_hits), 1, f"应检出中段黑帧掉帧，实际：{dropout_anoms}")
        self.assertEqual(dropout_hits[0]["severity"], "error")

        # 渐入区间纯黑帧（t=0.5s < 0.08 * 60s）不应误报中段掉帧或缺瓦片
        fadein_anoms = qa_publish.detect_frame_visual_anomalies(
            black_jpg, time_sec=0.5, total_duration_sec=60.0
        )
        self.assertEqual(fadein_anoms, [], f"片头渐入纯黑帧不应触发误报：{fadein_anoms}")

        # 4. 严重过曝帧（> 45% 像素亮度 >= 252） -> 检出 severe_overexposure (warning)
        over_arr = np.full((180, 320, 3), 60, dtype=np.uint8)
        over_arr[:110, :, :] = 255  # 61.1% > 45%
        over_jpg = self.sandbox / "overexposed.jpg"
        Image.fromarray(over_arr).save(over_jpg, format="JPEG", quality=92)

        over_anoms = qa_publish.detect_frame_visual_anomalies(
            over_jpg, time_sec=20.0, total_duration_sec=60.0
        )
        over_hits = [a for a in over_anoms if a.get("type") == "severe_overexposure"]
        self.assertEqual(len(over_hits), 1, f"应检出严重过曝告警，实际：{over_anoms}")
        self.assertEqual(over_hits[0]["severity"], "warning")

    def test_run_video_qa_persists_visual_anomalies_and_fails_on_error(self) -> None:
        """run_video_qa 抽取片头检测帧并在存在 severity=='error' 视觉异常时写入 qa_report.json、追加 warnings 且置 passed=False。"""
        ep_name = "2026-11-30_qa_visual_e2e"
        episode_store.create_episode(ep_name, str(self.raw_dir))
        export_dir = self.episodes_dir / ep_name / "03_export"
        (export_dir / "final-v1.mp4").write_bytes(b"synthetic-mp4")

        probe_json = json.dumps(
            {
                "format": {"duration": "60.0", "bit_rate": "25000000"},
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
                        "duration": "60.0",
                        "nb_frames": "1440",
                        "bit_rate": "24000000",
                    },
                    {
                        "codec_type": "audio",
                        "codec_name": "aac",
                        "sample_rate": "48000",
                        "channels": 2,
                        "duration": "60.0",
                    },
                ],
            }
        )
        ebur_stderr = (
            "Summary:\n"
            "  Integrated loudness:\n"
            "    I:         -14.0 LUFS\n"
            "  Loudness range:\n"
            "    LRA:         6.2 LU\n"
            "  True peak:\n"
            "    Peak:       -1.30 dBFS\n"
        )

        clean_img = _make_textured_dark_basemap(320, 180)
        broken_arr = np.asarray(clean_img, dtype=np.uint8).copy()
        broken_arr[:, : int(round(320 * 0.35)), :] = 0
        broken_img = Image.fromarray(broken_arr)

        over_arr = np.full((180, 320, 3), 50, dtype=np.uint8)
        over_arr[:110, :, :] = 255
        over_img = Image.fromarray(over_arr)

        def _run_with_mode(scenario: str) -> dict[str, Any]:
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
                    if scenario == "broken_intro" and out_jpg.name.startswith("qa_intro_"):
                        broken_img.save(out_jpg, format="JPEG", quality=88)
                    elif scenario == "overexposed_mid" and out_jpg.name.startswith("qa_03_"):
                        over_img.save(out_jpg, format="JPEG", quality=92)
                    else:
                        clean_img.save(out_jpg, format="JPEG", quality=88)
                    proc.stdout = ""
                    proc.stderr = ""
                return proc

            with mock.patch.object(qa_publish.subprocess, "run", side_effect=_fake_run):
                return qa_publish.run_video_qa(ep_name, "final-v1.mp4")

        rep_broken = _run_with_mode("broken_intro")
        self.assertFalse(rep_broken["passed"], "片头缺瓦片黑块 error 必须令 QA passed=False")
        self.assertTrue(
            any(a.get("type") == "missing_tile_or_black_block" and a.get("severity") == "error" for a in rep_broken["visual_anomalies"]),
            f"visual_anomalies 应包含缺瓦片 error：{rep_broken['visual_anomalies']}",
        )
        self.assertTrue(
            any("缺瓦片" in w or "黑块" in w for w in rep_broken["warnings"]),
            f"error 级别视觉异常应追加至 warnings：{rep_broken['warnings']}",
        )
        self.assertTrue(
            any(f.get("name", "").startswith("qa_intro_") for f in rep_broken["qa_frames"]),
            f"应抽取片头早期检测帧：{rep_broken['qa_frames']}",
        )
        persisted = json.loads(
            (self.episodes_dir / ep_name / "02_work" / "qa_final_v1" / "qa_report.json").read_text(encoding="utf-8")
        )
        self.assertEqual(persisted["visual_anomalies"], rep_broken["visual_anomalies"])

        # 仅有 warning 级严重过曝时，记录在 visual_anomalies 中且不阻塞 passed
        rep_warn = _run_with_mode("overexposed_mid")
        self.assertTrue(rep_warn["passed"], f"仅 warning 级过曝不应阻塞 passed，warnings: {rep_warn['warnings']}")
        self.assertTrue(
            any(a.get("type") == "severe_overexposure" and a.get("severity") == "warning" for a in rep_warn["visual_anomalies"]),
            f"应记录过曝 warning：{rep_warn['visual_anomalies']}",
        )

    def test_hud_scale_all_five_themes_landscape_and_vertical(self) -> None:
        """全 5 套 HUD 皮肤在横屏 1280x720 与竖屏 1080x1920 下均统一响应 hud_scale（单调放大、零裁剪越界）与 hud_opacity。"""
        sample = {
            "speed_kmh": 37.6,
            "grade_pct": 2.4,
            "distance_km": 18.4,
            "elevation_m": 245.0,
            "hr": 156,
            "cadence": 91,
            "power": 248,
            "lat": 23.62,
            "lon": 113.78,
        }
        route_coords = [(23.60 + i * 0.002, 113.75 + math.sin(i * 0.3) * 0.01) for i in range(40)]
        elev_series = [180.0 + i * 2.5 for i in range(40)]
        themes = ["safa_minimal", "velon_peloton", "norcal_crit", "alpine_arc", "vertical_pill"]

        for theme in themes:
            w, h = (1080, 1920) if theme == "vertical_pill" else (1280, 720)
            img_small = hud_renderer.render_hud_frame_image(
                sample, route_coords, 0.45, w, h, hud_style=theme, elev_series=elev_series, hud_scale=0.85, hud_opacity=0.75
            )
            img_large = hud_renderer.render_hud_frame_image(
                sample, route_coords, 0.45, w, h, hud_style=theme, elev_series=elev_series, hud_scale=1.40, hud_opacity=0.75
            )
            self.assertEqual(img_small.size, (w, h))
            self.assertEqual(img_large.size, (w, h))
            a_small = np.asarray(img_small, dtype=np.uint8)[:, :, 3]
            a_large = np.asarray(img_large, dtype=np.uint8)[:, :, 3]
            self.assertLessEqual(int(a_large.max()), int(round(255 * 0.78)), f"{theme} opacity 未生效")
            self.assertGreater(
                int((a_large > 10).sum()),
                int((a_small > 10).sum()),
                f"{theme} 在 hud_scale=1.40 下的有效像素面积应严格大于 0.85",
            )

    def test_auto_estimate_hud_offset_and_http_endpoint(self) -> None:
        """P0-3：码表特写抽取 + 运动/速度互相关自动预估偏移，经 HTTP 落盘且不绕过双点校验红线。"""
        ep_name = "2026-11-30_hud_assist_api"
        episode_store.create_episode(ep_name, str(self.raw_dir))
        ep_dir = self.episodes_dir / ep_name
        analysis_dir = ep_dir / "01_analysis"

        # 构造前 5s 静止、后 7s 剧烈运动的 12s 视频
        clip_path = self.raw_dir / "VID_001.mp4"
        cmd = [
            config.FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0x283038:s=320x180:r=10:d=5",
            "-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=7",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(clip_path),
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

        # 视频 creation_time=10:00:20Z；在 video t=5s（UTC 10:00:25）起动；遥测在 t=39s（UTC 10:00:39）起动 -> 真实偏移 +14s
        inv = {
            "episode_config": {"raw_dir": str(self.raw_dir), "clip_count": 1, "total_duration_sec": 12.0},
            "clips": [
                {
                    "id": "001",
                    "filename": "VID_001.mp4",
                    "abs_path": str(clip_path),
                    "duration_sec": 12.0,
                    "width": 320,
                    "height": 180,
                    "creation_time": "2026-11-30T10:00:20Z",
                }
            ],
        }
        (analysis_dir / "media_inventory.json").write_text(json.dumps(inv), encoding="utf-8")

        pts = []
        base_epoch = 1796032800.0  # 2026-11-30T10:00:00Z
        for sec in range(0, 65):
            spd = 0.0 if sec < 39 else min(36.0, (sec - 38) * 6.0)
            pts.append(
                {
                    "t_rel_sec": float(sec),
                    "epoch_sec": base_epoch + sec,
                    "timestamp": f"2026-11-30T10:{sec // 60:02d}:{sec % 60:02d}Z",
                    "speed_kmh": round(spd, 2),
                    "distance_km": round(max(0, sec - 38) * 0.01, 3),
                    "elevation_m": 120.0,
                    "grade_pct": 0.5,
                    "hr": 135,
                    "lat": 23.62,
                    "lon": 113.78,
                }
            )
        (analysis_dir / "telemetry_points.json").write_text(json.dumps({"points": pts}), encoding="utf-8")

        with _LocalTestServer() as srv:
            status, payload = srv.request("POST", f"/api/episodes/{ep_name}/hud/auto-sync-preview", {})
            self.assertEqual(status, 200, payload)
            assist = payload["hud_sync_assist"]
            self.assertIn(assist["confidence"], ("high", "medium"))
            self.assertAlmostEqual(float(assist["suggested_offset_sec"]), 14.0, delta=2.0)
            self.assertEqual(len(assist["clips"]), 1)
            crop_rel = assist["clips"][0]["crop_rel_path"]
            self.assertTrue(crop_rel)
            crop_abs = (config.WORKSPACE_ROOT / crop_rel) if not Path(crop_rel).is_absolute() else Path(crop_rel)
            if not crop_abs.is_file():
                crop_abs = self.episodes_dir / ep_name / "02_work" / "hud_sync_check" / Path(crop_rel).name
            self.assertTrue(crop_abs.is_file(), f"码表放大图未落盘: {crop_rel}")
            with Image.open(crop_abs) as cim:
                self.assertEqual(cim.size, (640, 640))
            self.assertGreaterEqual(len(assist["clips"][0]["offset_table"]), 5)
            # 确认未绕过双点校验红线
            self.assertFalse((analysis_dir / "hud_sync_verified.json").exists())

            st_det, det = srv.request("GET", f"/api/episodes/{ep_name}")
            self.assertEqual(st_det, 200)
            self.assertIsNotNone(det.get("hud_sync_assist"))

    def test_beat_sync_structure_and_duration_bounds_api(self) -> None:
        """P1-4a：BGM 抒情段/静默停顿/自然收尾检测，及强拍对齐支持 min/max 总时长区间收敛。"""
        ep_name = "2026-11-30_beat_bounds"
        episode_store.create_episode(ep_name, str(self.raw_dir))
        wav_path = self.bgm_dir / "structured_demo.wav"
        _write_structured_wav(wav_path, duration_sec=40.0)

        beats = beat_sync.analyze_bgm_beats(wav_path, target_duration_sec=36.0)
        self.assertGreaterEqual(len(beats.get("breakdowns", [])), 1, f"应检出 10-15s 抒情低谷: {beats}")
        self.assertGreaterEqual(len(beats.get("silent_pauses", [])), 1, f"应检出 22-23.4s 蓄力停顿: {beats}")
        self.assertIsNotNone(beats.get("natural_outro_sec"), "应检出自然收尾回落时间点")

        ep_dir = self.episodes_dir / ep_name
        (ep_dir / "01_analysis" / "media_inventory.json").write_text(
            json.dumps(
                {
                    "clips": [
                        {"id": "001", "filename": "clip_a.mp4", "duration_sec": 30.0},
                        {"id": "002", "filename": "clip_b.mp4", "duration_sec": 30.0},
                        {"id": "003", "filename": "clip_c.mp4", "duration_sec": 30.0},
                    ]
                }
            ),
            encoding="utf-8",
        )
        episode_store.save_shotlist(
            ep_name,
            {
                "episode_name": ep_name,
                "target_fps": 24,
                "shots": [
                    {"shot_id": "C01", "act": "Act1", "filename": "clip_a.mp4", "start_sec": 0.0, "end_sec": 4.0, "speed": 1.0, "digital_nd": False},
                    {"shot_id": "C02", "act": "Act2", "filename": "clip_b.mp4", "start_sec": 0.0, "end_sec": 4.0, "speed": 1.0, "digital_nd": False},
                    {"shot_id": "C03", "act": "Act3", "filename": "clip_c.mp4", "start_sec": 0.0, "end_sec": 4.0, "speed": 1.0, "digital_nd": False},
                ],
            },
        )

        with _LocalTestServer() as srv:
            status, payload = srv.request(
                "POST",
                f"/api/episodes/{ep_name}/shotlist/align-beats",
                {
                    "bgm_filename": "structured_demo.wav",
                    "lock_climax_to_drop": False,
                    "min_duration_sec": 18.0,
                    "max_duration_sec": 24.0,
                },
            )
            self.assertEqual(status, 200, payload)
            dbr = payload["duration_bounds_report"]
            self.assertTrue(dbr["satisfied"], dbr)
            self.assertGreaterEqual(dbr["actual_total_sec"], 18.0)
            self.assertLessEqual(dbr["actual_total_sec"], 24.0)
            for s in payload["shotlist"]["shots"]:
                self.assertEqual(s["speed"], 1.0)
                self.assertFalse(s.get("digital_nd", False))

    def test_remux_episode_audio_lossless_copy_and_http_endpoint(self) -> None:
        """P1-4b：POST /audio/remux 实现 -c:v copy 视频流位级无损直拷与版本严格递增。"""
        ep_name = "2026-11-30_audio_remux"
        episode_store.create_episode(ep_name, str(self.raw_dir))
        export_dir = self.episodes_dir / ep_name / "03_export"
        src_mp4 = export_dir / "preview-v1.mp4"
        _generate_synthetic_clip(src_mp4, duration_sec=3.0, width=320, height=180, fps=24, freq_hz=440)
        src_md5 = _video_stream_md5(src_mp4)
        src_bytes = src_mp4.read_bytes()

        bgm_wav = self.bgm_dir / "remux_track.wav"
        _write_structured_wav(bgm_wav, duration_sec=10.0)

        config.save_json(self.bgm_catalog_path, {"tracks": [{
            "filename": bgm_wav.name, "title": "换曲目标", "artist": "作者 B", "license": "CC BY 4.0",
            "attribution": "换曲目标 by 作者 B (CC BY 4.0)",
        }]})
        episode_store.update_gate_status(ep_name, "gate_2_preview", "approved", version=src_mp4.name)
        episode_store.save_shotlist(ep_name, {"shots": [], "bgm": {"file": "old.wav", "track": "旧曲"}})
        dry = self.episodes_dir / ep_name / "02_work" / "segments_preview_v1" / "ambient_mix.wav"
        dry.parent.mkdir()
        _write_structured_wav(dry, duration_sec=3.0)

        with _LocalTestServer() as srv:
            status, payload = srv.request(
                "POST",
                f"/api/episodes/{ep_name}/audio/remux",
                {"source_export": "preview-v1.mp4", "bgm_filename": "remux_track.wav", "bgm_auto_level": True},
            )
            self.assertEqual(status, 201, payload)
            remux = payload["remux"]
            self.assertEqual(remux["filename"], "preview-v2.mp4")
            self.assertTrue(remux["video_stream_copied"])
            out_v2 = export_dir / "preview-v2.mp4"
            self.assertTrue(out_v2.is_file())
            self.assertEqual(_video_stream_md5(out_v2), src_md5, "视频流必须为 bit-for-bit 无损拷贝")
            self.assertEqual(src_mp4.read_bytes(), src_bytes, "源文件 preview-v1.mp4 绝不可被修改或覆盖")

            # 再测试纯破风无 BGM 版 -> 递增至 preview-v3.mp4
            st2, p2 = srv.request(
                "POST",
                f"/api/episodes/{ep_name}/audio/remux",
                {"source_export": "preview-v1.mp4", "disable_bgm": True},
            )
            self.assertEqual(st2, 201, p2)
            self.assertEqual(p2["remux"]["filename"], "preview-v3.mp4")
            self.assertTrue(p2["remux"]["disable_bgm"])

        gate = episode_store.get_episode_state(ep_name)["gates"]["gate_2_preview"]
        self.assertEqual((gate["version"], gate["status"]), ("preview-v3.mp4", "pending_review"))
        self.assertEqual(gate["approved_versions"], ["preview-v1.mp4"])
        kit = qa_publish.generate_publish_kit(ep_name, "preview-v2.mp4")
        self.assertEqual(kit["music_credit"]["track"], "换曲目标")
        self.assertEqual(kit["music_credit"]["attribution_text"], "换曲目标 by 作者 B (CC BY 4.0)")
        kit = qa_publish.generate_publish_kit(ep_name, "preview-v3.mp4")
        self.assertEqual(kit["music_credit"]["track"], "未添加 BGM")

        # Earlier installations only kept the last remux in state and every remux in the production log.
        state = episode_store.get_episode_state(ep_name)
        state.pop("export_music")
        episode_store.save_episode_state(ep_name, state)
        self.assertEqual(qa_publish.generate_publish_kit(ep_name, "preview-v2.mp4")["music_credit"]["track"], "换曲目标")
        self.assertEqual(qa_publish.generate_publish_kit(ep_name, "preview-v3.mp4")["music_credit"]["track"], "未添加 BGM")

    def test_vertical_preview_remux_returns_to_review(self) -> None:
        ep = "vertical_review"
        episode_store.create_episode(ep, str(self.raw_dir), video_mode="vertical_sprint")
        ep_dir = self.episodes_dir / ep
        original = ep_dir / "03_export" / "vertical-v1.mp4"
        _generate_synthetic_clip(original, duration_sec=2, width=180, height=320)
        dry = ep_dir / "02_work" / "segments_vertical_v1" / "ambient_v.wav"
        dry.parent.mkdir()
        _write_structured_wav(dry, duration_sec=2)
        episode_store.update_episode_state(ep, lambda state: episode_store.record_preview_ready(state, original.name))
        episode_store.update_gate_status(ep, "preview", "approved", version=original.name)
        with _LocalTestServer() as srv:
            status, data = srv.request("POST", f"/api/episodes/{ep}/audio/remux",
                                       {"source_export": original.name, "disable_bgm": True})
        self.assertEqual(status, 201, data)
        new_name = data["remux"]["filename"]
        self.assertEqual(new_name, "vertical-v2.mp4")
        self.assertEqual(_video_stream_md5(original), _video_stream_md5(original.with_name(new_name)))
        gate = episode_store.get_episode_state(ep)["gates"]["gate_2_preview"]
        self.assertEqual((gate["version"], gate["status"]), (new_name, "pending_review"))
        self.assertEqual(gate["approved_versions"], [original.name])
        self.assertTrue(next(item for item in qa_publish.plan_export_cleanup(ep)["items"]
                             if item["filename"] == original.name)["protected"])
        with self.assertRaisesRegex(ValueError, "当前待审预览"):
            episode_store.update_gate_status(ep, "preview", "approved", version=original.name)
        episode_store.update_gate_status(ep, "preview", "approved", version=new_name)

    def test_unknown_mixed_audio_cannot_be_reused_as_a_dry_stem(self) -> None:
        ep = "unknown_mix"
        episode_store.create_episode(ep, str(self.raw_dir))
        ep_dir = self.episodes_dir / ep
        src = ep_dir / "03_export" / "preview-v1.mp4"
        _generate_synthetic_clip(src, duration_sec=2, freq_hz=1620)
        prior_stem = ep_dir / "02_work" / "remux_preview_v1" / "source_audio.wav"
        prior_stem.parent.mkdir()
        _write_structured_wav(prior_stem, duration_sec=2)
        track = self.bgm_dir / "replacement.wav"
        _write_structured_wav(track, duration_sec=2)
        with _LocalTestServer() as srv:
            path = f"/api/episodes/{ep}/audio/remux"
            for provenance in (None, "source_export_audio"):
                if provenance:
                    episode_store.update_episode_state(ep, lambda s: s.update(last_audio_remux={
                        "export_filename": src.name, "bgm_filename": None, "ambient_source": provenance,
                    }))
                for options in ({"disable_bgm": True}, {"bgm_filename": track.name}):
                    with self.subTest(provenance=provenance, options=options):
                        status, data = srv.request("POST", path, {"source_export": src.name, **options})
                        self.assertEqual(status, 400, data)
                        self.assertIn("干声", data["error"])
            self.assertEqual(list(src.parent.glob("*.mp4")), [src])
            self.assertFalse((prior_stem.parent.parent / "remux_preview_v2").exists())
            self.assertEqual(qa_publish.generate_publish_kit(ep, src.name)["music_credit"]["track"], "原混音配乐待核实")

            # A native render whose record confirms no BGM can safely supply its encoded audio.
            prior_stem.unlink()
            episode_store.update_episode_state(ep, lambda state: episode_store.record_export_music(state, src.name, None, {}))
            status, data = srv.request("POST", path, {"source_export": src.name, "bgm_filename": track.name})
            self.assertEqual(status, 201, data)
            self.assertEqual(data["remux"]["ambient_source"], "verified_source_export_audio")
            # Old source_export_audio markers remain uncertain; new receipts attest the extracted audio.
            episode_store.update_episode_state(ep, lambda state: state.pop("export_music"))
            saved = episode_store.get_episode_state(ep)
            self.assertNotIn("inherited_audio", episode_store.get_export_music(ep_dir, saved, data["remux"]["filename"]))
            status, clean = srv.request("POST", path, {"source_export": data["remux"]["filename"], "disable_bgm": True})
            self.assertEqual(status, 201, clean)
            self.assertEqual(clean["remux"]["ambient_source"], "cached_ambient_stem")

    def test_external_music_with_blank_title_credits_its_filename(self) -> None:
        ep = "external_track"
        episode_store.create_episode(ep, str(self.raw_dir))
        ep_dir = self.episodes_dir / ep
        src = ep_dir / "03_export" / "preview-v1.mp4"
        _generate_synthetic_clip(src, duration_sec=2)
        episode_store.update_episode_state(ep, lambda state: episode_store.record_export_music(state, src.name, None, {}))
        track = self.sandbox / "outside-catalog.wav"
        _write_structured_wav(track, duration_sec=2)
        bgm = {"file": str(track), "track": "  ", "artist": "合成测试作者", "license": "CC BY 4.0"}
        episode_store.save_shotlist(ep, {"shots": [], "bgm": bgm})
        # The external recording shares a basename with a different catalog recording.
        (self.bgm_dir / track.name).write_bytes(b"not a valid audio stream")
        config.save_json(self.bgm_catalog_path, {"tracks": [{"filename": track.name, "title": "另一首歌", "artist": "另一作者", "license": "CC0"}]})
        result = renderer.remux_episode_audio(ep, src.name, bgm_filename=str(track))
        name = result["filename"]
        music = episode_store.get_episode_state(ep)["export_music"][name]
        self.assertEqual(music["track"], track.name)
        for title in (track.name, "", None):
            with self.subTest(title=title):
                episode_store.update_episode_state(ep, lambda state: state["export_music"][name].update(track=title))
                credit = qa_publish.generate_publish_kit(ep, name)["music_credit"]
                self.assertEqual((credit["track"], credit["artist"], credit["license"]),
                                 (track.name, bgm["artist"], bgm["license"]))
                self.assertTrue(credit["attribution_required"])
                self.assertIn(track.name, credit["attribution_text"])
                self.assertIn(bgm["artist"], credit["attribution_text"])

    def test_music_only_versions_can_change_music_again_via_api(self) -> None:
        ep = "music_only"
        episode_store.create_episode(ep, str(self.raw_dir))
        ep_dir = self.episodes_dir / ep
        export = ep_dir / "03_export"
        raw = self.sandbox / "raw.mp4"
        _generate_synthetic_clip(raw, duration_sec=2)
        silent = export / "preview-v1.mp4"
        subprocess.run([config.FFMPEG_BIN, "-loglevel", "error", "-i", str(raw), "-an", "-c:v", "copy", str(silent)], check=True)
        for name, tone in (("first.wav", 330), ("second.wav", 980)):
            subprocess.run([config.FFMPEG_BIN, "-loglevel", "error", "-f", "lavfi", "-i",
                            f"sine=frequency={tone}:duration=2", str(self.bgm_dir / name)], check=True)
        with _LocalTestServer() as srv:
            endpoint = f"/api/episodes/{ep}/audio/remux"
            first, second = "preview-v2.mp4", "preview-v3.mp4"
            status, data = srv.request("POST", endpoint, {"source_export": silent.name, "bgm_filename": "first.wav"})
            self.assertEqual(status, 201, data)
            self.assertEqual(data["remux"]["ambient_source"], "none")
            # Exercise the older on-disk log as the only provenance, as well as a new receipt.
            def remove_receipts(state):
                state.pop("export_ambient_sources")
                state.pop("last_audio_remux")
            episode_store.update_episode_state(ep, remove_receipts)
            status, data = srv.request("POST", endpoint, {"source_export": first, "bgm_filename": "second.wav"})
            self.assertEqual(status, 201, data)
            self.assertEqual((data["remux"]["filename"], data["remux"]["ambient_source"]), (second, "none"))
            pcm = subprocess.check_output([config.FFMPEG_BIN, "-loglevel", "error", "-i", str(export / second),
                                          "-ss", "0.4", "-t", "0.5", "-ar", "8000", "-ac", "1", "-f", "f32le", "-"])
            samples = np.frombuffer(pcm, dtype="<f4")
            spectrum = np.abs(np.fft.rfft(samples))
            frequencies = np.fft.rfftfreq(len(samples), d=1 / 8000)
            self.assertAlmostEqual(float(frequencies[spectrum.argmax()]), 980, delta=3)
            self.assertLess(float(spectrum[np.abs(frequencies - 330) <= 3].max()), float(spectrum.max()) / 100)
            status, data = srv.request("POST", endpoint, {"source_export": second, "bgm_filename": "first.wav"})
            self.assertEqual(status, 201, data)
            self.assertEqual(_video_stream_md5(export / data["remux"]["filename"]), _video_stream_md5(silent))

    def test_reused_legacy_filename_cannot_take_the_wrong_producers_dry_stem(self) -> None:
        ep = "reused"
        episode_store.create_episode(ep, str(self.raw_dir))
        ep_dir = self.episodes_dir / ep
        src = ep_dir / "03_export" / "final-v2.mp4"
        _generate_synthetic_clip(src, duration_sec=2)
        stem = ep_dir / "02_work" / "remux_final_v2" / "ambient_mix.wav"
        stem.parent.mkdir()
        _write_structured_wav(stem, duration_sec=2)
        stale = ep_dir / "02_work" / "segments_final_v2" / "ambient_mix.wav"
        stale.parent.mkdir()
        _write_structured_wav(stale, duration_sec=4)
        episode_store.append_production_log(ep, f"音频无损重封装 `{src.name}`",
            "- **新音轨配置**：`music.wav`\n- **环境音来源**：`cached_ambient_stem`")
        result = renderer.remux_episode_audio(ep, src.name, disable_bgm=True)
        copied = ep_dir / "02_work" / "remux_final_v3" / "ambient_mix.wav"
        self.assertEqual(result["filename"], "final-v3.mp4")
        self.assertEqual(copied.read_bytes(), stem.read_bytes())

    def test_clip_curation_scores_and_http_endpoint(self) -> None:
        """P1-5：POST /media/curation-scores 综合遥测速度、风噪与接触表地平线/曝光给出高光与略过分级。"""
        ep_name = "2026-11-30_curation_api"
        episode_store.create_episode(ep_name, str(self.raw_dir))
        analysis_dir = self.episodes_dir / ep_name / "01_analysis"
        cs_dir = analysis_dir / "contact_sheets"
        cs_dir.mkdir(parents=True, exist_ok=True)

        # 高光片段接触表：清晰水平地平线纹理
        good_cs = _make_textured_dark_basemap(640, 360)
        good_cs.save(cs_dir / "clip_001.jpg", format="JPEG", quality=90)
        # 差片段接触表：全黑欠曝
        bad_cs = Image.new("RGB", (640, 360), (2, 2, 2))
        bad_cs.save(cs_dir / "clip_002.jpg", format="JPEG", quality=90)

        (analysis_dir / "media_inventory.json").write_text(
            json.dumps(
                {
                    "clips": [
                        {"id": "001", "filename": "VID_001.mp4", "duration_sec": 20.0, "creation_time": "2026-11-30T10:00:00Z"},
                        {"id": "002", "filename": "VID_002.mp4", "duration_sec": 2.5, "creation_time": "2026-11-30T10:01:00Z"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        (analysis_dir / "activity_metrics.json").write_text(
            json.dumps(
                {
                    "clips": {
                        "001": {
                            "filename": "VID_001.mp4",
                            "duration_sec": 20.0,
                            "audio": {"summary": {"clean_audio_windows": 5, "heavy_wind_windows": 0, "window_count": 6}},
                            "visual_motion": {"summary": {"mean_visual_diff": 28.0}},
                        },
                        "002": {
                            "filename": "VID_002.mp4",
                            "duration_sec": 2.5,
                            "audio": {"summary": {"clean_audio_windows": 0, "heavy_wind_windows": 2, "window_count": 2}},
                            "visual_motion": {"summary": {"mean_visual_diff": 2.0}},
                        },
                    }
                }
            ),
            encoding="utf-8",
        )

        with _LocalTestServer() as srv:
            status, payload = srv.request("POST", f"/api/episodes/{ep_name}/media/curation-scores", {})
            self.assertEqual(status, 200, payload)
            cur = payload["clip_curation"]
            self.assertEqual(cur["clip_count"], 2)
            by_id = cur["per_clip_map"]
            self.assertEqual(by_id["001"]["curation_tier"], "highlight")
            self.assertEqual(by_id["002"]["curation_tier"], "skip_suggested")
            self.assertGreater(by_id["001"]["score"], by_id["002"]["score"])
            self.assertTrue((analysis_dir / "clip_curation.json").is_file())

            st_det, det = srv.request("GET", f"/api/episodes/{ep_name}")
            self.assertEqual(st_det, 200)
            self.assertIsNotNone(det.get("clip_curation"))


if __name__ == "__main__":
    unittest.main()
