"""期次工作流。每个阶段由顺序执行的批次组成，批次内可并行。"""
from __future__ import annotations

from typing import Any, Dict, List

AGENT_DEFINITIONS: List[Dict[str, str]] = [
    {
        "id": "media_inspector",
        "name": "MediaTelemetryInspector",
        "title": "素材与遥测体检",
        "phase": "Phase 0",
        "description": "只读扫描原片（跳 .lrv）、FreeFrame 判定、风噪/动态窗口分析、接触表生成与 .fit/.gpx 遥测体检。",
    },
    {
        "id": "visual_director",
        "name": "VisualDirector",
        "title": "视觉编导与分镜",
        "phase": "Phase 1",
        "description": "综合画面动态、风噪干净窗与遥测高光，按 SAFA 四幕速度感编排全原速 1.0x 分镜单（闸门 1）。",
    },
    {
        "id": "music_architect",
        "name": "MusicBeatArchitect",
        "title": "音乐与节拍架构",
        "phase": "Phase 2",
        "description": "从合规 BGM 曲库匹配场景配乐、分析 BPM/能量 Drop 结构，并将全部分镜切点整帧量化至强拍网格。",
    },
    {
        "id": "render_engineer",
        "name": "RenderHudEngineer",
        "title": "HDR 调色 / HUD / 渲染",
        "phase": "Phase 3–4",
        "description": "执行双事件点 HUD 校时检查、SAFA 透明叠层、通透 HDR 调色（零假 ND）与 EBU R128 混音，渲染预览与终版。",
    },
    {
        "id": "qa_publisher",
        "name": "QualityAssuranceReviewer",
        "title": "视听 QA 与发布交付",
        "phase": "Phase 4–5",
        "description": "运行 ffprobe 检验、EBU R128 响度核查、6 帧 QA 抽检、封面与 CC-BY 发布包生成及可选 FCPXML 导出。",
    },
]


_BY_ID = {a["id"]: a for a in AGENT_DEFINITIONS}
_SEGMENT = {
    "id": "segment_selector", "name": "SegmentSelector", "title": "选赛段",
    "phase": "Phase 1", "description": "核对爬坡范围、统计和素材覆盖，生成按时间排序的硬切分镜。",
}


def _template(climb: bool) -> dict[str, Any]:
    selector = "segment_selector" if climb else "visual_director"
    agents = [
        {**_BY_ID["media_inspector"], "title": "体检与校时"},
        _SEGMENT,
        {**_BY_ID["render_engineer"], "title": "赛段 HUD 与成绩卡"},
        _BY_ID["qa_publisher"],
    ] if climb else AGENT_DEFINITIONS
    titles = {a["id"]: a["title"] for a in agents}

    def node(key: str, kind: str, x: int, y: int, title: str = "") -> dict[str, Any]:
        return {"id": key, "type": kind, "title": title or titles[key], "position": {"x": x, "y": y}}

    # 两行原尺寸。QA 成片节点同时承载第二道闸门。
    nodes = [
        node("input_media", "input", 0, 0, "原始素材 & 遥测输入"),
        node("media_inspector", "agent", 300, 75 if climb else 0),
        node(selector, "agent", 652, 75),
        node("gate_1_shotlist", "gate", 1004, 75, "闸门 1 · 赛段审批" if climb else "闸门 1 · 人工审批"),
        node("render_engineer", "agent", 652, 400),
        node("qa_publisher", "output", 1004, 330, "QA 质检 & 成片监看"),
    ]
    edges = [["input_media", "media_inspector"], ["media_inspector", selector],
             [selector, "gate_1_shotlist"], ["gate_1_shotlist", "render_engineer"],
             ["render_engineer", "qa_publisher"]]
    if not climb:
        nodes.insert(2, node("music_architect", "agent", 300, 150))
        edges.insert(1, ["input_media", "music_architect"])
        edges.insert(3, ["music_architect", selector])
    return {
        "id": "climb" if climb else "montage", "title": "爬坡挑战" if climb else "混剪",
        "nodes": nodes, "edges": edges, "agents": agents,
        "gates": [
            {"id": "gate_1_shotlist", "node": "gate_1_shotlist", "subject": "segment" if climb else "shotlist"},
            {"id": "gate_2_preview", "node": "qa_publisher", "subject": "preview"},
        ],
        "stages": {
            "stage1": [["media_inspector"], [selector]] if climb else [
                ["media_inspector", "music_architect"], [selector], ["music_architect"],
            ],
            "stage2": [["render_engineer"], ["qa_publisher"]],
            "stage3": [["render_engineer"], ["qa_publisher"]],
        },
    }


TEMPLATES = {t["id"]: t for t in (_template(False), _template(True))}


def get_template(workflow: str = "montage") -> dict[str, Any]:
    if not isinstance(workflow, str) or workflow not in TEMPLATES:
        raise ValueError("工作流仅支持 montage 或 climb")
    return TEMPLATES[workflow]
