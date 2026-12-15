import type { ShotItem, ShotlistDoc } from './types';

export const MAX_SHOTLIST_HISTORY = 50;
/** 前后端统一的最小单镜时长（与 pipeline/episode_store.py、renderer.py 保持一致，避免保存时被拉长漂移）。 */
export const MIN_SHOT_DUR_SEC = 0.5;

export interface ShotlistHistoryState {
  doc: ShotlistDoc | null;
  past: ShotlistDoc[];
  future: ShotlistDoc[];
  dirty: boolean;
  lastEdit: { key: string; at: number } | null;
}

export type ShotlistHistoryAction =
  | { type: 'RESET'; doc: ShotlistDoc | null }
  | { type: 'SYNC_KEEP_HISTORY'; doc: ShotlistDoc | null }
  | { type: 'MARK_SAVED'; doc?: ShotlistDoc }
  | { type: 'COMMIT'; next: ShotlistDoc; coalesceKey?: string; now: number }
  | { type: 'UNDO' }
  | { type: 'REDO' };

export const INITIAL_SHOTLIST_HISTORY: ShotlistHistoryState = {
  doc: null,
  past: [],
  future: [],
  dirty: false,
  lastEdit: null,
};

/** 纯函数历史栈 Reducer：严禁在 updater 中嵌套 setState 或修改 ref，React StrictMode 下安全无双写。 */
export function shotlistHistoryReducer(
  state: ShotlistHistoryState,
  action: ShotlistHistoryAction
): ShotlistHistoryState {
  switch (action.type) {
    case 'RESET':
      return {
        doc: action.doc ? structuredClone(action.doc) : null,
        past: [],
        future: [],
        dirty: false,
        lastEdit: null,
      };
    case 'SYNC_KEEP_HISTORY':
      return {
        ...state,
        doc: action.doc ? structuredClone(action.doc) : null,
        dirty: false,
        lastEdit: null,
      };
    case 'MARK_SAVED':
      return {
        ...state,
        doc: action.doc ? structuredClone(action.doc) : state.doc,
        dirty: false,
        lastEdit: null,
      };
    case 'COMMIT': {
      const shouldCoalesce =
        Boolean(action.coalesceKey) &&
        state.lastEdit !== null &&
        state.lastEdit.key === action.coalesceKey &&
        action.now - state.lastEdit.at < 700;

      let nextPast = state.past;
      let nextFuture = state.future;
      if (state.doc && !shouldCoalesce) {
        const snap = structuredClone(state.doc);
        nextPast =
          state.past.length >= MAX_SHOTLIST_HISTORY
            ? [...state.past.slice(state.past.length - MAX_SHOTLIST_HISTORY + 1), snap]
            : [...state.past, snap];
        nextFuture = [];
      }
      return {
        doc: action.next,
        past: nextPast,
        future: nextFuture,
        dirty: true,
        lastEdit: action.coalesceKey ? { key: action.coalesceKey, at: action.now } : null,
      };
    }
    case 'UNDO': {
      if (state.past.length === 0 || !state.doc) return state;
      const prev = state.past[state.past.length - 1];
      const currentSnap = structuredClone(state.doc);
      return {
        doc: prev,
        past: state.past.slice(0, -1),
        future: [currentSnap, ...state.future.slice(0, MAX_SHOTLIST_HISTORY - 1)],
        dirty: true,
        lastEdit: null,
      };
    }
    case 'REDO': {
      if (state.future.length === 0 || !state.doc) return state;
      const next = state.future[0];
      const currentSnap = structuredClone(state.doc);
      return {
        doc: next,
        past: [...state.past.slice(-(MAX_SHOTLIST_HISTORY - 1)), currentSnap],
        future: state.future.slice(1),
        dirty: true,
        lastEdit: null,
      };
    }
    default:
      return state;
  }
}

export function nextShotId(shots: ShotItem[]): string {
  const maxId = shots.reduce((m, s) => {
    const match = /^C(\d+)$/i.exec(String(s.shot_id || '').trim());
    return match ? Math.max(m, Number(match[1])) : m;
  }, 0);
  return `C${String(maxId + 1).padStart(2, '0')}`;
}

export function normalizeShotsAfterStructureChange(shots: ShotItem[], firstChanged = 0): ShotItem[] {
  return shots.map((s, index) => {
    const copy: ShotItem = { ...s, speed: 1.0, digital_nd: false };
    if (index < firstChanged) return copy;
    // Saving recomputes timestamps, but only beat alignment recomputes cut errors.
    delete copy.nearest_beat_err_ms;
    delete copy.timeline_in_sec;
    delete copy.timeline_out_sec;
    delete copy.n_frames;
    copy.out_dur_sec = Math.max(MIN_SHOT_DUR_SEC, Number(copy.end_sec || 0) - Number(copy.start_sec || 0));
    return copy;
  });
}

export function fmtDb(db: number): string {
  const v = Math.round(db * 10) / 10;
  if (Math.abs(v) < 0.05) return '0.0 dB';
  return `${v > 0 ? '+' : ''}${v.toFixed(1)} dB`;
}

/** 规范化可编辑内容签名（忽略 updated_at 与派生帧数），用于区分“自己刚保存的回显”与“外部改动”。 */
export function shotlistContentSig(sl?: ShotlistDoc | null): string {
  if (!sl) return '';
  const normShots = (sl.shots || []).map((s) => ({
    id: String(s.shot_id || ''),
    act: String(s.act || ''),
    fn: String(s.filename || ''),
    st: Math.round(Number(s.start_sec || 0) * 1000),
    en: Math.round(Number(s.end_sec || 0) * 1000),
    tr: String(s.transition_in || 'beat_cut'),
    ag: String(s.audio_group || 'wind'),
    cp: s.color_preset ? String(s.color_preset) : '',
    hud: s.hud_enabled !== false,
    clx: Boolean(s.is_climax),
    mute: Boolean(s.mute),
    vdb: Math.round(Number(s.volume_db ?? 0) * 10),
    notes: String(s.notes || ''),
  }));
  return JSON.stringify({
    bgm: sl.bgm?.file || '',
    bgmStart: Number(sl.bgm?.bgm_start_sec || 0),
    shots: normShots,
  });
}
