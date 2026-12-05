"""VeloTrace 网页直连 VeloCut 桥接接口测试：来源校验、期次 / 高光列举、下载路径校验，以及起本地服务测跨域与上传。"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import config, episode_store, velotrace_bridge  # noqa: E402

import studio_server  # noqa: E402

HAS_FFMPEG = bool(shutil.which(config.FFMPEG_BIN) or Path(config.FFMPEG_BIN).is_file())
EP_A = "2026-11-01_山路"
EP_B = "2026-11-08_环湖"
ACT = "11111111-2222-3333-4444-555555555555"
CLIP_BYTES = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 8


def _write_export(ep_dir: Path, version: int, exported_at: str, activity: str | None, clips: list[str]) -> Path:
    hdir = ep_dir / "03_export" / f"highlights-v{version}"
    hdir.mkdir(parents=True)
    for name in clips:
        (hdir / name).write_bytes(CLIP_BYTES)
    manifest = {
        "format": "velocut.highlight-clips",
        "version": 1,
        "episode_name": ep_dir.name,
        "exported_at": exported_at,
        "resolution": "1920x1080",
        "fps": 30,
        "offset_sec": 1.5,
        "offset_verified": True,
        "timezone": "Asia/Shanghai",
        "velotrace_activity_id": activity,
        "clips": [
            {"shot_id": f"S{i}", "filename": n, "duration_sec": 4.0, "recorded_at": "2026-11-01T01:00:00Z",
             "size_mb": 0.01}
            for i, n in enumerate(clips)
        ],
        "skipped": [],
    }
    (hdir / "highlights.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return hdir


class _BridgeFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.episodes_dir = root / "episodes"
        self.episodes_dir.mkdir()
        self._patches = [
            mock.patch.object(config, "EPISODES_DIR", self.episodes_dir),
            mock.patch.object(episode_store, "EPISODES_DIR", self.episodes_dir),
            mock.patch.dict(os.environ, {"VELOTRACE_URL": "https://trace.example.com:9443/app"}),
        ]
        for p in self._patches:
            p.start()
        for ep in (EP_A, EP_B):
            raw = root / f"raw-{ep}"
            raw.mkdir()
            episode_store.create_episode(name=ep, raw_dir=str(raw))
        # A 期关联了 VeloTrace 活动；清单里的活动 ID 为空，靠期次关联匹配
        episode_store.update_episode_state(EP_A, lambda s: s.update({"velotrace": {"activity_id": ACT}}))
        self.ep_a = self.episodes_dir / EP_A
        self.ep_b = self.episodes_dir / EP_B
        _write_export(self.ep_a, 1, "2026-11-02T10:00:00+08:00", None, ["VID_20261101_090000_S1.mp4"])
        _write_export(self.ep_a, 2, "2026-11-03T10:00:00+08:00", None, ["VID_20261101_090500_S2.mp4"])
        _write_export(self.ep_b, 1, "2026-11-09T10:00:00+08:00", "other-activity", ["VID_20261108_080000_S1.mp4"])
        # 无效目录：名称不合规 / 没有清单
        (self.ep_b / "03_export" / "highlights-vx").mkdir()
        (self.ep_b / "03_export" / "highlights-v9").mkdir()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()


class BridgeLogicTests(_BridgeFixture):
    def test_origin_check(self) -> None:
        ok = velotrace_bridge.is_allowed_bridge_origin
        self.assertTrue(ok("http://localhost:8080"))
        self.assertTrue(ok("http://127.0.0.1:5173"))
        self.assertTrue(ok("http://[::1]:8080"))
        self.assertTrue(ok("https://trace.example.com:9443"))
        self.assertTrue(ok("https://TRACE.example.com:9443"))
        self.assertFalse(ok("https://trace.example.com"))  # 端口不同
        self.assertFalse(ok("http://trace.example.com:9443"))  # scheme 不同
        self.assertFalse(ok("https://evil.example.com"))
        self.assertFalse(ok("http://localhost.evil.com"))
        self.assertFalse(ok("null"))
        self.assertFalse(ok(""))
        self.assertFalse(ok("file://localhost"))
        self.assertFalse(ok("http://localhost:8080/path"))
        with mock.patch.dict(os.environ, {"VELOTRACE_URL": ""}):
            self.assertFalse(ok("https://trace.example.com:9443"))
            self.assertTrue(ok("http://localhost:8080"))

    def test_list_episodes(self) -> None:
        eps = {e["name"]: e for e in velotrace_bridge.list_episodes()["episodes"]}
        self.assertEqual(set(eps), {EP_A, EP_B})
        self.assertEqual(eps[EP_A]["velotrace_activity_id"], ACT)
        self.assertEqual(eps[EP_A]["highlight_export_count"], 2)
        self.assertEqual(eps[EP_B]["highlight_export_count"], 1)
        self.assertEqual(eps[EP_B]["title"], EP_B)
        self.assertEqual(eps[EP_B]["intro_source"], "route")
        self.assertFalse(eps[EP_B]["has_film"])
        self.assertIsNone(eps[EP_B]["velotrace_activity_id"])

    def test_list_highlights_newest_first_and_filter(self) -> None:
        exports = velotrace_bridge.list_highlight_exports()["exports"]
        self.assertEqual([(e["episode"], e["name"]) for e in exports],
                         [(EP_B, "highlights-v1"), (EP_A, "highlights-v2"), (EP_A, "highlights-v1")])
        top = exports[1]
        self.assertEqual(top["count"], 1)
        self.assertTrue(top["offset_verified"])
        self.assertEqual(top["manifest"]["format"], "velocut.highlight-clips")
        f = top["files"][0]
        self.assertEqual(f["filename"], "VID_20261101_090500_S2.mp4")
        self.assertTrue(f["url"].startswith("/api/bridge/highlights/2026-11-01_%E5%B1%B1%E8%B7%AF/highlights-v2/"))
        # 期次关联匹配
        only_a = velotrace_bridge.list_highlight_exports(ACT)["exports"]
        self.assertEqual({e["episode"] for e in only_a}, {EP_A})
        # 清单内活动 ID 匹配
        only_b = velotrace_bridge.list_highlight_exports("other-activity")["exports"]
        self.assertEqual([e["episode"] for e in only_b], [EP_B])
        self.assertEqual(velotrace_bridge.list_highlight_exports("nope")["exports"], [])

    def test_resolve_highlight_file(self) -> None:
        good = velotrace_bridge.resolve_highlight_file(EP_A, "highlights-v1", "VID_20261101_090000_S1.mp4")
        self.assertTrue(good.is_file())
        # 磁盘上有但清单里没有的文件不给下载
        extra = self.ep_a / "03_export" / "highlights-v1" / "extra.mp4"
        extra.write_bytes(b"x")
        bad = [
            (EP_A, "highlights-v1", "extra.mp4"),
            (EP_A, "highlights-v1", "highlights.json"),
            (EP_A, "highlights-v1", "../highlights-v2/VID_20261101_090500_S2.mp4"),
            (EP_A, "highlights-v1", "VID_20261101_090500_S2.mp4"),
            (EP_A, "../" + EP_A, "VID_20261101_090000_S1.mp4"),
            (EP_A, "highlights-vx", "a.mp4"),
            ("..", "highlights-v1", "VID_20261101_090000_S1.mp4"),
            ("no-such-ep", "highlights-v1", "VID_20261101_090000_S1.mp4"),
        ]
        for args in bad:
            with self.assertRaises(FileNotFoundError, msg=str(args)):
                velotrace_bridge.resolve_highlight_file(*args)

    def test_manifest_with_traversal_filename_is_ignored(self) -> None:
        hdir = self.ep_b / "03_export" / "highlights-v1"
        manifest = json.loads((hdir / "highlights.json").read_text(encoding="utf-8"))
        manifest["clips"].append({"filename": "../../episode_state.json"})
        manifest["clips"].append({"filename": "/etc/passwd.mp4"})
        (hdir / "highlights.json").write_text(json.dumps(manifest), encoding="utf-8")
        exp = [e for e in velotrace_bridge.list_highlight_exports()["exports"] if e["episode"] == EP_B][0]
        self.assertEqual([f["filename"] for f in exp["files"]], ["VID_20261108_080000_S1.mp4"])
        with self.assertRaises(FileNotFoundError):
            velotrace_bridge.resolve_highlight_file(EP_B, "highlights-v1", "../../episode_state.json")


class BridgeHttpTests(_BridgeFixture):
    def setUp(self) -> None:
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), studio_server.StudioRequestHandler)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def _req(self, method: str, path: str, headers: dict | None = None, body: bytes | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
        finally:
            conn.close()

    def test_preflight_allowed_and_denied(self) -> None:
        status, h, _ = self._req("OPTIONS", "/api/bridge/highlights", {
            "Origin": "http://localhost:8080",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Private-Network": "true",
        })
        self.assertEqual(status, 204)
        self.assertEqual(h["access-control-allow-origin"], "http://localhost:8080")
        self.assertEqual(h["access-control-allow-methods"], "GET, POST, OPTIONS")
        self.assertIn("Content-Type", h["access-control-allow-headers"])
        self.assertEqual(h["access-control-max-age"], "600")
        self.assertEqual(h["access-control-allow-private-network"], "true")
        self.assertEqual(h["vary"], "Origin")

        status, h, _ = self._req("OPTIONS", "/api/bridge/highlights", {"Origin": "https://evil.example.com"})
        self.assertEqual(status, 403)
        self.assertNotIn("access-control-allow-origin", h)

    def test_status_and_cors_on_get(self) -> None:
        status, h, body = self._req("GET", "/api/bridge/status", {"Origin": "https://trace.example.com:9443"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"app": "velocut", "bridge_version": 1})
        self.assertEqual(h["access-control-allow-origin"], "https://trace.example.com:9443")
        status, h, _ = self._req("GET", "/api/bridge/status", {"Origin": "https://evil.example.com"})
        self.assertNotIn("access-control-allow-origin", h)
        # 非桥接接口不加跨域头
        status, h, _ = self._req("GET", "/api/bridge-nope", {"Origin": "http://localhost:8080"})
        self.assertNotIn("access-control-allow-origin", h)

    def test_download_range_and_traversal(self) -> None:
        exports = json.loads(self._req("GET", "/api/bridge/highlights")[2])["exports"]
        url = exports[0]["files"][0]["url"]
        status, h, body = self._req("GET", url, {"Origin": "http://localhost:8080"})
        self.assertEqual(status, 200)
        self.assertEqual(h["content-type"], "video/mp4")
        self.assertEqual(body, CLIP_BYTES)
        self.assertEqual(h["access-control-allow-origin"], "http://localhost:8080")
        status, h, body = self._req("GET", url, {"Range": "bytes=10-19"})
        self.assertEqual(status, 206)
        self.assertEqual(body, CLIP_BYTES[10:20])
        self.assertEqual(h["content-range"], f"bytes 10-19/{len(CLIP_BYTES)}")
        for bad in (
            "/api/bridge/highlights/%2E%2E/highlights-v1/VID_20261101_090000_S1.mp4",
            "/api/bridge/highlights/" + urllib_quote(EP_B) + "/highlights-v1/..%2Fhighlights.json",
            "/api/bridge/highlights/x/highlights-v1/%2E%2E%2F%2E%2E%2Fepisode_state.json",
            "/api/bridge/highlights/../../episode_state.json",
        ):
            status, _, _ = self._req("GET", bad)
            self.assertEqual(status, 404, bad)

    def test_upload_rejects_bad_origin_and_content_type(self) -> None:
        path = f"/api/bridge/episodes/{urllib_quote(EP_B)}/velotrace-film?filename=f.mp4"
        status, _, _ = self._req("POST", path, {"Origin": "https://evil.example.com",
                                                "Content-Type": "application/octet-stream"}, b"abc")
        self.assertEqual(status, 403)
        status, h, body = self._req("POST", path, {"Origin": "http://localhost:8080",
                                                   "Content-Type": "application/json"}, b"{}")
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(body))
        self.assertEqual(h["access-control-allow-origin"], "http://localhost:8080")
        status, _, _ = self._req("POST", "/api/bridge/episodes/no-such/velotrace-film?filename=f.mp4",
                                 {"Content-Type": "video/mp4"}, b"abc")
        self.assertEqual(status, 404)

    @unittest.skipUnless(HAS_FFMPEG, "需要 ffmpeg")
    def test_upload_film(self) -> None:
        film = Path(self._tmp.name) / "film.mp4"
        subprocess.run(
            [config.FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=30:duration=1.5",
             "-c:v", "libx264", "-preset", "ultrafast", str(film)],
            check=True,
        )
        data = film.read_bytes()
        path = f"/api/bridge/episodes/{urllib_quote(EP_B)}/velotrace-film?filename=trip.mp4"
        status, h, body = self._req("POST", path, {"Origin": "https://trace.example.com:9443",
                                                   "Content-Type": "video/mp4"}, data)
        self.assertEqual(status, 200, body)
        res = json.loads(body)
        self.assertTrue(res["ok"])
        self.assertEqual(res["episode"], EP_B)
        self.assertEqual(res["film"]["source_name"], "trip.mp4")
        self.assertEqual(h["access-control-allow-origin"], "https://trace.example.com:9443")
        eps = {e["name"]: e for e in velotrace_bridge.list_episodes()["episodes"]}
        self.assertTrue(eps[EP_B]["has_film"])
        self.assertEqual(eps[EP_B]["intro_source"], "velotrace_film")


def urllib_quote(text: str) -> str:
    import urllib.parse

    return urllib.parse.quote(text, safe="")


if __name__ == "__main__":
    unittest.main()
