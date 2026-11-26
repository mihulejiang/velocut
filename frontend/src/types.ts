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
  id: 'media_inspector' | 'visual_director' | 'music_architect' | 'render_engineer' | 'qa_publisher';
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
}

export interface EpisodeDetail {
  name: string;
  video_mode?: string;
  video_mode_meta?: VideoModeMeta;
  raw_dir?: string;
  telemetry_file?: string | null;
  use_hud?: boolean;
  custom_hud_mov?: string | null;
  style_note?: string;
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
  telemetry_summary?: Record<string, any> | null;
  hud_sync?: Record<string, any> | null;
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
    export_filename?: string;
    mode?: string;
  } | null;
}

export type CanvasNodeKey =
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
