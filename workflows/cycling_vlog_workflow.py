"""VeloCut v2 Antigravity 原生多智能体骑行 Vlog 剪辑工作流脚本（配合 run_workflow 工具执行）。

分四阶段调用以严格守住两大人工审批闸门并支持 9:16 竖屏高光派生：
- stage1_analyze_and_draft : 并行体检(素材+遥测+模式专属 VAD/多机位 FFT 同步 + BGM 节拍) -> 视觉编导看接触表出分镜单 -> 停在【闸门 1】
- stage2_preview_and_qa    : 闸门 1 通过后，HUD 同步核验与增量缓存 720p 预览渲染 -> 抽帧+响度 QA -> 停在【闸门 2】
- stage3_final_and_publish : 闸门 2 通过后，2K/原画高码率终版渲染 -> 终版全套 QA + 封面/CC-BY 发布包 + FCPXML -> 更新 PRODUCTION_LOG
- vertical_highlight       : 基于期次分镜一键派生 9:16 竖屏高光切片（vertical-vN.mp4，cinema_blur / crop_fill）+ 自动 6 帧/响度 QA
"""

episode_name = args["episode_name"]
raw_dir = str(args.get("raw_dir") or "")
telemetry_file = str(args.get("telemetry_file") or "")
video_mode = str(args.get("video_mode") or "safa_cinema")
use_hud = bool(args.get("use_hud", False))
hud_style = str(args.get("hud_style") or "safa_minimal")
custom_hud_mov = str(args.get("custom_hud_mov") or "")
vertical_layout = str(args.get("vertical_layout") or "cinema_blur")
stage = str(args.get("stage") or "stage1_analyze_and_draft")
target_duration = float(args.get("target_duration_sec", 90))
bgm_filename = str(args.get("bgm_filename") or "")
color_preset = str(args.get("color_preset") or "safa_hdr_daylight")
disable_bgm = bool(args.get("disable_bgm", False))

# 允许显式传参覆盖模式默认，未传时由对应视频模式预设决定
enable_route_intro = args.get("enable_route_intro", None)
enable_summary_outro = args.get("enable_summary_outro", None)
burn_subtitles = args.get("burn_subtitles", None)
lock_climax_to_drop = args.get("lock_climax_to_drop", None)

render_options = {
    "video_mode": video_mode,
    "color_preset": color_preset,
    "use_hud": use_hud,
    "hud_style": hud_style,
    "disable_bgm": disable_bgm,
    "use_cache": True,
}
if custom_hud_mov:
    render_options["custom_hud_mov"] = custom_hud_mov
if enable_route_intro is not None:
    render_options["enable_route_intro"] = bool(enable_route_intro)
if enable_summary_outro is not None:
    render_options["enable_summary_outro"] = bool(enable_summary_outro)
if burn_subtitles is not None:
    render_options["burn_subtitles"] = bool(burn_subtitles)

HARD_RULES = """
必须严格遵守 VeloCut 工作区红线：
1. 原始素材绝对只读（禁止移动/改名/覆盖/删除 raw_dir 或 00_raw/ 下任何文件，扫描自动跳过 .lrv）。
2. 彻底禁用后期数字 ND 运动模糊（严禁 tmix / tblend / minterpolate / zoompan / boxblur / gblur / avgblur 施加于主画面）与无缓动阶跃突加速，全片锁定 1.0x 原速。
3. 所有导出成片严格递增命名（preview-vN / final-vN / vertical-vN），绝不覆盖用户已审看或选定的历史版本。
4. 若启用内置 HUD，叠加前必须完成 >=2 个视觉物理事件点的时间同步核验（hud_sync_verified.json 中的 offset_sec），且无论内置 5 套皮肤或外部透明 custom_hud_mov 均必须「先 HDR 调色、后叠 HUD」。
5. 统一复用 VeloCut 既有 pipeline/ 模块与 presets/ 固化参数（video_modes.json / color_grades.json / audio_profiles.json / hud_safa_minimal.json），不重复造轮子。
""".strip()

log(
    f"=== 启动 VeloCut v2 多智能体工作流 | 期次: {episode_name} | 模式: {video_mode} | "
    f"HUD: {use_hud} ({hud_style}) | 阶段: {stage} ==="
)

if stage == "stage1_analyze_and_draft":
    phase(f"Stage 1A · 并行体检（素材 + 遥测 + {video_mode} 专项分析 + BGM 节拍）")

    mode_inspect_steps = []
    if video_mode == "voiceover_guide":
        mode_inspect_steps.append(
            f"3. 【口播模式专项】调用 pipeline.voiceover.analyze_episode_voiceover('{episode_name}') 执行零依赖人声 VAD 活跃段检测并落盘 voiceover_analysis.json（若 .venv 已装 faster-whisper 可同步产出字幕草案）。"
        )
    elif video_mode == "group_multicam":
        mode_inspect_steps.append(
            f"3. 【团骑多机位专项】调用 pipeline.multicam.analyze_episode_multicam('{episode_name}') 完成机位角色归类（cam_a/cam_b/cam_follow/cam_drone）与 FFT 音频互相关同步，落盘 multicam_sync.json（含 offset_sec）。"
        )
    mode_extra_prompt = "\n".join(mode_inspect_steps)

    inspect_tasks = [
        {
            "role": "MediaTelemetryInspector · 素材/遥测与模式专项体检",
            "prompt": f"""{HARD_RULES}

你是 VeloCut 素材与遥测体检专家（MediaTelemetryInspector）。
目标期次：{episode_name}
视频模式：{video_mode}
原始素材目录：{raw_dir or '按期次已有配置或 00_raw/video'}
遥测文件：{telemetry_file or '无'}
启用 HUD：{use_hud} | HUD 皮肤：{hud_style} | 外部透明 HUD：{custom_hud_mov or '无'}

请执行：
1. 使用 python3 调用 pipeline.episode_store（如期次不存在则 create_episode(..., video_mode='{video_mode}', use_hud={use_hud})；如已存在则按需同步 video_mode/use_hud/custom_hud_mov 设置），随后调用 pipeline.inspector.inspect_episode_media('{episode_name}') 完成原片只读 ffprobe 体检、FreeFrame 检测、风噪/动态分析及接触表生成。
2. 如提供了遥测文件，调用 pipeline.telemetry.analyze_episode_telemetry('{episode_name}', '{telemetry_file}') 输出遥测摘要与双事件点同步候选。
3. 调用 pipeline.inspector.build_clip_curation_scores('{episode_name}') 自动粗筛素材（highlight / candidate / skip_suggested）；如启用 HUD 且已解析遥测，再调用 pipeline.telemetry.auto_estimate_hud_offset('{episode_name}') 预估校时偏移（仅供参考，仍须 ≥2 事件点人工核验）。两步失败只记警告，不阻断体检。
{mode_extra_prompt}
核查产物文件已生成并返回结构化体检摘要。""",
            "schema": {
                "type": "object",
                "properties": {
                    "clip_count": {"type": "integer"},
                    "total_duration_sec": {"type": "number"},
                    "freeframe_detected": {"type": "boolean"},
                    "source_fps": {"type": "string"},
                    "clean_audio_clips": {"type": "array", "items": {"type": "string"}},
                    "telemetry_ready": {"type": "boolean"},
                    "voiceover_ready": {"type": "boolean"},
                    "multicam_ready": {"type": "boolean"},
                    "summary": {"type": "string"},
                },
                "required": ["clip_count", "freeframe_detected", "summary"],
            },
        },
        {
            "role": "MusicBeatArchitect · 曲库匹配与节拍预分析",
            "prompt": f"""{HARD_RULES}

你是 VeloCut 音乐与节拍架构师（MusicBeatArchitect）。
目标期次：{episode_name}
视频模式：{video_mode}
禁用 BGM（纯原声模式）：{disable_bgm}
指定 BGM：{bgm_filename or '未指定，请从 assets/bgm/catalog.json 按视频模式风格推荐 2-3 首并选定首选曲'}
目标成片时长：{target_duration} 秒
高潮撞 Drop 锁定：{lock_climax_to_drop if lock_climax_to_drop is not None else '按模式默认'}

请执行：
1. 若 disable_bgm 为 True：记录“纯环境原声模式，不叠加 BGM”，直接返回 selected_bgm=""、bpm=0 及摘要，无需分析曲库。
2. 若 disable_bgm 为 False：读取 assets/bgm/catalog.json，结合视频模式（{video_mode}）与目标时长匹配最契合的免版权/CC-BY 合规曲目（明确记录许可与署名要求），并调用 pipeline.beat_sync.analyze_bgm_beats 对首选曲目做强拍/能量 Drop 分析并保存至 episodes/{episode_name}/01_analysis/beats.json。
3. 返回推荐曲目清单、首选曲 BPM/强拍间隔、主 Drop 时间点与选段理由。""",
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
        phase(f"Stage 1B · 视觉编导看片挑高光（{video_mode} · 生成闸门 1 分镜单）")
        director_res = await agent(
            f"""{HARD_RULES}

你是 VeloCut 视觉编导与分镜师（VisualDirector）。
目标期次：{episode_name}
视频模式：{video_mode}
目标成片时长：约 {target_duration} 秒
素材体检结果：{inspect_res}
音乐分析结果：{music_res}
是否启用 HUD：{use_hud}（皮肤：{hud_style}，外部透明 HUD：{custom_hud_mov or '无'}）
禁用 BGM：{disable_bgm}
高潮撞 Drop 锁定：{lock_climax_to_drop if lock_climax_to_drop is not None else '按模式默认'}
开场轨迹 / 片尾账单 / 字幕压制：route_intro={enable_route_intro}, summary_outro={enable_summary_outro}, burn_subtitles={burn_subtitles}

请执行：
1. 读取 episodes/{episode_name}/01_analysis/contact_sheets/ 下的接触表图片（多模态看片），结合 activity_metrics.json 以及已生成的 telemetry_summary.json / voiceover_analysis.json / multicam_sync.json。
2. 剔除手挡镜头、静止等待、虚焦或严重过曝废片；可先调用 pipeline.inspector.auto_draft_shotlist('{episode_name}', target_duration_sec={target_duration}, video_mode='{video_mode}') 生成模式化基线，再基于接触表看片精细筛选并优化：
   - safa_cinema：四幕速度感结构、≥85% 强拍硬切；
   - kom_descent：连贯长镜头压弯/爬坡、保留真实破风原声；
   - voiceover_guide：优先采用人声 VAD 清晰讲解段、设置 audio_group='voiceover' 触发 BGM 闪避；
   - vertical_sprint：高密度 2.4–4.8s 强拍快切；
   - group_multicam：依据 multicam_sync.json 的 offset_sec 时间对齐并交替切入主/副机位；
   - touring_story：按拍摄时间晨→午→暮分幕叙事。
   全片严格锁定 speed=1.0、digital_nd=False。
3. 若 disable_bgm 为 False，调用 pipeline.beat_sync.align_shotlist_to_beats 将切点整帧量化至强拍网格（传入 media_inventory 防止越过原片结尾，按 lock_climax_to_drop 参数决定是否高潮撞 Drop）。
4. 通过 pipeline.episode_store.save_shotlist 保存 shotlist_active.json 与 shotlist_active.md。
5. 绝对不要开始渲染！停在【闸门 1】等待用户审批。""",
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
        print(
            {
                "gate": "GATE_1_SHOTLIST_APPROVAL",
                "video_mode": video_mode,
                "inspect": inspect_res,
                "music": music_res,
                "director": director_res,
            }
        )

elif stage == "stage2_preview_and_qa":
    phase(f"Stage 2A · 渲染 720p 预览版（{video_mode} · 增量缓存 + HDR + 可选 HUD/字幕）")
    render_res = await agent(
        f"""{HARD_RULES}

你是 VeloCut 调色、HUD 与渲染工程师（RenderHudEngineer）。
目标期次：{episode_name}
视频模式：{video_mode}
渲染参数 options：{render_options}

请先检查闸门 1（gate_1_shotlist）是否已由用户批准（approved）。若未批准，立即停止并返回 blocked=True 及 reason。
若已批准：
1. 若 use_hud=True 且未提供已同步的外部 custom_hud_mov，确认 episodes/{episode_name}/01_analysis/hud_sync_verified.json 已包含 >=2 个已核验视觉事件点；若尚未核验则停止并返回 blocked=True 及 reason。
2. 调用 pipeline.renderer.render_episode('{episode_name}', mode='preview', options={render_options!r}) 渲染递增版本 preview-vN.mp4（自动复用 02_work/segment_cache 增量缓存，严格执行先 HDR 调色后叠 HUD/字幕与两遍 EBU R128 响度归一）。
3. 返回导出文件名、时长、缓存命中统计与关键参数。""",
        schema={
            "type": "object",
            "properties": {
                "blocked": {"type": "boolean"},
                "reason": {"type": "string"},
                "export_filename": {"type": "string"},
                "duration_sec": {"type": "number"},
                "cache_hit_ratio_pct": {"type": "number"},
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

你是 VeloCut 视听技术与画面质检官（QualityAssuranceReviewer）。
目标期次：{episode_name}
待检文件：{render_res['export_filename']}

请执行：
1. 调用 pipeline.qa_publish.run_video_qa('{episode_name}', '{render_res['export_filename']}') 完成 ffprobe 检验、EBU R128 响度实测（目标 -14.0 ± 2.0 LUFS，真峰值严格 <= -1.0 dBTP）及 6 点抽帧 QA。
2. 逐张实看全部 6 张 QA 截图，核查是否存在黑帧、色块、过曝死白、HUD/字幕裁切或音画错位。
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
    phase(f"Stage 3A · 2K/原画高码率终版渲染（{video_mode} · 增量缓存）")
    final_res = await agent(
        f"""{HARD_RULES}

你是 VeloCut 调色、HUD 与渲染工程师（RenderHudEngineer）。
目标期次：{episode_name}
视频模式：{video_mode}
渲染参数 options：{render_options}

请先确认闸门 2（gate_2_preview）已由用户批准（approved）；若未批准，立即停止并返回 blocked=True 及 reason。
若已批准，调用 pipeline.renderer.render_episode('{episode_name}', mode='final', options={render_options!r}) 渲染递增版本高清终版 final-vN.mp4。""",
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

你是 VeloCut 视听技术与画面质检官（QualityAssuranceReviewer）。
目标期次：{episode_name}
终版文件：{final_res['export_filename']}

请执行：
1. 调用 pipeline.qa_publish.run_video_qa('{episode_name}', '{final_res['export_filename']}') 并实看全部 6 张终版 QA 截图（核查 -14 LUFS、真峰值 <= -1.0 dBTP、音画同步与画质）。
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

elif stage == "vertical_highlight":
    vertical_target_dur = target_duration if target_duration <= 60.0 else 25.0
    vertical_options = {
        "layout": vertical_layout,
        "target_duration_sec": vertical_target_dur,
        "color_preset": color_preset,
        "disable_bgm": disable_bgm,
    }
    phase(f"Vertical Highlight · 9:16 竖屏高光派生（{vertical_layout} · {vertical_target_dur:.0f}s）")
    vert_res = await agent(
        f"""{HARD_RULES}

你是 VeloCut 竖屏高光与渲染工程师（RenderHudEngineer）。
目标期次：{episode_name}
竖屏版式 layout：{vertical_layout}
目标竖屏时长：{vertical_target_dur} 秒
渲染选项 options：{vertical_options}

请执行：
1. 检查期次已有有效分镜单且闸门 1（gate_1_shotlist）已批准（approved）；若尚未批准，立即停止并返回 blocked=True 及 reason。
2. 调用 pipeline.vertical_export.render_vertical_highlight('{episode_name}', options={vertical_options!r}) 派生 1080x1920（9:16）递增版本 vertical-vN.mp4（自动精选高光镜、Drop 前 2 拍切入、1.0x 原速 + HDR + 两遍 EBU R128 响度归一）。
3. 返回导出文件名、时长、体积与精选镜头列表。""",
        schema={
            "type": "object",
            "properties": {
                "blocked": {"type": "boolean"},
                "reason": {"type": "string"},
                "export_filename": {"type": "string"},
                "layout": {"type": "string"},
                "duration_sec": {"type": "number"},
                "size_mb": {"type": "number"},
                "selected_shots": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["blocked", "export_filename"],
        },
        role="RenderHudEngineer · 9:16 竖屏高光派生",
    )
    log("竖屏高光渲染结果:", vert_res)

    if not vert_res.get("blocked"):
        phase("Vertical QA · 竖屏成片技术与画面安全区抽检")
        vqa_res = await agent(
            f"""{HARD_RULES}

你是 VeloCut 视听技术与画面质检官（QualityAssuranceReviewer）。
目标期次：{episode_name}
待检竖屏文件：{vert_res['export_filename']}

请执行：
1. 调用 pipeline.qa_publish.run_video_qa('{episode_name}', '{vert_res['export_filename']}') 完成 1080x1920 流参数检验、EBU R128 响度实测（-14 LUFS，真峰值 <= -1.0 dBTP）及 6 点关键帧抽检。
2. 逐张实看全部 6 张竖屏 QA 截图，重点核查 9:16 主体构图、顶部标题与底部数据签是否避开抖音/小红书交互遮挡区、无黑帧或过曝死白。
3. 整理质检报告，供用户审看竖屏成片。""",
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
            role="QualityAssuranceReviewer · 竖屏 9:16 QA 复核",
        )
        log("竖屏 QA 完成:", vqa_res)
        print({"gate": "READY_FOR_VERTICAL_ACCEPTANCE", "vertical": vert_res, "qa": vqa_res})
    else:
        print({"gate": "BLOCKED", "vertical": vert_res})

else:
    raise ValueError(
        f"不支持的 stage 参数: {stage!r}（仅允许 stage1_analyze_and_draft / stage2_preview_and_qa / "
        "stage3_final_and_publish / vertical_highlight）"
    )
