import { Handle, Position, type Edge, type Node, type NodeProps } from '@xyflow/react';
import { Clapperboard, FileText, Film, FolderOpen, Image, ShieldCheck, Smartphone } from 'lucide-react';
import { mediaUrl } from '../api';
import type { DerivativeItem, DeriveKind, DeriveNodeKey, EpisodeDetail } from '../types';
import { CanvasStatus, NodeFailure } from './CanvasStatus';
import { cn } from './ui';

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

// Top to bottom on the review card. The two longer connections arrive in the middle.
const jobs: DeriveKind[] = ['teaser', 'vertical', 'cover', 'copy'];
const icons = { derive_source: Film, vertical: Smartphone, teaser: Clapperboard, cover: Image,
  copy: FileText, derive_review: ShieldCheck, derive_package: FolderOpen };
const positions: Record<DeriveNodeKey, { x: number; y: number }> = {
  derive_source: { x: 0, y: 85 },
  vertical: { x: 300, y: 0 }, teaser: { x: 652, y: 0 },
  cover: { x: 300, y: 320 }, copy: { x: 652, y: 320 },
  derive_review: { x: 1004, y: 160 }, derive_package: { x: 1004, y: 460 },
};

type DeriveSummary = { status: string; metric: string; failedItem?: DerivativeItem };

function nodeSummary(id: DeriveNodeKey, source: string, items: DerivativeItem[]): DeriveSummary {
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
  // Retries append a version. A successful sibling in the same batch doesn't resolve a failure.
  const retried = new Set(group.map(i => i.request?.retry_of));
  const failedItem = group.filter(i => i.status === 'failed' && !retried.has(i.id)).at(-1);
  const status = group.some(i => ['running', 'pending'].includes(i.status)) ? 'running'
    : failedItem ? 'failed' : done ? 'completed' : 'idle';
  const empty = { vertical: '9:16 · 双版式', teaser: '16:9 · 12–18 秒', cover: '3 张候选', copy: '标题、简介与许可' };
  return { status, failedItem, metric: group.length ? `${done} / ${group.length} 份已生成` : empty[id] };
}

export function deriveGraph(episode: EpisodeDetail, selected: DeriveNodeKey | null, onRetry?: (itemId: string) => void): {
  nodes: Node[]; edges: Edge[];
} {
  const source = episode.derivatives?.source_final || '';
  const items = (episode.derivatives?.items || []).filter(i => !i.stale);
  const video = episode.exports?.find(v => v.filename === source);
  const thumb = video?.qa_frames?.[0]?.rel_path || video?.qa_report?.qa_frames?.[0]?.rel_path;
  const nodes = (Object.keys(positions) as DeriveNodeKey[]).map(id => ({
    id, type: 'deriveNode', position: positions[id], selected: id === selected,
    data: { ...nodeSummary(id, source, items), thumb: id === 'derive_source' ? thumb : undefined, onRetry },
  }));
  const edges: Edge[] = [];
  for (const kind of jobs) {
    const { status } = nodes.find(n => n.id === kind)!.data;
    const active = status === 'running';
    const completed = status === 'completed';
    const waiting = items.some(i => i.kind === kind && i.status === 'ready');
    const firstColumn = kind === 'vertical' || kind === 'cover';
    edges.push(
      {
        id: `source-${kind}`, source: 'derive_source', sourceHandle: firstColumn ? 'near' : kind, target: kind, type: 'beam',
        data: { active, completed, step: firstColumn ? undefined : { offset: 14 } },
      },
      {
        id: `${kind}-review`, source: kind, target: 'derive_review', targetHandle: kind, type: 'beam',
        // Turn inside the 32px column gap, then run straight between the rows.
        data: { completed, waiting, step: firstColumn ? { centerX: positions.teaser.x - 16, offset: 0 } : undefined },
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
  const { metric, status, thumb, failedItem, onRetry } = data as DeriveSummary & {
    thumb?: string; onRetry?: (itemId: string) => void;
  };
  return (
    <div className={cn('node-shell', input ? 'w-[268px]' : gate || output ? 'w-[300px]' : 'w-[320px]')}
      data-kind={gate ? 'gate' : undefined} data-selected={selected} data-status={status}>
      {gate ? jobs.map((kind, index) => (
        <Handle key={kind} type="target" id={kind} position={Position.Left} style={{ top: `${(index + 1) * 20}%` }} />
      )) : !input && (
        <Handle type="target" position={output || key === 'teaser' ? Position.Top : key === 'copy' ? Position.Bottom : Position.Left}
          style={key === 'teaser' || key === 'copy' ? { left: '12%' } : undefined} />
      )}
      <div className="node-inner space-y-3 px-3.5 pb-3.5 pt-3">
        <div className="flex items-center gap-2">
          <span className="grid size-7 shrink-0 place-items-center rounded-lg bg-(--text-primary)/6 text-(--text-secondary)">
            <Icon className="size-4" />
          </span>
          <span className="min-w-0 flex-1 truncate text-sm font-medium" title={deriveTitles[key]}>{deriveTitles[key]}</span>
          <CanvasStatus status={status} />
        </div>
        {thumb && <img src={mediaUrl(thumb)} alt={metric} className="aspect-video w-full rounded-lg bg-(--preview-surround) object-contain" />}
        {status === 'failed' && failedItem ? (
          <NodeFailure title={deriveTitles[key]} reason={failedItem.error}
            onRetry={onRetry && (() => onRetry(failedItem.id))} />
        ) : (
          <div className="truncate text-sm tabular-nums" title={metric}>{metric}</div>
        )}
      </div>
      {input ? (
        <>
          <Handle type="source" id="teaser" position={Position.Top} style={{ left: '88%' }} />
          <Handle type="source" id="near" position={Position.Right} />
          <Handle type="source" id="copy" position={Position.Bottom} style={{ left: '88%' }} />
        </>
      ) : !output && <Handle type="source" position={gate ? Position.Bottom : Position.Right} />}
    </div>
  );
}
