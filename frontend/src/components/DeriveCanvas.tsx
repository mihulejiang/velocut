import { Handle, Position, type Edge, type Node, type NodeProps } from '@xyflow/react';
import { Clapperboard, FileText, Film, FolderOpen, Image, ShieldCheck, Smartphone } from 'lucide-react';
import { mediaUrl } from '../api';
import type { DerivativeItem, DeriveKind, DeriveNodeKey, EpisodeDetail } from '../types';
import { cn, StatusPill } from './ui';

export const deriveTitles: Record<DeriveNodeKey, string> = {
  derive_source: '已选成片与分镜',
  vertical: '竖屏短切',
  teaser: '15 秒预告',
  cover: '封面',
  copy: '发布文案与署名',
  derive_review: '派生审批',
  derive_package: '发布包目录',
};

export function isDeriveNode(key: string): key is DeriveNodeKey {
  return Object.hasOwn(deriveTitles, key);
}

const jobs: DeriveKind[] = ['vertical', 'teaser', 'cover', 'copy'];
const icons = { derive_source: Film, vertical: Smartphone, teaser: Clapperboard, cover: Image,
  copy: FileText, derive_review: ShieldCheck, derive_package: FolderOpen };
const positions: Record<DeriveNodeKey, { x: number; y: number }> = {
  derive_source: { x: 0, y: 85 },
  vertical: { x: 300, y: 0 }, teaser: { x: 652, y: 0 },
  cover: { x: 300, y: 320 }, copy: { x: 652, y: 320 },
  derive_review: { x: 1004, y: 160 }, derive_package: { x: 1004, y: 460 },
};

function nodeSummary(id: DeriveNodeKey, source: string, items: DerivativeItem[]) {
  const approved = items.filter(i => i.status === 'approved').length;
  if (id === 'derive_source') return { status: source ? 'completed' : 'idle', metric: source || '尚无可用成片' };
  if (id === 'derive_package') return { status: approved ? 'completed' : 'idle', metric: `${approved} 份已通过` };
  if (id === 'derive_review') {
    const ready = items.filter(i => i.status === 'ready').length;
    const reviewed = items.filter(i => ['approved', 'rejected'].includes(i.status)).length;
    const status = ready ? 'waiting_gate' : reviewed ? 'completed' : 'idle';
    return { status, metric: ready ? `${ready} 份待审` : `${reviewed} 份已审 · ${approved} 份通过` };
  }
  const group = items.filter(i => i.kind === id);
  const done = group.filter(i => ['approved', 'ready', 'rejected'].includes(i.status)).length;
  const status = group.some(i => ['running', 'pending'].includes(i.status)) ? 'running'
    : group.at(-1)?.status === 'failed' ? 'failed' : done ? 'completed' : 'idle';
  const empty = { vertical: '9:16 · 双版式', teaser: '16:9 · 12–18 秒', cover: '3 张候选', copy: '标题、简介与许可' };
  return { status, metric: group.length ? `${done} / ${group.length} 份已生成` : empty[id] };
}

export function deriveGraph(episode: EpisodeDetail, selected: DeriveNodeKey | null): { nodes: Node[]; edges: Edge[] } {
  const source = episode.derivatives?.source_final || '';
  const items = (episode.derivatives?.items || []).filter(i => !i.stale);
  const video = episode.exports?.find(v => v.filename === source);
  const thumb = video?.qa_frames?.[0]?.rel_path || video?.qa_report?.qa_frames?.[0]?.rel_path;
  const nodes = (Object.keys(positions) as DeriveNodeKey[]).map(id => ({
    id, type: 'deriveNode', position: positions[id], selected: id === selected,
    data: { ...nodeSummary(id, source, items), thumb: id === 'derive_source' ? thumb : undefined },
  }));
  const edges: Edge[] = [];
  for (const kind of jobs) {
    const { status } = nodes.find(n => n.id === kind)!.data;
    const active = status === 'running';
    const completed = status === 'completed';
    const waiting = items.some(i => i.kind === kind && i.status === 'ready');
    // The first column exits around the second one, keeping all four branches independent.
    const outer = kind === 'vertical' || kind === 'cover';
    edges.push(
      { id: `source-${kind}`, source: 'derive_source', target: kind, type: 'beam', data: { active, completed } },
      {
        id: `${kind}-review`, source: kind, target: 'derive_review',
        targetHandle: outer ? kind : 'inner', type: outer ? 'smoothstep' : 'beam',
        data: { completed, waiting },
        style: outer ? { stroke: waiting ? 'var(--accent-amber)' : completed ? 'var(--accent-emerald)' : 'var(--border-strong)', strokeWidth: 1.75 } : undefined,
      },
    );
  }
  edges.push({ id: 'review-package', source: 'derive_review', target: 'derive_package', type: 'beam',
    data: { completed: items.some(i => i.status === 'approved') } });
  return { nodes, edges };
}

export function DeriveNode({ id, data, selected }: NodeProps) {
  const key = id as DeriveNodeKey;
  const Icon = icons[key];
  const gate = key === 'derive_review';
  const input = key === 'derive_source';
  const output = key === 'derive_package';
  const { metric, status, thumb } = data as { metric: string; status: string; thumb?: string };
  return (
    <div className={cn('node-shell', input ? 'w-[268px]' : gate || output ? 'w-[300px]' : 'w-[320px]')}
      data-kind={gate ? 'gate' : undefined} data-selected={selected} data-status={status}>
      {gate ? (
        <>
          <Handle type="target" id="vertical" position={Position.Top} />
          <Handle type="target" id="inner" position={Position.Left} />
          <Handle type="target" id="cover" position={Position.Bottom} style={{ left: '22%' }} />
        </>
      ) : !input && (
        <Handle type="target" position={output || key === 'copy' ? Position.Top : key === 'teaser' ? Position.Bottom : Position.Left} />
      )}
      <div className="node-inner space-y-3 px-3.5 pb-3.5 pt-3">
        <div className="flex items-center gap-2">
          <span className="grid size-7 shrink-0 place-items-center rounded-lg bg-(--text-primary)/6 text-(--text-secondary)">
            <Icon className="size-4" />
          </span>
          <span className="min-w-0 flex-1 truncate text-sm font-medium" title={deriveTitles[key]}>{deriveTitles[key]}</span>
          <StatusPill status={status} className="text-xs" />
        </div>
        {thumb && <img src={mediaUrl(thumb)} alt={metric} className="aspect-video w-full rounded-lg bg-(--preview-surround) object-contain" />}
        <div className="truncate text-sm tabular-nums" title={metric}>{metric}</div>
      </div>
      {!output && <Handle type="source" position={gate || key === 'cover' ? Position.Bottom : key === 'vertical' ? Position.Top : Position.Right} />}
    </div>
  );
}
