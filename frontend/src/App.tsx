import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Cpu,
  Film,
  Layers,
  Loader2,
  Moon,
  Play,
  Plus,
  RefreshCw,
  Sun,
  Terminal,
  Trash2,
  Workflow,
  X,
} from 'lucide-react';
import type { BgmTrack, CanvasNodeKey, EpisodeDetail, EpisodeListItem, HealthResponse, LogEntry, PresetsBundle } from './types';
import { api } from './api';
import { cn, StudioDialog } from './components/ui';
import { WorkflowCanvas } from './components/WorkflowCanvas';
import { InspectorDrawer } from './components/InspectorDrawer';
import { TimelineStudio } from './components/TimelineStudio';

export default function App() {
  const [theme, setTheme] = useState<'dark' | 'light'>(() =>
    document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'
  );
  const [viewMode, setViewMode] = useState<'canvas' | 'timeline'>('canvas');
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [episodes, setEpisodes] = useState<EpisodeListItem[]>([]);
  const [currentName, setCurrentName] = useState<string>('');
  const [episode, setEpisode] = useState<EpisodeDetail | null>(null);
  const [bgmTracks, setBgmTracks] = useState<BgmTrack[]>([]);
  const [presets, setPresets] = useState<PresetsBundle | null>(null);
  const [selectedNode, setSelectedNode] = useState<CanvasNodeKey | null>(null);

  // Realtime SSE + Logs
  const [sseConnected, setSseConnected] = useState(false);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [logsOpen, setLogsOpen] = useState(false);
  const [activeProgress, setActiveProgress] = useState<{ percent: number; message: string } | null>(null);
  const logEndRef = useRef<HTMLDivElement | null>(null);

  // Dialogs & Toasts
  const [newEpOpen, setNewEpOpen] = useState(false);
  const [newEpForm, setNewEpForm] = useState({
    name: '',
    raw_dir: '',
    telemetry_file: '',
    use_hud: false,
    style_note: 'SAFA Brian 电影速度感（全原速 1.0x + 通透 HDR + 零假 ND）',
  });
  const [lightbox, setLightbox] = useState<{
    items: Array<{ url: string; title: string; caption?: string }>;
    index: number;
  } | null>(null);
  const [toasts, setToasts] = useState<Array<{ id: number; msg: string; type: 'ok' | 'err' | 'info' }>>([]);

  const toast = useCallback((msg: string, type: 'ok' | 'err' | 'info' = 'info') => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev.slice(-3), { id, msg, type }]);
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 3400);
  }, []);

  const toggleTheme = () => {
    const next = theme === 'dark' ? 'light' : 'dark';
    setTheme(next);
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem('safa-studio-theme', next);
      const meta = document.querySelector('meta[name="color-scheme"]');
      if (meta) meta.setAttribute('content', next);
    } catch {}
  };

  const loadEpisodeDetail = useCallback(
    async (name: string) => {
      if (!name) return;
      try {
        const d = await api.getEpisode(name);
        setEpisode(d);
        if (Array.isArray(d.recent_logs) && d.recent_logs.length) {
          setLogs(d.recent_logs);
        }
      } catch (e: any) {
        toast(`加载期次失败：${e.message}`, 'err');
      }
    },
    [toast]
  );

  const bootstrap = useCallback(async () => {
    try {
      const [h, eps, bgm, pre] = await Promise.all([
        api.getHealth(),
        api.listEpisodes(),
        api.getBgmCatalog(),
        api.getPresets(),
      ]);
      setHealth(h);
      setEpisodes(eps.episodes || []);
      setBgmTracks(bgm.tracks || []);
      setPresets(pre);
      const first = eps.episodes?.[0]?.name || '';
      if (first) {
        setCurrentName((prev) => prev || first);
      }
    } catch (e: any) {
      toast(`初始化连接失败：${e.message}`, 'err');
    }
  }, [toast]);

  useEffect(() => {
    bootstrap();
  }, [bootstrap]);

  useEffect(() => {
    if (currentName) loadEpisodeDetail(currentName);
  }, [currentName, loadEpisodeDetail]);

  // SSE Realtime Subscription
  useEffect(() => {
    const es = new EventSource('/api/events');
    es.addEventListener('snapshot', () => setSseConnected(true));
    es.onopen = () => setSseConnected(true);
    es.onerror = () => setSseConnected(false);

    es.addEventListener('log', (ev) => {
      try {
        const data: LogEntry = JSON.parse(ev.data);
        setLogs((prev) => [...prev.slice(-180), data]);
      } catch {}
    });

    es.addEventListener('progress', (ev) => {
      try {
        const data = JSON.parse(ev.data);
        setActiveProgress({ percent: Number(data.percent || 0), message: String(data.message || '') });
      } catch {}
    });

    es.addEventListener('agent_status', (ev) => {
      try {
        const data = JSON.parse(ev.data);
        setEpisode((prev) => {
          if (!prev || prev.name !== data.episode) return prev;
          const nextAgents = (prev.agents || []).map((a) =>
            a.id === data.agent_id
              ? { ...a, status: data.status, percent: data.percent, summary: data.summary, duration_sec: data.duration_sec }
              : a
          );
          return { ...prev, agents: nextAgents };
        });
      } catch {}
    });

    es.addEventListener('episode_updated', (ev) => {
      try {
        const data = JSON.parse(ev.data);
        if (data.status && data.status !== 'running') setActiveProgress(null);
        if (data.episode && data.episode === currentName) {
          loadEpisodeDetail(data.episode);
        }
      } catch {}
    });

    return () => es.close();
  }, [currentName, loadEpisodeDetail]);

  useEffect(() => {
    if (logsOpen) logEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [logs, logsOpen]);

  // Keyboard navigation in lightbox
  useEffect(() => {
    if (!lightbox) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'ArrowRight') {
        setLightbox((prev) => (prev ? { ...prev, index: (prev.index + 1) % prev.items.length } : null));
      } else if (e.key === 'ArrowLeft') {
        setLightbox((prev) => (prev ? { ...prev, index: (prev.index - 1 + prev.items.length) % prev.items.length } : null));
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [lightbox]);

  const isRunning = Boolean(episode?.active_run_id) || Boolean(episode?.agents?.some((a) => a.status === 'running'));

  const triggerRun = useCallback(
    async (
      mode: 'auto_next_gate' | 'stage1' | 'stage2' | 'stage3' | 'single',
      agentId?: string,
      options?: Record<string, any>
    ) => {
      if (!currentName) return;
      try {
        const res = await api.runAgents(currentName, { mode, agent_id: agentId, options });
        setLogsOpen(true);
        toast(`多智能体任务已启动 (${res.run_id})`, 'info');
        await loadEpisodeDetail(currentName);
      } catch (e: any) {
        toast(e.message, 'err');
      }
    },
    [currentName, loadEpisodeDetail, toast]
  );

  const env = health?.environment || {};

  return (
    <div className="relative flex size-full flex-col overflow-hidden bg-[var(--canvas-bg)]">
      {/* ====================================================================
          Ultra-clean Floating Top Bar (48px)
          ==================================================================== */}
      <header className="z-30 flex h-12 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--surface-glass-strong)] px-3.5 backdrop-blur-xl">
        {/* Left: Brand & Episode Picker */}
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <span className="inline-flex size-7 items-center justify-center rounded-lg bg-gradient-to-br from-orange-500 to-amber-600 text-white shadow-sm">
              <Film className="size-3.5" />
            </span>
            <h1 className="text-[13.5px] font-bold tracking-tight text-[var(--text-primary)]">SAFA Studio</h1>
          </div>

          <span className="h-4 w-px bg-[var(--border-default)]" aria-hidden="true" />

          <select
            aria-label="选择骑行期次"
            value={currentName}
            onChange={(e) => {
              setSelectedNode(null);
              setCurrentName(e.target.value);
            }}
            className="max-w-[230px] rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] focus:outline-none focus:border-[var(--accent-cyan)]"
          >
            {episodes.map((ep) => (
              <option key={ep.name} value={ep.name}>
                {ep.name} ({ep.clip_count ?? 0}片/{ep.export_count ?? 0}导)
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => setNewEpOpen(true)}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--accent-orange)] transition cursor-pointer shrink-0"
          >
            <Plus className="size-3.5 text-[var(--accent-orange)]" />
            新建
          </button>
        </div>

        {/* Center: View Mode Segmented Switch */}
        <nav
          aria-label="工作台主视图"
          className="flex items-center rounded-full border border-[var(--border-default)] bg-[var(--surface-1)] p-0.5"
        >
          <button
            type="button"
            onClick={() => setViewMode('canvas')}
            aria-pressed={viewMode === 'canvas'}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium transition cursor-pointer',
              viewMode === 'canvas'
                ? 'bg-[var(--surface-2)] text-[var(--text-primary)] shadow-sm ring-1 ring-white/10'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
            )}
          >
            <Workflow className="size-3.5 text-[var(--accent-cyan)]" />
            节点画布
          </button>
          <button
            type="button"
            onClick={() => setViewMode('timeline')}
            aria-pressed={viewMode === 'timeline'}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium transition cursor-pointer',
              viewMode === 'timeline'
                ? 'bg-[var(--surface-2)] text-[var(--text-primary)] shadow-sm ring-1 ring-white/10'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
            )}
          >
            <Layers className="size-3.5 text-[var(--accent-orange)]" />
            影院时间线
          </button>
        </nav>

        {/* Right: Primary Orchestrator CTA + Engine Pill + Theme */}
        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            disabled={isRunning}
            onClick={() => triggerRun('auto_next_gate')}
            className="inline-flex items-center gap-1.5 rounded-full bg-gradient-to-r from-orange-500 to-amber-500 px-3.5 py-1.5 text-xs font-semibold text-white shadow-[0_0_20px_-4px_rgba(249,115,22,0.65)] hover:brightness-110 disabled:opacity-70 transition cursor-pointer"
          >
            {isRunning ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3 fill-current" />}
            <span>
              {isRunning && activeProgress ? `${activeProgress.percent}% 执行中` : '跑至下一闸门'}
            </span>
          </button>

          {/* Engine Status Popover */}
          <button
            type="button"
            {...({ popovertarget: 'safa-env-popover' } as any)}
            className="hidden xl:inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 py-1 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <span className={cn('size-1.5 rounded-full', sseConnected ? 'bg-emerald-400' : 'bg-amber-400')} />
            <Cpu className="size-3" />
            <span className="tabular-nums">
              FFmpeg {env.ffmpeg_version || '—'} · Py {env.python_version || '—'}
            </span>
          </button>
          <div
            id="safa-env-popover"
            {...({ popover: 'auto' } as any)}
            className="glass-panel rounded-2xl p-4 text-xs text-[var(--text-primary)] w-80 m-auto"
          >
            <div className="font-semibold mb-2.5">本地渲染引擎 & 红线策略</div>
            <dl className="grid grid-cols-[90px_1fr] gap-y-1.5 text-[11px]">
              <dt className="text-[var(--text-muted)]">FFmpeg</dt>
              <dd className="tabular-nums">{env.ffmpeg_version || '—'}</dd>
              <dt className="text-[var(--text-muted)]">Python</dt>
              <dd className="tabular-nums">{env.python_version || '—'}</dd>
              <dt className="text-[var(--text-muted)]">硬件编码</dt>
              <dd className="tabular-nums truncate">{(env.encoders || []).join(', ') || '—'}</dd>
              <dt className="text-[var(--text-muted)]">SSE 状态</dt>
              <dd className={sseConnected ? 'text-emerald-400' : 'text-amber-400'}>{sseConnected ? '实时已连接' : '重连中'}</dd>
              <dt className="text-[var(--text-muted)]">假 ND 策略</dt>
              <dd className="text-emerald-400">永久禁用 · 全 1.0x 原速</dd>
            </dl>
          </div>

          <button
            type="button"
            onClick={() => currentName && loadEpisodeDetail(currentName)}
            aria-label="刷新数据"
            className="inline-flex size-7 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition cursor-pointer"
          >
            <RefreshCw className="size-3.5" />
          </button>

          <button
            type="button"
            onClick={toggleTheme}
            aria-label="切换明暗主题"
            className="inline-flex size-7 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition cursor-pointer"
          >
            {theme === 'dark' ? <Sun className="size-3.5" /> : <Moon className="size-3.5" />}
          </button>
        </div>
      </header>

      {/* ====================================================================
          Main Workspace: Canvas Mode OR Cinema Timeline Mode
          ==================================================================== */}
      <main className="relative min-h-0 flex-1 overflow-hidden">
        {viewMode === 'canvas' ? (
          <>
            <WorkflowCanvas
              episode={episode}
              selectedNode={selectedNode}
              onSelectNode={setSelectedNode}
              onRunAgent={(aid) => triggerRun('single', aid)}
              onRunStage={(stage) => triggerRun(stage)}
              onQuickApproveGate1={async () => {
                if (!currentName) return;
                await api.updateGate(currentName, 'gate_1_shotlist', {
                  status: 'approved',
                  comment: '画布快捷批准分镜单',
                });
                toast('闸门 1 已批准', 'ok');
                await loadEpisodeDetail(currentName);
              }}
              onOpenTimeline={() => setViewMode('timeline')}
              onToggleLogs={() => setLogsOpen((v) => !v)}
              logsCount={logs.length}
              isRunning={isRunning}
            />

            <InspectorDrawer
              nodeKey={selectedNode}
              episode={episode}
              bgmTracks={bgmTracks}
              presets={presets}
              onClose={() => setSelectedNode(null)}
              onRefresh={async () => {
                if (currentName) await loadEpisodeDetail(currentName);
              }}
              onRunAgent={(aid, opts) => triggerRun('single', aid, opts)}
              onOpenLightbox={(items, index) => setLightbox({ items, index })}
              onOpenTimeline={() => setViewMode('timeline')}
              onToast={toast}
            />
          </>
        ) : (
          <TimelineStudio
            episode={episode}
            onApproveGate2={async (ver, comment) => {
              if (!currentName) return;
              await api.updateGate(currentName, 'gate_2_preview', { status: 'approved', version: ver, comment });
              toast('闸门 2 预览验收已通过', 'ok');
              await loadEpisodeDetail(currentName);
            }}
            onRejectGate2={async (ver, comment) => {
              if (!currentName) return;
              await api.updateGate(currentName, 'gate_2_preview', { status: 'revision_requested', version: ver, comment });
              toast('已记录退回修改意见', 'info');
              await loadEpisodeDetail(currentName);
            }}
            onRunQa={(exportFilename) => triggerRun('single', 'qa_publisher', { export_filename: exportFilename })}
            onGeneratePublishKit={async (exportFilename) => {
              if (!currentName) return;
              await api.generatePublishKit(currentName, { export_filename: exportFilename, include_fcpxml: true });
              toast('发布文案、封面与 FCPXML 已生成', 'ok');
              await loadEpisodeDetail(currentName);
            }}
            onOpenLightbox={(items, index) => setLightbox({ items, index })}
            onToast={toast}
          />
        )}

        {/* Floating Collapsible Realtime Multi-Agent Log Terminal */}
        {logsOpen && (
          <section
            aria-label="多智能体实时执行日志"
            className="glass-panel fixed bottom-16 left-4 z-30 flex h-64 w-[min(560px,calc(100vw-32px))] flex-col rounded-2xl overflow-hidden"
          >
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-3.5 py-2">
              <div className="flex items-center gap-2 text-xs font-semibold">
                <Terminal className="size-3.5 text-[var(--accent-cyan)]" />
                <span>多智能体实时日志流 (SSE)</span>
                <span className="tabular-nums text-[10.5px] text-[var(--text-muted)]">{logs.length} 条</span>
              </div>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => setLogs([])}
                  aria-label="清空日志"
                  className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  <Trash2 className="size-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => setLogsOpen(false)}
                  aria-label="收起日志"
                  className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  <X className="size-3.5" />
                </button>
              </div>
            </div>
            <pre
              role="region"
              aria-label="执行日志内容"
              tabIndex={0}
              className="studio-scroll flex-1 overflow-y-auto p-3 font-mono text-[11px] leading-relaxed m-0"
            >
              <code>
                {logs.length === 0 ? (
                  <span className="text-[var(--text-muted)]">等待多智能体事件推送… 点击画布节点或「跑至下一闸门」即可查看实时日志。</span>
                ) : (
                  logs.map((l, i) => (
                    <div key={i} className="flex gap-2 py-[1px]">
                      <span className="text-[var(--text-muted)] shrink-0">{String(l.timestamp || '').slice(11, 19)}</span>
                      <span className="text-sky-400 shrink-0">[{l.agent_id}]</span>
                      <span
                        className={cn(
                          'break-all',
                          l.level === 'error'
                            ? 'text-rose-400'
                            : l.level === 'warn'
                            ? 'text-amber-300'
                            : l.level === 'success'
                            ? 'text-emerald-400'
                            : 'text-[var(--text-primary)]'
                        )}
                      >
                        {l.message}
                      </span>
                    </div>
                  ))
                )}
                <div ref={logEndRef} />
              </code>
            </pre>
          </section>
        )}
      </main>

      {/* ====================================================================
          Dialogs: Create Episode + High-res Media Lightbox
          ==================================================================== */}
      <StudioDialog
        open={newEpOpen}
        onClose={() => setNewEpOpen(false)}
        title="新建骑行 Vlog 期次"
        subtitle="直接引用外部只读素材目录（不复制原片、不修改源文件）"
      >
        <form
          className="space-y-3.5 w-[min(460px,84vw)]"
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              await api.createEpisode(newEpForm);
              setNewEpOpen(false);
              toast(`已创建期次 ${newEpForm.name}`, 'ok');
              await bootstrap();
              setCurrentName(newEpForm.name);
            } catch (err: any) {
              toast(err.message, 'err');
            }
          }}
        >
          <label className="block space-y-1 text-xs">
            <span className="text-[var(--text-secondary)]">期次名称 *</span>
            <input
              required
              type="text"
              value={newEpForm.name}
              onChange={(e) => setNewEpForm({ ...newEpForm, name: e.target.value })}
              placeholder="2026-11-28_山路拉练"
              className="w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 text-xs"
            />
          </label>
          <label className="block space-y-1 text-xs">
            <span className="text-[var(--text-secondary)]">只读原片目录绝对路径 *</span>
            <input
              required
              type="text"
              value={newEpForm.raw_dir}
              onChange={(e) => setNewEpForm({ ...newEpForm, raw_dir: e.target.value })}
              placeholder="/Users/.../Bike Video/20261128/原片"
              className="w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 font-mono text-xs"
            />
          </label>
          <label className="block space-y-1 text-xs">
            <span className="text-[var(--text-secondary)]">可选 .fit / .gpx 码表轨迹路径</span>
            <input
              type="text"
              value={newEpForm.telemetry_file}
              onChange={(e) => setNewEpForm({ ...newEpForm, telemetry_file: e.target.value })}
              placeholder="/Users/.../ride.fit"
              className="w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 font-mono text-xs"
            />
          </label>
          <label className="flex items-center gap-2 text-xs cursor-pointer">
            <input
              type="checkbox"
              checked={newEpForm.use_hud}
              onChange={(e) => setNewEpForm({ ...newEpForm, use_hud: e.target.checked })}
            />
            <span>启用 SAFA 极简骑行 HUD 仪表盘（需完成 ≥2 事件点同步核验）</span>
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setNewEpOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-xs cursor-pointer"
            >
              取消
            </button>
            <button
              type="submit"
              className="rounded-lg bg-[var(--accent-orange)] px-4 py-1.5 text-xs font-semibold text-white cursor-pointer"
            >
              创建期次
            </button>
          </div>
        </form>
      </StudioDialog>

      <StudioDialog
        open={Boolean(lightbox)}
        onClose={() => setLightbox(null)}
        title={lightbox ? `${lightbox.items[lightbox.index]?.title} (${lightbox.index + 1}/${lightbox.items.length})` : ''}
        subtitle={lightbox?.items[lightbox.index]?.caption}
        className="w-[min(92vw,960px)]"
      >
        {lightbox && (
          <div className="space-y-3">
            <div className="relative flex items-center justify-center rounded-xl bg-black overflow-hidden">
              <img
                src={lightbox.items[lightbox.index].url}
                alt={lightbox.items[lightbox.index].title}
                width={960}
                height={540}
                className="max-h-[70dvh] w-auto object-contain"
              />
            </div>
            {lightbox.items.length > 1 && (
              <div className="flex items-center justify-between">
                <button
                  type="button"
                  onClick={() =>
                    setLightbox({ ...lightbox, index: (lightbox.index - 1 + lightbox.items.length) % lightbox.items.length })
                  }
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] px-3 py-1.5 text-xs cursor-pointer"
                >
                  <ChevronLeft className="size-4" />
                  上一张
                </button>
                <span className="tabular-nums text-xs text-[var(--text-muted)]">
                  {lightbox.index + 1} / {lightbox.items.length}
                </span>
                <button
                  type="button"
                  onClick={() => setLightbox({ ...lightbox, index: (lightbox.index + 1) % lightbox.items.length })}
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] px-3 py-1.5 text-xs cursor-pointer"
                >
                  下一张
                  <ChevronRight className="size-4" />
                </button>
              </div>
            )}
          </div>
        )}
      </StudioDialog>

      {/* Subtle Floating Toasts */}
      <div
        role="status"
        aria-live="polite"
        className="pointer-events-none fixed top-14 left-1/2 z-50 -translate-x-1/2 flex flex-col gap-1.5"
      >
        {toasts.map((t) => (
          <div
            key={t.id}
            className={cn(
              'glass-panel rounded-full px-4 py-1.5 text-xs font-medium shadow-xl',
              t.type === 'ok'
                ? 'border-emerald-500/40 text-emerald-300'
                : t.type === 'err'
                ? 'border-rose-500/40 text-rose-300'
                : 'border-sky-500/40 text-sky-200'
            )}
          >
            {t.msg}
          </div>
        ))}
      </div>
    </div>
  );
}
