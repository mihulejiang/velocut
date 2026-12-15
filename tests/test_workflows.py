"""模板、旧期次兼容性与本地 API 契约。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import studio_server
from pipeline import config, episode_store, orchestrator, workflows


def request(method, path, body=None):
    handler = object.__new__(studio_server.StudioRequestHandler)
    handler.command, handler.path = method, path
    handler.headers = {"Host": "localhost"}
    handler._read_json_body = lambda: body or {}
    result = {}
    handler._send_json = lambda payload, status=200: result.update(body=payload, status=int(status))
    getattr(handler, "do_" + method)()
    return result["status"], result["body"]


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for module in (config, episode_store):
            patch = mock.patch.object(module, "EPISODES_DIR", self.root)
            patch.start()
            self.addCleanup(patch.stop)

    def test_templates_and_demo_match(self):
        status, data = request("GET", "/api/workflows")
        self.assertEqual(status, 200)
        fixture = Path(__file__).resolve().parents[1] / "frontend/demo/fixtures/workflows.json"
        self.assertEqual(data, json.loads(fixture.read_text(encoding="utf-8")))
        self.assertEqual([w["id"] for w in data["workflows"]], ["montage", "climb"])
        for w in data["workflows"]:
            nodes = {n["id"]: n for n in w["nodes"]}
            self.assertEqual(len(nodes), 7 if w["id"] == "montage" else 6)
            for source, target in w["edges"]:
                self.assertIn(source, nodes)
                self.assertIn(target, nodes)
            self.assertEqual([nodes[g["node"]]["position"]["x"] for g in w["gates"]], [1004, 1004])
            self.assertEqual({a["id"] for a in w["agents"]},
                             {key for seq in w["stages"].values() for batch in seq for key in batch})

    def test_legacy_read_does_not_write_or_change_agents(self):
        ep = self.root / "legacy"
        ep.mkdir()
        self.assertEqual(episode_store.get_episode_state("legacy")["workflow"], "montage")
        state = ep / "episode_state.json"
        self.assertFalse(state.exists())
        state.write_text('{"name":"legacy"}')
        detail = episode_store.get_episode_detail("legacy")
        self.assertEqual(detail["workflow"], "montage")
        snapshot = orchestrator.MultiAgentOrchestrator().get_agents_snapshot("legacy", detail)
        self.assertEqual([a["id"] for a in snapshot["agents"]], [a["id"] for a in orchestrator.AGENT_DEFINITIONS])
        self.assertEqual(state.read_text(), '{"name":"legacy"}')

    def test_climb_creation_and_agent_routing(self):
        status, res = request("POST", "/api/episodes", {"name": "hill", "workflow": "climb", "use_hud": False})
        self.assertEqual(status, 201)
        self.assertTrue(res["episode"]["use_hud"])
        self.assertTrue(res["episode"]["disable_bgm"])
        self.assertEqual(episode_store.list_episodes()[0]["workflow"], "climb")
        orch = orchestrator.MultiAgentOrchestrator()
        self.assertEqual([a["id"] for a in orch.get_agents_snapshot("hill")["agents"]],
                         ["media_inspector", "segment_selector", "render_engineer", "qa_publisher"])
        with self.assertRaises(ValueError):
            orch.start_run("hill", "single", "visual_director")
        self.assertEqual(workflows.get_template("climb")["gates"][0]["subject"], "segment")

    def test_derive_is_not_an_episode_workflow(self):
        with self.assertRaises(ValueError):
            episode_store.create_episode("bad", "", workflow="derive")
        self.assertFalse((self.root / "bad").exists())
