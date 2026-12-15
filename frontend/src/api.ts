import type {
  BgmTrack,
  CustomCoverRecord,
  EpisodeDetail,
  EpisodeListItem,
  HealthResponse,
  HudThemeMeta,
  PresetsBundle,
  ShotlistDoc,
  SubtitlesResponse,
  TelemetrySpeedSeriesResponse,
  VelotraceActivitySummary,
  VelotraceLink,
  VelotraceRecentActivity,
  VelotraceStatus,
  VideoModeMeta,
  WorkflowTemplate,
  WorkflowId,
  DeriveOptions,
  Derivatives,
  SegmentRequest,
  SegmentCandidates,
  SegmentSelection,
} from './types';

export function mediaUrl(relPath: string): string {
  if (!relPath) return '';
  const cleaned = relPath.replace(/^\/+/, '');
  // 在线演示把媒体作为静态文件放在站点子路径下，正式版由本机服务的 /media 提供。
  const root = import.meta.env.VITE_DEMO === 'true' ? import.meta.env.BASE_URL : '/';
  return root + 'media/workspace/' + cleaned.split('/').map((seg) => encodeURIComponent(seg)).join('/');
}

async function apiRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
  });
  const text = await res.text();
  let data: any = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { error: text };
  }
  if (!res.ok) {
    throw new Error(data?.error || `HTTP ${res.status}`);
  }
  return data as T;
}

export const api = {
  getHealth: () => apiRequest<HealthResponse>('/api/health'),
  getModes: () => apiRequest<{ default_mode: string; modes: VideoModeMeta[] }>('/api/modes'),
  listEpisodes: () => apiRequest<{ episodes: EpisodeListItem[] }>('/api/episodes'),
  getWorkflows: () => apiRequest<{ workflows: WorkflowTemplate[] }>('/api/workflows'),
  runDerive: (name: string, payload: DeriveOptions = {}) =>
    apiRequest<{ ok: boolean; run_id: string }>(`/api/episodes/${encodeURIComponent(name)}/derive/run`, {
      method: 'POST', body: JSON.stringify(payload),
    }),
  reviewDerive: (name: string, payload: { item_id: string; status: 'approved' | 'rejected'; comment: string }) =>
    apiRequest<{ ok: boolean; derivatives: Derivatives }>(`/api/episodes/${encodeURIComponent(name)}/derive/review`, {
      method: 'POST', body: JSON.stringify(payload),
    }),
  revealDerive: (name: string) =>
    apiRequest<{ ok: boolean; abs_dir: string }>(`/api/episodes/${encodeURIComponent(name)}/derive/reveal`, {
      method: 'POST', body: '{}',
    }),
  getSegmentCandidates: (name: string) =>
    apiRequest<SegmentCandidates>(`/api/episodes/${encodeURIComponent(name)}/segment/candidates`),
  selectSegment: (name: string, payload: SegmentRequest) =>
    apiRequest<{ ok: boolean; segment: SegmentSelection }>(`/api/episodes/${encodeURIComponent(name)}/segment/select`, {
      method: 'POST', body: JSON.stringify(payload),
    }),
  createEpisode: (payload: {
    workflow?: WorkflowId;
    name: string;
    raw_dir: string;
    telemetry_file?: string;
    use_hud?: boolean;
    style_note?: string;
    video_mode?: string;
  }) => apiRequest<{ ok: boolean; episode: any }>('/api/episodes', { method: 'POST', body: JSON.stringify(payload) }),

  getEpisode: (name: string) => apiRequest<EpisodeDetail>(`/api/episodes/${encodeURIComponent(name)}`),

  renameEpisode: (name: string, new_name: string) =>
    apiRequest<{ ok: boolean; old_name: string; new_name: string; state?: any }>(
      `/api/episodes/${encodeURIComponent(name)}/rename`,
      { method: 'POST', body: JSON.stringify({ new_name }) }
    ),

  deleteEpisode: (name: string) =>
    apiRequest<{ ok: boolean; deleted: string; moved_to_trash: boolean; trash_name?: string }>(
      `/api/episodes/${encodeURIComponent(name)}`,
      { method: 'DELETE' }
    ),

  getSubtitles: (name: string) =>
    apiRequest<SubtitlesResponse>(`/api/episodes/${encodeURIComponent(name)}/subtitles`),

  saveSubtitles: (name: string, content: string) =>
    apiRequest<{ ok: boolean; exists: boolean; source: string; rel_path: string; cue_count: number; bytes: number }>(
      `/api/episodes/${encodeURIComponent(name)}/subtitles`,
      { method: 'PUT', body: JSON.stringify({ content }) }
    ),

  setEpisodeMode: (name: string, video_mode: string, apply_recommended_hud = false) =>
    apiRequest<{ ok: boolean; video_mode: string; video_mode_meta: VideoModeMeta; use_hud: boolean }>(
      `/api/episodes/${encodeURIComponent(name)}/mode`,
      { method: 'PUT', body: JSON.stringify({ video_mode, apply_recommended_hud }) }
    ),

  updateEpisodeSettings: (
    name: string,
    payload: {
      raw_dir?: string;
      use_hud?: boolean;
      hud_style?: string;
      hud_scale?: number;
      hud_opacity?: number;
      route_intro_sec?: number;
      enable_route_intro?: boolean;
      summary_position?: 'after_intro' | 'outro' | 'none';
      outro_fade_sec?: number;
      disable_bgm?: boolean;
      bgm_start_sec?: number | null;
      freeframe_policy?: 'continue_flat' | 'skip_freeframe' | null;
      burn_subtitles?: boolean;
      title_card?: { enabled: boolean; title?: string; subtitle?: string };
      telemetry_file?: string;
      style_note?: string;
      custom_hud_mov?: string;
      intro_source?: 'route' | 'velotrace_film';
      film_position?: 'intro' | 'outro';
      film_keep_audio?: boolean;
      excluded_clips?: string[];
    }
  ) =>
    apiRequest<{ ok: boolean; state?: any; episode?: any; use_hud?: boolean; custom_hud_mov?: string | null }>(
      `/api/episodes/${encodeURIComponent(name)}/settings`,
      { method: 'PUT', body: JSON.stringify(payload) }
    ),

  getHandoffPrompt: (name: string) =>
    apiRequest<{ ok: boolean; episode: string; prompt: string }>(
      `/api/episodes/${encodeURIComponent(name)}/handoff-prompt`
    ),

  analyzeVoiceover: (name: string, run_whisper = false) =>
    apiRequest<{ ok: boolean; voiceover: any }>(`/api/episodes/${encodeURIComponent(name)}/voiceover/analyze`, {
      method: 'POST',
      body: JSON.stringify({ run_whisper }),
    }),

  syncMulticam: (name: string) =>
    apiRequest<{ ok: boolean; multicam: any }>(`/api/episodes/${encodeURIComponent(name)}/multicam/sync`, {
      method: 'POST',
      body: JSON.stringify({}),
    }),

  saveMulticamOverrides: (
    name: string,
    overrides: Array<{ filename: string; angle?: string; offset_sec?: number }>
  ) =>
    apiRequest<{ ok: boolean; multicam: any }>(`/api/episodes/${encodeURIComponent(name)}/multicam/overrides`, {
      method: 'PUT',
      body: JSON.stringify({ overrides }),
    }),

  previewRouteIntro: (
    name: string,
    payload?: {
      title?: string;
      subtitle?: string;
      duration_sec?: number;
      summary_position?: 'after_intro' | 'outro' | 'none';
      use_basemap?: boolean;
    }
  ) =>
    apiRequest<{ ok: boolean; intro: any; outro: any }>(`/api/episodes/${encodeURIComponent(name)}/route-intro/preview`, {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    }),

  saveShotlist: (name: string, shotlist: ShotlistDoc) =>
    apiRequest<{ ok: boolean; shotlist: ShotlistDoc }>(`/api/episodes/${encodeURIComponent(name)}/shotlist`, {
      method: 'PUT',
      body: JSON.stringify({ shotlist }),
    }),

  alignShotlistBeats: (
    name: string,
    bgm_filename: string,
    options?: {
      target_duration_sec?: number;
      lock_climax_to_drop?: boolean;
      climax_shot_id?: string;
      min_duration_sec?: number;
      max_duration_sec?: number;
    }
  ) =>
    apiRequest<{
      ok: boolean;
      shotlist: ShotlistDoc;
      beats: any;
      drop_lock_report?: any;
      duration_bounds_report?: any;
    }>(
      `/api/episodes/${encodeURIComponent(name)}/shotlist/align-beats`,
      {
        method: 'POST',
        body: JSON.stringify({
          bgm_filename,
          target_duration_sec: options?.target_duration_sec,
          lock_climax_to_drop: options?.lock_climax_to_drop ?? true,
          climax_shot_id: options?.climax_shot_id,
          min_duration_sec: options?.min_duration_sec,
          max_duration_sec: options?.max_duration_sec,
        }),
      }
    ),

  buildClipCuration: (name: string) =>
    apiRequest<{ ok: boolean; clip_curation: any }>(
      `/api/episodes/${encodeURIComponent(name)}/media/curation-scores`,
      { method: 'POST', body: JSON.stringify({}) }
    ),

  remuxAudio: (
    name: string,
    payload: {
      source_export: string;
      bgm_filename?: string;
      bgm_start_sec?: number;
      bgm_base_db?: number;
      disable_bgm?: boolean;
      bgm_auto_level?: boolean;
    }
  ) =>
    apiRequest<{ ok: boolean; remux: any }>(
      `/api/episodes/${encodeURIComponent(name)}/audio/remux`,
      { method: 'POST', body: JSON.stringify(payload) }
    ),

  exportHighlights: (name: string, payload: { color_preset?: string; shot_ids?: string[] } = {}) =>
    apiRequest<{ ok: boolean; run_id: string }>(`/api/episodes/${encodeURIComponent(name)}/export/highlights`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  revealHighlights: (name: string, dirName: string) =>
    apiRequest<{ ok: boolean; abs_dir: string }>(`/api/episodes/${encodeURIComponent(name)}/highlights/reveal`, {
      method: 'POST',
      body: JSON.stringify({ name: dirName }),
    }),

  exportVertical: (
    name: string,
    payload: {
      layout: 'cinema_blur' | 'crop_fill';
      target_duration_sec: number;
      headline?: string;
      subline?: string;
      color_preset?: string;
      shot_ids?: string[];
      use_hud?: boolean;
      hud_style?: string;
    }
  ) =>
    apiRequest<{ ok: boolean; run_id: string }>(`/api/episodes/${encodeURIComponent(name)}/export/vertical`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateGate: (
    name: string,
    gate: 'gate_1_shotlist' | 'gate_2_preview',
    payload: { status: 'approved' | 'revision_requested'; comment: string; version?: string }
  ) =>
    apiRequest<{ ok: boolean; gates: any }>(`/api/episodes/${encodeURIComponent(name)}/gates/${gate}`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getPresets: () => apiRequest<PresetsBundle>('/api/presets'),
  savePreset: (kind: 'color' | 'audio' | 'hud', payload: any) =>
    apiRequest<{ ok: boolean }>(`/api/presets/${kind}`, { method: 'PUT', body: JSON.stringify(payload) }),

  getBgmCatalog: () => apiRequest<{ tracks: BgmTrack[]; total_tracks: number }>('/api/bgm'),
  deleteBgm: (filename: string) =>
    apiRequest<{ ok: boolean; deleted: string; title?: string; catalog: { tracks: BgmTrack[]; total_tracks: number } }>(
      `/api/bgm/${encodeURIComponent(filename)}`,
      { method: 'DELETE' }
    ),
  analyzeBgm: (payload: { filename: string; episode_name?: string; target_duration_sec?: number }) =>
    apiRequest<{ ok: boolean; beats: any }>('/api/bgm/analyze', { method: 'POST', body: JSON.stringify(payload) }),
  uploadBgm: async (
    file: File,
    meta?: { title?: string; artist?: string; license?: string }
  ): Promise<{ ok: boolean; track: BgmTrack; catalog: { tracks: BgmTrack[]; total_tracks: number } }> => {
    const params = new URLSearchParams({ filename: file.name });
    if (meta?.title?.trim()) params.set('title', meta.title.trim());
    if (meta?.artist?.trim()) params.set('artist', meta.artist.trim());
    if (meta?.license?.trim()) params.set('license', meta.license.trim());
    const res = await fetch(`/api/bgm/upload?${params.toString()}`, {
      method: 'POST',
      headers: {
        'Content-Type': file.type || 'application/octet-stream',
      },
      body: file,
    });
    const text = await res.text();
    let data: any = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { error: text };
    }
    if (!res.ok) {
      throw new Error(data?.error || `HTTP ${res.status}`);
    }
    return data;
  },

  uploadVelotraceFilm: async (name: string, file: File): Promise<{ ok: boolean; velotrace_film: any }> => {
    const params = new URLSearchParams({ filename: file.name });
    const res = await fetch(`/api/episodes/${encodeURIComponent(name)}/velotrace-film?${params.toString()}`, {
      method: 'POST',
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      body: file,
    });
    const text = await res.text();
    let data: any = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { error: text };
    }
    if (!res.ok) throw new Error(data?.error || `HTTP ${res.status}`);
    return data;
  },

  rawClipUrl: (name: string, filename: string) =>
    // 在线演示的原片作为静态文件随站点发布。
    import.meta.env.VITE_DEMO === 'true'
      ? `${import.meta.env.BASE_URL}media/raw/${encodeURIComponent(filename)}`
      : `/api/episodes/${encodeURIComponent(name)}/raw-clip?file=${encodeURIComponent(filename)}`,

  makeRawClipProxy: (name: string, file: string) =>
    apiRequest<{ ok: boolean; rel_path: string }>(`/api/episodes/${encodeURIComponent(name)}/raw-clip/proxy`, {
      method: 'POST',
      body: JSON.stringify({ file }),
    }),

  getVelotraceStatus: () => apiRequest<VelotraceStatus>('/api/velotrace/status'),

  listVelotraceActivities: (limit = 25) =>
    apiRequest<{ ok: boolean; activities: VelotraceRecentActivity[]; total?: number; base_url?: string | null }>(
      `/api/velotrace/activities?limit=${encodeURIComponent(String(limit))}`
    ),

  getVelotraceActivity: (ref: string) =>
    apiRequest<{ ok: boolean; activity: VelotraceActivitySummary }>(
      `/api/velotrace/activities/${encodeURIComponent(ref)}`
    ),

  importVelotrace: (name: string, activity: string) =>
    apiRequest<{ ok: boolean; velotrace: VelotraceLink; summary: VelotraceActivitySummary; reused: boolean }>(
      `/api/episodes/${encodeURIComponent(name)}/velotrace-import`,
      { method: 'POST', body: JSON.stringify({ activity }) }
    ),

  analyzeTelemetry: (name: string, telemetry_file: string) =>
    apiRequest<{ ok: boolean; telemetry_summary: any; telemetry_file: string }>(
      `/api/episodes/${encodeURIComponent(name)}/telemetry/analyze`,
      { method: 'POST', body: JSON.stringify({ telemetry_file }) }
    ),

  getTelemetrySpeedSeries: (name: string, maxPoints = 360) =>
    apiRequest<TelemetrySpeedSeriesResponse>(
      `/api/episodes/${encodeURIComponent(name)}/telemetry/speed-series?max_points=${encodeURIComponent(String(maxPoints))}`
    ),

  verifyHudSync: (
    name: string,
    offset_sec: number,
    events: Array<{ clip_filename: string; video_t_sec: number; event_type: string; label?: string }>
  ) =>
    apiRequest<{ ok: boolean; hud_sync: any }>(`/api/episodes/${encodeURIComponent(name)}/hud/verify-sync`, {
      method: 'POST',
      body: JSON.stringify({ offset_sec, events }),
    }),

  autoEstimateHudSync: (
    name: string,
    payload?: { clip_filenames?: string[]; search_range_sec?: number; max_clips?: number }
  ) =>
    apiRequest<{ ok: boolean; hud_sync_assist: any }>(
      `/api/episodes/${encodeURIComponent(name)}/hud/auto-sync-preview`,
      {
        method: 'POST',
        body: JSON.stringify(payload || {}),
      }
    ),

  previewHud: (
    name: string,
    payload: {
      telemetry_file?: string;
      sample_t_sec?: number;
      hud_style?: string;
      hud_scale?: number;
      hud_opacity?: number;
    }
  ) =>
    apiRequest<{
      ok: boolean;
      preview: { rel_path: string; sample: any; width: number; height: number; hud_style?: string; hud_scale?: number; hud_opacity?: number };
    }>(`/api/episodes/${encodeURIComponent(name)}/hud/preview`, { method: 'POST', body: JSON.stringify(payload) }),

  getHudThemes: () => apiRequest<{ themes: HudThemeMeta[] }>('/api/hud/themes'),

  previewHudGallery: (
    name: string,
    payload?: { telemetry_file?: string; sample_t_sec?: number; hud_scale?: number; hud_opacity?: number }
  ) =>
    apiRequest<{
      ok: boolean;
      gallery: {
        episode: string;
        is_demo_sample: boolean;
        sample: any;
        items: Array<HudThemeMeta & { rel_path: string; width: number; height: number }>;
      };
    }>(`/api/episodes/${encodeURIComponent(name)}/hud/gallery`, {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    }),

  runAgents: (
    name: string,
    payload: { mode: 'auto_next_gate' | 'stage1' | 'stage2' | 'stage3' | 'single'; agent_id?: string; options?: Record<string, any> }
  ) =>
    apiRequest<{ ok: boolean; run_id: string }>(`/api/episodes/${encodeURIComponent(name)}/agents/run`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  cancelAgents: (name: string) =>
    apiRequest<{ ok: boolean; cancelled?: boolean; message?: string }>(
      `/api/episodes/${encodeURIComponent(name)}/agents/cancel`,
      { method: 'POST', body: JSON.stringify({}) }
    ),

  generatePublishKit: (name: string, payload: { export_filename?: string; include_fcpxml?: boolean }) =>
    apiRequest<{ ok: boolean; publish_kit: any; fcpxml_rel_path?: string }>(
      `/api/episodes/${encodeURIComponent(name)}/publish-kit`,
      { method: 'POST', body: JSON.stringify(payload) }
    ),

  generateCustomCover: (
    name: string,
    payload: {
      video_filename?: string;
      time_sec: number;
      title?: string;
      subtitle?: string;
      show_metrics?: boolean;
    }
  ) =>
    apiRequest<{ ok: boolean; cover: CustomCoverRecord }>(
      `/api/episodes/${encodeURIComponent(name)}/covers/custom`,
      { method: 'POST', body: JSON.stringify(payload) }
    ),

  getCleanupPlan: (name: string) =>
    apiRequest<{
      items: Array<{ name: string; rel_path: string; size_mb: number; safe: boolean; reason: string }>;
      total_mb: number;
      reclaimable_mb: number;
    }>(`/api/episodes/${encodeURIComponent(name)}/cleanup-plan`),

  getExportCleanupPlan: (name: string) =>
    apiRequest<{
      selected_final: string | null;
      gate2_version: string | null;
      total_mb: number;
      reclaimable_mb: number;
      items: Array<{
        filename: string;
        kind: string;
        version: number;
        size_mb: number;
        protected: boolean;
        recommended: boolean;
        reason: string;
      }>;
    }>(`/api/episodes/${encodeURIComponent(name)}/exports/cleanup-plan`),

  selectFinal: (name: string, filename: string, comment = '') =>
    apiRequest<{ ok: boolean; selected_final: { filename: string } }>(
      `/api/episodes/${encodeURIComponent(name)}/exports/select-final`,
      { method: 'POST', body: JSON.stringify({ filename, comment }) }
    ),

  trashExports: (name: string, filenames: string[]) =>
    apiRequest<{ ok: boolean; moved: Array<{ filename: string; size_mb: number }>; freed_mb: number }>(
      `/api/episodes/${encodeURIComponent(name)}/exports/trash`,
      { method: 'POST', body: JSON.stringify({ filenames, confirm: true }) }
    ),

  executeCleanup: (name: string, target_names: string[]) =>
    apiRequest<{ ok: boolean; deleted: string[]; freed_mb: number }>(
      `/api/episodes/${encodeURIComponent(name)}/cleanup`,
      { method: 'POST', body: JSON.stringify({ target_names }) }
    ),
};

export function fmtTime(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || Number.isNaN(Number(sec))) return '00:00';
  const s = Math.max(0, Number(sec));
  const m = Math.floor(s / 60);
  const rem = s - m * 60;
  return `${String(m).padStart(2, '0')}:${rem < 10 ? '0' : ''}${rem.toFixed(1)}`;
}
