from __future__ import annotations

import json
import queue
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import beat_sync, config, episode_store, highlight_clips, hud_renderer, inspector, multicam, qa_publish, renderer, segment, telemetry, vertical_export, voiceover

from .workflows import AGENT_DEFINITIONS, get_template


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class EventBus:
    """线程安全的 SSE 实时事件广播总线（支持服务关停时立即唤醒全部订阅线程）。"""

    _WAKE: object = object()
    _SHUTDOWN: object = object()

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: List[queue.Queue] = []
        self._closed = threading.Event()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=256)
        with self._lock:
            if self._closed.is_set():
                q.put_nowait(self._SHUTDOWN)
            else:
                self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _enqueue_sentinel(self, queues: List[queue.Queue], sentinel: object) -> None:
        for q in queues:
            try:
                q.put_nowait(sentinel)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(sentinel)
                except Exception:
                    pass

    def wake_all(self) -> None:
        """唤醒当前全部 SSE 订阅者检查服务关闭状态，不关闭总线本身。"""
        with self._lock:
            subs = list(self._subscribers)
        self._enqueue_sentinel(subs, self._WAKE)

    def close(self) -> None:
        """关闭事件总线并立即唤醒全部 SSE 订阅者退出（避免关停阻塞 15s）。"""
        self._closed.set()
        with self._lock:
            subs = list(self._subscribers)
            self._subscribers.clear()
        self._enqueue_sentinel(subs, self._SHUTDOWN)

    def reopen(self) -> None:
        """重新打开事件总线（服务启动或测试重置时调用）。"""
        self._closed.clear()

    def publish(self, event: str, payload: Dict[str, Any]) -> None:
        if self._closed.is_set():
            return
        msg = {"event": event, "data": payload}
        with self._lock:
            dead: List[queue.Queue] = []
            for q in self._subscribers:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(msg)
                    except Exception:
                        dead.append(q)
            for q in dead:
                if q in self._subscribers:
                    self._subscribers.remove(q)


class MultiAgentOrchestrator:
    """本地可执行的多智能体工作流编排器（支持并行阶段、双审批闸门与实时 SSE 推送）。"""

    def __init__(self) -> None:
        self.bus = EventBus()
        self._lock = threading.Lock()
        # episode_name -> {agent_id: state_dict}
        self._agent_states: Dict[str, Dict[str, Dict[str, Any]]] = {}
        # episode_name -> recent log lines
        self._logs: Dict[str, List[Dict[str, Any]]] = {}
        # active episode run flags
        self._active_runs: Dict[str, str] = {}

    def _ensure_episode_agents(self, episode_name: str, workflow: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        if workflow is None:
            with self._lock:
                if episode_name in self._agent_states:
                    return self._agent_states[episode_name]
            workflow = episode_store.get_episode_state(episode_name).get("workflow", "montage")
        agents = get_template(workflow)["agents"]
        with self._lock:
            if list(self._agent_states.get(episode_name, {})) != [a["id"] for a in agents]:
                states: Dict[str, Dict[str, Any]] = {}
                for d in agents:
                    states[d["id"]] = {
                        **d,
                        "status": "idle",
                        "percent": 0,
                        "summary": "待命",
                        "started_at": None,
                        "finished_at": None,
                        "duration_sec": None,
                        "artifacts": [],
                    }
                self._agent_states[episode_name] = states
            return self._agent_states[episode_name]

    def get_agents_snapshot(
        self,
        episode_name: str,
        detail: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        # 如果尚无实时运行记录，结合磁盘已有产物推断历史完成态，避免首期展示全灰
        if detail is None:
            try:
                detail = episode_store.get_episode_detail(episode_name)
            except Exception:
                detail = {}

        states = self._ensure_episode_agents(episode_name, detail.get("workflow", "montage"))
        with self._lock:
            copied = [dict(st) for st in states.values()]
            active_run = self._active_runs.get(episode_name)
            recent_logs = list(self._logs.get(episode_name, [])[-120:])

        if not active_run and detail:
            for item in copied:
                if item["status"] != "idle":
                    continue
                aid = item["id"]
                if aid == "media_inspector" and detail.get("media_inventory"):
                    clips = len(detail["media_inventory"].get("clips", []))
                    item["status"] = "completed"
                    item["percent"] = 100
                    item["summary"] = f"已盘点 {clips} 段素材与接触表"
                elif aid in ("visual_director", "segment_selector") and detail.get("shotlist"):
                    shots = len(detail["shotlist"].get("shots", []))
                    item["status"] = "completed"
                    item["percent"] = 100
                    item["summary"] = f"已编排 {shots} 镜分镜单"
                elif aid == "music_architect" and detail.get("beats_summary"):
                    bpm = detail["beats_summary"].get("bpm", "-")
                    track = detail["beats_summary"].get("track", "BGM")
                    item["status"] = "completed"
                    item["percent"] = 100
                    item["summary"] = f"{track} · {bpm} BPM 已对齐"
                elif aid == "render_engineer" and detail.get("exports"):
                    latest = detail["exports"][-1]["filename"]
                    item["status"] = "completed"
                    item["percent"] = 100
                    item["summary"] = f"最新产物 {latest}"
                elif aid == "qa_publisher" and detail.get("exports"):
                    with_qa = [e for e in detail["exports"] if e.get("qa_frames")]
                    if with_qa:
                        item["status"] = "completed"
                        item["percent"] = 100
                        item["summary"] = f"已完成 {len(with_qa)} 版抽帧 QA"

        return {
            "episode": episode_name,
            "active_run_id": active_run,
            "agents": copied,
            "logs": recent_logs,
        }

    def _emit_log(
        self,
        episode_name: str,
        run_id: str,
        agent_id: str,
        message: str,
        level: str = "info",
    ) -> None:
        entry = {
            "episode": episode_name,
            "run_id": run_id,
            "agent_id": agent_id,
            "level": level,
            "message": message,
            "timestamp": _now_iso(),
        }
        with self._lock:
            buf = self._logs.setdefault(episode_name, [])
            buf.append(entry)
            if len(buf) > 400:
                del buf[:-400]
        self.bus.publish("log", entry)

    def _set_agent(
        self,
        episode_name: str,
        run_id: str,
        agent_id: str,
        status: str,
        percent: Optional[int] = None,
        summary: Optional[str] = None,
        artifacts: Optional[List[str]] = None,
    ) -> None:
        states = self._ensure_episode_agents(episode_name)
        now = _now_iso()
        with self._lock:
            st = states[agent_id]
            st["status"] = status
            if percent is not None:
                st["percent"] = max(0, min(100, int(percent)))
            if summary is not None:
                st["summary"] = summary
            if artifacts is not None:
                st["artifacts"] = artifacts
            if status == "running" and not st.get("started_at"):
                st["started_at"] = now
                st["finished_at"] = None
                st["_t0"] = time.time()
            elif status in ("completed", "failed", "waiting_gate", "cancelled"):
                st["finished_at"] = now
                t0 = st.get("_t0")
                if t0:
                    st["duration_sec"] = round(time.time() - t0, 2)
            payload = {
                "episode": episode_name,
                "run_id": run_id,
                "agent_id": agent_id,
                "status": st["status"],
                "percent": st["percent"],
                "summary": st["summary"],
                "duration_sec": st.get("duration_sec"),
                "artifacts": st.get("artifacts", []),
                "timestamp": now,
            }
        self.bus.publish("agent_status", payload)

    def _persist_run_record(self, episode_name: str, record: Dict[str, Any]) -> None:
        try:
            ep_dir = episode_store.get_episode_dir(episode_name)
            runs_file = ep_dir / "01_analysis" / "workflow_runs.json"
            runs = config.load_json(runs_file, default=[])
            if not isinstance(runs, list):
                runs = []
            runs.append(record)
            config.save_json(runs_file, runs[-40:])
        except Exception:
            pass

    def is_episode_running(self, episode_name: str) -> bool:
        """检查指定期次当前是否有在途多智能体任务。"""
        with self._lock:
            return episode_name in self._active_runs

    def rename_episode_state(self, old_name: str, new_name: str) -> None:
        """期次重命名后同步迁移内存中的智能体状态与日志缓存。"""
        with self._lock:
            if old_name in self._agent_states:
                self._agent_states[new_name] = self._agent_states.pop(old_name)
            if old_name in self._logs:
                logs = self._logs.pop(old_name)
                for entry in logs:
                    if isinstance(entry, dict) and entry.get("episode") == old_name:
                        entry["episode"] = new_name
                self._logs[new_name] = logs

    def clear_episode_state(self, episode_name: str) -> None:
        """期次删除后清理内存中的智能体状态与日志缓存。"""
        with self._lock:
            self._agent_states.pop(episode_name, None)
            self._logs.pop(episode_name, None)

    def start_run(
        self,
        episode_name: str,
        mode: str = "auto_next_gate",
        agent_id: Optional[str] = None,
        options: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        options = dict(options or {})
        state = episode_store.get_episode_state(episode_name)
        template = get_template(state.get("workflow", "montage"))
        if template["id"] == "climb" and (
            mode in ("vertical", "highlights")
            or (agent_id == "render_engineer" and options.get("render_mode", "preview") not in ("preview", "final"))
        ):
            raise ValueError("爬坡挑战只能渲染已选赛段。竖屏短切请在成片获批后使用派生画布")
        if mode == "derive":
            from .derive import validate_run
            validate_run(episode_name, options)
        if mode == "single" and agent_id not in {a["id"] for a in template["agents"]}:
            raise ValueError("该工作流没有指定的智能体")
        with self._lock:
            if episode_name in self._active_runs:
                raise RuntimeError(f"期次 {episode_name} 已有在途任务 ({self._active_runs[episode_name]})，请等待完成")
            run_id = f"run-{uuid.uuid4().hex[:8]}"
            self._active_runs[episode_name] = run_id

        t = threading.Thread(
            target=self._run_worker,
            args=(episode_name, run_id, mode, agent_id, options),
            daemon=True,
            name=f"orch-{episode_name}-{run_id}",
        )
        t.start()
        return {"ok": True, "run_id": run_id, "mode": mode, "agent_id": agent_id}

    def _is_cancelled(self, episode_name: str) -> bool:
        fn = getattr(config, "is_cancelled", None)
        return bool(callable(fn) and fn(episode_name))

    def _reset_cancel_flag(self, episode_name: str) -> None:
        fn = getattr(config, "reset_cancel_flag", None)
        if callable(fn):
            fn(episode_name)

    def _raise_if_cancelled(self, episode_name: str) -> None:
        if self._is_cancelled(episode_name):
            raise RuntimeError("任务已被用户中止")

    def cancel_run(self, episode_name: str) -> Dict[str, Any]:
        """协作式中止指定期次的在途多智能体任务，并终止其追踪中的 FFmpeg 子进程。"""
        with self._lock:
            run_id = self._active_runs.get(episode_name)
            states = self._agent_states.get(episode_name, {})
            running_agents = [
                aid for aid, st in states.items() if st.get("status") == "running"
            ]

        if not run_id:
            return {
                "cancelled": False,
                "run_id": None,
                "terminated_procs": 0,
                "message": f"期次 {episode_name} 当前无在途任务",
            }

        req_fn = getattr(config, "request_cancel", None)
        terminated_procs = 0
        if callable(req_fn):
            raw_term = req_fn(episode_name)
            if isinstance(raw_term, dict):
                terminated_procs = int(raw_term.get("terminated_procs", raw_term.get("killed", 0)) or 0)
            elif isinstance(raw_term, (list, tuple, set)):
                terminated_procs = len(raw_term)
            elif isinstance(raw_term, int):
                terminated_procs = raw_term

        for aid in running_agents:
            self._set_agent(
                episode_name,
                run_id,
                aid,
                "cancelled",
                summary="已中止：用户主动取消任务",
            )

        self._emit_log(
            episode_name,
            run_id,
            "orchestrator",
            f"已中止在途任务（{run_id}），已终止 {terminated_procs} 个子进程。",
            level="warn",
        )
        self.bus.publish(
            "episode_updated",
            {
                "episode": episode_name,
                "run_id": run_id,
                "status": "cancelled",
                "terminated_procs": terminated_procs,
            },
        )
        return {
            "cancelled": True,
            "run_id": run_id,
            "terminated_procs": terminated_procs,
        }

    def _progress_factory(self, episode_name: str, run_id: str, agent_id: str) -> Callable[[int, str], None]:
        def _cb(percent: int, message: str) -> None:
            if self._is_cancelled(episode_name):
                return
            self._set_agent(episode_name, run_id, agent_id, "running", percent=percent, summary=message)
            self._emit_log(episode_name, run_id, agent_id, f"[{percent}%] {message}")
            self.bus.publish(
                "progress",
                {
                    "episode": episode_name,
                    "run_id": run_id,
                    "agent_id": agent_id,
                    "percent": percent,
                    "message": message,
                    "timestamp": _now_iso(),
                },
            )

        return _cb

    def _execute_single_agent(
        self,
        episode_name: str,
        run_id: str,
        agent_id: str,
        options: Dict[str, Any],
    ) -> Dict[str, Any]:
        cb = self._progress_factory(episode_name, run_id, agent_id)
        states = self._ensure_episode_agents(episode_name)
        with self._lock:
            states[agent_id]["started_at"] = None
            states[agent_id]["_t0"] = time.time()

        self._set_agent(episode_name, run_id, agent_id, "running", percent=5, summary="启动中...")
        self._emit_log(episode_name, run_id, agent_id, f"开始执行 {agent_id}")

        try:
            self._raise_if_cancelled(episode_name)
            detail = episode_store.get_episode_detail(episode_name)
            result: Dict[str, Any] = {}
            artifacts: List[str] = []

            video_mode = str(options.get("video_mode") or detail.get("video_mode") or "safa_cinema")
            mode_meta = config.get_video_mode(video_mode)
            climb = detail.get("workflow") == "climb"
            if climb:
                options = {**options, "run_curation": False, "use_hud": True, "skip_gate_check": False,
                           "raw_dir": detail.get("raw_dir"), "telemetry_file": detail.get("telemetry_file")}
                video_mode = detail["video_mode"]
                if agent_id == "render_engineer" and options.get("render_mode", "preview") not in ("preview", "final"):
                    raise ValueError("请使用赛段预览或终版渲染")

            if agent_id == "media_inspector":
                raw_dir = options.get("raw_dir") or detail.get("raw_dir")
                inv = inspector.inspect_episode_media(
                    episode_name,
                    raw_dir=raw_dir,
                    generate_sheets=bool(options.get("generate_sheets", True)),
                    progress_cb=cb,
                )
                artifacts.append("01_analysis/media_inventory.json")
                artifacts.append("01_analysis/activity_metrics.json")
                tele_file = options.get("telemetry_file") or detail.get("telemetry_file")
                tele_res = None
                if tele_file and Path(tele_file).exists():
                    self._emit_log(episode_name, run_id, agent_id, f"同步体检遥测文件: {tele_file}")
                    tele_res = telemetry.analyze_episode_telemetry(episode_name, tele_file, progress_cb=cb)
                    artifacts.append("01_analysis/telemetry_summary.json")
                # 体检后自动粗筛：给每段素材打分分层，供视觉编导跳过废片、优先高光
                curation_res = None
                if options.get("run_curation", True):
                    try:
                        self._emit_log(episode_name, run_id, agent_id, "自动粗筛：综合遥测速度、风噪、地平线与曝光为素材打分...")
                        curation_res = inspector.build_clip_curation_scores(episode_name)
                        artifacts.append("01_analysis/clip_curation.json")
                    except Exception as exc:  # 粗筛失败不阻断体检
                        self._emit_log(episode_name, run_id, agent_id, f"自动粗筛未完成：{exc}", level="warn")
                # 启用 HUD 且有遥测时自动预估校时偏移（仅写辅助报告，不替代 ≥2 事件点人工核验）
                offset_res = None
                ep_state = episode_store.get_episode_state(episode_name)
                if tele_res and bool(options.get("use_hud", ep_state.get("use_hud"))) and options.get("run_auto_offset", True):
                    try:
                        self._emit_log(episode_name, run_id, agent_id, "HUD 已启用：自动抽取码表特写预估校时偏移（仅供核验参考）...")
                        offset_res = telemetry.auto_estimate_hud_offset(episode_name)
                        artifacts.append("01_analysis/hud_sync_assist.json")
                    except Exception as exc:
                        self._emit_log(episode_name, run_id, agent_id, f"校时预估未完成：{exc}", level="warn")
                vo_res = None
                mc_res = None
                if video_mode == "voiceover_guide" or options.get("run_voiceover_vad"):
                    self._emit_log(episode_name, run_id, agent_id, "口播模式：执行零依赖人声 VAD 活跃段分析...")
                    vo_res = voiceover.analyze_episode_voiceover(
                        episode_name, run_whisper=bool(options.get("run_whisper", False)), progress_cb=cb
                    )
                    artifacts.append("01_analysis/voiceover_analysis.json")
                if video_mode == "group_multicam" or options.get("run_multicam_sync"):
                    self._emit_log(episode_name, run_id, agent_id, "团骑多机位模式：执行机位识别与 FFT 声纹互相关同步...")
                    mc_res = multicam.analyze_episode_multicam(episode_name, progress_cb=cb)
                    artifacts.append("01_analysis/multicam_sync.json")
                clip_n = len(inv.get("clips", []))
                ff_warn = " [检测到 FreeFrame!]" if inv.get("episode_config", {}).get("freeframe_detected") else ""
                extra_tags = []
                if tele_res:
                    extra_tags.append("遥测已解析")
                if vo_res:
                    extra_tags.append(f"人声VAD {vo_res.get('speech_clip_count', 0)}段")
                if mc_res:
                    extra_tags.append(f"多机位 {mc_res.get('angle_count', 1)}机位")
                if curation_res:
                    extra_tags.append(
                        f"粗筛 高光{curation_res.get('highlight_count', 0)}/建议跳过{curation_res.get('skip_suggested_count', 0)}"
                    )
                if offset_res and offset_res.get("suggested_offset_sec") is not None:
                    extra_tags.append(f"预估偏移 {float(offset_res['suggested_offset_sec']):+.1f}s（待人工核验）")
                summary = f"体检完成：{clip_n} 段原片{ff_warn}" + (f" · {' / '.join(extra_tags)}" if extra_tags else "")
                result = {
                    "inventory": inv,
                    "telemetry": tele_res,
                    "voiceover": vo_res,
                    "multicam": mc_res,
                    "clip_curation": curation_res,
                    "hud_sync_assist": offset_res,
                }

            elif agent_id == "segment_selector":
                choices = segment.get_candidates(episode_name)
                summary = f"找到 {len(choices['candidates'])} 个爬坡候选，请在选赛段中核对范围和覆盖率。"
                result = choices

            elif agent_id == "visual_director":
                target_dur = float(options.get("target_duration_sec") or mode_meta.get("default_duration_sec", 90.0))
                bgm_file = options.get("bgm_filename")
                draft = inspector.auto_draft_shotlist(
                    episode_name,
                    target_duration_sec=target_dur,
                    bgm_filename=bgm_file,
                    video_mode=video_mode,
                    overwrite_active=True,
                    freeframe_policy=options.get("freeframe_policy"),
                    progress_cb=cb,
                )
                artifacts.extend(["01_analysis/shotlist_active.json", "01_analysis/shotlist_active.md"])
                summary = f"[{mode_meta.get('short_name', video_mode)}] 已生成 {len(draft.get('shots', []))} 镜全原速分镜单（待闸门 1 审批）"
                result = {"shotlist": draft}

            elif agent_id == "music_architect":
                bgm_filename = options.get("bgm_filename")
                shotlist, _ = episode_store.load_shotlist(episode_name)
                if not bgm_filename:
                    if shotlist and shotlist.get("bgm", {}).get("file"):
                        bgm_filename = Path(shotlist["bgm"]["file"]).name
                    else:
                        cat = beat_sync.list_bgm_catalog()
                        tracks = cat.get("tracks", [])
                        if not tracks:
                            raise RuntimeError("assets/bgm/ 曲库为空，请先放入合规 BGM")
                        bgm_filename = tracks[0]["filename"]
                raw_bgm = str(bgm_filename).strip()
                if (
                    not raw_bgm
                    or "\x00" in raw_bgm
                    or Path(raw_bgm).is_absolute()
                    or ".." in Path(raw_bgm).parts
                    or "/" in raw_bgm
                    or "\\" in raw_bgm
                ):
                    raise ValueError(f"非法 BGM 路径（禁止路径穿越或越出曲库目录）: {bgm_filename}")
                bgm_root = config.BGM_DIR.resolve()
                bgm_path = (bgm_root / raw_bgm).resolve()
                try:
                    bgm_path.relative_to(bgm_root)
                except ValueError as exc:
                    raise ValueError(f"非法 BGM 路径（越出曲库目录）: {bgm_filename}") from exc
                if not bgm_path.is_file():
                    raise FileNotFoundError(f"未找到曲目文件: {bgm_filename}")
                ep_dir = episode_store.get_episode_dir(episode_name)
                target_dur = float(options.get("target_duration_sec", (shotlist or {}).get("actual_total_sec") or mode_meta.get("default_duration_sec", 92.0)))
                beats = beat_sync.analyze_bgm_beats(
                    bgm_path,
                    target_duration_sec=target_dur,
                    episode_dir=ep_dir,
                    progress_cb=cb,
                    restrict_to_bgm_dir=True,
                )
                artifacts.append("01_analysis/beats.json")
                aligned = None
                if shotlist and options.get("align_shotlist", True):
                    lock_drop = bool(
                        options["lock_climax_to_drop"]
                        if options.get("lock_climax_to_drop") is not None
                        else mode_meta.get("lock_climax_to_drop", True)
                    )
                    cb(82, "量化全部分镜切点至强拍整帧网格（含高潮撞 Drop）..." if lock_drop else "量化分镜切点至强拍整帧网格...")
                    aligned = beat_sync.align_shotlist_to_beats(
                        shotlist,
                        beats,
                        lock_climax_to_drop=lock_drop,
                        climax_shot_id=options.get("climax_shot_id"),
                        media_inventory=detail.get("media_inventory"),
                    )
                    episode_store.save_shotlist(episode_name, aligned)
                    artifacts.append("01_analysis/shotlist_active.json")
                drop_note = ""
                if aligned and aligned.get("drop_lock_report", {}).get("locked"):
                    dlr = aligned["drop_lock_report"]
                    drop_note = f" · {dlr.get('climax_shot_id')}撞Drop@{dlr.get('target_drop_sec')}s"
                summary = f"{beats.get('track', bgm_filename)} · {beats.get('bpm')} BPM（强拍 {beats.get('strong_beat_interval_sec')}s）{drop_note}"
                result = {"beats": beats, "aligned_shotlist": aligned}

            elif agent_id == "render_engineer":
                render_mode = options.get("render_mode", "preview")
                gates = detail.get("gates", {})
                is_vertical_dispatch = (render_mode == "vertical") or (
                    video_mode == "vertical_sprint"
                    and render_mode in ("preview", "final")
                    and not options.get("force_landscape")
                )
                if render_mode == "highlights":
                    # 逐镜头导出也是批量渲染：同样要求闸门 1 已通过
                    if gates.get("gate_1_shotlist", {}).get("status") != "approved" and not options.get("skip_gate_check"):
                        self._set_agent(episode_name, run_id, agent_id, "waiting_gate", percent=0, summary="暂停：等待闸门 1 分镜审批")
                        self._emit_log(episode_name, run_id, agent_id, "闸门 1（分镜审批）尚未通过，高光片段导出已阻断。", level="warn")
                        return {"blocked": True, "gate": "gate_1_shotlist"}
                    res = highlight_clips.export_highlight_clips(episode_name, options=options, progress_cb=cb)
                    artifacts.append(res.get("dir", ""))
                    man = res.get("manifest") or {}
                    skipped = len(man.get("skipped") or [])
                    summary = f"高光片段导出完成：{len(man.get('clips') or [])} 段 → {res.get('dir')}" + (
                        f"（跳过 {skipped} 段）" if skipped else ""
                    )
                    result = res
                elif is_vertical_dispatch:
                    if render_mode == "preview" and gates.get("gate_1_shotlist", {}).get("status") != "approved" and not options.get("skip_gate_check"):
                        self._set_agent(episode_name, run_id, agent_id, "waiting_gate", percent=0, summary="暂停：等待闸门 1 分镜审批")
                        self._emit_log(episode_name, run_id, agent_id, "闸门 1（分镜审批）尚未通过，渲染已阻断。", level="warn")
                        return {"blocked": True, "gate": "gate_1_shotlist"}
                    if render_mode == "final" and gates.get("gate_2_preview", {}).get("status") != "approved" and not options.get("skip_gate_check"):
                        self._set_agent(episode_name, run_id, agent_id, "waiting_gate", percent=0, summary="暂停：等待闸门 2 预览验收")
                        self._emit_log(episode_name, run_id, agent_id, "闸门 2（预览验收）尚未通过，竖屏终版渲染已阻断。", level="warn")
                        return {"blocked": True, "gate": "gate_2_preview"}
                    v_opts = {
                        "layout": mode_meta.get("vertical_layout", "cinema_blur"),
                        "target_duration_sec": mode_meta.get("default_duration_sec", 25.0),
                        **options,
                        "render_mode": render_mode,
                    }
                    res = vertical_export.render_vertical_highlight(
                        episode_name,
                        options=v_opts,
                        progress_cb=cb,
                    )
                    artifacts.append(res.get("rel_path", ""))
                    cs = res.get("cache_stats") or {}
                    cache_tag = f" · 缓存{cs.get('hits', 0)}/{cs.get('total', 0)}" if cs else ""
                    summary = f"竖屏渲染完成：{res.get('filename')}（9:16 {res.get('layout')} · {res.get('size_mb')} MB{cache_tag} · {res.get('elapsed_sec')}s）"
                    result = res
                else:
                    if render_mode == "preview" and gates.get("gate_1_shotlist", {}).get("status") != "approved" and not options.get("skip_gate_check"):
                        self._set_agent(episode_name, run_id, agent_id, "waiting_gate", percent=0, summary="暂停：等待闸门 1 分镜审批")
                        self._emit_log(episode_name, run_id, agent_id, "闸门 1（分镜审批）尚未通过，渲染已阻断。", level="warn")
                        return {"blocked": True, "gate": "gate_1_shotlist"}
                    if render_mode == "final" and gates.get("gate_2_preview", {}).get("status") != "approved" and not options.get("skip_gate_check"):
                        self._set_agent(episode_name, run_id, agent_id, "waiting_gate", percent=0, summary="暂停：等待闸门 2 预览验收")
                        self._emit_log(episode_name, run_id, agent_id, "闸门 2（预览验收）尚未通过，终版渲染已阻断。", level="warn")
                        return {"blocked": True, "gate": "gate_2_preview"}
                    res = renderer.render_episode(
                        episode_name,
                        mode=render_mode,
                        options={**options, "video_mode": video_mode},
                        progress_cb=cb,
                    )
                    artifacts.append(res.get("rel_path", ""))
                    cs = res.get("cache_stats") or {}
                    cache_tag = f" · 缓存{cs.get('hits', 0)}/{cs.get('total', 0)} · {cs.get('elapsed_sec', '-')}s" if cs else ""
                    summary = f"渲染完成：{res.get('filename')}（{res.get('size_mb')} MB{cache_tag}）"
                    result = res

            elif agent_id == "qa_publisher":
                export_filename = options.get("export_filename")
                exports = detail.get("exports", [])
                if not export_filename:
                    if not exports:
                        raise RuntimeError("当前期次尚无任何导出成片，无法执行 QA")
                    export_filename = exports[-1]["filename"]
                qa_res = qa_publish.run_video_qa(episode_name, export_filename, progress_cb=cb)
                artifacts.append(qa_res.get("qa_report_rel_path", ""))
                if not qa_res["passed"]:
                    warnings = "；".join(qa_res.get("warnings") or [])
                    raise RuntimeError(f"{export_filename} 自动 QA 未通过：{warnings or '请查看质检报告'}")
                pub_res = None
                fcpxml_res = None
                if options.get("generate_publish_kit", False) or export_filename.startswith("final-"):
                    cb(85, "生成封面帧与 CC-BY 发布套件...")
                    pub_res = qa_publish.generate_publish_kit(episode_name, export_filename)
                    artifacts.append(pub_res.get("md_rel_path", ""))
                    if options.get("export_fcpxml", True):
                        fcpxml_res = qa_publish.export_fcpxml(episode_name)
                        artifacts.append(fcpxml_res.get("rel_path", ""))
                lufs = qa_res.get("loudness", {}).get("integrated_lufs", "-")
                tp = qa_res.get("loudness", {}).get("true_peak_dbfs", "-")
                summary = f"QA 完成：{export_filename} · {lufs} LUFS / TP {tp} dBFS"
                result = {"qa": qa_res, "publish_kit": pub_res, "fcpxml": fcpxml_res}

            else:
                raise ValueError(f"未知智能体 ID: {agent_id}")

            self._raise_if_cancelled(episode_name)
            self._set_agent(
                episode_name,
                run_id,
                agent_id,
                "completed",
                percent=100,
                summary=summary,
                artifacts=[a for a in artifacts if a],
            )
            self._emit_log(episode_name, run_id, agent_id, f"完成：{summary}", level="success")
            self.bus.publish("episode_updated", {"episode": episode_name, "run_id": run_id, "agent_id": agent_id})
            return result

        except Exception as exc:
            err_msg = str(exc)
            if self._is_cancelled(episode_name) or "任务已被用户中止" in err_msg:
                self._set_agent(episode_name, run_id, agent_id, "cancelled", summary="已中止：用户主动取消任务")
                self._emit_log(episode_name, run_id, agent_id, "任务已被用户中止", level="warn")
                raise RuntimeError("任务已被用户中止") from exc
            self._set_agent(episode_name, run_id, agent_id, "failed", summary=f"失败：{err_msg}")
            self._emit_log(episode_name, run_id, agent_id, f"异常：{err_msg}\n{traceback.format_exc(limit=4)}", level="error")
            raise

    def _run_worker(
        self,
        episode_name: str,
        run_id: str,
        mode: str,
        agent_id: Optional[str],
        options: Dict[str, Any],
    ) -> None:
        started_at = _now_iso()
        status = "completed"
        summary = ""
        self._reset_cancel_flag(episode_name)
        try:
            state = episode_store.get_episode_state(episode_name)
            template = get_template(state.get("workflow", "montage"))
            # 自动决策下一步阶段
            effective_mode = mode
            if mode == "auto_next_gate":
                detail = episode_store.get_episode_detail(episode_name)
                g1 = detail.get("gates", {}).get("gate_1_shotlist", {}).get("status")
                g2 = detail.get("gates", {}).get("gate_2_preview", {}).get("status")
                if g1 != "approved":
                    effective_mode = "stage1"
                elif g2 != "approved":
                    effective_mode = "stage2"
                else:
                    effective_mode = "stage3"
                self._emit_log(episode_name, run_id, "orchestrator", f"智能路由至 {effective_mode}（闸门1={g1}, 闸门2={g2}）")

            batches = template["stages"].get(effective_mode)
            if effective_mode == "derive":
                from .derive import run_derivatives

                def progress(percent: int, message: str) -> None:
                    if self._is_cancelled(episode_name):
                        return
                    self._emit_log(episode_name, run_id, "derive", message)
                    data = {"episode": episode_name, "run_id": run_id, "agent_id": "derive",
                            "percent": percent, "message": message}
                    self.bus.publish("progress", data)
                    self.bus.publish("episode_updated", {**data, "status": "running"})

                run_derivatives(episode_name, options, progress)
                self._raise_if_cancelled(episode_name)
                status = "waiting_gate"
                summary = "成片派生完成，请逐项审阅。"
                self._emit_log(episode_name, run_id, "derive", summary, level="success")
            elif effective_mode == "single":
                if not agent_id:
                    raise ValueError("single 模式必须提供 agent_id")
                self._execute_single_agent(episode_name, run_id, agent_id, options)
                summary = f"单智能体 {agent_id} 执行完毕"

            elif effective_mode == "stage1":
                if template["id"] == "climb":
                    (inspect_id,), (selector_id,) = batches
                    self._execute_single_agent(episode_name, run_id, inspect_id, options)
                    self._raise_if_cancelled(episode_name)
                    detail = episode_store.get_episode_detail(episode_name)
                    if not detail.get("telemetry_summary") or not detail.get("telemetry_file"):
                        summary = "请前往体检与校时，关联本期 .fit 或 .gpx 遥测文件。"
                    elif not (detail.get("hud_sync") or {}).get("verified"):
                        summary = "请在体检与校时核验至少两个视觉事件点，再打开选赛段。"
                    else:
                        self._execute_single_agent(episode_name, run_id, selector_id, options)
                        summary = "请在选赛段中核对起止、素材覆盖与片段，再提交闸门 1 审批。"
                    status = "waiting_gate"
                    self._emit_log(episode_name, run_id, "orchestrator", summary, level="warn")
                    return
                (inspect_id, music_id), (director_id,), (align_id,) = batches
                ep_dir_s1 = episode_store.get_episode_dir(episode_name)
                existing_inv = config.load_json(ep_dir_s1 / "01_analysis" / "media_inventory.json", default=None)
                existing_beats = config.load_json(ep_dir_s1 / "01_analysis" / "beats.json", default=None)
                if options.get("resume_after_freeframe") and isinstance(existing_inv, dict) and existing_inv.get("clips"):
                    self._emit_log(episode_name, run_id, "orchestrator", "沿用已有素材体检结果，按选定 FreeFrame 策略继续编排分镜...")
                    ins_res = {"inventory": existing_inv}
                    if isinstance(existing_beats, dict) and existing_beats.get("file"):
                        mus_res = {"beats": existing_beats}
                    else:
                        mus_res = self._execute_single_agent(
                            episode_name,
                            run_id,
                            music_id,
                            {**options, "align_shotlist": False},
                        )
                else:
                    self._emit_log(episode_name, run_id, "orchestrator", "Stage 1 启动：并发运行 MediaTelemetryInspector + MusicBeatArchitect")
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        f_ins = pool.submit(self._execute_single_agent, episode_name, run_id, inspect_id, options)
                        f_mus = pool.submit(
                            self._execute_single_agent,
                            episode_name,
                            run_id,
                            music_id,
                            {**options, "align_shotlist": False},
                        )
                        ins_res = f_ins.result()
                        mus_res = f_mus.result()

                self._raise_if_cancelled(episode_name)
                ep_state_s1 = episode_store.get_episode_state(episode_name)
                ff_policy = str(options.get("freeframe_policy") or ep_state_s1.get("freeframe_policy") or "").strip().lower() or None
                ff_detected = bool(ins_res.get("inventory", {}).get("episode_config", {}).get("freeframe_detected"))
                if ff_detected and ff_policy not in ("continue_flat", "skip_freeframe"):
                    status = "waiting_gate"
                    summary = "检测到 FreeFrame 未固化视频，已暂停等待用户选择处理策略（按标准平面继续 / 跳过疑似 FreeFrame 片段）"
                    self._emit_log(episode_name, run_id, "orchestrator", summary, level="warn")
                else:
                    if ff_detected and ff_policy in ("continue_flat", "skip_freeframe"):
                        p_label = "按标准平面继续编排" if ff_policy == "continue_flat" else "跳过疑似 FreeFrame 片段继续"
                        self._emit_log(episode_name, run_id, "orchestrator", f"已应用 FreeFrame 策略：{p_label}", level="info")
                    bgm_name = Path(mus_res["beats"]["file"]).name if mus_res.get("beats", {}).get("file") else None
                    self._execute_single_agent(
                        episode_name,
                        run_id,
                        director_id,
                        {**options, "bgm_filename": bgm_name, "freeframe_policy": ff_policy},
                    )
                    self._raise_if_cancelled(episode_name)
                    self._execute_single_agent(
                        episode_name,
                        run_id,
                        align_id,
                        {**options, "bgm_filename": bgm_name, "align_shotlist": True},
                    )
                    status = "waiting_gate"
                    summary = "Stage 1 完成：分镜单与强拍对齐已就绪，停在【闸门 1】等待人工审批。"
                    self._emit_log(episode_name, run_id, "orchestrator", summary, level="warn")

            elif effective_mode == "stage2":
                self._emit_log(episode_name, run_id, "orchestrator", "Stage 2 启动：核验闸门 1 -> 720p 预览渲染 -> 视听 QA")
                ren_res = self._execute_single_agent(
                    episode_name,
                    run_id,
                    batches[0][0],
                    {**options, "render_mode": "preview"},
                )
                if ren_res.get("blocked"):
                    status = "waiting_gate"
                    summary = "已阻断：请先审批通过闸门 1（分镜单）"
                else:
                    self._raise_if_cancelled(episode_name)
                    self._execute_single_agent(
                        episode_name,
                        run_id,
                        batches[1][0],
                        {**options, "export_filename": ren_res["filename"], "generate_publish_kit": False},
                    )
                    status = "waiting_gate"
                    summary = f"Stage 2 完成：{ren_res['filename']} 已完成渲染与 QA，停在【闸门 2】等待用户审片。"
                    self._emit_log(episode_name, run_id, "orchestrator", summary, level="warn")

            elif effective_mode == "stage3":
                self._emit_log(episode_name, run_id, "orchestrator", "Stage 3 启动：核验闸门 2 -> 2K/原画终版渲染 -> 终版 QA 与发布包")
                ren_res = self._execute_single_agent(
                    episode_name,
                    run_id,
                    batches[0][0],
                    {**options, "render_mode": "final"},
                )
                if ren_res.get("blocked"):
                    status = "waiting_gate"
                    summary = "已阻断：请先审批通过闸门 2（预览验收）"
                else:
                    self._raise_if_cancelled(episode_name)
                    self._execute_single_agent(
                        episode_name,
                        run_id,
                        batches[1][0],
                        {
                            **options,
                            "export_filename": ren_res["filename"],
                            "generate_publish_kit": True,
                            "export_fcpxml": True,
                        },
                    )
                    summary = f"Stage 3 完成：终版 {ren_res['filename']}、QA、封面与 CC-BY 发布包已交付，待用户最终确认。"
                    self._emit_log(episode_name, run_id, "orchestrator", summary, level="success")
            elif effective_mode == "vertical":
                self._emit_log(episode_name, run_id, "orchestrator", "启动 9:16 竖屏高光派生流水线（RenderHudEngineer -> QualityAssuranceReviewer）")
                vres = self._execute_single_agent(
                    episode_name,
                    run_id,
                    "render_engineer",
                    {**options, "render_mode": "vertical"},
                )
                self._raise_if_cancelled(episode_name)
                self._execute_single_agent(
                    episode_name,
                    run_id,
                    "qa_publisher",
                    {"export_filename": vres["filename"], "generate_publish_kit": False},
                )
                summary = f"竖屏 9:16 派生完成：{vres['filename']}（{vres['size_mb']} MB）并已通过自动 QA"
                self._emit_log(episode_name, run_id, "orchestrator", summary, level="success")
            elif effective_mode == "highlights":
                self._emit_log(episode_name, run_id, "orchestrator", "导出高光片段（逐镜头调色短片，带校正后的拍摄时间，供 VeloTrace 路线影片）")
                hres = self._execute_single_agent(
                    episode_name,
                    run_id,
                    "render_engineer",
                    {**options, "render_mode": "highlights"},
                )
                if hres.get("blocked"):
                    status = "waiting_gate"
                    summary = "已阻断：请先审批通过闸门 1（分镜单）"
                else:
                    clips = (hres.get("manifest") or {}).get("clips") or []
                    summary = f"高光片段导出完成：{len(clips)} 段 → {hres.get('dir')}"
                    self._emit_log(episode_name, run_id, "orchestrator", summary, level="success")
            else:
                raise ValueError(f"不支持的执行模式: {effective_mode}")

        except Exception as exc:
            err_msg = str(exc)
            if self._is_cancelled(episode_name) or "任务已被用户中止" in err_msg:
                status = "cancelled"
                summary = "任务已被用户中止"
                self._emit_log(episode_name, run_id, "orchestrator", summary, level="warn")
            else:
                status = "failed"
                summary = f"工作流异常中止：{exc}"
                self._emit_log(episode_name, run_id, "orchestrator", summary, level="error")
        finally:
            self._persist_run_record(
                episode_name,
                {
                    "run_id": run_id,
                    "mode": mode,
                    "agent_id": agent_id,
                    "status": status,
                    "summary": summary,
                    "started_at": started_at,
                    "finished_at": _now_iso(),
                },
            )
            with self._lock:
                if self._active_runs.get(episode_name) == run_id:
                    del self._active_runs[episode_name]
            self.bus.publish(
                "episode_updated",
                {"episode": episode_name, "run_id": run_id, "status": status, "summary": summary},
            )


ORCHESTRATOR = MultiAgentOrchestrator()
