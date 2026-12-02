import React, { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import {
  Check,
  ChevronLeft,
  ChevronRight,
  ClipboardCopy,
  Cpu,
  Film,
  Layers,
  Loader2,
  Moon,
  Play,
  Plus,
  RefreshCw,
  Sparkles,
  Square,
  Sun,
  Terminal,
  Trash2,
  Workflow,
  X,
} from 'lucide-react';
import type {
  BgmTrack,
  CanvasNodeKey,
  EpisodeDetail,
  EpisodeListItem,
  HealthResponse,
  LogEntry,
  PresetsBundle,
  VelotraceActivitySummary,
  VelotraceStatus,
  VideoModeMeta,
} from './types';
import { api } from './api';
import { cn, StudioDialog } from './components/ui';
import { WorkflowCanvas } from './components/WorkflowCanvas';
import { InspectorDrawer } from './components/InspectorDrawer';

const TimelineStudio = lazy(() =>
  import('./components/TimelineStudio').then((m) => ({ default: m.TimelineStudio }))
);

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
  const [videoModes, setVideoModes] = useState<VideoModeMeta[]>([]);
  const [selectedNode, setSelectedNode] = useState<CanvasNodeKey | null>(null);

  // Realtime SSE + Logs
  const [sseConnected, setSseConnected] = useState(false);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [logsOpen, setLogsOpen] = useState(false);
  const [activeProgress, setActiveProgress] = useState<{ percent: number; message: string } | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const logEndRef = useRef<HTMLDivElement | null>(null);

  // Dialogs & Toasts
  const [modeModalOpen, setModeModalOpen] = useState(false);
  const [applyModeHud, setApplyModeHud] = useState(false);
  const [handoffText, setHandoffText] = useState<string | null>(null);
  const [newEpOpen, setNewEpOpen] = useState(false);
  const [newEpForm, setNewEpForm] = useState({
    name: '',
    raw_dir: '',
    telemetry_file: '',
    velotrace_activity: '',
    use_hud: false,
    video_mode: 'safa_cinema',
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
      localStorage.setItem('velocut-theme', next);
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
      const [h, eps, bgm, pre, modesRes] = await Promise.all([
        api.getHealth(),
        api.listEpisodes(),
        api.getBgmCatalog(),
        api.getPresets(),
        api.getModes(),
      ]);
      setHealth(h);
      setEpisodes(eps.episodes || []);
      setBgmTracks(bgm.tracks || []);
      setPresets(pre);
      setVideoModes(modesRes.modes || pre.modes?.modes || []);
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

  // 骑迹（VeloTrace）活动页跳转过来时带 ?velotrace_activity=<id>：预填新建期次
  const [velotraceStatus, setVelotraceStatus] = useState<VelotraceStatus | null>(null);
  const [velotracePreview, setVelotracePreview] = useState<VelotraceActivitySummary | null>(null);
  useEffect(() => {
    api.getVelotraceStatus().then(setVelotraceStatus).catch(() => setVelotraceStatus(null));
    const params = new URLSearchParams(window.location.search);
    const ref = params.get('velotrace_activity');
    if (!ref) return;
    params.delete('velotrace_activity');
    const rest = params.toString();
    window.history.replaceState(null, '', window.location.pathname + (rest ? `?${rest}` : '') + window.location.hash);
    setNewEpForm((f) => ({ ...f, velotrace_activity: ref }));
    setNewEpOpen(true);
    api
      .getVelotraceActivity(ref)
      .then(({ activity }) => {
        setVelotracePreview(activity);
        const safeName = `${activity.start_date || ''}_${activity.name}`.replace(/[\\/\x00]|\.\./g, '-').replace(/^_/, '');
        setNewEpForm((f) => ({ ...f, name: f.name || safeName }));
      })
      .catch((e: any) => toast(`读取骑迹活动失败：${e.message}`, 'err'));
  }, [toast]);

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
      <header className="z-30 flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-glass-strong)] px-3 backdrop-blur-xl">
        {/* Left: Brand & Episode Picker */}
        <div className="flex items-center gap-2 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <span className="inline-flex size-7 items-center justify-center rounded-lg bg-gradient-to-br from-orange-500 to-amber-600 text-white shadow-sm">
              <Film className="size-3.5" />
            </span>
            <h1 className="text-[13.5px] font-bold tracking-tight text-[var(--text-primary)] whitespace-nowrap">VeloCut</h1>
          </div>

          <span className="h-4 w-px bg-[var(--border-default)] shrink-0" aria-hidden="true" />

          <select
            aria-label="选择骑行期次"
            value={currentName}
            onChange={(e) => {
              setSelectedNode(null);
              setCurrentName(e.target.value);
            }}
            className="h-7 max-w-[190px] rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-xs font-medium text-[var(--text-primary)] whitespace-nowrap truncate focus:outline-none focus:border-[var(--accent-cyan)]"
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
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-1 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--accent-orange)] transition cursor-pointer shrink-0 whitespace-nowrap"
          >
            <Plus className="size-3.5 text-[var(--accent-orange)]" />
            新建
          </button>

          {episode && (
            <button
              type="button"
              onClick={() => setModeModalOpen(true)}
              title="切换本期骑行视频模式（6 大模式）"
              className="inline-flex items-center gap-1 rounded-full border border-sky-400/30 bg-sky-500/10 px-2.5 py-1 text-[11px] font-medium text-sky-300 hover:bg-sky-500/20 transition cursor-pointer shrink-0 whitespace-nowrap"
            >
              <Sparkles className="size-3 text-sky-400 shrink-0" />
              <span>{episode.video_mode_meta?.short_name || 'SAFA 高光'}</span>
              <span className="hidden 2xl:inline text-[10px] text-sky-200/70">
                · {episode.video_mode_meta?.aspect || '16:9'}
              </span>
            </button>
          )}
        </div>

        {/* Center: View Mode Segmented Switch */}
        <nav
          aria-label="工作台主视图"
          className="flex items-center rounded-full border border-[var(--border-default)] bg-[var(--surface-1)] p-0.5 shrink-0"
        >
          <button
            type="button"
            onClick={() => setViewMode('canvas')}
            aria-pressed={viewMode === 'canvas'}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap transition cursor-pointer',
              viewMode === 'canvas'
                ? 'bg-[var(--surface-2)] text-[var(--text-primary)] shadow-sm ring-1 ring-white/10'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
            )}
          >
            <Workflow className="size-3.5 text-[var(--accent-cyan)] shrink-0" />
            节点画布
          </button>
          <button
            type="button"
            onClick={() => setViewMode('timeline')}
            aria-pressed={viewMode === 'timeline'}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap transition cursor-pointer',
              viewMode === 'timeline'
                ? 'bg-[var(--surface-2)] text-[var(--text-primary)] shadow-sm ring-1 ring-white/10'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
            )}
          >
            <Layers className="size-3.5 text-[var(--accent-orange)] shrink-0" />
            影院时间线
          </button>
        </nav>

        {/* Right: Primary Orchestrator CTA + AI Handoff + Engine Pill + Theme */}
        <div className="flex items-center gap-1.5 shrink-0">
          {currentName && (
            <button
              type="button"
              onClick={async () => {
                try {
                  const res = await api.getHandoffPrompt(currentName);
                  setHandoffText(res.prompt);
                  try {
                    await navigator.clipboard.writeText(res.prompt);
                    toast('AI 编导交接包已复制到剪贴板，可直接粘贴到任意 AI 对话', 'ok');
                  } catch {
                    toast('已生成 AI 编导交接包，请从弹窗复制', 'info');
                  }
                } catch (e: any) {
                  toast(e.message, 'err');
                }
              }}
              title="一键生成并复制 AI 编导交接包，可粘贴进 Antigravity / Claude / ChatGPT 继续审片剪辑"
              className="inline-flex items-center gap-1 rounded-full border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1 text-[11px] font-medium text-[var(--text-secondary)] hover:border-[var(--accent-cyan)] hover:text-[var(--text-primary)] transition cursor-pointer whitespace-nowrap"
            >
              <ClipboardCopy className="size-3 text-[var(--accent-cyan)] shrink-0" />
              <span className="hidden lg:inline">AI 交接包</span>
            </button>
          )}

          <button
            type="button"
            disabled={isRunning}
            onClick={() => triggerRun('auto_next_gate')}
            className="inline-flex items-center gap-1.5 rounded-full bg-gradient-to-r from-orange-500 to-amber-500 px-3 py-1.5 text-xs font-semibold text-white whitespace-nowrap shadow-[0_0_20px_-4px_rgba(249,115,22,0.65)] hover:brightness-110 disabled:opacity-70 transition cursor-pointer"
          >
            {isRunning ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3 fill-current" />}
            <span>
              {isRunning && activeProgress ? `${activeProgress.percent}% 执行中` : '跑至下一闸门'}
            </span>
          </button>

          {isRunning && currentName && (
            <button
              type="button"
              disabled={cancelling}
              onClick={async () => {
                setCancelling(true);
                try {
                  await api.cancelAgents(currentName);
                  setActiveProgress(null);
                  toast('已发送中止指令，正在停止当前任务', 'info');
                  await loadEpisodeDetail(currentName);
                } catch (e: any) {
                  toast(`中止任务失败：${e.message}`, 'err');
                } finally {
                  setCancelling(false);
                }
              }}
              title="中止当前运行中的多智能体任务"
              className="inline-flex items-center gap-1 rounded-full border border-rose-500/45 bg-rose-500/15 px-2.5 py-1.5 text-xs font-semibold text-rose-300 hover:bg-rose-500/25 disabled:opacity-50 transition cursor-pointer whitespace-nowrap"
            >
              <Square className="size-3 fill-current" />
              <span>中止</span>
            </button>
          )}

          {/* Engine Status Popover */}
          <button
            type="button"
            {...({ popovertarget: 'velocut-env-popover' } as any)}
            className="hidden 2xl:inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 py-1 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer whitespace-nowrap"
          >
            <span className={cn('size-1.5 rounded-full', sseConnected ? 'bg-emerald-400' : 'bg-amber-400')} />
            <Cpu className="size-3" />
            <span className="tabular-nums">
              FFmpeg {env.ffmpeg_version || '—'} · Py {env.python_version || '—'}
            </span>
          </button>
          <div
            id="velocut-env-popover"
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
              onRefreshBgm={async () => {
                const bgm = await api.getBgmCatalog();
                setBgmTracks(bgm.tracks || []);
              }}
              onRunAgent={(aid, opts) => triggerRun('single', aid, opts)}
              onOpenLightbox={(items, index) => setLightbox({ items, index })}
              onOpenTimeline={() => setViewMode('timeline')}
              onToast={toast}
            />
          </>
        ) : (
          <Suspense
            fallback={
              <div className="flex size-full items-center justify-center gap-2 text-xs text-[var(--text-secondary)]">
                <Loader2 className="size-4 animate-spin text-[var(--accent-orange)]" />
                <span>加载影院时间线工作台…</span>
              </div>
            }
          >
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
          </Suspense>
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
              const { velotrace_activity: vtRaw, ...createPayload } = newEpForm;
              const vtRef = velotraceStatus?.import_configured ? vtRaw.trim() : '';
              await api.createEpisode(vtRef ? { ...createPayload, telemetry_file: '' } : createPayload);
              setNewEpOpen(false);
              toast(`已创建期次 ${newEpForm.name}`, 'ok');
              if (vtRaw.trim() && !vtRef) {
                toast('未配置骑迹 API Key，期次未关联骑迹活动', 'info');
              }
              if (vtRef) {
                try {
                  const r = await api.importVelotrace(newEpForm.name, vtRef);
                  toast(`已关联骑迹活动：${r.summary.name}（${r.summary.gps_point_count} 个轨迹点）`, 'ok');
                } catch (err: any) {
                  toast(`期次已创建，但骑迹导入失败：${err.message}`, 'err');
                }
              }
              setVelotracePreview(null);
              setNewEpForm((f) => ({ ...f, velotrace_activity: '' }));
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
            <span className="text-[var(--text-secondary)]">
              可选：骑迹活动 ID 或链接
              {velotraceStatus && !velotraceStatus.import_configured && (
                <span className="ms-1 text-[var(--text-muted)]">（未配置 VELOTRACE_URL / VELOTRACE_API_KEY，无法导入）</span>
              )}
            </span>
            <input
              type="text"
              value={newEpForm.velotrace_activity}
              onChange={(e) => {
                setVelotracePreview(null);
                setNewEpForm({ ...newEpForm, velotrace_activity: e.target.value });
              }}
              placeholder="http://localhost:8080/activity/…"
              className="w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 font-mono text-xs"
            />
            {velotracePreview && (
              <span className="block text-[11px] text-[var(--text-muted)]">
                {velotracePreview.name} · {velotracePreview.start_date} · {velotracePreview.distance_km} km ·{' '}
                {velotracePreview.gps_point_count} 个轨迹点
                {velotracePreview.sensors.length ? ` · ${velotracePreview.sensors.join(' / ')}` : ''}
              </span>
            )}
          </label>
          {!(newEpForm.velotrace_activity.trim() && velotraceStatus?.import_configured) && (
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
          )}
          <div className="space-y-1.5 text-xs">
            <span className="text-[var(--text-secondary)]">选择视频剪辑模式（6 大骑行场景）</span>
            <div className="grid grid-cols-2 gap-1.5">
              {videoModes.map((m) => {
                const active = newEpForm.video_mode === m.id;
                return (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() =>
                      setNewEpForm({
                        ...newEpForm,
                        video_mode: m.id,
                        use_hud: Boolean(m.default_use_hud),
                        style_note: m.description,
                      })
                    }
                    className={cn(
                      'rounded-xl border p-2 text-start transition cursor-pointer',
                      active
                        ? 'border-[var(--accent-orange)] bg-orange-500/12'
                        : 'border-[var(--border-subtle)] bg-[var(--surface-1)] hover:border-[var(--border-strong)]'
                    )}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-[11.5px] font-semibold text-[var(--text-primary)] truncate">{m.short_name}</span>
                      <span className="rounded bg-white/5 px-1.5 py-[1px] text-[9.5px] text-[var(--text-muted)] shrink-0">
                        {m.aspect}
                      </span>
                    </div>
                    <div className="mt-0.5 text-[10px] text-[var(--text-muted)] truncate">{m.badge}</div>
                  </button>
                );
              })}
            </div>
          </div>
          <label className="flex items-center gap-2 text-xs cursor-pointer">
            <input
              type="checkbox"
              checked={newEpForm.use_hud}
              onChange={(e) => setNewEpForm({ ...newEpForm, use_hud: e.target.checked })}
            />
            <span>启用骑行 HUD 仪表盘（需完成 ≥2 事件点同步核验）</span>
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

      {/* 6-Mode Switcher Dialog */}
      <StudioDialog
        open={modeModalOpen}
        onClose={() => setModeModalOpen(false)}
        title="切换骑行视频剪辑模式"
        subtitle="切换模式后可重新运行「视觉编导」按新模式自动重排分镜，原有历史成片永不覆盖"
        className="w-[min(92vw,740px)]"
      >
        <div className="space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            {videoModes.map((m) => {
              const isCurrent = episode?.video_mode === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={async () => {
                    if (!currentName) return;
                    try {
                      await api.setEpisodeMode(currentName, m.id, applyModeHud);
                      setModeModalOpen(false);
                      toast(`已切换至「${m.name}」模式`, 'ok');
                      await Promise.all([loadEpisodeDetail(currentName), bootstrap()]);
                    } catch (e: any) {
                      toast(e.message, 'err');
                    }
                  }}
                  className={cn(
                    'rounded-xl border p-3 text-start transition cursor-pointer space-y-1.5',
                    isCurrent
                      ? 'border-[var(--accent-orange)] bg-orange-500/12 ring-1 ring-orange-400/40'
                      : 'border-[var(--border-subtle)] bg-[var(--surface-1)] hover:border-[var(--accent-cyan)]'
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span className="text-xs font-semibold text-[var(--text-primary)] truncate">{m.name}</span>
                      {isCurrent && <Check className="size-3.5 text-orange-400 shrink-0" />}
                    </div>
                    <span className="rounded-full border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)] shrink-0">
                      {m.badge}
                    </span>
                  </div>
                  <p className="text-[11px] leading-relaxed text-[var(--text-secondary)] line-clamp-2">{m.description}</p>
                  <div className="flex flex-wrap gap-1.5 text-[10px] font-mono text-[var(--text-muted)] pt-0.5">
                    <span>默认 {m.default_duration_sec}s</span>
                    <span>· HUD: {m.hud_style}</span>
                    <span>· BGM {m.bgm_base_db}dB</span>
                    {m.enable_route_intro && <span className="text-rose-300">· 4s轨迹开场</span>}
                    {m.enable_voiceover_vad && <span className="text-emerald-300">· 人声VAD/SRT</span>}
                    {m.enable_multicam && <span className="text-amber-300">· FFT多机位</span>}
                  </div>
                </button>
              );
            })}
          </div>
          <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer pt-1">
            <input
              type="checkbox"
              checked={applyModeHud}
              onChange={(e) => setApplyModeHud(e.target.checked)}
            />
            <span>切换模式时同步更新本期 HUD 开关为该模式推荐值</span>
          </label>
        </div>
      </StudioDialog>

      {/* AI Director Handoff Prompt Dialog */}
      <StudioDialog
        open={Boolean(handoffText)}
        onClose={() => setHandoffText(null)}
        title="AI 编导交接包（免 API Key 直接粘贴进任意 AI 对话）"
        subtitle="包含本期原片路径、模式策略、接触表索引、遥测/VAD/多机位摘要与全部红线约束"
        className="w-[min(92vw,700px)]"
      >
        {handoffText && (
          <div className="space-y-3">
            <textarea
              readOnly
              value={handoffText}
              rows={14}
              className="studio-scroll w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-0)] p-3 font-mono text-[11px] leading-relaxed text-[var(--text-primary)]"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(handoffText);
                    toast('已复制到剪贴板', 'ok');
                  } catch {
                    toast('请全选上方文本框手动复制', 'info');
                  }
                }}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-orange)] px-3.5 py-1.5 text-xs font-semibold text-white cursor-pointer"
              >
                <ClipboardCopy className="size-3.5" />
                再次复制
              </button>
              <button
                type="button"
                onClick={() => setHandoffText(null)}
                className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-xs cursor-pointer"
              >
                关闭
              </button>
            </div>
          </div>
        )}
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
