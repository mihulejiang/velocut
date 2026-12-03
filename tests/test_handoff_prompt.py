"""AI 交接包带上在 VeloCut 剪辑建议框里提交的意见（仅依赖标准库 unittest）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

import studio_server  # noqa: E402
from pipeline import episode_store  # noqa: E402


def _detail(gates: dict) -> dict:
    return {"name": "ep", "video_mode": "safa_cinema", "raw_dir": "/raw", "gates": gates}


class HandoffPromptTests(unittest.TestCase):
    def _prompt(self, gates: dict) -> str:
        with mock.patch.object(episode_store, "get_episode_detail", return_value=_detail(gates)):
            return studio_server._build_ai_handoff_prompt("ep")

    def test_sent_back_suggestions_are_listed_with_their_version(self) -> None:
        prompt = self._prompt(
            {
                "gate_1_shotlist": {"status": "approved", "comment": "分镜单已审阅通过"},
                "gate_2_preview": {
                    "status": "revision_requested",
                    "version": "preview-v3.mp4",
                    "comment": "1. [00:40.0 · C06] 转场再慢一点\n2. 片尾渐暗再长一些",
                },
            }
        )
        self.assertIn("## 4. 待处理的剪辑建议", prompt)
        self.assertIn("闸门 2 · 预览（针对 `preview-v3.mp4`）", prompt)
        self.assertIn("[00:40.0 · C06] 转场再慢一点", prompt)
        self.assertIn("## 5. 本次请帮我完成", prompt)
        self.assertIn("先逐条落实第 4 节的剪辑建议", prompt)
        # An approved gate's comment is not a pending change request.
        self.assertNotIn("分镜单已审阅通过", prompt)

    def test_no_section_when_nothing_was_sent_back(self) -> None:
        prompt = self._prompt({"gate_2_preview": {"status": "approved", "comment": "预览验收通过"}})
        self.assertNotIn("待处理的剪辑建议", prompt)
        self.assertIn("## 4. 本次请帮我完成", prompt)


if __name__ == "__main__":
    unittest.main()
