"""桌面版改造：数据目录分离、实例登记、跨平台编码器 / 字体 / 回收站。"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import config, desktop_registry, qa_publish, velotrace_link  # noqa: E402


class EnsureWorkspaceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.res = self.tmp / "res"
        self.data = self.tmp / "data"
        (self.res / "presets").mkdir(parents=True)
        (self.res / "assets" / "bgm").mkdir(parents=True)
        (self.res / "presets" / "color_grades.json").write_text('{"v": "bundled"}', encoding="utf-8")
        (self.res / "presets" / ".hidden").write_text("x", encoding="utf-8")
        (self.res / "assets" / "bgm" / "catalog.json").write_text("{}", encoding="utf-8")
        self.patches = [
            mock.patch.object(config, "RESOURCE_ROOT", self.res),
            mock.patch.object(config, "WORKSPACE_ROOT", self.data),
            mock.patch.object(config, "EPISODES_DIR", self.data / "episodes"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self) -> None:
        for p in self.patches:
            p.stop()

    def test_seeds_missing_files_and_keeps_user_edits(self) -> None:
        copied = config.ensure_workspace()
        self.assertEqual(sorted(copied), ["assets/bgm/catalog.json", "presets/color_grades.json"])
        self.assertTrue((self.data / "episodes").is_dir())
        self.assertFalse((self.data / "presets" / ".hidden").exists())

        (self.data / "presets" / "color_grades.json").write_text('{"v": "user"}', encoding="utf-8")
        self.assertEqual(config.ensure_workspace(), [])
        self.assertEqual(json.loads((self.data / "presets" / "color_grades.json").read_text())["v"], "user")

    def test_noop_when_data_dir_is_resource_dir(self) -> None:
        with mock.patch.object(config, "WORKSPACE_ROOT", self.res):
            self.assertEqual(config.ensure_workspace(), [])


class LoadEnvFileTest(unittest.TestCase):
    def test_parses_and_does_not_override(self) -> None:
        tmp = Path(tempfile.mkdtemp()) / ".env"
        tmp.write_text(
            "# comment\nVELO_T_A=1\nexport VELO_T_B='two words'\nVELO_T_C=keep\nbad-key=x\n", encoding="utf-8"
        )
        with mock.patch.dict(os.environ, {"VELO_T_C": "env"}, clear=False):
            loaded = config.load_env_file(tmp)
            self.assertEqual(sorted(loaded), ["VELO_T_A", "VELO_T_B"])
            self.assertEqual(os.environ["VELO_T_B"], "two words")
            self.assertEqual(os.environ["VELO_T_C"], "env")
            os.environ.pop("VELO_T_A", None)
            os.environ.pop("VELO_T_B", None)


class EncoderSelectionTest(unittest.TestCase):
    def test_priority_and_fallback(self) -> None:
        self.assertEqual(config.preferred_h264_hw_encoder(["hevc_videotoolbox", "h264_videotoolbox"]), "h264_videotoolbox")
        self.assertEqual(config.preferred_h264_hw_encoder(["h264_amf", "h264_qsv"]), "h264_qsv")
        self.assertIsNone(config.preferred_h264_hw_encoder(["hevc_videotoolbox"]))
        self.assertIsNone(config.preferred_h264_hw_encoder(None))

    def test_args_keep_videotoolbox_unchanged(self) -> None:
        self.assertEqual(
            config.h264_hw_args("h264_videotoolbox", "18M"),
            ["-c:v", "h264_videotoolbox", "-b:v", "18M", "-profile:v", "high"],
        )
        self.assertEqual(config.h264_hw_args("h264_videotoolbox", "3M", profile_high=False), ["-c:v", "h264_videotoolbox", "-b:v", "3M"])
        self.assertEqual(config.h264_hw_args("h264_nvenc", "18M")[-2:], ["-pix_fmt", "yuv420p"])

    def test_non_videotoolbox_requires_trial_encode(self) -> None:
        config._HW_TRIAL_CACHE.clear()
        with mock.patch.object(config.subprocess, "run", return_value=types.SimpleNamespace(returncode=1)) as run:
            self.assertFalse(config._hw_encoder_works("h264_nvenc"))
            self.assertFalse(config._hw_encoder_works("h264_nvenc"))
            self.assertEqual(run.call_count, 1)
        self.assertTrue(config._hw_encoder_works("h264_videotoolbox"))
        config._HW_TRIAL_CACHE.clear()


class FontCandidatesTest(unittest.TestCase):
    def test_bundled_fonts_first_and_windows_paths(self) -> None:
        with mock.patch.object(config.os, "name", "nt"), mock.patch.dict(os.environ, {"WINDIR": "C:\\Windows"}):
            cands = config.system_font_candidates("cjk")
        self.assertTrue(cands[0].startswith(str(config.RESOURCE_ROOT / "fonts")))
        self.assertTrue(any("msyh.ttc" in c and "Windows" in c for c in cands))
        self.assertTrue(config.system_font_candidates("unknown-role"))


class SystemTrashTest(unittest.TestCase):
    def test_uses_send2trash_when_no_trash_dir(self) -> None:
        calls: list[str] = []
        fake = types.ModuleType("send2trash")
        fake.send2trash = lambda p: calls.append(p)  # type: ignore[attr-defined]
        with mock.patch.dict(sys.modules, {"send2trash": fake}):
            qa_publish._send_to_system_trash(Path("/tmp/x.mp4"))
        self.assertEqual(calls, ["/tmp/x.mp4"])

    def test_macos_uses_osascript_finder_fallback_when_send2trash_missing(self) -> None:
        fake_res = types.SimpleNamespace(returncode=0, stdout="", stderr="")
        with mock.patch.dict(sys.modules, {"send2trash": None}), mock.patch.object(
            qa_publish.sys, "platform", "darwin"
        ), mock.patch.object(qa_publish.subprocess, "run", return_value=fake_res) as run_mock:
            qa_publish._send_to_system_trash(Path("/tmp/test_tcc.mp4"))
        run_mock.assert_called_once()
        cmd = run_mock.call_args[0][0]
        self.assertEqual(cmd[0], "osascript")
        self.assertEqual(cmd[-1], str(Path("/tmp/test_tcc.mp4").resolve()))


class _Health(BaseHTTPRequestHandler):
    app = "velotrace"

    def do_GET(self) -> None:  # noqa: N802
        body = json.dumps({"app": self.app}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass


class RegistryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.reg = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"VELO_REGISTRY_DIR": str(self.reg)})
        self.env.start()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Health)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.env.stop()

    def _write(self, app: str = "velotrace", health_path: str = "/status") -> None:
        desktop_registry.write_instance(
            app, url=self.url, health_url=self.url + health_path, version="0.0.1", started_at="2026-12-03T00:00:00+08:00"
        )

    def test_round_trip_and_health(self) -> None:
        self._write()
        rec = desktop_registry.read_instance("velotrace")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["url"], self.url)  # type: ignore[index]

    def test_wrong_app_in_health_is_rejected(self) -> None:
        self._write(app="velocut")  # 健康检查返回 app=velotrace，与登记的 velocut 不符
        self.assertIsNone(desktop_registry.read_instance("velocut"))

    def test_stale_record_is_rejected(self) -> None:
        self._write()
        self.server.shutdown()
        self.server.server_close()
        self.assertIsNone(desktop_registry.read_instance("velotrace"))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Health)  # 供 tearDown 关闭（shutdown 需要正在运行的循环）
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def test_non_local_url_is_rejected(self) -> None:
        path = self.reg / "velotrace.json"
        self._write()
        rec = json.loads(path.read_text())
        rec["url"] = "http://example.com:8080"
        path.write_text(json.dumps(rec))
        self.assertIsNone(desktop_registry.read_instance("velotrace", check_health=False))

    def test_remove_only_own_record(self) -> None:
        self._write()
        path = self.reg / "velotrace.json"
        rec = json.loads(path.read_text())
        rec["pid"] = -1
        path.write_text(json.dumps(rec))
        desktop_registry.remove_instance("velotrace")
        self.assertTrue(path.exists())
        rec["pid"] = os.getpid()
        path.write_text(json.dumps(rec))
        desktop_registry.remove_instance("velotrace")
        self.assertFalse(path.exists())

    def test_velotrace_link_uses_registry_when_env_unset(self) -> None:
        self._write()
        with mock.patch.dict(os.environ, {"VELOTRACE_URL": ""}):
            self.assertEqual(velotrace_link.get_config()["base_url"], self.url)
        with mock.patch.dict(os.environ, {"VELOTRACE_URL": "http://localhost:9999"}):
            self.assertEqual(velotrace_link.get_config()["base_url"], "http://localhost:9999")
        (self.reg / "velotrace.json").unlink()
        with mock.patch.dict(os.environ, {"VELOTRACE_URL": ""}):
            self.assertEqual(velotrace_link.get_config()["base_url"], velotrace_link.DEFAULT_VELOTRACE_URL)


class LauncherShellProtocolTest(unittest.TestCase):
    """--shell 协议：ready 行只写到原始 stdout；stdin EOF 即停止；已有实例时直接输出其地址。"""

    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location("velocut_launcher", WORKSPACE_ROOT / "desktop" / "launcher.py")
        cls.launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.launcher)

    def test_announce_ready_writes_one_json_line(self) -> None:
        out = io.StringIO()
        self.launcher.announce_ready(out, "http://127.0.0.1:8765", Path("/tmp/vc"))
        self.assertEqual(out.getvalue().count("\n"), 1)
        self.assertEqual(
            json.loads(out.getvalue()), {"event": "ready", "url": "http://127.0.0.1:8765", "data_dir": "/tmp/vc"}
        )

    def test_stdin_eof_sets_stop(self) -> None:
        stop = threading.Event()
        self.launcher.stop_on_stdin_eof(io.StringIO("keep-alive"), stop)
        self.assertTrue(stop.wait(2))

    def test_shell_hands_over_to_existing_instance(self) -> None:
        out = io.StringIO()
        with mock.patch.object(
            self.launcher.desktop_registry, "read_instance", return_value={"url": "http://127.0.0.1:9999"}
        ), mock.patch.object(self.launcher, "resolve_data_dir", return_value=Path("/tmp/vc")), mock.patch.object(
            self.launcher.webbrowser, "open"
        ) as browser, mock.patch.object(sys, "stdout", out):
            self.assertEqual(self.launcher.main(["--shell"]), 0)
        browser.assert_not_called()
        self.assertEqual(json.loads(out.getvalue())["url"], "http://127.0.0.1:9999")

    def test_rotating_log_stream_rotates_and_caps_backups(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        log_path = tmp / "velocut.log"
        stream = self.launcher._RotatingLogStream(log_path, max_bytes=64, backup_count=2)
        try:
            for i in range(6):
                stream.write(f"line-{i}-" + ("a" * 50) + "\n")
        finally:
            stream.close()
        self.assertTrue(log_path.is_file())
        self.assertTrue((tmp / "velocut.log.1").is_file())
        self.assertTrue((tmp / "velocut.log.2").is_file())
        self.assertFalse((tmp / "velocut.log.3").exists())

    def test_rotating_log_stream_recovers_open_handle_on_rotation_error(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        log_path = tmp / "velocut.log"
        stream = self.launcher._RotatingLogStream(log_path, max_bytes=32, backup_count=2)
        try:
            self.assertEqual(stream.encoding, "utf-8")
            stream.writelines(["a" * 40 + "\n"])
            with mock.patch.object(stream, "_rotate_files", side_effect=OSError("locked")):
                stream.write("after-rotation-error\n")
            self.assertFalse(stream._fh.closed)
        finally:
            stream.close()
        self.assertIn("after-rotation-error", log_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
