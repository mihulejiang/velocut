export interface HealthResponse {
  status: string;
  workspace_root: string;
  environment: {
    ffmpeg_version?: string;
    python_version?: string;
    node_version?: string;
    venv_exists?: boolean;
    encoders?: string[];
    optional_packages?: Record<string, boolean>;
    policy?: Record<string, unknown>;
  };
}

export interface GateRecord {
  status: 'pending' | 'approved' | 'revision_requested' | string;
  updated_at?: string | null;
  comment?: string;
  version?: string;
}

export interface AgentRecord {
  id: 'media_inspector' | 'segment_selector' | 'visual_director' | 'music_architect' | 'render_engineer' | 'qa_publisher';
  name: string;
  title: string;
  phase: string;
  description: string;
  status: 'idle' | 'running' | 'completed' | 'failed' | 'waiting_gate' | string;
  percent: number;
  summary: string;
  duration_sec?: number | null;
  artifacts?: string[];
}

export interface VideoModeMeta {
  id: string;
  name: string;
  short_name: string;
  badge: string;
  accent: string;
  aspect: string;
  default_duration_sec: number;
  shot_duration_range?: [number, number];
  default_use_hud: boolean;
  hud_style: 'safa_minimal' | 'kom_race' | string;
  default_color_preset: string;
  bgm_strategy: string;
  bgm_base_db: number;
  lock_climax_to_drop: boolean;
  enable_route_intro: boolean;
  enable_summary_outro: boolean;
  enable_voiceover_vad: boolean;
  enable_multicam: boolean;
  vertical_layout?: 'cinema_blur' | 'crop_fill' | string;
  description: string;
}

export interface EpisodeListItem {
  workflow?: WorkflowId;
  name: string;
  video_mode?: string;
  video_mode_short?: string;
  video_mode_badge?: string;
  raw_dir?: string;
  use_hud?: boolean;
  clip_count?: number;
  shot_count?: number;
  export_count?: number;
  latest_preview?: string | null;
  latest_final?: string | null;
  gate_1?: string;
  gate_2?: string;
  gates?: {
    gate_1_shotlist?: GateRecord;
    gate_2_preview?: GateRecord;
  };
}

export interface ShotItem {
  shot_id: string;
  act: string;
  clip_id?: string;
  filename: string;
  start_sec: number;
  end_sec: number;
  speed: number;
  n_frames?: number;
  out_dur_sec?: number;
  timeline_in_sec?: number;
  timeline_out_sec?: number;
  nearest_beat_err_ms?: number | null;
  digital_nd?: boolean;
  hud_enabled?: boolean;
  is_climax?: boolean;
  drop_locked?: boolean;
  transition_in?: string;
  audio_group?: string;
  /** 单镜调色预设；不填时渲染按幕次/备注关键词在整期日光与落日预设间自动选择。 */
  color_preset?: string;
  /** 单镜静音开关（开启后该镜原声置静音）。 */
  mute?: boolean;
  /** 单镜原声音量微调（dB，范围 -24 到 +12）。 */
  volume_db?: number;
  notes?: string;
}

export interface DropLockReport {
  enabled: boolean;
  locked: boolean;
  climax_shot_id?: string;
  target_drop_sec?: number;
  actual_in_sec?: number;
  error_ms?: number;
  delta_beats_applied?: number;
  adjusted_shots?: Array<{ shot_id: string; delta_beats: number; delta_sec: number }>;
  reason?: string;
}

export interface ShotlistDoc {
  episode_name?: string;
  variant?: string;
  raw_dir?: string;
  use_hud?: boolean;
  style?: string;
  target_fps?: number;
  actual_total_sec?: number;
  drop_lock_report?: DropLockReport;
  duration_bounds_report?: {
    min_duration_sec?: number | null;
    max_duration_sec?: number | null;
    actual_total_sec: number;
    satisfied: boolean;
  } | null;
  bgm?: {
    track?: string;
    artist?: string;
    license?: string;
    file?: string;
    bpm?: number;
    strong_beat_interval_sec?: number;
    bgm_start_sec?: number;
  };
  shots: ShotItem[];
}

export interface ClipCurationItem {
  clip_id: string;
  filename: string;
  duration_sec: number;
  score: number;
  curation_tier: 'highlight' | 'candidate' | 'skip_suggested' | string;
  reasons: string[];
  telemetry?: { matched?: boolean; avg_speed_kmh?: number | null; max_speed_kmh?: number | null };
  audio?: { clean_ratio?: number | null; heavy_wind_ratio?: number | null };
  visual?: {
    mean_visual_diff?: number | null;
    contact_sheet_analyzed?: boolean;
    horizon_skew_deg?: number | null;
    tilt_jitter_deg?: number | null;
    dark_frame_ratio?: number | null;
    overexposed_frame_ratio?: number | null;
    mean_sharpness?: number | null;
  };
}

export interface ClipCurationReport {
  episode_name: string;
  analyzed_at?: string;
  clip_count: number;
  highlight_count: number;
  candidate_count: number;
  skip_suggested_count: number;
  clips: ClipCurationItem[];
  per_clip_map?: Record<string, ClipCurationItem>;
  report_rel_path?: string;
}

export interface HudSyncAssistClip {
  clip_id: string;
  clip_filename: string;
  creation_time?: string | null;
  video_t_sec: number;
  crop_rel_path?: string | null;
  estimated_offset_sec?: number | null;
  correlation_score?: number | null;
  telemetry_at_zero?: Record<string, any> | null;
  telemetry_at_suggested?: Record<string, any> | null;
  offset_table?: Array<{
    offset_sec: number;
    telemetry_t_sec?: number;
    speed_kmh?: number | null;
    distance_km?: number | null;
    elevation_m?: number | null;
    hr?: number | null;
  }>;
}

export interface HudSyncAssistReport {
  episode_name: string;
  generated_at?: string;
  suggested_offset_sec: number;
  confidence: 'high' | 'medium' | 'low' | string;
  method?: string;
  correlation_score?: number;
  search_range_sec?: number;
  clips: HudSyncAssistClip[];
  report_rel_path?: string;
}

export interface ExportRecord {
  filename: string;
  kind: 'preview' | 'final' | 'vertical' | 'other' | string;
  version: number;
  size_mb: number;
  rel_path: string;
  mtime?: string;
  qa_frames?: Array<{ name: string; rel_path: string; time_sec?: number; mean_luma?: number }>;
  qa_report?: {
    passed?: boolean;
    inferred_from_log?: boolean;
    video?: {
      width?: number;
      height?: number;
      fps?: number;
      duration_sec?: number;
      bit_rate_kbps?: number;
    };
    audio?: { sample_rate?: number; channels?: number };
    av_diff_sec?: number | null;
    loudness?: {
      integrated_lufs?: number | null;
      lra_lu?: number | null;
      true_peak_dbfs?: number | null;
    };
    qa_frames?: Array<{ name?: string; label?: string; rel_path: string; time_sec?: number; mean_luma?: number }>;
    warnings?: string[];
    visual_anomalies?: Array<{
      type: string;
      severity: 'error' | 'warning' | string;
      frame: string;
      time_sec: number;
      message: string;
      metrics?: Record<string, any>;
    }>;
  } | null;
}

export interface LogEntry {
  episode?: string;
  run_id?: string;
  agent_id: string;
  level: 'info' | 'warn' | 'error' | 'success' | string;
  message: string;
  timestamp: string;
}

export interface BgmTrack {
  scene_id: string;
  scene_name: string;
  filename: string;
  title: string;
  artist: string;
  style_tag?: string;
  scene_fit?: string;
  license: string;
  attribution?: string;
  duration_sec: number;
  bitrate_kbps: number;
  estimated_bpm: number;
  exists?: boolean;
  is_local_upload?: boolean;
  is_custom?: boolean;
}

export interface VelotraceAthlete {
  ftp?: number | null;
  max_heart_rate?: number | null;
  weight_kg?: number | null;
}

/** 期次关联的 VeloTrace 活动。 */
export interface VelotraceLink {
  activity_id: string;
  name: string;
  start_time?: string | null;
  web_url?: string | null;
  athlete?: VelotraceAthlete | null;
  gpx_file: string;
  imported_at: string;
}

export interface VelotraceStatus {
  base_url: string | null;
  link_configured: boolean;
  import_configured: boolean;
  auth: 'api_key' | 'local_sign_in';
}

export interface VelotraceActivitySummary {
  activity_id: string;
  name: string;
  start_time?: string | null;
  start_date?: string | null;
  distance_km: number;
  elevation_gain_m?: number | null;
  web_url?: string | null;
  athlete?: VelotraceAthlete | null;
  gps_point_count: number;
  sensors: string[];
}

export interface VelotraceRecentActivity {
  id: string;
  name: string;
  start_time?: string | null;
  distance_m: number;
  elevation_gain_m?: number | null;
  moving_time_s?: number | null;
  activity_type?: string;
}

export interface TelemetrySpeedPoint {
  t_rel_sec: number;
  utc_iso?: string | null;
  epoch_sec?: number | null;
  speed_kmh: number;
  grade_pct: number;
  elevation_m?: number | null;
  distance_km?: number | null;
}

export interface TelemetrySpeedSeriesResponse {
  ok: boolean;
  episode_name: string;
  total_points: number;
  returned_points: number;
  duration_sec: number;
  start_utc?: string | null;
  start_epoch_sec?: number | null;
  max_speed_kmh: number;
  series: TelemetrySpeedPoint[];
  sync_candidates?: Array<{
    event_type: string;
    t_rel_sec: number;
    utc_iso?: string | null;
    speed_before_kmh?: number;
    speed_at_event_kmh?: number;
    speed_after_kmh?: number;
    description?: string;
  }>;
}

export interface CustomCoverRecord {
  name: string;
  filename?: string;
  version?: number;
  rel_path: string;
  mtime?: string | null;
  video_filename?: string;
  time_sec?: number;
  title?: string;
  subtitle?: string;
  show_metrics?: boolean;
  metrics_text?: string;
}

/** 03_export/highlights-vN：逐镜头调色短片，带校正后的拍摄时间，供 VeloTrace 路线影片按时间落位。 */
export interface HighlightExport {
  name: string;
  abs_dir: string;
  count: number;
  skipped: Array<{ shot_id: string; reason: string }>;
  offset_sec: number | null;
  offset_verified: boolean;
  resolution: string | null;
  exported_at: string | null;
}

/** 导入的 VeloTrace 骑行实况（渲染时按 film_position 放在开场或片尾）。 */
export interface VelotraceFilm {
  file: string;
  rel_path: string;
  source_name: string;
  duration_sec: number;
  width: number;
  height: number;
  vcodec?: string;
  imported_at: string;
}

export interface EpisodeDetail {
  workflow?: WorkflowId;
  segment?: SegmentSelection | null;
  derivatives?: Derivatives;
  name: string;
  video_mode?: string;
  video_mode_meta?: VideoModeMeta;
  raw_dir?: string;
  telemetry_file?: string | null;
  use_hud?: boolean;
  hud_style?: string | null;
  hud_scale?: number;
  hud_opacity?: number;
  route_intro_sec?: number;
  enable_route_intro?: boolean | null;
  summary_position?: 'after_intro' | 'outro' | 'none' | string;
  outro_fade_sec?: number;
  disable_bgm?: boolean;
  bgm_start_sec?: number | null;
  freeframe_policy?: 'continue_flat' | 'skip_freeframe' | null;
  burn_subtitles?: boolean | null;
  title_card?: { enabled: boolean; title?: string; subtitle?: string } | null;
  custom_hud_mov?: string | null;
  excluded_clips?: string[];
  style_note?: string;
  velotrace?: VelotraceLink | null;
  highlight_exports?: HighlightExport[];
  velotrace_film?: VelotraceFilm | null;
  intro_source?: 'route' | 'velotrace_film';
  film_position?: 'intro' | 'outro';
  film_keep_audio?: boolean;
  selected_final?: { filename: string; selected_at: string; comment?: string } | null;
  gates: {
    gate_1_shotlist: GateRecord;
    gate_2_preview: GateRecord;
  };
  final_status?: string;
  media_inventory?: {
    episode_config?: Record<string, any>;
    clips?: Array<Record<string, any>>;
  } | null;
  activity_summary?: ({
    per_clip_map?: Record<string, any>;
    per_clip?: Array<Record<string, any>> | Record<string, any>;
  } & Record<string, any>) | null;
  clip_curation?: ClipCurationReport | null;
  telemetry_summary?: Record<string, any> | null;
  hud_sync?: Record<string, any> | null;
  hud_sync_assist?: HudSyncAssistReport | null;
  last_audio_remux?: Record<string, any> | null;
  voiceover_analysis?: Record<string, any> | null;
  multicam_sync?: Record<string, any> | null;
  subtitles_rel_path?: string | null;
  route_intro_preview?: {
    intro_png_rel?: string;
    outro_png_rel?: string;
    intro_mp4_rel?: string;
  } | null;
  contact_sheets?: Array<{ name: string; rel_path: string }>;
  shotlist?: ShotlistDoc | null;
  shotlist_filename?: string | null;
  beats_summary?: Record<string, any> | null;
  exports?: ExportRecord[];
  custom_covers?: CustomCoverRecord[];
  publish_kit?: Record<string, any> | null;
  fcpxml_files?: Array<{ name: string; rel_path: string }>;
  production_log_md?: string;
  disk_usage?: { analysis_mb: number; work_mb: number; export_mb: number };
  workflow_runs?: Array<Record<string, any>>;
  agents?: AgentRecord[];
  active_run_id?: string | null;
  recent_logs?: LogEntry[];
  last_render_cache_stats?: {
    enabled: boolean;
    hits: number;
    misses: number;
    total: number;
    hit_ratio_pct: number;
    elapsed_sec: number;
    timeline_hit?: boolean;
    audio_mix_hit?: boolean;
    hud_overlay_hit?: boolean;
    export_filename?: string;
    mode?: string;
  } | null;
}

export type CanvasNodeKey = MainNodeKey | DeriveNodeKey;
export type MainNodeKey =
  | 'segment_selector'
  | 'input_media'
  | 'media_inspector'
  | 'visual_director'
  | 'gate_1_shotlist'
  | 'music_architect'
  | 'render_engineer'
  | 'qa_publisher';

export interface HudThemeMeta {
  id: string;
  name: string;
  short_name: string;
  subtitle: string;
  best_for: string;
  aspect: string;
  accent_hex: string;
}

export interface PresetsBundle {
  color: {
    policy?: Record<string, any>;
    default_preset?: string;
    presets: Record<string, Record<string, any>>;
  };
  audio: {
    master: Record<string, any>;
    groups: Record<string, Record<string, any>>;
  };
  hud: Record<string, any>;
  hud_themes?: HudThemeMeta[];
  modes?: {
    schema_version?: number;
    default_mode: string;
    modes: VideoModeMeta[];
  };
}

export interface SubtitlesResponse {
  ok: boolean;
  exists: boolean;
  source: string | null;
  rel_path: string | null;
  content: string;
  cue_count: number;
}

export type WorkflowId = 'montage' | 'climb';
export interface WorkflowTemplate {
  id: WorkflowId;
  title: string;
  nodes: Array<{
    id: MainNodeKey;
    type: 'input' | 'agent' | 'gate' | 'output';
    title: string;
    position: { x: number; y: number };
  }>;
  edges: [MainNodeKey, MainNodeKey][];
  gates: Array<{ id: keyof EpisodeDetail['gates']; node: MainNodeKey; subject: 'shotlist' | 'segment' | 'preview' }>;
  agents: Pick<AgentRecord, 'id' | 'name' | 'title' | 'phase' | 'description'>[];
  stages: Record<'stage1' | 'stage2' | 'stage3', AgentRecord['id'][][]>;
}

export type DeriveKind = 'vertical' | 'teaser' | 'cover' | 'copy';
export type DeriveNodeKey = 'derive_source' | 'derive_review' | 'derive_package' | DeriveKind;
export type VerticalLayout = 'cinema_blur' | 'crop_fill';
export interface DeriveOptions {
  kind?: DeriveKind;
  item_id?: string;
  count?: number;
  duration_sec?: number;
  layouts?: VerticalLayout[];
}
export interface DerivativeItem {
  id: string;
  kind: DeriveKind;
  file: string;
  status: 'pending' | 'running' | 'ready' | 'approved' | 'rejected' | 'failed';
  comment: string;
  created_at: string;
  source_final: string;
  stale: boolean;
  request?: { retry_of?: string };
  plan?: { beat_aligned: boolean };
  error?: string;
  layout?: VerticalLayout;
  duration_sec?: number;
}
export interface Derivatives {
  source_final: string;
  items: DerivativeItem[];
  package_dir?: string;
}

export interface SegmentStats {
  duration_sec: number;
  distance_km: number;
  ascent_m: number;
  avg_grade_pct: number;
  avg_speed_kmh: number;
  avg_hr?: number | null;
  avg_power?: number | null;
  vam: number;
  start_elevation_m: number;
  end_elevation_m: number;
}
export interface SegmentRange {
  start_t: number;
  end_t: number;
  stats: SegmentStats;
}
export interface SegmentSelection extends SegmentRange {
  shotlist_sha256?: string;
  preview_version?: string;
  source_id?: string;
  offset_sec?: number;
  source: 'auto' | 'manual';
  name: string;
  coverage_ratio: number;
  clips: Array<{ filename: string; start_sec: number; end_sec: number; tel_start_t: number; excluded: boolean }>;
  bgm_filename?: string;
}
export interface SegmentRequest {
  source: 'auto' | 'manual';
  start_t: number;
  end_t: number;
  name?: string;
  excluded?: string[];
  bgm_filename?: string;
  preview_only?: boolean;
}
export interface SegmentCandidates {
  candidates: SegmentRange[];
  profile: Array<{ t: number; elevation_m: number; distance_km: number }>;
}
