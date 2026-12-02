"""骑迹（VeloTrace）互通回归测试：数据包解析、GPX 往返、鉴权错误与期次导入（仅依赖标准库 unittest）。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import config, episode_store, telemetry, velotrace_link

ACTIVITY_ID = "3f2a9c1e-5b7d-4e2f-9a11-0c6d8e4b7a52"
API_KEY = "test-key-not-a-secret"


def _package(**overrides: Any) -> dict[str, Any]:
    pkg: dict[str, Any] = {
        "format": "velotrace.ride-package",
        "format_version": 1,
        "web_url": f"http://velotrace.test/activity/{ACTIVITY_ID}",
        "activity": {
            "id": ACTIVITY_ID,
            "name": "流溪河 <测试> & 骑行",
            "activity_type": "ride",
            "start_time": "2026-11-28T03:15:38Z",
            "timezone": "Asia/Shanghai",
            "distance_m": 1234,
            "elevation_gain_m": 12,
        },
        "points": [
            {"time": "2026-11-28T03:15:38Z", "lat": 23.5, "lon": 113.6, "elevation_m": 40.0, "speed_mps": 5.0},
            {"time": "2026-11-28T03:15:39Z", "lat": 23.50005, "lon": 113.6, "elevation_m": 40.5, "speed_mps": 5.5,
             "heart_rate_bpm": 120, "power_w": 180, "cadence_rpm": 82},
            # 只有心率、与上一个 GPS 点相差 0.5 秒：并入最近的 GPS 点（03:15:40）
            {"time": "2026-11-28T03:15:40.500Z", "heart_rate_bpm": 125},
            {"time": "2026-11-28T03:15:41Z", "lat": 23.5001, "lon": 113.6, "elevation_m": 41.0, "speed_mps": 6.0},
            # 相差超过 1 秒的孤立心率点：丢弃，不插值
            {"time": "2026-11-28T03:15:45Z", "heart_rate_bpm": 199},
        ],
    }
    pkg.update(overrides)
    return pkg


class _FakeVeloTrace:
    """临时端口上的假骑迹服务：校验 X-API-Key，按路径返回数据包。"""

    def __init__(self, package: dict[str, Any]) -> None:
        fake = self
        self.package = package
        self.seen_keys: list[str | None] = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # noqa: D401 - 静默
                return

            def do_GET(self) -> None:
                fake.seen_keys.append(self.headers.get("X-API-Key"))
                if self.headers.get("X-API-Key") != API_KEY:
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path != f"/api/v1/activities/{ACTIVITY_ID}/ride-package":
                    self.send_response(404)
                    self.end_headers()
                    return
                body = json.dumps(fake.package).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "_FakeVeloTrace":
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2.0)


class ParseAndConvertTests(unittest.TestCase):
    def test_parse_activity_ref_accepts_id_activity_link_and_query_link(self) -> None:
        self.assertEqual(velotrace_link.parse_activity_ref(ACTIVITY_ID.upper()), ACTIVITY_ID)
        self.assertEqual(
            velotrace_link.parse_activity_ref(f"http://localhost:8080/activity/{ACTIVITY_ID}/film"), ACTIVITY_ID
        )
        self.assertEqual(
            velotrace_link.parse_activity_ref(f"http://127.0.0.1:8765/?velotrace_activity={ACTIVITY_ID}"), ACTIVITY_ID
        )
        for bad in ("", "123", "http://localhost:8080/heatmap", f"{ACTIVITY_ID}/../x"):
            with self.assertRaises(ValueError):
                velotrace_link.parse_activity_ref(bad)

    def test_validate_rejects_unknown_format_or_version(self) -> None:
        with self.assertRaises(velotrace_link.VeloTraceError):
            velotrace_link.validate_package(_package(format="other"))
        with self.assertRaises(velotrace_link.VeloTraceError):
            velotrace_link.validate_package(_package(format_version=2))

    def test_gpx_round_trips_through_the_telemetry_parser(self) -> None:
        gpx = velotrace_link.package_to_gpx(_package())
        self.assertIn("&lt;测试&gt; &amp;", gpx)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ride.gpx"
            path.write_text(gpx, encoding="utf-8")
            parsed = telemetry.parse_telemetry_file(path)
        points = parsed["points"]
        self.assertEqual(len(points), 3)
        self.assertEqual(points[0]["utc_iso"][:19], "2026-11-28T03:15:38")
        self.assertEqual((points[1]["hr"], points[1]["power"], points[1]["cadence"]), (120, 180, 82))
        self.assertAlmostEqual(points[1]["speed_kmh"], 19.8, places=1)
        self.assertEqual(points[1]["elevation_m"], 40.5)
        # 03:15:40.5 的心率并入 03:15:41 的 GPS 点；03:15:45 的孤立心率被丢弃
        self.assertEqual(points[2]["hr"], 125)
        self.assertNotIn(199, [p["hr"] for p in points])

    def test_gpx_needs_a_gps_track(self) -> None:
        pkg = _package(points=[{"time": "2026-11-28T03:15:38Z", "heart_rate_bpm": 120}])
        with self.assertRaises(velotrace_link.VeloTraceError):
            velotrace_link.package_to_gpx(pkg)


class FetchAndImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.episodes_dir = Path(self._tmp.name) / "episodes"
        self.episodes_dir.mkdir()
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

    def _env(self, url: str, key: str = API_KEY) -> Any:
        return mock.patch.dict(os.environ, {"VELOTRACE_URL": url + "/", "VELOTRACE_API_KEY": key})

    def test_status_never_exposes_the_key(self) -> None:
        with self._env("http://velotrace.test"):
            st = velotrace_link.status()
        self.assertEqual(st["base_url"], "http://velotrace.test")
        self.assertTrue(st["import_configured"])
        self.assertNotIn(API_KEY, json.dumps(st))

    def test_fetch_without_config_or_with_a_rejected_key_explains_why(self) -> None:
        with mock.patch.dict(os.environ, {"VELOTRACE_URL": "", "VELOTRACE_API_KEY": ""}):
            with self.assertRaisesRegex(velotrace_link.VeloTraceError, "未配置"):
                velotrace_link.fetch_ride_package(ACTIVITY_ID)
        with _FakeVeloTrace(_package()) as fake, self._env(fake.url, key="wrong"):
            with self.assertRaisesRegex(velotrace_link.VeloTraceError, "API Key"):
                velotrace_link.fetch_ride_package(ACTIVITY_ID)

    def test_import_writes_outside_raw_sets_telemetry_and_never_overwrites(self) -> None:
        raw_dir = Path(self._tmp.name) / "raw"
        raw_dir.mkdir()
        episode_store.create_episode(name="2026-11-28_测试", raw_dir=str(raw_dir))
        with _FakeVeloTrace(_package()) as fake, self._env(fake.url):
            first = velotrace_link.import_into_episode("2026-11-28_测试", f"{fake.url}/activity/{ACTIVITY_ID}")
            again = velotrace_link.import_into_episode("2026-11-28_测试", ACTIVITY_ID)
            fake.package = _package(activity={**_package()["activity"], "name": "改名后"})
            changed = velotrace_link.import_into_episode("2026-11-28_测试", ACTIVITY_ID)
            self.assertEqual(set(fake.seen_keys), {API_KEY})

        ep_dir = (self.episodes_dir / "2026-11-28_测试").resolve()
        gpx = Path(first["velotrace"]["gpx_file"])
        self.assertEqual(gpx.parent, ep_dir / "01_analysis" / "velotrace")
        self.assertNotIn("00_raw", gpx.parts)
        self.assertTrue(again["reused"])
        self.assertEqual(again["velotrace"]["gpx_file"], str(gpx))
        self.assertEqual(Path(changed["velotrace"]["gpx_file"]).name, gpx.stem + "-v2.gpx")
        self.assertTrue(gpx.is_file())

        state = episode_store.get_episode_state("2026-11-28_测试")
        self.assertEqual(state["telemetry_file"], changed["velotrace"]["gpx_file"])
        self.assertEqual(state["velotrace"]["activity_id"], ACTIVITY_ID)
        self.assertEqual(state["velotrace"]["web_url"], f"http://velotrace.test/activity/{ACTIVITY_ID}")
        self.assertIn("关联骑迹活动", (ep_dir / "PRODUCTION_LOG.md").read_text(encoding="utf-8"))
        self.assertEqual(list(raw_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
