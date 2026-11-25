"""Antigravity 原生多智能体骑行 Vlog 剪辑工作流脚本（配合 run_workflow 工具执行）。

分三段调用以严格守住两大人工审批闸门：
- stage1_analyze_and_draft : 并行体检(素材+遥测+BGM) -> 视觉编导多模态看接触表出分镜单 -> 停在【闸门 1】
- stage2_preview_and_qa    : 闸门 1 通过后，节拍精确量化 -> HUD 同步核验与 720p 预览渲染 -> 抽帧+响度 QA -> 停在【闸门 2】
- stage3_final_and_publish : 闸门 2 通过后，2K/原画终版渲染 -> 终版全套 QA + 封面/CC-BY 发布包 + FCPXML -> 更新 PRODUCTION_LOG
"""

episode_name = args["episode_name"]
raw_dir = args.get("raw_dir", "")
telemetry_file = args.get("telemetry_file", "")
use_hud = bool(args.get("use_hud", False))
stage = args.get("stage", "stage1_analyze_and_draft")
target_duration = float(args.get("target_duration_sec", 90))
bgm_filename = args.get("bgm_filename", "")
color_preset = args.get("color_preset", "safa_hdr_daylight")

HARD_RULES = """
必须严格遵守工作区红线：
1. 原始素材绝对只读（禁止修改/移动/删除 raw_dir 或 00_raw/ 下任何文件，跳过 .lrv）。
2. 彻底禁用后期数字 ND 运动模糊（严禁 tmix / 径向模糊）与无缓动阶跃突加速，默认全片 1.0x 原速。
3. 所有导出成片与版本递增命名（-v1/-v2），绝不覆盖历史版本。
4. 若启用 HUD，叠加前必须完成 >=2 个视觉物理事件点的时间同步核验（offset_sec）并先调色后叠 HUD。
5. 复用项目已有 pipeline/ 模块与 presets/ 参数，不重复造轮子。
""".strip()

log(f"=== 启动骑行 Vlog 多智能体工作流 | 期次: {episode_name} | 阶段: {stage} ===")

if stage == "stage1_analyze_and_draft":
    phase("Stage 1A · 并行体检（素材 + 遥测 + BGM 推荐）")

    inspect_tasks = [
        {
            "role": "MediaTelemetryInspector · 素材与遥测体检",
            "prompt": f"""{HARD_RULES}

你是素材与遥测体检专家（MediaTelemetryInspector）。
目标期次：{episode_name}
原始素材目录：{raw_dir or '按期次已有配置或 00_raw/video'}
遥测文件：{telemetry_file or '无'}

请执行：
1. 使用 python3 调用 pipeline.episode_store（如期次不存在则 create_episode）与 pipeline.inspector.inspect_episode_media('{episode_name}') 完成原片 ffprobe 体检、FreeFrame 检测、风噪/动态分析及接触表生成。
2. 如提供了遥测文件，调用 pipeline.telemetry.analyze_episode_telemetry('{episode_name}', '{telemetry_file}') 输出遥测摘要与双事件点同步候选。
3. 核查产物文件已生成并返回结构化体检摘要。""",
            "schema": {
                "type": "object",
                "properties": {
                    "clip_count": {"type": "integer"},
                    "total_duration_sec": {"type": "number"},
                    "freeframe_detected": {"type": "boolean"},
                    "source_fps": {"type": "string"},
                    "clean_audio_clips": {"type": "array", "items": {"type": "string"}},
                    "telemetry_ready": {"type": "boolean"},
                    "summary": {"type": "string"},
                },
                "required": ["clip_count", "freeframe_detected", "summary"],
            },
        },
        {
            "role": "MusicBeatArchitect · 曲库匹配与节拍预分析",
            "prompt": f"""{HARD_RULES}

你是音乐与节拍架构师（MusicBeatArchitect）。
目标期次：{episode_name}
指定 BGM：{bgm_filename or '未指定，请从 assets/bgm/catalog.json 按 SAFA 电影速度感推荐 2-3 首并选定首选曲'}
目标成片时长：{target_duration} 秒

请执行：
1. 读取 assets/bgm/catalog.json，结合目标时长和骑行风格推荐最契合的合规曲目（记录许可协议与署名要求）。
2. 调用 pipeline.beat_sync.analyze_bgm_beats 对首选曲目做强拍/能量 Drop 分析并保存 beats.json。
3. 返回推荐曲目清单、首选曲 BPM/强拍间隔、选段起止理由。""",
            "schema": {
                "type": "object",
                "properties": {
                    "selected_bgm": {"type": "string"},
                    "license": {"type": "string"},
                    "bpm": {"type": "number"},
                    "strong_beat_interval_sec": {"type": "number"},
                    "drop_sec": {"type": "number"},
                    "alternatives": {"type": "array", "items": {"type": "string"}},
                    "summary": {"type": "string"},
                },
                "required": ["selected_bgm", "bpm", "summary"],
            },
        },
    ]

    inspect_res, music_res = await parallel(
        inspect_tasks,
        lambda t: agent(t["prompt"], schema=t["schema"], role=t["role"]),
    )
    log("素材体检完成:", inspect_res.get("summary"))
    log("音乐预分析完成:", music_res.get("summary"))

    if inspect_res.get("freeframe_detected"):
        log("检测到 FreeFrame 未固化视频！按红线暂停，需用户二选一（Gyroflow CLI / Insta360 Studio）。")
        print({"gate": "FREEFRAME_DECISION_REQUIRED", "inspect": inspect_res, "music": music_res})
    else:
        phase("Stage 1B · 视觉编导看片挑高光（生成闸门 1 分镜单）")
        director_res = await agent(
            f"""{HARD_RULES}

你是视觉编导与分镜师（VisualDirector）。
目标期次：{episode_name}
目标成片时长：约 {target_duration} 秒
素材体检结果：{inspect_res}
音乐分析结果：{music_res}
是否启用 HUD：{use_hud}

请执行：
1. 读取 episodes/{episode_name}/01_analysis/contact_sheets/ 下的接触表图片（多模态看片）及 activity_metrics.json / telemetry_summary.json（如有）。
2. 剔除手挡镜头、静止等待、虚焦或严重过曝废片；按 SAFA Brian 四幕电影速度感结构（起步 -> 提速追风 -> 巡航呼吸 -> 高潮收尾）精选连续流畅镜头，全片 1.0x 原速、digital_nd=false、硬切 >=85%。
3. 调用 pipeline.beat_sync.align_shotlist_to_beats 将切点对齐至强拍网格，并通过 pipeline.episode_store.save_shotlist 保存 shotlist_active.json 与 shotlist_active.md。
4. 绝对不要开始渲染！停在【闸门 1】等待用户审批。""",
            schema={
                "type": "object",
                "properties": {
                    "shot_count": {"type": "integer"},
                    "actual_total_sec": {"type": "number"},
                    "shotlist_md_path": {"type": "string"},
                    "highlights": {"type": "array", "items": {"type": "string"}},
                    "gate_1_ready": {"type": "boolean"},
                },
                "required": ["shot_count", "actual_total_sec", "gate_1_ready"],
            },
            role="VisualDirector · 多模态看片与分镜编排",
        )
        log("闸门 1 分镜单已生成:", director_res)
        print({"gate": "GATE_1_SHOTLIST_APPROVAL", "inspect": inspect_res, "music": music_res, "director": director_res})

elif stage == "stage2_preview_and_qa":
    phase("Stage 2A · 渲染 720p 预览版（HDR + 可选已核验 HUD）")
    render_res = await agent(
        f"""{HARD_RULES}

你是调色、HUD 与渲染工程师（RenderHudEngineer）。
目标期次：{episode_name}
HDR 主预设：{color_preset}
启用 HUD：{use_hud}

请先检查闸门 1（shotlist）是否已由用户批准。若已批准：
1. 若 use_hud=True，确认 episodes/{episode_name}/01_analysis/hud_sync_verified.json 已包含 >=2 个核验事件点；若尚未核验则停止并返回 blocked 原因。
2. 调用 pipeline.renderer.render_episode('{episode_name}', mode='preview', options={{'color_preset': '{color_preset}'}}) 渲染递增版本 preview-vN.mp4。
3. 返回导出路径与渲染关键参数。""",
        schema={
            "type": "object",
            "properties": {
                "blocked": {"type": "boolean"},
                "reason": {"type": "string"},
                "export_filename": {"type": "string"},
                "duration_sec": {"type": "number"},
            },
            "required": ["blocked", "export_filename"],
        },
        role="RenderHudEngineer · 720p 预览渲染",
    )
    log("预览渲染结果:", render_res)

    if not render_res.get("blocked"):
        phase("Stage 2B · 预览技术与视觉多模态 QA（准备闸门 2）")
        qa_res = await agent(
            f"""{HARD_RULES}

你是视听技术与画面质检官（QualityAssuranceReviewer）。
目标期次：{episode_name}
待检文件：{render_res['export_filename']}

请执行：
1. 调用 pipeline.qa_publish.run_video_qa('{episode_name}', '{render_res['export_filename']}') 完成 ffprobe 检验、EBU R128 响度实测（目标 -14 LUFS, <= -1.0 dBTP）及 6 点抽帧 QA。
2. 逐张实看 6 张 QA 截图，核查是否存在黑帧、色块、过曝死白、HUD 裁切或音画错位。
3. 严禁自动出终版！整理质检结论供用户在【闸门 2】审片验收。""",
            schema={
                "type": "object",
                "properties": {
                    "passed": {"type": "boolean"},
                    "lufs": {"type": "number"},
                    "true_peak_dbfs": {"type": "number"},
                    "av_diff_sec": {"type": "number"},
                    "visual_notes": {"type": "string"},
                },
                "required": ["passed", "visual_notes"],
            },
            role="QualityAssuranceReviewer · 预览 QA 复核",
        )
        log("预览 QA 完成:", qa_res)
        print({"gate": "GATE_2_PREVIEW_APPROVAL", "render": render_res, "qa": qa_res})
    else:
        print({"gate": "BLOCKED", "render": render_res})

elif stage == "stage3_final_and_publish":
    phase("Stage 3A · 2K/原画高码率终版渲染")
    final_res = await agent(
        f"""{HARD_RULES}

你是调色、HUD 与渲染工程师（RenderHudEngineer）。
目标期次：{episode_name}

请确认闸门 2（预览验收）已通过，随后调用 pipeline.renderer.render_episode('{episode_name}', mode='final', options={{'color_preset': '{color_preset}'}}) 渲染递增版本高清终版 final-vN.mp4。""",
        schema={
            "type": "object",
            "properties": {
                "blocked": {"type": "boolean"},
                "export_filename": {"type": "string"},
                "size_mb": {"type": "number"},
                "reason": {"type": "string"},
            },
            "required": ["blocked", "export_filename"],
        },
        role="RenderHudEngineer · 高清终版渲染",
    )
    log("终版渲染结果:", final_res)

    if not final_res.get("blocked"):
        phase("Stage 3B · 终版 QA、封面、CC-BY 发布包与 FCPXML")
        pub_res = await agent(
            f"""{HARD_RULES}

你是视听技术与画面质检官（QualityAssuranceReviewer）。
目标期次：{episode_name}
终版文件：{final_res['export_filename']}

请执行：
1. 调用 pipeline.qa_publish.run_video_qa('{episode_name}', '{final_res['export_filename']}') 并实看全部 6 张终版 QA 截图。
2. 调用 pipeline.qa_publish.generate_publish_kit('{episode_name}', '{final_res['export_filename']}') 生成封面帧与含 CC-BY 署名、分幕时间戳的发布文案。
3. 调用 pipeline.qa_publish.export_fcpxml('{episode_name}') 生成可选 NLE 工程文件。
4. 更新 episodes/{episode_name}/PRODUCTION_LOG.md，明确区分“技术质检通过”与“待用户终版确认”。""",
            schema={
                "type": "object",
                "properties": {
                    "qa_passed": {"type": "boolean"},
                    "publish_kit_path": {"type": "string"},
                    "fcpxml_path": {"type": "string"},
                    "summary": {"type": "string"},
                },
                "required": ["qa_passed", "summary"],
            },
            role="QualityAssuranceReviewer · 终版交付与发布包",
        )
        log("终版质检与发布包完成:", pub_res)
        print({"gate": "READY_FOR_USER_FINAL_ACCEPTANCE", "final": final_res, "publish": pub_res})
    else:
        print({"gate": "BLOCKED", "final": final_res})
