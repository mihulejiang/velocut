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

export interface EpisodeListItem {
  name: string;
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
  transition_in?: string;
  audio_group?: string;
  notes?: string;
}

export interface ShotlistDoc {
  episode_name?: string;
  variant?: string;
  raw_dir?: string;
  use_hud?: boolean;
  style?: string;
  target_fps?: number;
  actual_total_sec?: number;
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
  kind: 'preview' | 'final' | 'other' | string;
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
  raw_dir?: string;
  telemetry_file?: string | null;
  use_hud?: boolean;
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
  activity_summary?: Record<string, any> | null;
  telemetry_summary?: Record<string, any> | null;
  hud_sync?: Record<string, any> | null;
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
}

export type CanvasNodeKey =
  | 'input_media'
  | 'media_inspector'
  | 'visual_director'
  | 'gate_1_shotlist'
  | 'music_architect'
  | 'render_engineer'
  | 'qa_publisher';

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
}
