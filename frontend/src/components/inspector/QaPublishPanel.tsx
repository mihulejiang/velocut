import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Camera, Check, CheckCircle2, ClipboardCopy, Download, Sparkles } from 'lucide-react';
import type { CustomCoverRecord, EpisodeDetail, ExportRecord } from '../../types';
import { api, mediaUrl } from '../../api';
import { currentReviewPreview } from '../../review';
import { cn, StatusPill, StudioDialog } from '../ui';
import { SuggestionBox } from '../SuggestionBox';

const EXPORT_KIND_PRIORITY: Record<string, number> = {
  final: 3,
  preview: 2,
  vertical: 1,
};

function parseExportVersionNum(ex: ExportRecord): number {
  if (typeof ex.version === 'number' && Number.isFinite(ex.version)) return ex.version;
  const m = /-v(\d+)\.mp4$/i.exec(ex.filename || '');
  return m ? Number(m[1]) : 0;
}

function sortExportsForCover(exps: ExportRecord[]): ExportRecord[] {
  return [...exps].sort((a, b) => {
    const pa = EXPORT_KIND_PRIORITY[a.kind || ''] ?? 0;
    const pb = EXPORT_KIND_PRIORITY[b.kind || ''] ?? 0;
    if (pa !== pb) return pb - pa;
    const va = parseExportVersionNum(a);
    const vb = parseExportVersionNum(b);
    if (va !== vb) return vb - va;
    return (b.filename || '').localeCompare(a.filename || '');
  });
}

export function QaPublishPanel({
  episode,
  onRefresh,
  onOpenTimeline,
  onOpenLightbox,
  onToast,
}: {
  episode: EpisodeDetail;
  onRefresh: () => Promise<void>;
  onOpenTimeline: () => void;
  onOpenLightbox?: (items: Array<{ url: string; title: string; caption?: string }>, index: number) => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const [busy, setBusy] = useState(false);
  const [kitMdText, setKitMdText] = useState('');
  const [copiedKit, setCopiedKit] = useState(false);
  const [cleanupPlan, setCleanupPlan] = useState<{
    items: Array<{ name: string; rel_path: string; size_mb: number; safe: boolean; reason: string }>;
    total_mb: number;
    reclaimable_mb: number;
  } | null>(null);
  const [cleanupSelected, setCleanupSelected] = useState<string[]>([]);
  const [cleanupConfirmOpen, setCleanupConfirmOpen] = useState(false);
  type ExportPlan = Awaited<ReturnType<typeof api.getExportCleanupPlan>>;
  const [exportPlan, setExportPlan] = useState<ExportPlan | null>(null);
  const [exportSelected, setExportSelected] = useState<string[]>([]);
  const [trashConfirmOpen, setTrashConfirmOpen] = useState(false);

  // Custom Frame Cover & Text Overlay state
  const [coverVideo, setCoverVideo] = useState('');
  const [coverTimeSec, setCoverTimeSec] = useState(0);
  const [coverDurSec, setCoverDurSec] = useState(0);
  const [coverTitle, setCoverTitle] = useState('');
  const [coverSubtitle, setCoverSubtitle] = useState('');
  const [coverShowMetrics, setCoverShowMetrics] = useState(true);
  const [coverBusy, setCoverBusy] = useState(false);
  const [latestCustomCover, setLatestCustomCover] = useState<CustomCoverRecord | null>(null);
  const coverVideoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    setCleanupPlan(null);
    setCleanupSelected([]);
    setCleanupConfirmOpen(false);
    setExportPlan(null);
    setExportSelected([]);
    setTrashConfirmOpen(false);
    setCopiedKit(false);
    setCoverTitle(episode.name.replace(/_/g, ' '));
    setCoverSubtitle('');
    setLatestCustomCover(null);
  }, [episode.name]);

  const sortedCoverExports = useMemo(() => sortExportsForCover(episode.exports || []), [episode.exports]);
  const exportsKey = useMemo(() => (episode.exports || []).map((e) => e.filename).join('|'), [episode.exports]);

  useEffect(() => {
    if (sortedCoverExports.length > 0) {
      const preferred = sortedCoverExports[0].filename;
      if (!sortedCoverExports.some((e) => e.filename === coverVideo)) {
        setCoverVideo(preferred);
        setCoverTimeSec(0);
        setCoverDurSec(0);
      }
    } else if (coverVideo !== '') {
      setCoverVideo('');
      setCoverTimeSec(0);
      setCoverDurSec(0);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [episode.name, exportsKey, sortedCoverExports]);

  useEffect(() => {
    const pk = episode.publish_kit;
    if (!pk) {
      setKitMdText('');
      return;
    }
    if (typeof pk.markdown_content === 'string' && pk.markdown_content.length > 0) {
      setKitMdText(pk.markdown_content);
      return;
    }
    const mdRel = pk.md_rel_path || pk.markdown_rel_path;
    if (!mdRel) {
      setKitMdText('');
      return;
    }
    let active = true;
    fetch(mediaUrl(mdRel))
      .then((r) => (r.ok ? r.text() : ''))
      .then((txt) => {
        if (active) setKitMdText(txt);
      })
      .catch(() => {
        if (active) setKitMdText('');
      });
    return () => {
      active = false;
    };
  }, [episode.name, episode.publish_kit?.generated_at, episode.publish_kit?.markdown_content, episode.publish_kit?.md_rel_path, episode.publish_kit?.markdown_rel_path]);

  const loadExportPlan = async () => {
    setBusy(true);
    try {
      const plan = await api.getExportCleanupPlan(episode.name);
      setExportPlan(plan);
      setExportSelected(plan.items.filter((i) => i.recommended).map((i) => i.filename));
    } catch (e: any) {
      onToast(e.message, 'err');
    } finally {
      setBusy(false);
    }
  };
  const trashMb = (exportPlan?.items || [])
    .filter((i) => exportSelected.includes(i.filename))
    .reduce((s, i) => s + i.size_mb, 0);

  const exports = episode.exports || [];
  const latestExport = exports[exports.length - 1];
  const preview = currentReviewPreview(episode);
  const qaTarget = preview ?? latestExport;
  const qa = qaTarget?.qa_report;

  return (
    <>
      <div className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3">
        <div>
          <div className="text-xs font-medium">{qaTarget?.filename || '暂无导出'}</div>
          <div className="text-xs text-[var(--text-secondary)]">
            共 {exports.length} 个历史版本（严格递增永不覆盖）
          </div>
        </div>
        <button
          type="button"
          onClick={onOpenTimeline}
          className="rounded-lg bg-[var(--accent-orange)] px-3 py-1.5 text-xs font-semibold text-[var(--on-accent-orange)] hover:brightness-110 cursor-pointer"
        >
          影院播放审片 →
        </button>
      </div>

      {/* Version-specific QA & Visual Anomaly Summary */}
      {qa && (
        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 space-y-2 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium">
              {qa.passed === false ? (
                <AlertTriangle className="size-3.5 text-(--accent-rose-text)" />
              ) : (
                <CheckCircle2 className="size-3.5 text-(--accent-emerald-text)" />
              )}
              QA 质检 · {qaTarget?.filename}
            </span>
            <StatusPill
              status={qa.passed === false ? 'failed' : 'completed'}
              label={qa.passed === false ? '未通过' : '全部达标'}
            />
          </div>
          <div className="flex flex-wrap gap-2 tabular-nums text-micro text-[var(--text-secondary)]">
            {qa.loudness?.integrated_lufs != null && (
              <span>响度 {qa.loudness.integrated_lufs} LUFS</span>
            )}
            {qa.loudness?.true_peak_dbfs != null && (
              <span>· 峰值 {qa.loudness.true_peak_dbfs} dBFS</span>
            )}
            {qa.av_diff_sec != null && (
              <span>· 音画差 {qa.av_diff_sec}s</span>
            )}
          </div>
          {Array.isArray(qa.visual_anomalies) && qa.visual_anomalies.length > 0 ? (
            <div className="space-y-1 pt-1 border-t border-[var(--border-subtle)]">
              {qa.visual_anomalies.map((an, idx) => (
                <div
                  key={`${an.frame}-${idx}`}
                  className={cn(
                    'rounded-lg border px-2 py-1.5 text-micro',
                    an.severity === 'error'
                      ? 'border-(--accent-rose)/40 bg-(--accent-rose)/10 text-(--accent-rose-text)'
                      : 'border-(--accent-amber)/35 bg-(--accent-amber)/10 text-(--accent-amber-text)'
                  )}
                >
                  <div className="font-medium">
                    [{an.severity === 'error' ? '阻断' : '提示'}] {an.frame} @ {an.time_sec}s
                  </div>
                  <div className="text-micro opacity-90">{an.message}</div>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-micro text-(--accent-emerald-text)/90">
              视觉异常检测通过：未检出黑帧掉帧、片头缺瓦片黑块或严重过曝。
            </div>
          )}
        </div>
      )}

      {qaTarget && !qa && (
        <div className="text-xs text-[var(--text-secondary)]">{qaTarget.filename} 尚无 QA 报告</div>
      )}

      {/* Gate 2: same edit-suggestion list as the timeline page */}
      <SuggestionBox
        episodeName={episode.name}
        gateLabel="闸门 2"
        gate={episode.gates?.gate_2_preview}
        approveLabel={preview ? `批准 ${preview.filename}` : '批准预览'}
        reviewDisabled={!preview}
        approveDisabledTitle="需先渲染生成预览版，才能通过闸门 2"
        defaultApproveComment="预览验收通过"
        onApprove={async (comment) => {
          try {
            await api.updateGate(episode.name, 'gate_2_preview', {
              status: 'approved',
              version: preview?.filename || '',
              comment,
            });
            onToast('闸门 2 已通过，已解锁 2K 终版渲染', 'ok');
            await onRefresh();
          } catch (e: any) {
            onToast(`批准闸门 2 失败：${e.message}`, 'err');
            throw e;
          }
        }}
        onReject={async (comment) => {
          try {
            await api.updateGate(episode.name, 'gate_2_preview', {
              status: 'revision_requested',
              version: preview?.filename || '',
              comment,
            });
            onToast('已提交剪辑建议并退回修改', 'info');
            await onRefresh();
          } catch (e: any) {
            onToast(`退回修改失败：${e.message}`, 'err');
            throw e;
          }
        }}
      />

      {/* Publish Kit */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium">一键发布套件（CC-BY 署名 + 封面 + FCPXML）</span>
        </div>
        <button
          type="button"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              const r = await api.generatePublishKit(episode.name, { export_filename: latestExport?.filename, include_fcpxml: true });
              if (r.publish_kit?.markdown_content) {
                setKitMdText(r.publish_kit.markdown_content);
              }
              onToast('已生成发布文案、封面帧与 FCPXML 工程', 'ok');
              await onRefresh();
            } catch (e: any) {
              onToast(e.message, 'err');
            } finally {
              setBusy(false);
            }
          }}
          className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] py-1.5 text-xs font-medium hover:border-[var(--border-strong)] cursor-pointer"
        >
          <Sparkles className="size-3.5 text-[var(--text-secondary)]" />
          {latestExport ? `生成 / 刷新 ${latestExport.filename} 发布包` : '生成 / 刷新发布包'}
        </button>

        {/* Cover Thumbnails Grid */}
        {Array.isArray(episode.publish_kit?.covers) && episode.publish_kit.covers.length > 0 && (
          <div className="space-y-1.5">
            <div className="text-micro text-[var(--text-muted)]">
              高光封面候选帧（{episode.publish_kit.covers.length} 张 · 点击查看大图）
            </div>
            <div className="grid grid-cols-3 gap-1.5">
              {episode.publish_kit.covers.map((cov: any, idx: number, arr: any[]) => (
                <button
                  key={cov.name || idx}
                  type="button"
                  onClick={() =>
                    onOpenLightbox?.(
                      arr.map((x: any) => ({
                        url: mediaUrl(x.rel_path),
                        title: `封面 ${x.index ?? ''} · ${x.label || x.name}`,
                        caption: x.rel_path,
                      })),
                      idx
                    )
                  }
                  className="group relative aspect-video overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-black cursor-pointer"
                >
                  <img
                    src={mediaUrl(cov.rel_path)}
                    alt={cov.label || cov.name || `封面 ${idx + 1}`}
                    width={180}
                    height={101}
                    loading="lazy"
                    className="size-full object-cover group-hover:scale-105 transition duration-200"
                  />
                  <span className="absolute bottom-1 start-1 rounded bg-black/75 px-1 py-[1px] text-micro font-mono text-white">
                    #{cov.index ?? idx + 1}
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Online publish_kit.md Preview & One-Click Copy */}
        {kitMdText && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-micro font-medium text-[var(--text-secondary)]">
                发布文案预览（publish_kit.md）
              </span>
              <button
                type="button"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(kitMdText);
                    setCopiedKit(true);
                    onToast('已复制 publish_kit.md 全部文案到剪贴板', 'ok');
                    setTimeout(() => setCopiedKit(false), 2000);
                  } catch {
                    onToast('剪贴板受限，请直接选中下方文案手动复制', 'info');
                  }
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] hover:border-[var(--border-strong)] px-2.5 py-1 text-micro font-semibold text-[var(--text-primary)] cursor-pointer shrink-0"
              >
                {copiedKit ? <Check className="size-3" /> : <ClipboardCopy className="size-3" />}
                <span>{copiedKit ? '已复制' : '一键复制文案'}</span>
              </button>
            </div>
            <pre className="studio-scroll max-h-48 overflow-y-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)] p-2.5 font-mono text-micro leading-relaxed text-[var(--text-secondary)] whitespace-pre-wrap break-words m-0">
              {kitMdText}
            </pre>
          </div>
        )}

        {!kitMdText && episode.publish_kit?.music_credit?.attribution_text && (
          <div className="rounded-lg bg-[var(--surface-0)] p-2.5 text-xs font-mono text-[var(--text-secondary)]">
            {episode.publish_kit.music_credit.attribution_text}
          </div>
        )}
      </div>

      {/* Custom Frame Cover & Text Overlay Generator */}
      {exports.length > 0 && (
        <div className="rounded-xl border border-(--accent-orange)/30 bg-(--accent-orange)/[0.04] p-3.5 space-y-2.5 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 font-medium text-(--accent-orange-text)">
              <Camera className="size-3.5" />
              自选帧封面 & 自定义叠字
            </span>
            <select
              aria-label="选择截取封面的成片"
              value={coverVideo}
              onChange={(e) => {
                setCoverVideo(e.target.value);
                setCoverTimeSec(0);
                setCoverDurSec(0);
              }}
              className="max-w-[165px] rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 font-mono text-micro truncate"
            >
              {sortedCoverExports.map((ex) => (
                <option key={ex.filename} value={ex.filename}>
                  {ex.filename}
                </option>
              ))}
            </select>
          </div>

          {(() => {
            const activeExp = sortedCoverExports.find((e) => e.filename === coverVideo) || sortedCoverExports[0];
            if (!activeExp) return null;
            return (
              <div className="space-y-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)] p-2">
                <video
                  ref={coverVideoRef}
                  key={activeExp.rel_path}
                  src={mediaUrl(activeExp.rel_path)}
                  controls
                  preload="metadata"
                  playsInline
                  onLoadedMetadata={(e) => setCoverDurSec(e.currentTarget.duration || 0)}
                  onTimeUpdate={(e) => setCoverTimeSec(e.currentTarget.currentTime)}
                  className="w-full rounded-md bg-black aspect-video object-contain"
                />
                <div className="flex items-center justify-between gap-1 text-micro">
                  <span className="tabular-nums font-mono text-[var(--text-primary)]">
                    当前帧 {coverTimeSec.toFixed(2)}s{coverDurSec > 0 ? ` / ${coverDurSec.toFixed(1)}s` : ''}
                  </span>
                  <div className="flex items-center gap-1">
                    {[-1.0, -0.1, 0.1, 1.0].map((delta) => (
                      <button
                        key={delta}
                        type="button"
                        onClick={() => {
                          const v = coverVideoRef.current;
                          if (!v) return;
                          v.pause();
                          const next = Math.max(
                            0,
                            Math.min(v.duration || coverDurSec || 9999, Math.round((v.currentTime + delta) * 100) / 100)
                          );
                          v.currentTime = next;
                          setCoverTimeSec(next);
                        }}
                        className="rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 py-0.5 tabular-nums hover:border-[var(--accent-orange)] cursor-pointer"
                      >
                        {delta > 0 ? `+${delta}s` : `${delta}s`}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            );
          })()}

          <div className="grid grid-cols-2 gap-1.5">
            <input
              type="text"
              value={coverTitle}
              onChange={(e) => setCoverTitle(e.target.value)}
              placeholder="封面主标题（留空不叠标题）"
              className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs"
            />
            <input
              type="text"
              value={coverSubtitle}
              onChange={(e) => setCoverSubtitle(e.target.value)}
              placeholder="副标题（如 晨骑刷圈 · 全原速）"
              className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs"
            />
          </div>

          <div className="flex items-center justify-between gap-2">
            <label className="inline-flex items-center gap-1.5 text-micro text-[var(--text-secondary)] cursor-pointer">
              <input
                type="checkbox"
                checked={coverShowMetrics}
                onChange={(e) => setCoverShowMetrics(e.target.checked)}
              />
              <span>叠加骑行数据（里程 / 均速 / 爬升）</span>
            </label>
            <button
              type="button"
              disabled={coverBusy || !coverVideo}
              onClick={async () => {
                setCoverBusy(true);
                try {
                  const res = await api.generateCustomCover(episode.name, {
                    video_filename: coverVideo,
                    time_sec: Math.round(coverTimeSec * 100) / 100,
                    title: coverTitle,
                    subtitle: coverSubtitle,
                    show_metrics: coverShowMetrics,
                  });
                  setLatestCustomCover(res.cover);
                  onToast(`已生成自定义封面：${res.cover.name}`, 'ok');
                  await onRefresh();
                } catch (e: any) {
                  onToast(`生成封面失败：${e.message}`, 'err');
                } finally {
                  setCoverBusy(false);
                }
              }}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent-orange)] px-3 py-1.5 text-xs font-semibold text-[var(--on-accent-orange)] hover:brightness-110 disabled:opacity-45 cursor-pointer shrink-0"
            >
              <Camera className="size-3.5" />
              {coverBusy ? '生成中…' : '生成封面图'}
            </button>
          </div>

          {(() => {
            const allCustom = [
              ...(latestCustomCover ? [latestCustomCover] : []),
              ...(episode.custom_covers || []).filter((c) => c.name !== latestCustomCover?.name),
            ];
            if (!allCustom.length) return null;
            return (
              <div className="space-y-1.5 pt-1 border-t border-[var(--border-subtle)]">
                <div className="text-micro text-[var(--text-muted)]">
                  已生成自定义封面（{allCustom.length} 张 · 递增保存不覆盖）
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  {allCustom.slice(0, 6).map((cov, idx, arr) => (
                    <div
                      key={cov.name}
                      className="group relative overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-black"
                    >
                      <button
                        type="button"
                        onClick={() =>
                          onOpenLightbox?.(
                            arr.map((x) => ({
                              url: mediaUrl(x.rel_path),
                              title: x.name,
                              caption: x.rel_path,
                            })),
                            idx
                          )
                        }
                        className="block w-full aspect-video cursor-pointer"
                      >
                        <img
                          src={mediaUrl(cov.rel_path)}
                          alt={cov.name}
                          width={240}
                          height={135}
                          className="size-full object-cover group-hover:scale-105 transition duration-200"
                        />
                      </button>
                      <div className="flex items-center justify-between gap-1 bg-[var(--surface-0)]/95 px-2 py-1 text-micro">
                        <span className="font-mono truncate">{cov.name}</span>
                        <a
                          href={mediaUrl(cov.rel_path)}
                          download={cov.name}
                          title={`下载 ${cov.name}`}
                          className="text-(--accent-orange-text) hover:underline shrink-0"
                        >
                          <Download className="size-3" />
                        </a>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            );
          })()}
        </div>
      )}

      {/* 03_export 版本管理：选定终版 + 旧版本移到废纸篓 */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium">
            导出版本管理
            <span className="ms-1.5 font-normal text-[var(--text-muted)]">
              选定终版：{episode.selected_final?.filename || '未选定'}
            </span>
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={loadExportPlan}
            className="rounded-lg border border-[var(--border-default)] px-2.5 py-1 text-xs hover:bg-(--text-primary)/5 disabled:opacity-50 cursor-pointer"
          >
            {exportPlan ? '刷新' : '查看版本'}
          </button>
        </div>
        {exportPlan && (
          <div className="space-y-1.5">
            <div className="text-xs text-[var(--text-secondary)]">
              共 <strong className="tabular-nums">{exportPlan.total_mb} MB</strong>，建议移走{' '}
              <strong className="tabular-nums text-(--accent-emerald-text)">{exportPlan.reclaimable_mb} MB</strong>
              （选定终版与闸门 2 审批版本受保护）
            </div>
            {exportPlan.items.map((it) => {
              const isFinal = it.kind === 'final' || it.kind === 'vertical';
              const isSelected = exportPlan.selected_final === it.filename;
              return (
                <div
                  key={it.filename}
                  className="flex items-center justify-between gap-2 rounded-lg bg-[var(--surface-0)] px-2.5 py-1.5 text-xs"
                >
                  <label className={cn('flex items-center gap-2 min-w-0', !it.protected && 'cursor-pointer')}>
                    <input
                      type="checkbox"
                      disabled={it.protected}
                      checked={exportSelected.includes(it.filename)}
                      onChange={(e) =>
                        setExportSelected((prev) =>
                          e.target.checked ? [...prev, it.filename] : prev.filter((x) => x !== it.filename)
                        )
                      }
                    />
                    <span className="font-mono truncate">{it.filename}</span>
                    <span
                      className={cn(
                        'rounded-full px-1 text-micro shrink-0',
                        it.protected
                          ? 'bg-(--accent-emerald)/15 text-(--accent-emerald-text)'
                          : it.recommended
                            ? 'bg-(--text-primary)/5 text-[var(--text-muted)]'
                            : 'bg-(--accent-amber)/15 text-(--accent-amber-text)'
                      )}
                    >
                      {it.reason}
                    </span>
                  </label>
                  <span className="flex items-center gap-2 shrink-0">
                    {isFinal && !isSelected && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={async () => {
                          setBusy(true);
                          try {
                            await api.selectFinal(episode.name, it.filename);
                            onToast(`已选定终版 ${it.filename}`, 'ok');
                            await onRefresh();
                            await loadExportPlan();
                          } catch (e: any) {
                            onToast(e.message, 'err');
                          } finally {
                            setBusy(false);
                          }
                        }}
                        className="text-(--accent-orange-text) hover:underline disabled:opacity-50 cursor-pointer"
                      >
                        设为选定终版
                      </button>
                    )}
                    <span className="tabular-nums text-[var(--text-muted)]">{it.size_mb} MB</span>
                  </span>
                </div>
              );
            })}
            <button
              type="button"
              disabled={busy || exportSelected.length === 0}
              onClick={() => setTrashConfirmOpen(true)}
              className="w-full rounded-lg border border-(--accent-rose)/40 bg-(--accent-rose)/12 py-1.5 text-xs font-medium text-(--accent-rose-text) hover:bg-(--accent-rose)/20 disabled:opacity-35 cursor-pointer"
            >
              把已选 {exportSelected.length} 个版本移到废纸篓…
            </button>
          </div>
        )}
      </div>

      <StudioDialog
        open={trashConfirmOpen}
        preventClose={busy}
        onClose={() => setTrashConfirmOpen(false)}
        title="确认把旧版本移到废纸篓"
        subtitle="文件移到系统废纸篓（Windows 为回收站），清空前都能恢复；选定终版与闸门 2 审批版本不会被移动"
      >
        <div className="space-y-4 w-[min(420px,80vw)]">
          <div className="rounded-xl bg-[var(--surface-1)] border border-[var(--border-subtle)] p-3 font-mono text-xs space-y-1">
            {exportSelected.map((n) => (
              <div key={n}>• 03_export/{n}</div>
            ))}
            <div className="pt-1 text-[var(--text-secondary)]">共 {trashMb.toFixed(2)} MB</div>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              data-dialog-autofocus
              disabled={busy}
              onClick={() => setTrashConfirmOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-xs disabled:opacity-50 cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const res = await api.trashExports(episode.name, exportSelected);
                  setTrashConfirmOpen(false);
                  onToast(`已移到废纸篓 ${res.moved.length} 个版本，释放 ${res.freed_mb} MB`, 'ok');
                  await onRefresh();
                  await loadExportPlan();
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="rounded-lg bg-(--accent-rose) hover:brightness-110 px-3.5 py-1.5 text-xs font-medium text-white disabled:opacity-50 cursor-pointer"
            >
              {busy ? '处理中…' : '移到废纸篓'}
            </button>
          </div>
        </div>
      </StudioDialog>

      {/* Safe 02_work Cleanup */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium">安全清理 02_work 中间缓存</span>
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                const plan = await api.getCleanupPlan(episode.name);
                setCleanupPlan(plan);
                setCleanupSelected(plan.items.filter((i) => i.safe).map((i) => i.name));
              } catch (e: any) {
                onToast(`扫描缓存失败：${e.message}`, 'err');
              } finally {
                setBusy(false);
              }
            }}
            className="rounded-lg border border-[var(--border-default)] px-2.5 py-1 text-xs hover:bg-(--text-primary)/5 disabled:opacity-50 cursor-pointer"
          >
            扫描缓存
          </button>
        </div>
        {cleanupPlan && (
          <div className="space-y-1.5">
            <div className="text-xs text-[var(--text-secondary)]">
              可安全释放：<strong className="tabular-nums text-(--accent-emerald-text)">{cleanupPlan.reclaimable_mb} MB</strong>
              （自动保护 QA 证据目录）
            </div>
            {cleanupPlan.items.map((it) => (
              <label
                key={it.name}
                className="flex items-center justify-between gap-2 rounded-lg bg-[var(--surface-0)] px-2.5 py-1.5 text-xs cursor-pointer"
              >
                <span className="flex items-center gap-2 min-w-0">
                  <input
                    type="checkbox"
                    checked={cleanupSelected.includes(it.name)}
                    onChange={(e) =>
                      setCleanupSelected((prev) =>
                        e.target.checked ? [...prev, it.name] : prev.filter((x) => x !== it.name)
                      )
                    }
                  />
                  <span className="font-mono truncate">{it.name}</span>
                  {!it.safe && (
                    <span className="rounded-full bg-(--accent-amber)/15 px-1 text-micro text-(--accent-amber-text) shrink-0">建议保留</span>
                  )}
                </span>
                <span className="tabular-nums text-[var(--text-muted)] shrink-0">{it.size_mb} MB</span>
              </label>
            ))}
            <button
              type="button"
              disabled={busy || cleanupSelected.length === 0}
              onClick={() => setCleanupConfirmOpen(true)}
              className="w-full rounded-lg border border-(--accent-rose)/40 bg-(--accent-rose)/12 py-1.5 text-xs font-medium text-(--accent-rose-text) hover:bg-(--accent-rose)/20 disabled:opacity-35 cursor-pointer"
            >
              清理已选 {cleanupSelected.length} 项缓存…
            </button>
          </div>
        )}
      </div>

      {/* Secondary Confirm Dialog for Safe Cleanup */}
      <StudioDialog
        open={cleanupConfirmOpen}
        preventClose={busy}
        onClose={() => setCleanupConfirmOpen(false)}
        title="确认清理 02_work 中间缓存"
        subtitle="仅删除勾选的中间切片目录，绝不触碰原片、01_analysis 或 03_export 成片"
      >
        <div className="space-y-4 w-[min(420px,80vw)]">
          <div className="rounded-xl bg-[var(--surface-1)] border border-[var(--border-subtle)] p-3 font-mono text-xs space-y-1">
            {cleanupSelected.map((n) => (
              <div key={n}>• 02_work/{n}</div>
            ))}
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              data-dialog-autofocus
              disabled={busy}
              onClick={() => setCleanupConfirmOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-xs disabled:opacity-50 cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const res = await api.executeCleanup(episode.name, cleanupSelected);
                  setCleanupConfirmOpen(false);
                  setCleanupPlan(null);
                  onToast(`已安全清理 ${res.deleted.length} 项，释放 ${res.freed_mb} MB`, 'ok');
                  await onRefresh();
                } catch (e: any) {
                  onToast(`清理缓存失败：${e.message}`, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="rounded-lg bg-(--accent-rose) hover:brightness-110 px-3.5 py-1.5 text-xs font-medium text-white disabled:opacity-50 cursor-pointer"
            >
              {busy ? '清理中…' : '确认永久清理'}
            </button>
          </div>
        </div>
      </StudioDialog>
    </>
  );
}
