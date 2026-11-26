import React, { useEffect, useMemo, useState } from 'react';
import { Play, Search } from 'lucide-react';
import type { BgmTrack, EpisodeDetail } from '../../types';
import { api, fmtTime, mediaUrl } from '../../api';
import { cn } from '../ui';
import { WaveSurferTrack } from '../WaveSurferTrack';

export function BgmLibraryPanel({
  episode,
  bgmTracks,
  onRefresh,
  onToast,
}: {
  episode: EpisodeDetail;
  bgmTracks: BgmTrack[];
  onRefresh: () => Promise<void>;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const [bgmSearch, setBgmSearch] = useState('');
  const [bgmScene, setBgmScene] = useState('all');
  const [auditionFile, setAuditionFile] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const bound = episode.shotlist?.bgm?.file?.split('/').pop() || episode.beats_summary?.file?.split('/').pop() || '';
    if (bound) {
      setAuditionFile((prev) => prev || bound);
    }
  }, [episode.name, episode.shotlist?.bgm?.file, episode.beats_summary?.file]);

  const scenes = useMemo(() => {
    const m = new Map<string, string>();
    for (const t of bgmTracks) m.set(t.scene_id, t.scene_name.replace(/^场景[一二三四五]：/, ''));
    return Array.from(m.entries());
  }, [bgmTracks]);

  const filteredBgm = useMemo(() => {
    const q = bgmSearch.trim().toLowerCase();
    return bgmTracks.filter((t) => {
      if (bgmScene !== 'all' && t.scene_id !== bgmScene) return false;
      if (!q) return true;
      return `${t.title} ${t.artist} ${t.license} ${t.scene_fit || ''} ${t.style_tag || ''}`.toLowerCase().includes(q);
    });
  }, [bgmTracks, bgmSearch, bgmScene]);

  return (
    <>
      {auditionFile && (
        <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold truncate">{auditionFile.replace(/_/g, ' ').replace('.mp3', '')}</span>
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await api.analyzeBgm({ filename: auditionFile, episode_name: episode.name });
                  onToast(`已分析强拍：${r.beats.bpm} BPM · 强拍 ${r.beats.strong_beat_interval_sec}s`, 'ok');
                  await onRefresh();
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="rounded-lg bg-[var(--accent-orange)] px-2.5 py-1 text-[11px] font-semibold text-white shrink-0 cursor-pointer"
            >
              分析强拍并绑定
            </button>
          </div>
          <WaveSurferTrack audioUrl={mediaUrl(`assets/bgm/${auditionFile}`)} height={52} />
        </div>
      )}

      <search className="space-y-2">
        <div className="relative">
          <Search className="pointer-events-none absolute start-2.5 top-2 size-3.5 text-[var(--text-muted)]" />
          <input
            type="search"
            value={bgmSearch}
            onChange={(e) => setBgmSearch(e.target.value)}
            placeholder="搜索曲名、作者、CC0、日落、下坡…"
            className="w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] ps-8 pe-3 py-1.5 text-xs"
          />
        </div>
        <div className="flex flex-wrap gap-1">
          <button
            type="button"
            onClick={() => setBgmScene('all')}
            className={cn(
              'rounded-full border px-2.5 py-0.5 text-[10.5px] cursor-pointer transition',
              bgmScene === 'all'
                ? 'border-[var(--accent-orange)] bg-orange-500/15 text-orange-300'
                : 'border-[var(--border-subtle)] text-[var(--text-secondary)]'
            )}
          >
            全部 ({bgmTracks.length})
          </button>
          {scenes.map(([sid, sname]) => (
            <button
              key={sid}
              type="button"
              onClick={() => setBgmScene(sid)}
              className={cn(
                'rounded-full border px-2.5 py-0.5 text-[10.5px] cursor-pointer transition',
                bgmScene === sid
                  ? 'border-[var(--accent-orange)] bg-orange-500/15 text-orange-300'
                  : 'border-[var(--border-subtle)] text-[var(--text-secondary)]'
              )}
            >
              {sname.split('/')[0]}
            </button>
          ))}
        </div>
      </search>

      <div className="space-y-2">
        {filteredBgm.map((t) => {
          const isBound =
            episode.beats_summary?.file?.endsWith(t.filename) || episode.shotlist?.bgm?.file?.endsWith(t.filename);
          const isAud = auditionFile === t.filename;
          return (
            <div
              key={t.filename}
              className={cn(
                'rounded-xl border p-3 transition space-y-1.5',
                isAud
                  ? 'border-[var(--accent-cyan)] bg-sky-500/[0.06]'
                  : 'border-[var(--border-subtle)] bg-[var(--surface-1)] hover:border-[var(--border-strong)]'
              )}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="text-xs font-semibold text-[var(--text-primary)] truncate">{t.title}</span>
                    {isBound && (
                      <span className="rounded-full bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-[1px] text-[9.5px] text-emerald-400">
                        当期绑定
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-[var(--text-secondary)]">
                    {t.artist} · <span className="tabular-nums">{fmtTime(t.duration_sec)}</span> ·{' '}
                    <span className="tabular-nums">{Math.round(t.bitrate_kbps)}k</span> · {t.license}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setAuditionFile(t.filename)}
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1 text-[10.5px] font-medium hover:border-[var(--accent-cyan)] shrink-0 cursor-pointer"
                >
                  <Play className="size-2.5 fill-current" />
                  波形试听
                </button>
              </div>
              {t.scene_fit && <p className="text-[10.5px] text-[var(--text-muted)] line-clamp-2">{t.scene_fit}</p>}
            </div>
          );
        })}
      </div>
    </>
  );
}
