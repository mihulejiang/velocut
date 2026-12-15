import React, { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import {
  Check,
  ChevronLeft,
  ChevronRight,
  ClipboardCopy,
  Cpu,
  FolderOpen,
  Layers,
  Loader2,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Sparkles,
  Square,
  Terminal,
  Trash2,
  Workflow,
  X,
} from 'lucide-react';
import { cn, monthGroup, MoreMenu, SecondaryButton, Select, SelectOptions, StudioDialog } from './components/ui';
import type {
  BgmTrack,
  CanvasNodeKey,
  EpisodeDetail,
  EpisodeListItem,
  HealthResponse,
  LogEntry,
  PresetsBundle,
  VelotraceActivitySummary,
  VelotraceRecentActivity,
  VelotraceStatus,
  VideoModeMeta,
  WorkflowId,
  WorkflowTemplate,
} from './types';
import { api } from './api';
import { pendingApproval } from './review';
import { isDeriveNode } from './components/DeriveCanvas';
import { WorkflowPicker } from './components/WorkflowPicker';
import { WorkflowCanvas } from './components/WorkflowCanvas';
import { InspectorDrawer } from './components/InspectorDrawer';

const TimelineStudio = lazy(() =>
  import('./components/TimelineStudio').then((m) => ({ default: m.TimelineStudio }))
);

function VeloCutLogo({ className = 'size-7' }: { className?: string }) {
  return (
    <svg viewBox="0 0 100 100" aria-hidden="true" className={className}>
      <rect width="100" height="100" rx="22.5" fill="#FF4D1A" />
      <polygon points="63,15.5 84,11.5 54,74 47,66" fill="#fff" />
      <polygon
        points="16,25 34.5,21.5 57,76 50,86"
        fill="#FF4D1A"
        stroke="#FF4D1A"
        strokeWidth="6.4"
        strokeLinejoin="miter"
      />
      <polygon points="16,25 34.5,21.5 57,76 50,86" fill="#fff" />
      <polygon points="50,44 90,26 90,30.5 50,48.5" fill="#FF4D1A" />
    </svg>
  );
}

const DEFAULT_NEW_EP_FORM = {
  workflow: 'montage' as WorkflowId,
  name: '',
  raw_dir: '',
  telemetry_file: '',
  velotrace_activity: '',
  use_hud: false,
  video_mode: 'safa_cinema',
  style_note: 'SAFA Brian 电影速度感（全原速 1.0x + 通透 HDR + 零假 ND）',
};

export default function App() {
  const [view, setView] = useState<'canvas' | 'timeline' | 'review'>('canvas');
  const viewMode = view === 'review' ? 'timeline' : view;
  const [bootstrapped, setBootstrapped] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [episodes, setEpisodes] = useState<EpisodeListItem[]>([]);
  const [currentName, setCurrentName] = useState<string>('');
  const [episode, setEpisode] = useState<EpisodeDetail | null>(null);
  const [bgmTracks, setBgmTracks] = useState<BgmTrack[]>([]);
  const [presets, setPresets] = useState<PresetsBundle | null>(null);
  const [workflows, setWorkflows] = useState<WorkflowTemplate[]>([]);
  const [videoModes, setVideoModes] = useState<VideoModeMeta[]>([]);
  const [deriveOpen, setDeriveOpen] = useState(false);
  const canDerive = episode?.name === currentName && Boolean(episode.derivatives?.source_final);
  const deriving = deriveOpen && canDerive && viewMode === 'canvas';
  const [selectedNode, setSelectedNode] = useState<CanvasNodeKey | null>(null);
  const showDeriveForm = deriving && selectedNode && !['derive_review', 'derive_package'].includes(selectedNode);

  // Set input modality before a control's handler, including Escape outside the drawer.
  useEffect(() => {
    const root = document.documentElement;
    const keyboard = () => root.setAttribute('data-keyboard', '');
    const pointer = () => root.removeAttribute('data-keyboard');
    window.addEventListener('keydown', keyboard, true);
    window.addEventListener('pointerdown', pointer, true);
    return () => {
      window.removeEventListener('keydown', keyboard, true);
      window.removeEventListener('pointerdown', pointer, true);
      pointer();
    };
  }, []);

  const timelineEdits = useRef<{ dirty: boolean; saving: boolean }>(null);
  const [pendingExit, setPendingExit] = useState<(() => void) | null>(null);
  const switchView = (next: typeof view, node?: CanvasNodeKey) => {
    const change = () => {
      setView(next);
      if (node) {
        setDeriveOpen(isDeriveNode(node));
        setSelectedNode(node);
      }
    };
    const activate = () => {
      if (document.documentElement.hasAttribute('data-keyboard') || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        change();
      } else {
        React.startTransition(change);
      }
    };
    if (next === 'canvas' && timelineEdits.current?.saving) {
      toast('分镜正在保存，请稍后切换');
    } else if (next === 'canvas' && timelineEdits.current?.dirty) {
      setPendingExit(() => activate);
    } else {
      activate();
    }
  };

  // Realtime SSE + Logs
  const [sseConnected, setSseConnected] = useState(false);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [logsOpen, setLogsOpen] = useState(false);
  const [activeProgress, setActiveProgress] = useState<{ percent: number; message: string } | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const logEndRef = useRef<HTMLDivElement | null>(null);
  const currentNameRef = useRef<string>('');
  const loadSeqRef = useRef(0);

  // Dialogs & Toasts
  const [modeModalOpen, setModeModalOpen] = useState(false);
  const [applyModeHud, setApplyModeHud] = useState(false);
  const [handoffText, setHandoffText] = useState<string | null>(null);
  const [climbFinal, setClimbFinal] = useState('');
  const [gate1ConfirmOpen, setGate1ConfirmOpen] = useState(false);
  const [gate1Approving, setGate1Approving] = useState(false);
  const [newEpOpen, setNewEpOpen] = useState(false);
  const [creatingEp, setCreatingEp] = useState(false);
  const [newEpForm, setNewEpForm] = useState(DEFAULT_NEW_EP_FORM);
  const [renameEpOpen, setRenameEpOpen] = useState(false);
  const [renameValue, setRenameValue] = useState('');
  const [deleteEpOpen, setDeleteEpOpen] = useState(false);
  const [epActionBusy, setEpActionBusy] = useState(false);
  const desktopBridge = typeof window !== 'undefined' ? window.velocutDesktop : undefined;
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

  const loadEpisodeDetail = useCallback(
    async (name: string) => {
      if (!name) return;
      const seq = ++loadSeqRef.current;
      try {
        const d = await api.getEpisode(name);
        if (seq !== loadSeqRef.current || currentNameRef.current !== name) return;
        setEpisode(d);
        setLogs(Array.isArray(d.recent_logs) ? d.recent_logs : []);
      } catch (e: any) {
        if (seq !== loadSeqRef.current || currentNameRef.current !== name) return;
        toast(`加载期次失败：${e.message}`, 'err');
      }
    },
    [toast]
  );

  const bootstrap = useCallback(async () => {
    try {
      const [h, eps, bgm, pre, modesRes, templates] = await Promise.all([
        api.getHealth(),
        api.listEpisodes(),
        api.getBgmCatalog(),
        api.getPresets(),
        api.getModes(),
        api.getWorkflows(),
      ]);
      setHealth(h);
      setWorkflows(templates.workflows);
      const list = eps.episodes || [];
      setEpisodes(list);
      setBgmTracks(bgm.tracks || []);
      setPresets(pre);
      setVideoModes(modesRes.modes || pre.modes?.modes || []);
      const first = list[0]?.name || '';
      if (first) {
        setCurrentName((prev) => (prev && list.some((e) => e.name === prev) ? prev : first));
      } else {
        setCurrentName('');
        setEpisode(null);
      }
    } catch (e: any) {
      toast(`初始化连接失败：${e.message}`, 'err');
    } finally {
      setBootstrapped(true);
    }
  }, [toast]);

  useEffect(() => {
    bootstrap();
  }, [bootstrap]);

  // VeloTrace 活动页跳转过来时带 ?velotrace_activity=<id>：预填新建期次
  const [velotraceStatus, setVelotraceStatus] = useState<VelotraceStatus | null>(null);
  const [velotracePreview, setVelotracePreview] = useState<VelotraceActivitySummary | null>(null);
  const [vtRecent, setVtRecent] = useState<VelotraceRecentActivity[]>([]);
  const [vtRecentLoading, setVtRecentLoading] = useState(false);
  const [vtRecentError, setVtRecentError] = useState<string | null>(null);

  const loadVelotraceRecent = useCallback(async () => {
    setVtRecentLoading(true);
    setVtRecentError(null);
    try {
      const res = await api.listVelotraceActivities(25);
      setVtRecent(res.activities || []);
    } catch (e: any) {
      setVtRecent([]);
      setVtRecentError(e?.message || '无法连接 VeloTrace');
    } finally {
      setVtRecentLoading(false);
    }
  }, []);

  useEffect(() => {
    if (newEpOpen && velotraceStatus?.import_configured) {
      void loadVelotraceRecent();
    }
  }, [newEpOpen, velotraceStatus?.import_configured, loadVelotraceRecent]);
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
      .catch((e: any) => toast(`读取 VeloTrace 活动失败：${e.message}`, 'err'));
  }, [toast]);

  useEffect(() => {
    currentNameRef.current = currentName;
    setDeriveOpen(false);
    setClimbFinal('');
    setSelectedNode(null);
    setLogs([]);
    setActiveProgress(null);
    if (currentName) {
      loadEpisodeDetail(currentName);
    } else {
      setEpisode(null);
    }
  }, [currentName, loadEpisodeDetail]);

  useEffect(() => {
    if (!canDerive && deriveOpen) {
      setDeriveOpen(false);
      setSelectedNode(null);
    }
  }, [canDerive, deriveOpen]);

  // Persistent single SSE Realtime Subscription (filters by currentNameRef to isolate episodes)
  useEffect(() => {
    const es = new EventSource('/api/events');
    es.addEventListener('snapshot', () => setSseConnected(true));
    es.onopen = () => setSseConnected(true);
    es.onerror = () => setSseConnected(false);

    es.addEventListener('log', (ev) => {
      try {
        const data: LogEntry = JSON.parse(ev.data);
        const cur = currentNameRef.current;
        if (!cur || (data.episode && data.episode !== cur)) return;
        setLogs((prev) => [...prev.slice(-180), data]);
      } catch {}
    });

    es.addEventListener('progress', (ev) => {
      try {
        const data = JSON.parse(ev.data);
        const cur = currentNameRef.current;
        if (!cur || (data.episode && data.episode !== cur)) return;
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
        if (data.action === 'episode_deleted' || data.action === 'episode_renamed') return;
        const cur = currentNameRef.current;
        if (data.episode && data.episode === cur) {
          if (data.status && data.status !== 'running') setActiveProgress(null);
          loadEpisodeDetail(data.episode);
        }
      } catch {}
    });

    return () => es.close();
  }, [loadEpisodeDetail]);

  useEffect(() => {
    if (logsOpen) logEndRef.current?.scrollIntoView({ block: 'nearest' });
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
  const approval = !deriving && !isRunning && episode?.name === currentName ? pendingApproval(episode) : null;
  const primaryInHeader = viewMode === 'canvas' && currentName && !gate1ConfirmOpen && !climbFinal
    && (!selectedNode || (deriving && !showDeriveForm));

  const runDerive = useCallback(async (itemId?: string) => {
    if (!deriving || isRunning) return;
    try {
      await api.runDerive(currentName, itemId ? { item_id: itemId } : {});
      if (!itemId) setSelectedNode('derive_review');
      await loadEpisodeDetail(currentName);
    } catch (e: any) {
      toast(e.message, 'err');
    }
  }, [currentName, deriving, isRunning, loadEpisodeDetail, toast]);

  const startRun = useCallback(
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

  const climb = episode?.workflow === 'climb';
  const preview = episode?.gates.gate_2_preview;
  const canFinishClimb = climb && episode.gates.gate_1_shotlist.status === 'approved'
    && preview?.status === 'approved' && preview.version && preview.version === episode.segment?.preview_version;
  const triggerRun: typeof startRun = async (mode, agentId, options) => {
    if (!episode || episode.name !== currentName) return;
    if (climb) {
      if (agentId === 'segment_selector') return switchView('canvas', 'segment_selector');
      if (agentId === 'render_engineer') mode = 'stage2';
      if (mode !== 'stage1' && mode !== 'single' && episode.media_inventory) {
        if (!episode.hud_sync?.verified) return switchView('canvas', 'media_inspector');
        if (episode.segment && (episode.segment.source_id !== episode.hud_sync.source_id
          || episode.segment.offset_sec !== episode.hud_sync.offset_sec)) {
          return switchView('canvas', 'segment_selector');
        }
      }
      if (mode === 'auto_next_gate') {
        if (episode.gates.gate_1_shotlist.status === 'approved') {
          mode = preview?.status === 'approved' ? 'stage3' : 'stage2';
        } else if (episode.media_inventory) {
          return switchView('canvas', episode.segment ? 'gate_1_shotlist' : 'segment_selector');
        } else mode = 'stage1';
      }
      if (mode === 'stage2' && episode.gates.gate_1_shotlist.status !== 'approved') {
        return switchView('canvas', episode.segment ? 'gate_1_shotlist' : 'segment_selector');
      }
      if (mode === 'stage3') {
        if (!canFinishClimb || !preview?.version) return toast('请先通过本赛段的两道审批', 'info');
        return setClimbFinal(preview.version);
      }
    }
    await startRun(mode, agentId, options);
  };

  const env = health?.environment || {};

  return (
    <div className="relative flex size-full flex-col overflow-hidden bg-[var(--canvas-bg)]">
      {/* ====================================================================
          Ultra-clean Floating Top Bar (48px)
          ==================================================================== */}
      <header className="z-40 grid shrink-0 grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-glass-strong)] px-3 backdrop-blur-xl sm:h-12 max-sm:grid-cols-1 max-sm:gap-1 max-sm:py-1">
        {/* Left: Brand & Episode Picker */}
        <div className="flex items-center gap-2 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <VeloCutLogo className="size-7 shrink-0 rounded-lg" />
            <h1 className="max-xl:sr-only text-item font-medium tracking-tight text-[var(--text-primary)] whitespace-nowrap">VeloCut</h1>
          </div>

          <span className="h-4 w-px bg-[var(--border-default)] shrink-0" aria-hidden="true" />

          <Select
            aria-label="选择骑行期次"
            disabled={episodes.length === 0}
            value={currentName}
            onChange={(e) => {
              setSelectedNode(null);
              setCurrentName(e.target.value);
            }}
            title={currentName}
            className="min-w-0 max-w-[190px] flex-1 truncate"
          >
            {episodes.length === 0 ? (
              <option value="">暂无期次</option>
            ) : (
              <SelectOptions
                items={episodes}
                getValue={(ep) => ep.name}
                getLabel={(ep) => `${ep.name} (${ep.clip_count ?? 0}片/${ep.export_count ?? 0}导)`}
                getGroup={(ep) => monthGroup(ep.name)}
              />
            )}
          </Select>

          {currentName && (
            <MoreMenu
              label="期次更多操作"
              items={[
                {
                  label: '重命名当前期次',
                  icon: <Pencil />,
                  disabled: isRunning,
                  onSelect: () => {
                    setRenameValue(currentName);
                    setRenameEpOpen(true);
                  },
                },
                {
                  label: '删除期次（移至废纸篓）',
                  icon: <Trash2 />,
                  danger: true,
                  disabled: isRunning,
                  onSelect: () => setDeleteEpOpen(true),
                },
              ]}
            />
          )}

          <SecondaryButton
            aria-label="新建期次"
            title="新建期次"
            onClick={() => setNewEpOpen(true)}
            className="shrink-0 whitespace-nowrap px-2"
          >
            <Plus className="size-3.5" />
            <span className="hidden lg:inline">新建</span>
          </SecondaryButton>

          {climb ? (
            <span className="hidden shrink-0 text-meta text-(--text-secondary) lg:inline">爬坡挑战</span>
          ) : episode && (
            <button
              type="button"
              onClick={() => setModeModalOpen(true)}
              aria-label="切换本期骑行视频模式"
              title={`切换本期骑行视频模式（${episode.video_mode_meta?.short_name || 'SAFA 高光'}）`}
              className="inline-flex items-center gap-1 rounded-full border border-[var(--border-default)] bg-(--text-primary)/5 max-w-36 shrink-0 whitespace-nowrap px-2 py-1 text-meta font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] transition-colors cursor-pointer"
            >
              <Sparkles className="size-3 text-[var(--text-secondary)] shrink-0" />
              <span className="hidden truncate lg:inline">{episode.video_mode_meta?.short_name || 'SAFA 高光'}</span>
              <span className="hidden 2xl:inline text-xs tabular-nums text-[var(--text-secondary)]">
                · {episode.video_mode_meta?.aspect || '16:9'}
              </span>
            </button>
          )}
        </div>

        {/* Center: View Mode Segmented Switch */}
        <nav
          aria-label="工作台主视图"
          className="flex items-center justify-self-center rounded-full border border-[var(--border-default)] bg-[var(--surface-1)] p-0.5"
        >
          <button
            type="button"
            onClick={() => switchView('canvas')}
            aria-label="节点画布"
            title="节点画布"
            aria-pressed={viewMode === 'canvas'}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-meta font-medium whitespace-nowrap transition-colors cursor-pointer',
              viewMode === 'canvas'
                ? 'bg-[var(--surface-2)] text-[var(--text-primary)] ring-1 ring-(--text-primary)/10'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
            )}
          >
            <Workflow className="size-3.5 shrink-0" />
            <span className="sm:max-lg:hidden">节点画布</span>
          </button>
          <button
            type="button"
            disabled={!currentName}
            onClick={() => switchView('timeline')}
            aria-label="影院时间线"
            title="影院时间线"
            aria-pressed={viewMode === 'timeline'}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-meta font-medium whitespace-nowrap transition-colors enabled:cursor-pointer disabled:opacity-40',
              viewMode === 'timeline'
                ? 'bg-[var(--surface-2)] text-[var(--text-primary)] ring-1 ring-(--text-primary)/10'
                : 'text-[var(--text-secondary)] enabled:hover:text-[var(--text-primary)]'
            )}
          >
            <Layers className="size-3.5 shrink-0" />
            <span className="sm:max-lg:hidden">影院时间线</span>
          </button>
        </nav>

        {/* Right: Primary Orchestrator CTA + AI Handoff + Engine Pill */}
        <div className="flex min-w-0 items-center justify-self-end gap-1.5 max-sm:justify-self-center">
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
              aria-label="AI 编导交接包"
              title="一键生成并复制 AI 编导交接包，可粘贴进 Antigravity / Claude / ChatGPT 继续审片剪辑"
              className="inline-flex items-center gap-1 rounded-full border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-1.5 text-meta font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)] transition-colors cursor-pointer whitespace-nowrap"
            >
              <ClipboardCopy className="size-3 text-[var(--text-secondary)] shrink-0" />
              <span className="hidden xl:inline">AI 交接包</span>
            </button>
          )}

          {(!showDeriveForm || isRunning) && <button
            type="button"
            disabled={isRunning || !currentName || episode?.name !== currentName}
            onClick={() => {
              if (approval) return switchView('canvas', approval);
              if (deriving) return runDerive();
              return triggerRun('auto_next_gate');
            }}
            className={cn(
              'press inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs sm:text-meta font-medium tabular-nums whitespace-nowrap disabled:opacity-45 enabled:cursor-pointer',
              primaryInHeader
                ? 'bg-(--accent-orange) text-[var(--on-accent-orange)] enabled:hover:bg-(--accent-orange-bright)'
                : 'ring-1 ring-inset ring-(--border-default) text-[var(--text-primary)] enabled:hover:ring-(--border-strong)'
            )}
          >
            {isRunning ? <Loader2 className="size-3.5 animate-spin" /> : approval ? <Check className="size-3.5" /> : <Play className="size-3 fill-current" />}
            <span>
              {approval === 'gate_1_shotlist' ? (climb ? '审批赛段' : '审批分镜') : approval === 'qa_publisher' ? '审片'
                : isRunning && activeProgress ? `${activeProgress.percent}% 执行中` : deriving ? '生成全部派生物' : '跑至下一闸门'}
            </span>
          </button>}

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
              aria-label="中止当前任务"
              title="中止当前运行中的多智能体任务"
              className="inline-flex items-center gap-1 rounded-full border border-(--accent-rose)/45 bg-(--accent-rose)/15 px-2 py-1.5 text-meta font-medium text-(--accent-rose-text) hover:bg-(--accent-rose)/25 disabled:opacity-50 transition-colors cursor-pointer whitespace-nowrap"
            >
              <Square className="size-3 fill-current" />
              <span className="hidden lg:inline">中止</span>
            </button>
          )}

          {/* Engine Status Popover */}
          <button
            type="button"
            popoverTarget="velocut-env-popover"
            aria-label="关于 / 环境"
            title="关于 / 环境"
            className="relative grid size-7 shrink-0 cursor-pointer place-items-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)]"
          >
            <Cpu className="size-3.5" />
            <span className={cn('absolute right-0.5 top-0.5 size-1.5 rounded-full', sseConnected ? 'bg-(--accent-emerald)' : 'bg-(--accent-amber)')} />
          </button>
          <div
            id="velocut-env-popover"
            popover="auto"
            aria-label="关于 / 环境"
            className="glass-panel m-auto w-80 max-w-[92vw] rounded-2xl p-4 text-[var(--text-primary)]"
          >
            <h2 className="mb-2.5 text-base font-medium">本地渲染引擎与红线策略</h2>
            <dl className="grid grid-cols-[90px_minmax(0,1fr)] gap-y-1.5 break-words text-meta">
              <dt className="text-[var(--text-muted)]">FFmpeg</dt>
              <dd className="tabular-nums">{env.ffmpeg_version || '—'}</dd>
              <dt className="text-[var(--text-muted)]">Python</dt>
              <dd className="tabular-nums">{env.python_version || '—'}</dd>
              <dt className="text-[var(--text-muted)]">硬件编码</dt>
              <dd className="tabular-nums">{(env.encoders || []).join(', ') || '—'}</dd>
              <dt className="text-[var(--text-muted)]">SSE 状态</dt>
              <dd className={sseConnected ? 'text-(--accent-emerald-text)' : 'text-(--accent-amber-text)'}>{sseConnected ? '实时已连接' : '重连中'}</dd>
              <dt className="text-[var(--text-muted)]">假 ND 策略</dt>
              <dd className="text-(--accent-emerald-text)">永久禁用 · 全 1.0x 原速</dd>
            </dl>
          </div>

          <button
            type="button"
            disabled={!currentName}
            onClick={() => currentName && loadEpisodeDetail(currentName)}
            aria-label="刷新数据"
            title="刷新数据"
            className="inline-flex size-7 shrink-0 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] enabled:hover:text-[var(--text-primary)] disabled:opacity-40 transition-colors enabled:cursor-pointer"
          >
            <RefreshCw className="size-3.5" />
          </button>

        </div>
      </header>

      {/* ====================================================================
          Main Workspace: Canvas Mode OR Cinema Timeline Mode
          ==================================================================== */}
      <main className="relative min-h-0 flex-1 overflow-hidden">
        {bootstrapped && episodes.length === 0 ? (
          <section
            aria-label="首次使用引导"
            className="flex size-full items-center justify-center p-6"
          >
            <div className="glass-panel w-[min(560px,100%)] rounded-2xl p-8 text-center space-y-6">
              <div className="flex flex-col items-center gap-3">
                <VeloCutLogo className="size-14 rounded-2xl" />
                <div className="space-y-1.5">
                  <h2 className="text-xl font-medium tracking-tight text-[var(--text-primary)]">
                    欢迎使用 VeloCut 骑行剪辑工作台
                  </h2>
                  <p className="text-meta leading-relaxed text-[var(--text-secondary)]">
                    本地只读引用骑行原片，不复制、不改动源文件；全程锁定 1.0x 原速、通透 HDR 与真实遥测 HUD。
                  </p>
                </div>
              </div>

              <ol className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 text-start">
                {[
                  ['01', '关联只读素材', '指定原片目录与 .fit/.gpx 或 VeloTrace 骑行记录'],
                  ['02', '体检与分镜审批', '自动生成接触表、强拍对齐并在闸门 1 人工把关'],
                  ['03', '调色 HUD 与发布', '硬件加速导出 720p 预览、2K 终版及 9:16 竖屏'],
                ].map(([step, title, desc]) => (
                  <li
                    key={step}
                    className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/80 p-3 space-y-1"
                  >
                    <div className="tabular-nums text-xs font-medium text-[var(--text-muted)]">{step}</div>
                    <div className="text-sm font-medium text-[var(--text-primary)]">{title}</div>
                    <p className="text-xs leading-relaxed text-[var(--text-muted)]">{desc}</p>
                  </li>
                ))}
              </ol>

              <div className="flex flex-col items-center gap-2.5">
                <button
                  type="button"
                  onClick={() => setNewEpOpen(true)}
                  className="inline-flex items-center gap-2 rounded-full bg-(--accent-orange) px-6 py-2.5 text-meta font-medium text-[var(--on-accent-orange)] hover:bg-(--accent-orange-bright) transition-colors cursor-pointer"
                >
                  <Plus className="size-4" />
                  新建第一期骑行 Vlog
                </button>
                <span className="tabular-nums text-xs text-[var(--text-muted)]">
                  FFmpeg {env.ffmpeg_version || '检测中'} · Python {env.python_version || '检测中'} · {sseConnected ? '本地引擎就绪' : '正在连接本地引擎'}
                </span>
              </div>
            </div>
          </section>
        ) : (
          <Suspense
            fallback={
              <div className="anim-delayed-fade flex size-full items-center justify-center gap-2 text-xs text-[var(--text-secondary)]">
                <Loader2 className="size-4 animate-spin text-[var(--accent-orange)]" />
                <span>加载影院时间线工作台…</span>
              </div>
            }
          >
            <React.ViewTransition name="velocut-workspace">
              <div className="size-full">
                {viewMode === 'canvas' ? (
                  <>
                    <div className="absolute left-3 top-2 z-20 flex items-center gap-2">
                      <div role="group" aria-label="选择画布"
                        className="flex gap-1 rounded-xl border border-(--border-subtle) bg-(--surface-2) p-1 text-meta">
                        {(['主流程', '派生'] as const).map((label, i) => (
                          <button key={label} type="button" disabled={i === 1 && !canDerive}
                            aria-pressed={deriving === Boolean(i)}
                            onClick={() => { setDeriveOpen(i === 1); setSelectedNode(null); }}
                            className="rounded-lg px-3 py-1 text-(--text-secondary) aria-pressed:bg-(--surface-3) aria-pressed:text-(--accent-orange-text) enabled:cursor-pointer disabled:opacity-50">
                            {label}
                          </button>
                        ))}
                      </div>
                      {!canDerive && <span className="text-xs text-(--text-secondary)">选定终版或批准预览后可派生</span>}
                    </div>
                    <WorkflowCanvas
                      derive={deriving}
                      key={deriving ? 'derive' : episode?.workflow || 'montage'}
                      template={workflows.find((w) => w.id === (episode?.workflow || 'montage'))}
                      episode={episode}
                      selectedNode={selectedNode}
                      onSelectNode={setSelectedNode}
                      onRunAgent={(aid) => triggerRun('single', aid)}
                      onRetryDerive={runDerive}
                      onRunStage={(stage) => triggerRun(stage)}
                      onQuickApproveGate1={() => {
                        if (!currentName || !episode?.shotlist?.shots?.length) return;
                        if (climb) return setSelectedNode('gate_1_shotlist');
                        setGate1ConfirmOpen(true);
                      }}
                      onOpenTimeline={() => switchView('review')}
                      onToggleLogs={() => setLogsOpen((v) => !v)}
                      logsCount={logs.length}
                      isRunning={isRunning}
                    />

                    <InspectorDrawer
                      onSelectNode={setSelectedNode}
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
                      onRefreshPresets={async () => {
                        const pre = await api.getPresets();
                        setPresets(pre);
                      }}
                      onRunAgent={(aid, opts) => triggerRun('single', aid, opts)}
                      onRunStage={(stage, opts) => triggerRun(stage, undefined, opts)}
                      onOpenLightbox={(items, index) => setLightbox({ items, index })}
                      onOpenTimeline={() => switchView('review')}
                      onToast={toast}
                    />
                  </>
                ) : (
                  <TimelineStudio
                    openReview={view === 'review'}
                    editStateRef={timelineEdits}
                    episode={episode}
                    onRefresh={async () => {
                      if (currentName) await loadEpisodeDetail(currentName);
                    }}
                    onApproveGate2={async (ver, comment) => {
                      if (!currentName) return;
                      try {
                        await api.updateGate(currentName, 'gate_2_preview', { status: 'approved', version: ver, comment });
                        toast('闸门 2 预览验收已通过', 'ok');
                        await loadEpisodeDetail(currentName);
                      } catch (e: any) {
                        toast(`闸门 2 通过失败：${e.message}`, 'err');
                        throw e;
                      }
                    }}
                    onRejectGate2={async (ver, comment) => {
                      if (!currentName) return;
                      try {
                        await api.updateGate(currentName, 'gate_2_preview', { status: 'revision_requested', version: ver, comment });
                        toast('已记录退回修改意见', 'info');
                        await loadEpisodeDetail(currentName);
                      } catch (e: any) {
                        toast(`退回修改失败：${e.message}`, 'err');
                        throw e;
                      }
                    }}
                    onCreateDraft={() => {
                      switchView('canvas', climb ? 'segment_selector' : 'visual_director');
                    }}
                    onRunQa={(exportFilename) => triggerRun('single', 'qa_publisher', { export_filename: exportFilename })}
                    onGeneratePublishKit={async (exportFilename) => {
                      if (!currentName) return;
                      try {
                        await api.generatePublishKit(currentName, { export_filename: exportFilename, include_fcpxml: true });
                        toast('发布文案、封面与 FCPXML 已生成', 'ok');
                        await loadEpisodeDetail(currentName);
                      } catch (e: any) {
                        toast(`生成发布包失败：${e.message}`, 'err');
                        throw e;
                      }
                    }}
                    onOpenLightbox={(items, index) => setLightbox({ items, index })}
                    onToast={toast}
                  />
                )}
              </div>
            </React.ViewTransition>
          </Suspense>
        )}

        {/* Floating Collapsible Realtime Multi-Agent Log Terminal */}
        {logsOpen && (
          <section
            aria-label="多智能体实时执行日志"
            className="glass-panel fixed bottom-16 left-4 z-30 flex h-64 w-[min(560px,calc(100vw-32px))] flex-col rounded-2xl overflow-hidden"
          >
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-3.5 py-2">
              <div className="flex items-center gap-2 text-base font-medium">
                <Terminal className="size-3.5 text-[var(--text-secondary)]" />
                <span>多智能体实时日志流 (SSE)</span>
                <span className="tabular-nums text-xs text-[var(--text-muted)]">{logs.length} 条</span>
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
              className="studio-scroll flex-1 overflow-y-auto p-3 font-mono text-xs tabular-nums leading-relaxed m-0"
            >
              <code>
                {logs.length === 0 ? (
                  <span className="text-[var(--text-muted)]">等待多智能体事件推送… 点击画布节点或「跑至下一闸门」即可查看实时日志。</span>
                ) : (
                  logs.map((l, i) => (
                    <div key={i} className="flex gap-2 py-[1px]">
                      <span className="text-[var(--text-muted)] shrink-0">{String(l.timestamp || '').slice(11, 19)}</span>
                      <span className="text-[var(--text-secondary)] shrink-0">[{l.agent_id}]</span>
                      <span
                        className={cn(
                          'break-all',
                          l.level === 'error'
                            ? 'text-(--accent-rose-text)'
                            : l.level === 'warn'
                            ? 'text-(--accent-amber-text)'
                            : l.level === 'success'
                            ? 'text-(--accent-emerald-text)'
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
          Dialogs: Gate 1 Confirm + Create Episode + High-res Media Lightbox
          ==================================================================== */}
      <StudioDialog
        open={pendingExit !== null}
        onClose={() => setPendingExit(null)}
        title="时间线分镜尚未保存"
      >
        <div className="w-[min(360px,78vw)] space-y-4 text-meta">
          <p>切回画布会丢弃本地改动和撤销记录。要保留改动，请先在「剪辑草稿」中保存分镜。</p>
          <div className="flex justify-end gap-3">
            <SecondaryButton data-dialog-autofocus onClick={() => setPendingExit(null)}>继续编辑</SecondaryButton>
            <button
              type="button"
              className="cursor-pointer font-medium text-(--accent-rose-text) hover:underline"
              onClick={() => {
                setPendingExit(null);
                pendingExit?.();
              }}
            >
              放弃改动并切换
            </button>
          </div>
        </div>
      </StudioDialog>

      <StudioDialog
        open={gate1ConfirmOpen}
        preventClose={gate1Approving}
        onClose={() => setGate1ConfirmOpen(false)}
        title="确认批准闸门 1（分镜单）"
        subtitle="批准后将放行进入阶段 2 渲染预览；建议已核对分镜顺序、1.0x 原速与强拍对齐"
      >
        <div className="space-y-4 w-[min(420px,82vw)]">
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 text-xs text-[var(--text-secondary)] space-y-1">
            <div>
              期次：<span className="font-mono text-[var(--text-primary)]">{currentName}</span>
            </div>
            <div>
              镜头数：<span className="tabular-nums text-[var(--text-primary)]">{episode?.shotlist?.shots?.length || 0} 镜</span>
            </div>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              data-dialog-autofocus
              disabled={gate1Approving}
              onClick={() => setGate1ConfirmOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-meta font-medium cursor-pointer disabled:opacity-50"
            >
              取消
            </button>
            <button
              type="button"
              disabled={gate1Approving}
              onClick={async () => {
                if (!currentName) return;
                setGate1Approving(true);
                try {
                  await api.updateGate(currentName, 'gate_1_shotlist', {
                    status: 'approved',
                    comment: '画布快捷批准分镜单',
                  });
                  setGate1ConfirmOpen(false);
                  toast('闸门 1 已批准', 'ok');
                  await loadEpisodeDetail(currentName);
                } catch (e: any) {
                  toast(`批准闸门 1 失败：${e.message}`, 'err');
                } finally {
                  setGate1Approving(false);
                }
              }}
              className="rounded-lg bg-(--accent-orange) px-4 py-1.5 text-meta font-medium text-[var(--on-accent-orange)] hover:bg-(--accent-orange-bright) disabled:opacity-50 cursor-pointer"
            >
              {gate1Approving ? '批准中…' : '确认批准分镜单'}
            </button>
          </div>
        </div>
      </StudioDialog>

      <StudioDialog
        open={Boolean(climbFinal)}
        onClose={() => setClimbFinal('')}
        title="确认渲染爬坡终版"
        subtitle="按已批准的赛段另存新版本，并执行质检和发布包生成"
      >
        <div className="space-y-3 text-meta">
          <p>{episode?.segment?.name} · {climbFinal} · {episode?.segment?.bgm_filename || '原声'}</p>
          <div className="flex justify-end gap-2">
            <SecondaryButton data-dialog-autofocus onClick={() => setClimbFinal('')}>取消</SecondaryButton>
            <button type="button" disabled={!canFinishClimb || isRunning || preview?.version !== climbFinal}
              className="rounded-lg bg-(--accent-orange) px-4 py-1.5 font-medium text-(--on-accent-orange) enabled:cursor-pointer disabled:opacity-50"
              onClick={() => { setClimbFinal(''); void startRun('stage3'); }}>渲染终版</button>
          </div>
        </div>
      </StudioDialog>

      <StudioDialog
        open={newEpOpen}
        preventClose={creatingEp}
        onClose={() => setNewEpOpen(false)}
        title="新建骑行 Vlog 期次"
        subtitle="直接引用外部只读素材目录（不复制原片、不修改源文件）"
      >
        <form
          className="space-y-3.5 w-[min(460px,84vw)]"
          onSubmit={async (e) => {
            e.preventDefault();
            if (creatingEp) return;
            setCreatingEp(true);
            try {
              const { velotrace_activity: vtRaw, ...createPayload } = newEpForm;
              if (createPayload.workflow === 'climb') {
                Object.assign(createPayload, { video_mode: 'safa_cinema', use_hud: true, style_note: '' });
              }
              const createdName = createPayload.name.trim();
              const vtRef = velotraceStatus?.import_configured ? vtRaw.trim() : '';
              await api.createEpisode(
                vtRef ? { ...createPayload, name: createdName, telemetry_file: '' } : { ...createPayload, name: createdName }
              );
              setNewEpOpen(false);
              toast(`已创建期次 ${createdName}`, 'ok');
              if (vtRaw.trim() && !vtRef) {
                toast('VELOTRACE_URL 无效，期次未关联 VeloTrace 活动', 'info');
              }
              if (vtRef) {
                try {
                  const r = await api.importVelotrace(createdName, vtRef);
                  toast(`已关联 VeloTrace 活动：${r.summary.name}（${r.summary.gps_point_count} 个轨迹点）`, 'ok');
                } catch (err: any) {
                  toast(`期次已创建，但 VeloTrace 导入失败：${err.message}`, 'err');
                }
              }
              setVelotracePreview(null);
              setNewEpForm(DEFAULT_NEW_EP_FORM);
              await bootstrap();
              setCurrentName(createdName);
            } catch (err: any) {
              toast(err.message, 'err');
            } finally {
              setCreatingEp(false);
            }
          }}
        >
          <WorkflowPicker value={newEpForm.workflow} onChange={workflow => setNewEpForm(f => ({ ...f, workflow }))} />
          <label className="block space-y-1 text-meta">
            <span className="text-[var(--text-secondary)]">期次名称 *</span>
            <input
              required
              type="text"
              value={newEpForm.name}
              onChange={(e) => setNewEpForm({ ...newEpForm, name: e.target.value })}
              placeholder="2026-11-28_山路拉练"
              className="w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 text-meta"
            />
          </label>
          <div className="space-y-1 text-meta">
            <span className="text-[var(--text-secondary)]">只读原片目录绝对路径 *</span>
            <div className="flex gap-1.5">
              <input
                required
                type="text"
                aria-label="只读原片目录绝对路径"
                value={newEpForm.raw_dir}
                onChange={(e) => setNewEpForm({ ...newEpForm, raw_dir: e.target.value })}
                placeholder="/Users/.../Bike Video/20261128/原片"
                className="min-w-0 flex-1 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 font-mono text-meta"
              />
              {desktopBridge?.pickDirectory && (
                <button
                  type="button"
                  onClick={async () => {
                    const picked = await desktopBridge.pickDirectory({
                      title: '选择只读原片目录',
                      defaultPath: newEpForm.raw_dir || undefined,
                    });
                    if (picked) setNewEpForm((f) => ({ ...f, raw_dir: picked }));
                  }}
                  className="inline-flex items-center gap-1 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 text-meta font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] shrink-0 cursor-pointer"
                >
                  <FolderOpen className="size-3.5" />
                  浏览…
                </button>
              )}
            </div>
          </div>
          <div className="space-y-1.5 text-meta">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[var(--text-secondary)]">
                可选：VeloTrace 骑行活动
                {velotraceStatus && !velotraceStatus.import_configured && (
                  <span className="ms-1 text-[var(--text-muted)]">（VELOTRACE_URL 无效，无法导入）</span>
                )}
              </span>
              {velotraceStatus?.import_configured && (
                <button
                  type="button"
                  disabled={vtRecentLoading}
                  onClick={() => void loadVelotraceRecent()}
                  className="inline-flex items-center gap-1 text-meta font-medium text-(--accent-orange-text) hover:underline disabled:opacity-50 cursor-pointer"
                >
                  <RefreshCw className={cn('size-3', vtRecentLoading && 'animate-spin')} />
                  刷新活动列表
                </button>
              )}
            </div>
            {velotraceStatus?.import_configured && (
              <div className="space-y-1">
                <Select
                  aria-label="从 VeloTrace 选择最近骑行活动"
                  disabled={vtRecentLoading || vtRecent.length === 0}
                  value={vtRecent.some((a) => a.id === newEpForm.velotrace_activity) ? newEpForm.velotrace_activity : ''}
                  onChange={(e) => {
                    const id = e.target.value;
                    const act = vtRecent.find((x) => x.id === id);
                    setVelotracePreview(null);
                    if (!act) {
                      setNewEpForm((f) => ({ ...f, velotrace_activity: '' }));
                      return;
                    }
                    const datePart = act.start_time ? String(act.start_time).slice(0, 10) : '';
                    const safeName = `${datePart}_${act.name}`.replace(/[\\/\x00]|\.\./g, '-').replace(/^_/, '');
                    setNewEpForm((f) => ({
                      ...f,
                      velotrace_activity: act.id,
                      name: f.name.trim() ? f.name : safeName,
                    }));
                  }}
                  className="w-full"
                >
                  <option value="">
                    {vtRecentLoading
                      ? '正在读取 VeloTrace 最近骑行活动…'
                      : vtRecent.length > 0
                      ? `从 VeloTrace 选择最近骑行活动（共 ${vtRecent.length} 条）`
                      : vtRecentError
                      ? `VeloTrace 列表暂不可用（可下方手工粘贴 ID/链接）`
                      : '暂无可选择的 VeloTrace 活动'}
                  </option>
                  <SelectOptions
                    items={vtRecent}
                    getValue={(act) => act.id}
                    getLabel={(act) => {
                      const dateStr = act.start_time ? String(act.start_time).slice(0, 10) : '未知日期';
                      const km = (Number(act.distance_m || 0) / 1000).toFixed(1);
                      const elev = act.elevation_gain_m != null ? ` · +${Math.round(act.elevation_gain_m)}m` : '';
                      return `${dateStr} · ${act.name}（${km} km${elev}）`;
                    }}
                    getGroup={(act) => monthGroup(act.start_time)}
                  />
                </Select>
                {vtRecentError && (
                  <div className="text-xs text-[var(--text-muted)] truncate" title={vtRecentError}>
                    提示：{vtRecentError}
                  </div>
                )}
              </div>
            )}
            <input
              type="text"
              aria-label="VeloTrace 活动 ID 或链接"
              value={newEpForm.velotrace_activity}
              onChange={(e) => {
                setVelotracePreview(null);
                setNewEpForm({ ...newEpForm, velotrace_activity: e.target.value });
              }}
              placeholder="或手工粘贴活动 ID / http://localhost:8080/activity/…"
              className="w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 font-mono text-meta"
            />
            {velotracePreview && (
              <span className="block text-xs text-[var(--text-muted)]">
                {velotracePreview.name} · {velotracePreview.start_date} · {velotracePreview.distance_km} km ·{' '}
                {velotracePreview.gps_point_count} 个轨迹点
                {velotracePreview.sensors.length ? ` · ${velotracePreview.sensors.join(' / ')}` : ''}
              </span>
            )}
          </div>
          {!(newEpForm.velotrace_activity.trim() && velotraceStatus?.import_configured) && (
            <div className="space-y-1 text-meta">
              <span className="text-[var(--text-secondary)]">可选 .fit / .gpx 码表轨迹路径</span>
              <div className="flex gap-1.5">
                <input
                  type="text"
                  aria-label=".fit / .gpx 码表轨迹路径"
                  value={newEpForm.telemetry_file}
                  onChange={(e) => setNewEpForm({ ...newEpForm, telemetry_file: e.target.value })}
                  placeholder="/Users/.../ride.fit"
                  className="min-w-0 flex-1 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 font-mono text-meta"
                />
                {desktopBridge?.pickFile && (
                  <button
                    type="button"
                    onClick={async () => {
                      const picked = await desktopBridge.pickFile({
                        title: '选择码表轨迹文件 (.fit / .gpx)',
                        defaultPath: newEpForm.telemetry_file || undefined,
                        filters: [{ name: '骑行遥测', extensions: ['fit', 'gpx'] }],
                      });
                      if (picked) setNewEpForm((f) => ({ ...f, telemetry_file: picked }));
                    }}
                    className="inline-flex items-center gap-1 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 text-meta font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] shrink-0 cursor-pointer"
                  >
                    <FolderOpen className="size-3.5" />
                    浏览…
                  </button>
                )}
              </div>
            </div>
          )}
          {newEpForm.workflow === 'montage' && <>
          <div className="space-y-1.5 text-meta">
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
                      'rounded-xl border p-2 text-start transition-colors cursor-pointer',
                      active
                        ? 'border-[var(--accent-orange)] bg-(--accent-orange)/12'
                        : 'border-[var(--border-subtle)] bg-[var(--surface-1)] hover:border-[var(--border-strong)]'
                    )}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-meta font-medium text-[var(--text-primary)] truncate">{m.short_name}</span>
                      <span className="rounded-full bg-(--text-primary)/5 px-1.5 py-[1px] text-micro font-medium tabular-nums text-[var(--text-muted)] shrink-0">
                        {m.aspect}
                      </span>
                    </div>
                    <div className="mt-0.5 text-xs text-[var(--text-muted)] truncate">{m.badge}</div>
                  </button>
                );
              })}
            </div>
          </div>
          <label className="flex items-center gap-2 text-meta cursor-pointer">
            <input
              type="checkbox"
              checked={newEpForm.use_hud}
              onChange={(e) => setNewEpForm({ ...newEpForm, use_hud: e.target.checked })}
            />
            <span>启用骑行 HUD 仪表盘（需完成 ≥2 事件点同步核验）</span>
          </label>
          </>}
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              disabled={creatingEp}
              onClick={() => setNewEpOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-meta font-medium cursor-pointer disabled:opacity-50"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={creatingEp}
              className="rounded-lg bg-[var(--accent-orange)] px-4 py-1.5 text-meta font-medium text-[var(--on-accent-orange)] cursor-pointer disabled:opacity-50"
            >
              {creatingEp ? '创建中…' : '创建期次'}
            </button>
          </div>
        </form>
      </StudioDialog>

      {/* Rename Episode Dialog */}
      <StudioDialog
        open={renameEpOpen}
        preventClose={epActionBusy}
        onClose={() => setRenameEpOpen(false)}
        title="重命名期次"
        subtitle="仅重命名 episodes/ 下的期次目录并同步内部元数据，绝不触碰外部原片目录"
      >
        <form
          className="space-y-4 w-[min(420px,82vw)]"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!currentName || epActionBusy) return;
            const nextName = renameValue.trim();
            if (!nextName || nextName === currentName) {
              setRenameEpOpen(false);
              return;
            }
            setEpActionBusy(true);
            try {
              const res = await api.renameEpisode(currentName, nextName);
              setRenameEpOpen(false);
              toast(`已重命名期次：${res.new_name}`, 'ok');
              const eps = await api.listEpisodes();
              setEpisodes(eps.episodes || []);
              setCurrentName(res.new_name);
            } catch (err: any) {
              toast(`重命名失败：${err.message}`, 'err');
            } finally {
              setEpActionBusy(false);
            }
          }}
        >
          <label className="block space-y-1 text-meta">
            <span className="text-[var(--text-secondary)]">新期次名称 *</span>
            <input
              required
              type="text"
              data-dialog-autofocus
              value={renameValue}
              onChange={(e) => setRenameValue(e.target.value)}
              placeholder="2026-12-10_新期次名"
              className="w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 text-meta"
            />
          </label>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              disabled={epActionBusy}
              onClick={() => setRenameEpOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-meta font-medium cursor-pointer disabled:opacity-50"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={epActionBusy || !renameValue.trim() || renameValue.trim() === currentName}
              className="rounded-lg bg-[var(--accent-orange)] px-4 py-1.5 text-meta font-medium text-[var(--on-accent-orange)] cursor-pointer disabled:opacity-50"
            >
              {epActionBusy ? '重命名中…' : '确认重命名'}
            </button>
          </div>
        </form>
      </StudioDialog>

      {/* Delete Episode Confirm Dialog */}
      <StudioDialog
        open={deleteEpOpen}
        preventClose={epActionBusy}
        onClose={() => setDeleteEpOpen(false)}
        title="确认删除期次（移至系统废纸篓）"
        subtitle="仅将本期目录移入系统废纸篓/回收站（清空前可恢复），绝不删除外部原片目录中的用户原片"
      >
        <div className="space-y-4 w-[min(440px,82vw)]">
          <div className="rounded-xl border border-(--accent-rose)/35 bg-(--accent-rose)/[0.08] p-3 text-xs space-y-1.5">
            <div className="font-medium text-(--accent-rose-text)">将移至系统废纸篓的目录：</div>
            <div className="font-mono text-[var(--text-primary)] break-all">episodes/{currentName}</div>
            {episode?.raw_dir && (
              <div className="pt-1 text-xs text-[var(--text-secondary)]">
                受保护外部原片目录（绝不触碰）：<span className="font-mono">{episode.raw_dir}</span>
              </div>
            )}
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              data-dialog-autofocus
              disabled={epActionBusy}
              onClick={() => setDeleteEpOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-meta font-medium cursor-pointer disabled:opacity-50"
            >
              取消
            </button>
            <button
              type="button"
              disabled={epActionBusy}
              onClick={async () => {
                if (!currentName) return;
                setEpActionBusy(true);
                try {
                  await api.deleteEpisode(currentName);
                  setDeleteEpOpen(false);
                  setSelectedNode(null);
                  toast(`已将期次 ${currentName} 移至系统废纸篓`, 'ok');
                  const eps = await api.listEpisodes();
                  const nextList = eps.episodes || [];
                  setEpisodes(nextList);
                  setCurrentName(nextList[0]?.name || '');
                } catch (err: any) {
                  toast(`删除失败：${err.message}`, 'err');
                } finally {
                  setEpActionBusy(false);
                }
              }}
              className="rounded-lg border border-(--accent-rose)/45 px-4 py-1.5 text-meta font-medium text-(--accent-rose-text) hover:bg-(--accent-rose)/12 cursor-pointer disabled:opacity-50"
            >
              {epActionBusy ? '移入废纸篓中…' : '确认移至废纸篓'}
            </button>
          </div>
        </div>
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
                    'rounded-xl border p-3 text-start transition-colors cursor-pointer space-y-1.5',
                    isCurrent
                      ? 'border-[var(--accent-orange)] bg-(--accent-orange)/12 ring-1 ring-(--accent-orange)/40'
                      : 'border-[var(--border-subtle)] bg-[var(--surface-1)] hover:border-[var(--border-strong)]'
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span className="text-meta font-medium text-[var(--text-primary)] truncate">{m.name}</span>
                      {isCurrent && <Check className="size-3.5 text-(--accent-orange-text) shrink-0" />}
                    </div>
                    <span className="rounded-full border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-0.5 text-micro font-medium whitespace-nowrap text-[var(--text-secondary)] shrink-0">
                      {m.badge}
                    </span>
                  </div>
                  <p className="text-xs leading-relaxed text-[var(--text-secondary)] line-clamp-2">{m.description}</p>
                  <div className="flex flex-wrap gap-1.5 text-xs tabular-nums font-mono text-[var(--text-muted)] pt-0.5">
                    <span>默认 {m.default_duration_sec}s</span>
                    <span>· HUD: {m.hud_style}</span>
                    <span>· BGM {m.bgm_base_db}dB</span>
                    {m.enable_route_intro && <span className="text-(--accent-rose-text)">· 轨迹开场</span>}
                    {m.enable_voiceover_vad && <span className="text-(--accent-emerald-text)">· 人声VAD/SRT</span>}
                    {m.enable_multicam && <span className="text-(--accent-amber-text)">· FFT多机位</span>}
                  </div>
                </button>
              );
            })}
          </div>
          <label className="flex items-center gap-2 text-meta text-[var(--text-secondary)] cursor-pointer pt-1">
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
              className="studio-scroll w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-0)] p-3 font-mono text-xs leading-relaxed text-[var(--text-primary)]"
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
                className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-orange)] px-3.5 py-1.5 text-meta font-medium text-[var(--on-accent-orange)] cursor-pointer"
              >
                <ClipboardCopy className="size-3.5" />
                再次复制
              </button>
              <button
                type="button"
                onClick={() => setHandoffText(null)}
                className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-meta font-medium cursor-pointer"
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
            <div className="relative flex items-center justify-center rounded-xl bg-[var(--preview-surround)] overflow-hidden">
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
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] px-3 py-1.5 text-meta font-medium cursor-pointer"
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
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] px-3 py-1.5 text-meta font-medium cursor-pointer"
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
              'glass-panel rounded-full px-4 py-1.5 text-meta font-medium',
              t.type === 'ok'
                ? 'border-(--accent-emerald)/40 text-(--accent-emerald-text)'
                : t.type === 'err'
                ? 'border-(--accent-rose)/40 text-(--accent-rose-text)'
                : 'border-[var(--border-strong)] text-[var(--text-primary)]'
            )}
          >
            {t.msg}
          </div>
        ))}
      </div>
    </div>
  );
}
