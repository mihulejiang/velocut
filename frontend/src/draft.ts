import type { CSSProperties } from 'react';
import { mediaUrl } from './api';
import type { EpisodeDetail, ShotItem } from './types';

/** A shot placed on the draft timeline (main body only: intro / outro cards are made at export). */
export interface DraftShot extends ShotItem {
  idx: number;
  tIn: number;
  tOut: number;
  dur: number;
  actIdx: number;
}

export function buildDraftShots(shots: ShotItem[]): DraftShot[] {
  let cursor = 0;
  const acts = Array.from(new Set(shots.map((s) => s.act || '')));
  return shots.map((s, idx) => {
    const dur = Number(s.out_dur_sec || Math.max(0.5, (s.end_sec || 0) - (s.start_sec || 0)));
    const tIn = s.timeline_in_sec !== undefined ? Number(s.timeline_in_sec) : cursor;
    const tOut = s.timeline_out_sec !== undefined ? Number(s.timeline_out_sec) : tIn + dur;
    cursor = tOut;
    return { ...s, idx, tIn, tOut, dur: Math.max(0.4, tOut - tIn), actIdx: Math.max(0, acts.indexOf(s.act || '')) };
  });
}

export function shotAt(shots: DraftShot[], t: number): DraftShot | undefined {
  return shots.find((s) => t >= s.tIn && t < s.tOut) ?? (shots.length && t >= shots[shots.length - 1].tOut ? shots[shots.length - 1] : undefined);
}

/** "Act3 云海大弯" → "云海大弯". */
export function actName(act?: string): string {
  return (act || '').replace(/^\s*Act\s*\d+\s*/i, '').trim() || act || '';
}

/** Notes carry production tags like 【Drop 1 精准命中 15.00s】; keep the plain description. */
export function plainNotes(notes?: string): string {
  return (notes || '').replace(/【[^】]*】/g, '').replace(/（[^）]*s[^）]*）/g, '').trim();
}

export function transitionLabel(tr?: string): string {
  const t = (tr || 'beat_cut').toLowerCase();
  if (t.startsWith('dissolve') || t.startsWith('fade')) return '叠化';
  if (t.startsWith('smoothleft') || t.startsWith('slide') || t.startsWith('wipe')) return '滑入';
  return '硬切';
}

/** Seconds of the transition into this shot, 0 for a cut. */
export function transitionSec(tr?: string): number {
  const m = /_(\d+(?:\.\d+)?)s?$/.exec(tr || '');
  return m && transitionLabel(tr) !== '硬切' ? Number(m[1]) : 0;
}

export function fmtClock(sec: number): string {
  const s = Math.max(0, Math.floor(sec + 0.0001));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/**
 * Crop the frame nearest a source time out of the clip's contact sheet
 * (pipeline/inspector.py: 4 columns of 320×180 tiles, 8px padding, 40px header,
 * one tile every 2/3/4 s by clip length, 20 tiles per sheet). The burnt-in
 * timecode at the bottom of each tile is cropped away.
 */
export function thumbStyle(episode: EpisodeDetail | null, filename: string, sourceSec: number, heightPx: number): CSSProperties | null {
  const clips = episode?.media_inventory?.clips || [];
  const clip = clips.find((c) => c.filename === filename || c.rel_path === filename);
  if (!clip) return null;
  const dur = Number(clip.duration_sec || 0);
  const step = dur <= 28 ? 2 : dur <= 75 ? 3 : 4;
  const frameIdx = Math.max(0, Math.floor(sourceSec / step));
  const part = Math.floor(frameIdx / 20);
  const local = frameIdx % 20;
  const sheets = episode?.contact_sheets || [];
  const single = sheets.find((s) => s.name === `${clip.id}.jpg`);
  const sheet = single && part === 0 ? single : sheets.find((s) => s.name === `${clip.id}_part${part + 1}.jpg`) || single;
  if (!sheet) return null;
  const visibleTileH = 140; // drop the timecode strip
  const scale = heightPx / visibleTileH;
  const col = local % 4;
  const row = Math.floor(local / 4);
  const x = 8 + col * 328;
  const y = 48 + row * 188;
  return {
    backgroundImage: `url("${mediaUrl(sheet.rel_path)}")`,
    backgroundSize: `${1320 * scale}px auto`,
    backgroundPosition: `${-x * scale}px ${-y * scale}px`,
    backgroundRepeat: 'no-repeat',
    width: `${320 * scale}px`,
    height: `${heightPx}px`,
  };
}

export function bgmRelPath(episode: EpisodeDetail | null): string {
  const raw = episode?.shotlist?.bgm?.file || episode?.beats_summary?.file || '';
  if (!raw) return '';
  const i = raw.indexOf('assets/bgm/');
  if (i >= 0) return raw.slice(i);
  const name = raw.split(/[\\/]/).pop();
  return name ? `assets/bgm/${name}` : '';
}
