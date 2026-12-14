import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Play, Save, Search, Trash2, Upload, VolumeX } from 'lucide-react';
import type { BgmTrack, EpisodeDetail } from '../../types';
import { api, fmtTime, mediaUrl } from '../../api';
import { cn, StudioDialog } from '../ui';
import { WaveSurferTrack } from '../WaveSurferTrack';

function extractDropSeconds(raw: unknown): number[] {
  if (!Array.isArray(raw)) return [];
  const out: number[] = [];
  for (const d of raw) {
    const val =
      typeof d === 'object' && d !== null
        ? Number((d as Record<string, unknown>).quantized_sec ?? (d as Record<string, unknown>).time_sec)
        : Number(d);
    if (Number.isFinite(val) && val > 0) out.push(val);
  }
  return out;
}

export function BgmLibraryPanel({
  episode,
  bgmTracks,
  onRefresh,
  onRefreshBgm,
  onToast,
}: {
  episode: EpisodeDetail;
  bgmTracks: BgmTrack[];
  onRefresh: () => Promise<void>;
  onRefreshBgm: () => Promise<void>;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const uploadHeadingId = useId();
  const fileInputId = useId();
  const titleInputId = useId();
  const artistInputId = useId();
  const bgmStartId = useId();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [bgmSearch, setBgmSearch] = useState('');
  const [bgmScene, setBgmScene] = useState('all');
  const [auditionFile, setAuditionFile] = useState('');
  const [bgmStartInput, setBgmStartInput] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<BgmTrack | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploadTitle, setUploadTitle] = useState('');
  const [uploadArtist, setUploadArtist] = useState('');
  const [uploadStatus, setUploadStatus] = useState('');
  const [uploading, setUploading] = useState(false);
  const [busy, setBusy] = useState(false);
  const prevEpisodeRef = useRef(episode.name);

  useEffect(() => {
    setBgmStartInput(
      episode.bgm_start_sec !== null && episode.bgm_start_sec !== undefined ? String(episode.bgm_start_sec) : ''
    );
  }, [episode.name, episode.bgm_start_sec]);

  useEffect(() => {
    const bound = episode.shotlist?.bgm?.file?.split(/[\\/]/).pop() || episode.beats_summary?.file?.split(/[\\/]/).pop() || '';
    if (prevEpisodeRef.current !== episode.name) {
      prevEpisodeRef.current = episode.name;
      setAuditionFile(bound);
    } else if (bound) {
      setAuditionFile((prev) => prev || bound);
    }
  }, [episode.name, episode.shotlist?.bgm?.file, episode.beats_summary?.file]);

  const dropSeconds = useMemo(
    () => extractDropSeconds(episode.beats_summary?.drop_points),
    [episode.beats_summary?.drop_points]
  );
  const strongBeatSec = Number(episode.beats_summary?.strong_beat_interval_sec) || 0.8;
  const beatsFilename = episode.beats_summary?.file?.split(/[\\/]/).pop() || '';
  const isAuditionAnalyzed = Boolean(episode.beats_summary && (!beatsFilename || beatsFilename === auditionFile));
  const autoStartHint = Number(
    episode.shotlist?.bgm?.bgm_start_sec ?? episode.beats_summary?.selected_bgm_start_sec ?? 0
  );

  const handleSaveBgmStart = async (nextVal: string) => {
    setBusy(true);
    try {
      const trimmed = nextVal.trim();
      const parsed = trimmed === '' ? null : Math.max(0, Number(trimmed));
      if (parsed !== null && !Number.isFinite(parsed)) {
        onToast('请输入有效的起播秒数（>= 0）', 'err');
        return;
      }
      await api.updateEpisodeSettings(episode.name, { bgm_start_sec: parsed });
      setBgmStartInput(parsed === null ? '' : String(parsed));
      onToast(parsed === null ? '已恢复自动 BGM 起播点' : `已保存 BGM 起播点：${parsed.toFixed(1)}s`, 'ok');
      await onRefresh();
    } catch (e: any) {
      onToast(e.message, 'err');
    } finally {
      setBusy(false);
    }
  };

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

  const handleUploadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) {
      setUploadStatus('请先选择一个本地音频文件（.mp3 / .wav / .m4a / .flac）');
      fileInputRef.current?.focus();
      return;
    }
    setUploading(true);
    setUploadStatus('正在校验音轨、测算 BPM 并写入曲库…');
    try {
      const res = await api.uploadBgm(selectedFile, {
        title: uploadTitle || undefined,
        artist: uploadArtist || undefined,
      });
      setAuditionFile(res.track.filename);
      setSelectedFile(null);
      setUploadTitle('');
      setUploadArtist('');
      if (fileInputRef.current) fileInputRef.current.value = '';
      setUploadStatus(`已导入「${res.track.title}」（${res.track.estimated_bpm} BPM · ${fmtTime(res.track.duration_sec)}）`);
      onToast(`本地 BGM 导入成功：${res.track.title}`, 'ok');
      await onRefreshBgm();
    } catch (err: any) {
      setUploadStatus(`导入失败：${err.message}`);
      onToast(`导入失败：${err.message}`, 'err');
    } finally {
      setUploading(false);
    }
  };

  return (
    <>
      {/* Pure Wind / No-BGM Mode Toggle */}
      <label className="flex items-center justify-between gap-2 rounded-xl border border-(--accent-amber)/25 bg-(--accent-amber)/[0.06] p-3 text-xs cursor-pointer select-none">
        <div className="min-w-0">
          <div className="inline-flex items-center gap-1.5 font-medium text-(--accent-amber-text)">
            <VolumeX className="size-3.5 text-(--accent-amber-text) shrink-0" />
            <span>纯破风无 BGM 模式（发片套平台正版曲库）</span>
          </div>
          <div className="mt-0.5 text-micro text-[var(--text-muted)]">
            开启后渲染仅保留自然破风环境音，方便在抖音 / 小红书 / B站直接选用热门华语正版音乐
          </div>
        </div>
        <span className="relative inline-flex items-center shrink-0">
          <input
            type="checkbox"
            {...({ switch: '' } as any)}
            role="switch"
            aria-checked={Boolean(episode.disable_bgm)}
            disabled={busy}
            checked={Boolean(episode.disable_bgm)}
            onChange={async (e) => {
              setBusy(true);
              try {
                await api.updateEpisodeSettings(episode.name, { disable_bgm: e.target.checked });
                onToast(e.target.checked ? '已切换为纯破风无 BGM 模式' : '已恢复 BGM 自动响度预平衡混音', 'ok');
                await onRefresh();
              } catch (err: any) {
                onToast(err.message, 'err');
              } finally {
                setBusy(false);
              }
            }}
            className="peer sr-only"
          />
          <span className="h-5 w-9 rounded-full bg-(--text-muted)/70 transition-colors peer-checked:bg-(--accent-amber) peer-disabled:opacity-50 peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-(--accent-amber) after:content-[''] after:absolute after:top-0.5 after:start-0.5 after:size-4 after:rounded-full after:bg-white after:shadow after:transition-transform peer-checked:after:translate-x-4" />
        </span>
      </label>

      {/* Local BGM Upload Form (modern-web-guidance: forms + visually-hidden file input) */}
      <form
        aria-labelledby={uploadHeadingId}
        onSubmit={handleUploadSubmit}
        className="rounded-xl border border-[var(--border-default)] bg-(--text-primary)/[0.03] p-3 space-y-2"
      >
        <div className="flex items-center justify-between gap-2">
          <span id={uploadHeadingId} className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
            <Upload className="size-3.5 text-[var(--text-secondary)]" />
            导入本地 BGM（.mp3 / .wav / .m4a / .flac）
          </span>
          <span className="text-micro text-[var(--text-muted)]">≤ 40MB · 自动测 BPM</span>
        </div>

        <div className="flex items-center gap-2">
          <input
            ref={fileInputRef}
            id={fileInputId}
            name="bgm_file"
            type="file"
            accept=".mp3,.wav,.m4a,.flac,.aac,.ogg,audio/*"
            onChange={(e) => {
              const f = e.target.files?.[0] || null;
              setSelectedFile(f);
              setUploadStatus('');
              if (f && !uploadTitle) {
                setUploadTitle(f.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' '));
              }
            }}
            className="visually-hidden"
          />
          <label
            htmlFor={fileInputId}
            className="inline-flex items-center gap-1.5 rounded-lg border border-dashed border-[var(--border-strong)] bg-[var(--surface-0)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] cursor-pointer truncate flex-1"
          >
            <Upload className="size-3 shrink-0" />
            <span className="truncate">{selectedFile ? selectedFile.name : '点击选择本地音频文件…'}</span>
          </label>
          <button
            type="submit"
            disabled={uploading}
            className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] hover:border-[var(--border-strong)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50 shrink-0 cursor-pointer"
          >
            {uploading ? '导入中…' : '上传入库'}
          </button>
        </div>

        {selectedFile && (
          <div className="grid grid-cols-2 gap-1.5">
            <div>
              <label htmlFor={titleInputId} className="sr-only">
                曲名
              </label>
              <input
                id={titleInputId}
                name="title"
                type="text"
                value={uploadTitle}
                onChange={(e) => setUploadTitle(e.target.value)}
                placeholder="曲名（可选）"
                className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-xs"
              />
            </div>
            <div>
              <label htmlFor={artistInputId} className="sr-only">
                作者
              </label>
              <input
                id={artistInputId}
                name="artist"
                type="text"
                value={uploadArtist}
                onChange={(e) => setUploadArtist(e.target.value)}
                placeholder="作者 / 歌手（可选）"
                className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-xs"
              />
            </div>
          </div>
        )}

        {uploadStatus && (
          <div role="status" aria-live="polite" className="text-micro text-[var(--text-secondary)]">
            {uploadStatus}
          </div>
        )}
      </form>

      {auditionFile && (
        <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="font-medium truncate">{auditionFile.replace(/_/g, ' ').replace(/\.[^.]+$/, '')}</span>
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
              className="rounded-lg bg-[var(--accent-orange)] px-2.5 py-1 text-xs font-medium text-[var(--on-accent-orange)] shrink-0 cursor-pointer"
            >
              分析强拍并绑定
            </button>
          </div>
          <WaveSurferTrack
            audioUrl={mediaUrl(`assets/bgm/${auditionFile}`)}
            height={52}
            strongBeatSec={isAuditionAnalyzed ? strongBeatSec : undefined}
            dropPoints={isAuditionAnalyzed ? dropSeconds : []}
          />
          {episode.beats_summary && (
            <div className="flex flex-wrap items-center gap-1.5 pt-0.5 text-micro tabular-nums text-[var(--text-secondary)]">
              {episode.beats_summary.bpm && (
                <span className="rounded-full border border-[var(--border-subtle)] bg-[var(--surface-0)] px-1.5 py-0.5">
                  {episode.beats_summary.bpm} BPM
                </span>
              )}
              {dropSeconds.length > 0 && (
                <span className="rounded-full border border-(--accent-amber)/30 bg-(--accent-amber)/10 px-1.5 py-0.5 text-(--accent-amber-text)">
                  Drop {dropSeconds[0].toFixed(1)}s
                </span>
              )}
              {Array.isArray(episode.beats_summary.breakdowns) && episode.beats_summary.breakdowns.length > 0 && (
                <span className="rounded-full border border-[var(--border-default)] bg-(--text-primary)/5 px-1.5 py-0.5 text-[var(--text-secondary)]">
                  抒情段 {episode.beats_summary.breakdowns.length} 处
                </span>
              )}
              {Array.isArray(episode.beats_summary.silent_pauses) && episode.beats_summary.silent_pauses.length > 0 && (
                <span className="rounded-full border border-[var(--border-default)] bg-(--text-primary)/5 px-1.5 py-0.5 text-[var(--text-secondary)]">
                  蓄力停顿 {episode.beats_summary.silent_pauses.length} 处
                </span>
              )}
              {episode.beats_summary.natural_outro_sec != null && (
                <span className="rounded-full border border-(--accent-emerald)/30 bg-(--accent-emerald)/10 px-1.5 py-0.5 text-(--accent-emerald-text)">
                  自然收尾 {Number(episode.beats_summary.natural_outro_sec).toFixed(1)}s
                </span>
              )}
            </div>
          )}

          {/* Persistent BGM start offset control */}
          <div className="flex items-center justify-between gap-1.5 border-t border-[var(--border-subtle)] pt-2 text-xs">
            <label htmlFor={bgmStartId} className="text-micro text-[var(--text-secondary)] shrink-0">
              BGM 起播点 (秒)
            </label>
            <div className="flex items-center gap-1.5">
              <input
                id={bgmStartId}
                name="bgm_start_sec"
                type="number"
                min={0}
                step={0.1}
                value={bgmStartInput}
                onChange={(e) => setBgmStartInput(e.target.value)}
                placeholder={`自动 (${autoStartHint.toFixed(1)}s)`}
                className="w-28 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-micro text-[var(--text-primary)]"
              />
              <button
                type="button"
                disabled={busy}
                onClick={() => handleSaveBgmStart(bgmStartInput)}
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-micro font-medium hover:border-[var(--accent-orange)] disabled:opacity-45 cursor-pointer"
              >
                <Save className="size-2.5" />
                保存
              </button>
              {episode.bgm_start_sec !== null && episode.bgm_start_sec !== undefined && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => handleSaveBgmStart('')}
                  className="rounded-lg border border-[var(--border-subtle)] px-1.5 py-1 text-micro text-[var(--text-muted)] hover:text-[var(--text-primary)] disabled:opacity-45 cursor-pointer"
                >
                  自动
                </button>
              )}
            </div>
          </div>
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
              'rounded-full border px-2.5 py-0.5 text-micro cursor-pointer transition',
              bgmScene === 'all'
                ? 'border-[var(--accent-orange)] bg-(--accent-orange)/15 text-(--accent-orange-text)'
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
                'rounded-full border px-2.5 py-0.5 text-micro cursor-pointer transition',
                bgmScene === sid
                  ? 'border-[var(--accent-orange)] bg-(--accent-orange)/15 text-(--accent-orange-text)'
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
          const isCustom = Boolean(t.is_custom || t.is_local_upload || t.scene_id === 'user_local');
          return (
            <div
              key={t.filename}
              className={cn(
                'rounded-xl border p-3 transition space-y-1.5',
                isAud
                  ? 'border-[var(--accent-orange)] bg-(--accent-orange)/[0.06]'
                  : 'border-[var(--border-subtle)] bg-[var(--surface-1)] hover:border-[var(--border-strong)]'
              )}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="text-xs font-medium text-[var(--text-primary)] truncate">{t.title}</span>
                    {isBound && (
                      <span className="rounded-full bg-(--accent-emerald)/15 border border-(--accent-emerald)/30 px-1.5 py-[1px] text-micro text-(--accent-emerald-text)">
                        当期绑定
                      </span>
                    )}
                    {isCustom && (
                      <span className="rounded-full bg-(--text-primary)/5 border border-[var(--border-default)] px-1.5 py-[1px] text-micro text-[var(--text-secondary)]">
                        自定义
                      </span>
                    )}
                  </div>
                  <div className="text-xs text-[var(--text-secondary)]">
                    {t.artist} · <span className="tabular-nums">{fmtTime(t.duration_sec)}</span> ·{' '}
                    <span className="tabular-nums">{Math.round(t.bitrate_kbps)}k</span> · {t.license}
                  </div>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    onClick={() => setAuditionFile(t.filename)}
                    className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1 text-micro font-medium hover:border-[var(--border-strong)] cursor-pointer"
                  >
                    <Play className="size-2.5 fill-current" />
                    波形试听
                  </button>
                  {isCustom && (
                    <button
                      type="button"
                      disabled={busy}
                      aria-label={`删除自定义 BGM ${t.title}`}
                      title="删除自定义上传曲目"
                      onClick={() => setDeleteTarget(t)}
                      className="inline-flex size-6 items-center justify-center rounded-lg border border-(--accent-rose)/35 bg-(--accent-rose)/10 text-(--accent-rose-text) hover:bg-(--accent-rose)/20 disabled:opacity-45 cursor-pointer"
                    >
                      <Trash2 className="size-3" />
                    </button>
                  )}
                </div>
              </div>
              {t.scene_fit && <p className="text-micro text-[var(--text-muted)] line-clamp-2">{t.scene_fit}</p>}
            </div>
          );
        })}
      </div>

      <StudioDialog
        open={Boolean(deleteTarget)}
        preventClose={busy}
        onClose={() => setDeleteTarget(null)}
        title="确认删除自定义 BGM"
        subtitle="仅删除你自行上传到曲库的音频副本，不影响内置合规曲目与任何原始素材"
      >
        {deleteTarget && (
          <div className="space-y-4 w-[min(400px,80vw)]">
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 text-xs space-y-1">
              <div className="font-medium text-[var(--text-primary)]">{deleteTarget.title}</div>
              <div className="font-mono text-micro text-[var(--text-muted)] truncate">{deleteTarget.filename}</div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                data-dialog-autofocus
                disabled={busy}
                onClick={() => setDeleteTarget(null)}
                className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-xs cursor-pointer disabled:opacity-50"
              >
                取消
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={async () => {
                  const target = deleteTarget;
                  setBusy(true);
                  try {
                    await api.deleteBgm(target.filename);
                    if (auditionFile === target.filename) setAuditionFile('');
                    setDeleteTarget(null);
                    onToast(`已删除自定义 BGM：${target.title}`, 'ok');
                    await onRefreshBgm();
                  } catch (err: any) {
                    onToast(`删除失败：${err.message}`, 'err');
                  } finally {
                    setBusy(false);
                  }
                }}
                className="rounded-lg border border-(--accent-rose)/45 px-3.5 py-1.5 text-xs font-medium text-(--accent-rose-text) hover:bg-(--accent-rose)/12 cursor-pointer disabled:opacity-50"
              >
                {busy ? '删除中…' : '确认删除'}
              </button>
            </div>
          </div>
        )}
      </StudioDialog>
    </>
  );
}
