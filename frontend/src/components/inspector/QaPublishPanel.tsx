import React, { useState } from 'react';
import { AlertTriangle, CheckCircle2, Sparkles } from 'lucide-react';
import type { EpisodeDetail } from '../../types';
import { api } from '../../api';
import { cn, StatusPill, StudioDialog } from '../ui';

export function QaPublishPanel({
  episode,
  onRefresh,
  onOpenTimeline,
  onToast,
}: {
  episode: EpisodeDetail;
  onRefresh: () => Promise<void>;
  onOpenTimeline: () => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const [gate2Comment, setGate2Comment] = useState('');
  const [busy, setBusy] = useState(false);
  const [cleanupPlan, setCleanupPlan] = useState<{
    items: Array<{ name: string; rel_path: string; size_mb: number; safe: boolean; reason: string }>;
    total_mb: number;
    reclaimable_mb: number;
  } | null>(null);
  const [cleanupSelected, setCleanupSelected] = useState<string[]>([]);
  const [cleanupConfirmOpen, setCleanupConfirmOpen] = useState(false);

  const exports = episode.exports || [];
  const latestExport = exports[exports.length - 1];

  return (
    <>
      <div className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3">
        <div>
          <div className="text-xs font-semibold">{latestExport?.filename || '暂无导出'}</div>
          <div className="text-[11px] text-[var(--text-secondary)]">
            共 {exports.length} 个历史版本（严格递增永不覆盖）
          </div>
        </div>
        <button
          type="button"
          onClick={onOpenTimeline}
          className="rounded-lg bg-[var(--accent-orange)] px-3 py-1.5 text-xs font-semibold text-white hover:brightness-110 cursor-pointer"
        >
          影院播放审片 →
        </button>
      </div>

      {/* Latest QA & Visual Anomaly Summary */}
      {latestExport?.qa_report && (
        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 space-y-2 text-[11px]">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold">
              {latestExport.qa_report.passed === false ? (
                <AlertTriangle className="size-3.5 text-rose-400" />
              ) : (
                <CheckCircle2 className="size-3.5 text-emerald-400" />
              )}
              技术与视觉异常 QA 质检
            </span>
            <StatusPill
              status={latestExport.qa_report.passed === false ? 'failed' : 'completed'}
              label={latestExport.qa_report.passed === false ? '未通过' : '全部达标'}
            />
          </div>
          <div className="flex flex-wrap gap-2 tabular-nums text-[10.5px] text-[var(--text-secondary)]">
            {latestExport.qa_report.loudness?.integrated_lufs != null && (
              <span>响度 {latestExport.qa_report.loudness.integrated_lufs} LUFS</span>
            )}
            {latestExport.qa_report.loudness?.true_peak_dbfs != null && (
              <span>· 峰值 {latestExport.qa_report.loudness.true_peak_dbfs} dBFS</span>
            )}
            {latestExport.qa_report.av_diff_sec != null && (
              <span>· 音画差 {latestExport.qa_report.av_diff_sec}s</span>
            )}
          </div>
          {Array.isArray(latestExport.qa_report.visual_anomalies) && latestExport.qa_report.visual_anomalies.length > 0 ? (
            <div className="space-y-1 pt-1 border-t border-[var(--border-subtle)]">
              {latestExport.qa_report.visual_anomalies.map((an, idx) => (
                <div
                  key={`${an.frame}-${idx}`}
                  className={cn(
                    'rounded-lg border px-2 py-1.5 text-[10.5px]',
                    an.severity === 'error'
                      ? 'border-rose-500/40 bg-rose-500/10 text-rose-200'
                      : 'border-amber-500/35 bg-amber-500/10 text-amber-200'
                  )}
                >
                  <div className="font-semibold">
                    [{an.severity === 'error' ? '阻断' : '提示'}] {an.frame} @ {an.time_sec}s
                  </div>
                  <div className="text-[10px] opacity-90">{an.message}</div>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-[10.5px] text-emerald-400/90">
              视觉异常检测通过：未检出黑帧掉帧、片头缺瓦片黑块或严重过曝。
            </div>
          )}
        </div>
      )}

      {/* Gate 2 */}
      <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3.5 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold">闸门 2 · 预览验收结论</span>
          <StatusPill status={episode.gates?.gate_2_preview?.status || 'pending'} />
        </div>
        <input
          type="text"
          value={gate2Comment}
          onChange={(e) => setGate2Comment(e.target.value)}
          placeholder="填写验收意见或需微调的时间段"
          className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs"
        />
        <div className="flex gap-2">
          <button
            type="button"
            onClick={async () => {
              await api.updateGate(episode.name, 'gate_2_preview', {
                status: 'approved',
                version: latestExport?.filename || '',
                comment: gate2Comment || '预览验收通过',
              });
              onToast('闸门 2 已通过，已解锁 2K 终版渲染', 'ok');
              await onRefresh();
            }}
            className="flex-1 rounded-lg bg-emerald-500/90 hover:bg-emerald-500 py-1.5 text-xs font-semibold text-white cursor-pointer"
          >
            批准预览
          </button>
          <button
            type="button"
            onClick={async () => {
              await api.updateGate(episode.name, 'gate_2_preview', {
                status: 'revision_requested',
                version: latestExport?.filename || '',
                comment: gate2Comment || '需继续微调',
              });
              onToast('已记录退回迭代意见', 'info');
              await onRefresh();
            }}
            className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-300 cursor-pointer"
          >
            退回修改
          </button>
        </div>
      </div>

      {/* Publish Kit */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold">一键发布套件（CC-BY 署名 + 封面 + FCPXML）</span>
        </div>
        <button
          type="button"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              await api.generatePublishKit(episode.name, { export_filename: latestExport?.filename, include_fcpxml: true });
              onToast('已生成发布文案、封面帧与 FCPXML 工程', 'ok');
              await onRefresh();
            } catch (e: any) {
              onToast(e.message, 'err');
            } finally {
              setBusy(false);
            }
          }}
          className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] py-1.5 text-xs font-medium hover:border-[var(--accent-cyan)] cursor-pointer"
        >
          <Sparkles className="size-3.5 text-[var(--accent-cyan)]" />
          生成 / 刷新发布包
        </button>
        {episode.publish_kit?.music_credit?.attribution_text && (
          <div className="rounded-lg bg-[var(--surface-0)] p-2.5 text-[11px] font-mono text-[var(--text-secondary)]">
            {episode.publish_kit.music_credit.attribution_text}
          </div>
        )}
      </div>

      {/* Safe 02_work Cleanup */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold">安全清理 02_work 中间缓存</span>
          <button
            type="button"
            onClick={async () => {
              const plan = await api.getCleanupPlan(episode.name);
              setCleanupPlan(plan);
              setCleanupSelected(plan.items.filter((i) => i.safe).map((i) => i.name));
            }}
            className="rounded-lg border border-[var(--border-default)] px-2.5 py-1 text-[11px] hover:bg-white/5 cursor-pointer"
          >
            扫描缓存
          </button>
        </div>
        {cleanupPlan && (
          <div className="space-y-1.5">
            <div className="text-[11px] text-[var(--text-secondary)]">
              可安全释放：<strong className="tabular-nums text-emerald-400">{cleanupPlan.reclaimable_mb} MB</strong>
              （自动保护 QA 证据目录）
            </div>
            {cleanupPlan.items.map((it) => (
              <label
                key={it.name}
                className="flex items-center justify-between gap-2 rounded-lg bg-[var(--surface-0)] px-2.5 py-1.5 text-[11px] cursor-pointer"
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
                    <span className="rounded bg-amber-500/15 px-1 text-[9.5px] text-amber-300 shrink-0">建议保留</span>
                  )}
                </span>
                <span className="tabular-nums text-[var(--text-muted)] shrink-0">{it.size_mb} MB</span>
              </label>
            ))}
            <button
              type="button"
              disabled={cleanupSelected.length === 0}
              onClick={() => setCleanupConfirmOpen(true)}
              className="w-full rounded-lg border border-rose-500/40 bg-rose-500/12 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-35 cursor-pointer"
            >
              清理已选 {cleanupSelected.length} 项缓存…
            </button>
          </div>
        )}
      </div>

      {/* Secondary Confirm Dialog for Safe Cleanup */}
      <StudioDialog
        open={cleanupConfirmOpen}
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
              onClick={() => setCleanupConfirmOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-xs cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              onClick={async () => {
                const res = await api.executeCleanup(episode.name, cleanupSelected);
                setCleanupConfirmOpen(false);
                setCleanupPlan(null);
                onToast(`已安全清理 ${res.deleted.length} 项，释放 ${res.freed_mb} MB`, 'ok');
                await onRefresh();
              }}
              className="rounded-lg bg-rose-500 hover:bg-rose-600 px-3.5 py-1.5 text-xs font-semibold text-white cursor-pointer"
            >
              确认永久清理
            </button>
          </div>
        </div>
      </StudioDialog>
    </>
  );
}
