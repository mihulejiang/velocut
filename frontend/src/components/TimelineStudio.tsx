import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Check,
  CheckCircle2,
  ClipboardCopy,
  Download,
  Film,
  Pause,
  Play,
  RotateCcw,
  SkipBack,
  SkipForward,
  Sparkles,
} from 'lucide-react';
import type { EpisodeDetail, ExportRecord, ShotItem } from '../types';
import { fmtTime, mediaUrl } from '../api';
import { cn, StatusPill } from './ui';
import { WaveSurferTrack } from './WaveSurferTrack';

const ACT_COLORS = [
  'from-sky-500/30 to-sky-500/15 border-sky-400/40 text-sky-200',
  'from-amber-500/30 to-amber-500/15 border-amber-400/40 text-amber-200',
  'from-emerald-500/30 to-emerald-500/15 border-emerald-400/40 text-emerald-200',
  'from-orange-500/35 to-rose-500/20 border-orange-400/45 text-orange-200',
];

export function TimelineStudio({
  episode,
  onApproveGate2,
  onRejectGate2,
  onRunQa,
  onGeneratePublishKit,
  onOpenLightbox,
  onToast,
}: {
  episode: EpisodeDetail | null;
  onApproveGate2: (version: string, comment: string) => void;
  onRejectGate2: (version: string, comment: string) => void;
  onRunQa: (exportFilename: string) => void;
  onGeneratePublishKit: (exportFilename: string) => Promise<void>;
  onOpenLightbox: (items: Array<{ url: string; title: string; caption?: string }>, index: number) => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const exports = episode?.exports || [];
  const [selectedFile, setSelectedFile] = useState<string>('');
  const [playing, setPlaying] = useState(false);
  const [curTime, setCurTime] = useState(0);
  const [duration, setDuration] = useState(episode?.shotlist?.actual_total_sec || 92);
  const [sideTab, setSideTab] = useState<'qa' | 'shot' | 'publish'>('qa');
  const [selectedShotIdx, setSelectedShotIdx] = useState<number>(0);
  const [gateComment, setGateComment] = useState('');
  const [genPubBusy, setGenPubBusy] = useState(false);
  const [metaVertical, setMetaVertical] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    if (exports.length && !exports.some((e) => e.filename === selectedFile)) {
      setSelectedFile(exports[exports.length - 1].filename);
    }
  }, [exports, selectedFile]);

  const activeExport: ExportRecord | undefined = exports.find((e) => e.filename === selectedFile) || exports[exports.length - 1];

  useEffect(() => {
    setMetaVertical(false);
  }, [activeExport?.rel_path]);
  const shots: ShotItem[] = episode?.shotlist?.shots || [];

  const computedShots = useMemo(() => {
    let cursor = 0;
    const acts = Array.from(new Set(shots.map((s) => s.act || 'Act')));
    return shots.map((s, idx) => {
      const dur = Number(s.out_dur_sec || Math.max(0.5, (s.end_sec || 0) - (s.start_sec || 0)));
      const tIn = s.timeline_in_sec !== undefined ? Number(s.timeline_in_sec) : cursor;
      const tOut = s.timeline_out_sec !== undefined ? Number(s.timeline_out_sec) : tIn + dur;
      cursor = tOut;
      const actIdx = Math.max(0, acts.indexOf(s.act || 'Act'));
      return { ...s, _idx: idx, _in: tIn, _out: tOut, _dur: Math.max(0.4, tOut - tIn), _actIdx: actIdx };
    });
  }, [shots]);

  const totalTimeline = Math.max(
    duration || 1,
    computedShots.length ? computedShots[computedShots.length - 1]._out : 92
  );

  const bgmRelPath = useMemo(() => {
    const rawFile = episode?.shotlist?.bgm?.file || episode?.beats_summary?.file || '';
    if (!rawFile) return '';
    const idx = rawFile.indexOf('assets/bgm/');
    if (idx >= 0) return rawFile.slice(idx);
    const fname = rawFile.split('/').pop();
    return fname ? `assets/bgm/${fname}` : '';
  }, [episode]);

  const seekTo = (t: number) => {
    const v = videoRef.current;
    const clamped = Math.max(0, Math.min(totalTimeline, t));
    setCurTime(clamped);
    if (v) v.currentTime = clamped;
  };

  const togglePlay = () => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      v.play().catch(() => {});
    } else {
      v.pause();
    }
  };

  const stepFrame = (dir: number) => {
    const fps = episode?.shotlist?.target_fps || 24;
    seekTo(curTime + dir * (1 / fps));
  };

  const currentShot = computedShots.find((s) => curTime >= s._in && curTime < s._out) || computedShots[selectedShotIdx];
  const qa = activeExport?.qa_report;
  const qaFrames = activeExport?.qa_frames || qa?.qa_frames || [];
  const isVertical = Boolean(
    activeExport?.kind === 'vertical' ||
      activeExport?.filename?.startsWith('vertical-') ||
      (qa?.video?.height && qa?.video?.width && qa.video.height > qa.video.width) ||
      metaVertical
  );

  const publishText = useMemo(() => {
    const kit = episode?.publish_kit;
    if (!kit) return '';
    if (kit.copy_text || kit.markdown) return kit.copy_text || kit.markdown;
    const lines = [`【${episode?.name}】VeloCut · ${episode?.video_mode_meta?.name || '骑行 Vlog'}`, ''];
    if (Array.isArray(kit.chapters)) {
      lines.push('章节时间戳：');
      for (const c of kit.chapters) lines.push(`${c.timestamp} ${c.title}`);
      lines.push('');
    }
    if (kit.music_credit?.attribution_text) {
      lines.push(`BGM: ${kit.music_credit.attribution_text}`);
    }
    return lines.join('\n');
  }, [episode]);

  return (
    <div className="flex size-full flex-col overflow-hidden bg-[var(--canvas-bg)]">
      {/* Upper Workspace: Cinema Monitor + Context Side Panel */}
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_360px] border-b border-[var(--border-subtle)] overflow-hidden">
        {/* Left: Cinema Monitor */}
        <div className="flex min-h-0 min-w-0 flex-col bg-[#050608] p-4 overflow-hidden">
          <div className="mb-3 flex items-center justify-between gap-2 min-w-0">
            <div className="flex min-w-0 flex-1 items-center gap-1.5 overflow-x-auto studio-scroll pb-0.5">
              {exports.map((ex) => {
                const active = ex.filename === activeExport?.filename;
                const isVert = ex.kind === 'vertical' || ex.filename.startsWith('vertical-');
                return (
                  <button
                    key={ex.filename}
                    type="button"
                    onClick={() => setSelectedFile(ex.filename)}
                    className={cn(
                      'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11.5px] font-medium transition cursor-pointer whitespace-nowrap',
                      active
                        ? 'border-[var(--accent-orange)] bg-orange-500/15 text-orange-300'
                        : 'border-white/10 bg-white/[0.03] text-zinc-400 hover:text-white'
                    )}
                  >
                    <Film className="size-3" />
                    <span className="tabular-nums">{ex.filename}</span>
                    {isVert && (
                      <span className="rounded bg-violet-500/25 px-1 text-[9.5px] font-semibold text-violet-300">9:16</span>
                    )}
                    <span className="text-[10px] opacity-70">{ex.size_mb}M</span>
                  </button>
                );
              })}
            </div>

            {activeExport && (
              <a
                href={mediaUrl(activeExport.rel_path)}
                download={activeExport.filename}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-white/10 bg-white/[0.04] px-3 py-1 text-xs text-zinc-300 hover:bg-white/10 transition whitespace-nowrap"
              >
                <Download className="size-3.5" />
                下载成片
              </a>
            )}
          </div>

          {/* Cinema Monitor Viewport (16:9 / 9:16 Adaptive) */}
          <div className="relative flex min-h-0 flex-1 items-center justify-center rounded-2xl border border-white/[0.08] bg-black overflow-hidden shadow-2xl">
            {activeExport ? (
              <video
                ref={videoRef}
                key={activeExport.rel_path}
                src={mediaUrl(activeExport.rel_path)}
                controls
                width={isVertical ? 720 : 1280}
                height={isVertical ? 1280 : 720}
                onPlay={() => setPlaying(true)}
                onPause={() => setPlaying(false)}
                onTimeUpdate={(e) => setCurTime((e.target as HTMLVideoElement).currentTime)}
                onLoadedMetadata={(e) => {
                  const vid = e.target as HTMLVideoElement;
                  if (Number.isFinite(vid.duration) && vid.duration > 0) setDuration(vid.duration);
                  if (vid.videoHeight > vid.videoWidth) setMetaVertical(true);
                }}
                className={cn(
                  'object-contain',
                  isVertical ? 'aspect-[9/16] max-h-full w-auto' : 'max-h-full max-w-full aspect-video'
                )}
              />
            ) : (
              <div className="text-sm text-zinc-500">当前期次尚未导出成片，请在画布中执行 Stage 2 预览渲染</div>
            )}
          </div>

          {/* Transport Bar */}
          <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => stepFrame(-1)}
                aria-label="后退一帧"
                className="inline-flex size-8 items-center justify-center rounded-lg border border-white/10 bg-white/[0.04] text-zinc-300 hover:bg-white/10 cursor-pointer"
              >
                <SkipBack className="size-3.5" />
              </button>
              <button
                type="button"
                onClick={togglePlay}
                aria-label={playing ? '暂停' : '播放'}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[var(--accent-orange)] px-3.5 text-xs font-semibold text-white hover:brightness-110 cursor-pointer"
              >
                {playing ? <Pause className="size-3.5" /> : <Play className="size-3.5 fill-current" />}
                {playing ? '暂停' : '播放'}
              </button>
              <button
                type="button"
                onClick={() => stepFrame(1)}
                aria-label="前进一帧"
                className="inline-flex size-8 items-center justify-center rounded-lg border border-white/10 bg-white/[0.04] text-zinc-300 hover:bg-white/10 cursor-pointer"
              >
                <SkipForward className="size-3.5" />
              </button>
              <span className="ms-2 tabular-nums text-xs text-zinc-300">
                {fmtTime(curTime)} <span className="text-zinc-600">/</span> {fmtTime(totalTimeline)}
              </span>
              {currentShot && (
                <span className="ms-2 rounded-md border border-white/10 bg-white/[0.04] px-2 py-0.5 text-[11px] text-zinc-300">
                  {currentShot.shot_id} · {currentShot.act}
                </span>
              )}
            </div>

            <button
              type="button"
              onClick={() => {
                const stamp = fmtTime(curTime);
                setGateComment((prev) => `${prev ? prev + '；' : ''}[${stamp}] `);
                setSideTab('qa');
              }}
              className="rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1.5 text-[11.5px] text-zinc-300 hover:border-amber-400/50 hover:text-amber-300 transition cursor-pointer"
            >
              + 标记当前时间点 ({fmtTime(curTime)}) 到审片意见
            </button>
          </div>
        </div>

        {/* Right: QA / Shot / Publish Inspector */}
        <aside className="flex min-h-0 min-w-0 flex-col border-s border-[var(--border-subtle)] bg-[var(--surface-0)] overflow-hidden">
          <div role="tablist" aria-label="监看侧栏切换" className="grid grid-cols-3 border-b border-[var(--border-subtle)] p-1.5 gap-1">
            {[
              ['qa', 'QA & 闸门2'],
              ['shot', '当前镜头'],
              ['publish', '发布套件'],
            ].map(([id, label]) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={sideTab === id}
                onClick={() => setSideTab(id as any)}
                className={cn(
                  'rounded-lg py-1.5 text-xs font-medium transition cursor-pointer',
                  sideTab === id
                    ? 'bg-[var(--surface-2)] text-[var(--text-primary)] shadow-sm'
                    : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                )}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="studio-scroll min-h-0 flex-1 overflow-y-auto p-4 space-y-4">
            {sideTab === 'qa' && (
              <>
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-semibold">技术质检指标</span>
                    <StatusPill status={qa?.passed ? 'completed' : 'idle'} label={qa?.passed ? 'QA 通过' : '未质检'} />
                  </div>
                  {activeExport && (
                    <button
                      type="button"
                      onClick={() => onRunQa(activeExport.filename)}
                      className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] px-2.5 py-1 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      <RotateCcw className="size-3" />
                      重跑 QA
                    </button>
                  )}
                </div>

                <div className="grid grid-cols-2 gap-2">
                  {[
                    ['画幅 / 帧率', qa?.video?.width ? `${qa.video.width}×${qa.video.height} · ${qa.video.fps || 24}fps` : '—'],
                    ['综合响度', qa?.loudness?.integrated_lufs != null ? `${Number(qa.loudness.integrated_lufs).toFixed(2)} LUFS` : '—'],
                    ['真峰值 TP', qa?.loudness?.true_peak_dbfs != null ? `${Number(qa.loudness.true_peak_dbfs).toFixed(2)} dBFS` : '—'],
                    ['音画偏差', qa?.av_diff_sec != null ? `${Number(qa.av_diff_sec).toFixed(4)} s` : '—'],
                  ].map(([k, v]) => (
                    <div key={k} className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5">
                      <div className="text-[10.5px] text-[var(--text-muted)]">{k}</div>
                      <div className="mt-0.5 tabular-nums text-xs font-semibold text-[var(--text-primary)]">{v}</div>
                    </div>
                  ))}
                </div>

                {/* 6-Frame QA Gallery */}
                <div>
                  <div className="mb-2 flex items-center justify-between text-xs">
                    <span className="font-semibold">6 点抽帧画面核查</span>
                    <span className="tabular-nums text-[var(--text-muted)]">{qaFrames.length} 张</span>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    {qaFrames.map((f, idx) => (
                      <button
                        key={f.rel_path}
                        type="button"
                        onClick={() =>
                          onOpenLightbox(
                            qaFrames.map((x) => ({ url: mediaUrl(x.rel_path), title: x.name || x.rel_path })),
                            idx
                          )
                        }
                        className="group relative aspect-video overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-black cursor-pointer"
                      >
                        <img
                          src={mediaUrl(f.rel_path)}
                          alt={f.name || `QA ${idx + 1}`}
                          width={320}
                          height={180}
                          loading="lazy"
                          className="size-full object-cover group-hover:scale-105 transition duration-300"
                        />
                        <span className="absolute bottom-1 inset-x-1 truncate rounded bg-black/70 px-1.5 py-0.5 text-[9.5px] font-mono text-white">
                          {f.name}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>

                {/* Gate 2 Approval */}
                <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3 space-y-2.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold">闸门 2 · 预览验收</span>
                    <StatusPill status={episode?.gates?.gate_2_preview?.status || 'pending'} />
                  </div>
                  <textarea
                    rows={2}
                    value={gateComment}
                    onChange={(e) => setGateComment(e.target.value)}
                    placeholder="填写验收备注或修改时间段（如：00:24-00:31 落日暖调偏暗）"
                    className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] p-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none focus:border-[var(--accent-cyan)]"
                  />
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => onApproveGate2(activeExport?.filename || '', gateComment || '预览验收通过')}
                      className="flex-1 inline-flex items-center justify-center gap-1 rounded-lg bg-emerald-500/90 hover:bg-emerald-500 py-1.5 text-xs font-semibold text-white transition cursor-pointer"
                    >
                      <Check className="size-3.5" />
                      批准预览
                    </button>
                    <button
                      type="button"
                      onClick={() => onRejectGate2(activeExport?.filename || '', gateComment || '需按时间点微调')}
                      className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-300 hover:bg-amber-500/20 transition cursor-pointer"
                    >
                      退回迭代
                    </button>
                  </div>
                </div>
              </>
            )}

            {sideTab === 'shot' && currentShot && (
              <div className="space-y-3">
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="tabular-nums text-sm font-bold text-[var(--accent-orange)]">{currentShot.shot_id}</span>
                    <span className="rounded-full bg-white/5 px-2 py-0.5 text-[11px] text-[var(--text-secondary)]">
                      {currentShot.act}
                    </span>
                  </div>
                  <p className="text-xs leading-relaxed text-[var(--text-primary)]">{currentShot.notes || '无备注'}</p>
                  <div className="grid grid-cols-2 gap-2 pt-2 text-[11px]">
                    <div className="rounded-lg bg-[var(--surface-0)] p-2">
                      <span className="text-[var(--text-muted)] block">源素材</span>
                      <span className="tabular-nums font-medium truncate block">{currentShot.filename}</span>
                    </div>
                    <div className="rounded-lg bg-[var(--surface-0)] p-2">
                      <span className="text-[var(--text-muted)] block">入出点 / 速度</span>
                      <span className="tabular-nums font-medium">
                        {currentShot.start_sec}s–{currentShot.end_sec}s · 1.0x
                      </span>
                    </div>
                    <div className="rounded-lg bg-[var(--surface-0)] p-2">
                      <span className="text-[var(--text-muted)] block">转场入 / 拍点误差</span>
                      <span className="tabular-nums font-medium">
                        {currentShot.transition_in || 'beat_cut'} ({currentShot.nearest_beat_err_ms ?? 0}ms)
                      </span>
                    </div>
                    <div className="rounded-lg bg-[var(--surface-0)] p-2">
                      <span className="text-[var(--text-muted)] block">音轨分组</span>
                      <span className="tabular-nums font-medium">{currentShot.audio_group || 'wind'}</span>
                    </div>
                  </div>
                </div>
              </div>
            )}

            {sideTab === 'publish' && (
              <div className="space-y-3">
                <button
                  type="button"
                  disabled={genPubBusy}
                  onClick={async () => {
                    setGenPubBusy(true);
                    try {
                      await onGeneratePublishKit(activeExport?.filename || '');
                    } finally {
                      setGenPubBusy(false);
                    }
                  }}
                  className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-[var(--accent-orange)] py-2 text-xs font-semibold text-white hover:brightness-110 disabled:opacity-50 transition cursor-pointer"
                >
                  <Sparkles className="size-3.5" />
                  {genPubBusy ? '生成发布包与 FCPXML 中…' : '一键生成 CC-BY 发布文案 + 封面 + FCPXML'}
                </button>

                <textarea
                  readOnly
                  rows={10}
                  value={publishText || '点击上方按钮，自动生成含 B 站 / YouTube 章节时间戳与 CC-BY 强制署名的发布文案。'}
                  className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 font-mono text-[11px] leading-relaxed text-[var(--text-secondary)]"
                />

                {publishText && (
                  <button
                    type="button"
                    onClick={() => {
                      navigator.clipboard?.writeText(publishText);
                      onToast('已复制发布文案（含 CC-BY 署名）', 'ok');
                    }}
                    className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] py-1.5 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--surface-2)] cursor-pointer"
                  >
                    <ClipboardCopy className="size-3.5" />
                    一键复制发布文案
                  </button>
                )}

                {episode?.fcpxml_files && episode.fcpxml_files.length > 0 && (
                  <a
                    href={mediaUrl(episode.fcpxml_files[0].rel_path)}
                    download
                    className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-[var(--border-default)] py-1.5 text-xs text-[var(--accent-cyan)] hover:bg-sky-500/10"
                  >
                    <Download className="size-3.5" />
                    下载 DaVinci / FCP 工程 ({episode.fcpxml_files[0].name})
                  </a>
                )}
              </div>
            )}
          </div>
        </aside>
      </div>

      {/* Bottom Dock: Multi-track NLE Timeline (V1 Shot Blocks + A1 WaveSurfer Audio) */}
      <section aria-label="多轨分镜与音频波形时间线" className="h-[224px] shrink-0 bg-[var(--surface-0)] p-3.5 flex flex-col gap-2.5">
        {/* Time Ruler */}
        <div
          onClick={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            const ratio = (e.clientX - rect.left) / rect.width;
            seekTo(ratio * totalTimeline);
          }}
          className="relative h-5 rounded-md bg-[var(--surface-1)] border border-[var(--border-subtle)] cursor-pointer select-none overflow-hidden"
        >
          {[0, 0.2, 0.4, 0.6, 0.8, 1].map((p) => (
            <span
              key={p}
              style={p === 1 ? { right: '6px' } : { left: `${p * 96 + 1}%` }}
              className="absolute top-0.5 tabular-nums text-[10px] text-[var(--text-muted)]"
            >
              {fmtTime(p * totalTimeline)}
            </span>
          ))}
          <div
            style={{ left: `${Math.min(100, (curTime / totalTimeline) * 100)}%` }}
            className="absolute top-0 bottom-0 w-0.5 bg-[var(--accent-orange)]"
          />
        </div>

        {/* V1 Video Track */}
        <div className="flex items-center gap-2.5">
          <span className="w-12 shrink-0 text-[10.5px] font-mono font-semibold text-[var(--text-muted)]">V1 镜头</span>
          <div className="relative flex flex-1 h-12 rounded-xl bg-[var(--surface-1)] border border-[var(--border-subtle)] p-1 gap-1 overflow-hidden">
            {computedShots.map((s) => {
              const widthPct = (s._dur / totalTimeline) * 100;
              const isPlayingShot = curTime >= s._in && curTime < s._out;
              return (
                <button
                  key={s.shot_id}
                  type="button"
                  onClick={() => {
                    setSelectedShotIdx(s._idx);
                    setSideTab('shot');
                    seekTo(s._in);
                  }}
                  style={{ width: `${widthPct}%` }}
                  title={`${s.shot_id} ${s.act} · ${s.filename} (${s._dur.toFixed(1)}s)`}
                  className={cn(
                    'h-full rounded-lg border bg-gradient-to-b px-1.5 text-start overflow-hidden transition cursor-pointer flex flex-col justify-center min-w-[22px]',
                    ACT_COLORS[s._actIdx % ACT_COLORS.length],
                    isPlayingShot && 'ring-2 ring-white/80 brightness-125'
                  )}
                >
                  <div className="tabular-nums text-[10.5px] font-bold truncate leading-tight">{s.shot_id}</div>
                  <div className="tabular-nums text-[9.5px] opacity-75 truncate leading-tight">{s._dur.toFixed(1)}s</div>
                </button>
              );
            })}
            <div
              style={{ left: `${Math.min(100, (curTime / totalTimeline) * 100)}%` }}
              className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-white shadow-[0_0_8px_#fff]"
            />
          </div>
        </div>

        {/* A1 WaveSurfer BGM Audio Track */}
        <div className="flex items-center gap-2.5">
          <span className="w-12 shrink-0 text-[10.5px] font-mono font-semibold text-[var(--text-muted)]">A1 BGM</span>
          <div className="flex-1 min-w-0">
            {bgmRelPath ? (
              <WaveSurferTrack
                audioUrl={mediaUrl(bgmRelPath)}
                height={42}
                compact
                syncTimeSec={curTime}
                durationOverride={totalTimeline}
                strongBeatSec={episode?.beats_summary?.strong_beat_interval_sec || 0.8}
                dropPoints={
                  Array.isArray(episode?.beats_summary?.drop_points)
                    ? episode!.beats_summary!.drop_points.map((d: any) => Number(d?.time_sec ?? d))
                    : [13.6]
                }
                onSeek={(sec) => seekTo(sec)}
              />
            ) : (
              <div className="flex h-12 items-center justify-center rounded-xl border border-dashed border-[var(--border-subtle)] text-xs text-[var(--text-muted)]">
                未绑定 BGM，请在画布中点击「音乐与节拍对齐」节点选择合规配乐
              </div>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
