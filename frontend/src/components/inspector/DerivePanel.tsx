import { useEffect, useState } from 'react';
import { Check, FileText, FolderOpen, Play, RotateCcw } from 'lucide-react';
import { api, fmtTime, mediaUrl } from '../../api';
import type { DerivativeItem, DeriveNodeKey, DeriveOptions, EpisodeDetail, VerticalLayout } from '../../types';
import { deriveTitles } from '../DeriveCanvas';
import { SecondaryButton, Select, StatusPill, StudioDialog } from '../ui';
import { NumberField } from './InspectorControls';

const layouts: Record<VerticalLayout, string> = {
  cinema_blur: '保留横幅 · 柔焦背景',
  crop_fill: '满屏竖裁',
};

type Decision = 'approved' | 'rejected';

interface PanelProps {
  episode: EpisodeDetail;
  nodeKey: DeriveNodeKey;
  onRefresh: () => Promise<void>;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
  onSelect: (key: DeriveNodeKey) => void;
}

function CopyPreview({ url }: { url: string }) {
  const [text, setText] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    fetch(url, { signal: controller.signal }).then(async res => {
      if (!res.ok) throw new Error(`文案读取失败（${res.status}）`);
      return res.text();
    }).then(setText).catch(error => {
      if (!controller.signal.aborted) setText(error.message);
    });
    return () => controller.abort();
  }, [url]);
  return <pre className="whitespace-pre-wrap break-words font-sans text-meta leading-relaxed">{text || '正在读取文案…'}</pre>;
}

function ItemPreview({ item, name }: { item: DerivativeItem; name: string }) {
  const [open, setOpen] = useState(false);
  const url = mediaUrl(item.file);
  const copy = item.kind === 'copy';
  const cover = item.kind === 'cover';
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} aria-label={`预览 ${name}`}
        className="relative grid aspect-video w-full cursor-pointer place-items-center overflow-hidden rounded-lg bg-(--preview-surround)">
        {copy ? (
          <span className="inline-flex items-center gap-1.5"><FileText className="size-4" />查看文案</span>
        ) : cover ? (
          <img src={url} loading="lazy" alt={name} className="absolute size-full object-contain" />
        ) : (
          <>
            <video preload="metadata" muted playsInline src={url} className="absolute size-full object-contain" />
            <span className="relative grid size-8 place-items-center rounded-full bg-(--preview-surround)/80">
              <Play className="size-4 fill-current" />
            </span>
          </>
        )}
      </button>
      {open && (
        <StudioDialog open title={deriveTitles[item.kind]} subtitle={name} onClose={() => setOpen(false)}>
          <div className="w-[min(720px,78vw)]">
            {copy ? <CopyPreview url={url} /> : cover ? (
              <img src={url} alt={name} className="max-h-[65dvh] w-full bg-(--preview-surround) object-contain" />
            ) : (
              <video controls playsInline autoPlay src={url} className="max-h-[65dvh] w-full bg-(--preview-surround) object-contain" />
            )}
          </div>
        </StudioDialog>
      )}
    </>
  );
}

function ReviewItem({ item, busy, review, rerun }: {
  item: DerivativeItem;
  busy: boolean;
  review: (status: Decision, comment: string) => void;
  rerun: () => void;
}) {
  const [comment, setComment] = useState('');
  const name = item.file?.split('/').pop() || deriveTitles[item.kind];
  const canReview = !item.stale && item.status === 'ready';
  const canRerun = !item.stale && (item.status === 'rejected' || item.status === 'failed');
  return (
    <article aria-label={name} className="min-w-0 space-y-1.5">
      <div className="flex items-center justify-between gap-1">
        <h4 className="truncate font-medium" title={deriveTitles[item.kind]}>{deriveTitles[item.kind]}</h4>
        <StatusPill status={item.status === 'ready' ? 'waiting_gate' : item.status}
          label={item.status === 'pending' ? '排队中' : undefined} />
      </div>
      {item.stale && <p className="break-all text-xs text-(--accent-amber-text)">基于旧成片 · {item.source_final}</p>}
      {item.file && ['ready', 'approved', 'rejected'].includes(item.status) && <ItemPreview item={item} name={name} />}
      <p className="truncate text-xs text-(--text-secondary)" title={name}>{name}</p>
      {item.layout && <p className="text-xs text-(--text-muted)">
        {layouts[item.layout]}{item.duration_sec != null && ` · ${fmtTime(item.duration_sec)}`}
      </p>}
      {item.kind === 'teaser' && item.plan?.beat_aligned === false && (
        <p className="text-xs text-(--accent-amber-text)">缺少可用拍点，未对拍</p>
      )}
      {item.error && <p className="break-words text-xs text-(--accent-rose-text)">{item.error}</p>}
      {item.comment && <p className="whitespace-pre-wrap break-words">{item.comment}</p>}
      {canReview && (
        <>
          <textarea rows={2} aria-label={`${name} 的审批意见`} placeholder="审批意见（选填）"
            value={comment} onChange={e => setComment(e.target.value)}
            className="block w-full resize-y rounded-lg border border-(--border-default) bg-(--surface-0) px-2 py-1.5 placeholder:text-(--text-muted)" />
          <div className="grid grid-cols-2 gap-1.5">
            <SecondaryButton size="sm" disabled={busy} onClick={() => review('approved', comment.trim())}>
              <Check className="size-3.5" />通过
            </SecondaryButton>
            <SecondaryButton size="sm" disabled={busy} onClick={() => review('rejected', comment.trim())}>退回</SecondaryButton>
          </div>
        </>
      )}
      {canRerun && (
        <SecondaryButton size="sm" disabled={busy} onClick={rerun}>
          <RotateCcw className="size-3.5" />单独重跑
        </SecondaryButton>
      )}
    </article>
  );
}

export function DerivePanel({ episode, nodeKey, onRefresh, onToast, onSelect }: PanelProps) {
  const [count, setCount] = useState('2');
  const [duration, setDuration] = useState('25');
  const [layout, setLayout] = useState<VerticalLayout | 'both'>('both');
  const [sending, setSending] = useState(false);
  const busy = sending || Boolean(episode.active_run_id);
  const source = episode.derivatives?.source_final;
  const video = episode.exports?.find(v => v.filename === source);
  const items = episode.derivatives?.items || [];
  const all = nodeKey === 'derive_source';
  const review = nodeKey === 'derive_review';
  const pack = nodeKey === 'derive_package';
  const vertical = all || nodeKey === 'vertical';
  const current = items.filter(i => !i.stale);
  const visible = pack ? current.filter(i => i.status === 'approved')
    : items.filter(i => review || i.kind === nodeKey).slice().reverse();
  const unreviewed = current.filter(i => i.status === 'ready').length;

  async function submit(action: () => Promise<unknown>, success?: string) {
    if (sending) return;
    setSending(true);
    try {
      await action();
      if (success) {
        onToast(success, 'ok');
        await onRefresh();
      }
    } catch (error) {
      onToast(error instanceof Error ? error.message : String(error), 'err');
    } finally {
      setSending(false);
    }
  }

  function run(options: DeriveOptions) {
    void submit(() => api.runDerive(episode.name, options), '已开始生成，进度会自动更新');
  }

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2 text-meta">
        <span className="min-w-0 truncate text-(--text-secondary)" title={source}>来源 · {source || '暂无成片'}</span>
        {!review && <SecondaryButton size="sm" onClick={() => onSelect('derive_review')}>集中审批 · {unreviewed} 份待审</SecondaryButton>}
      </div>
      {all && video && (
        <div className="space-y-2">
          <video controls preload="metadata" playsInline src={mediaUrl(video.rel_path)}
            className="aspect-video w-full rounded-lg bg-(--preview-surround) object-contain" />
          <p className="text-meta">已批分镜 · {episode.shotlist?.shots.length || 0} 镜</p>
        </div>
      )}
      {!pack && !review && (
        <form className="space-y-3" onSubmit={e => {
          e.preventDefault();
          if (busy || !source) return;
          const options: DeriveOptions = all ? {} : { kind: nodeKey };
          if (vertical) {
            options.count = Number(count);
            options.duration_sec = Number(duration);
            options.layouts = layout === 'both' ? ['cinema_blur', 'crop_fill'] : [layout];
          }
          run(options);
        }}>
          {vertical && (
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium">竖屏短切 · 9:16</legend>
              <div className="grid grid-cols-2 gap-3">
                <NumberField label="条数" value={count} initial="2" min={1} max={6} step={1} onTextChange={setCount} />
                <NumberField label="每条时长（秒）" value={duration} initial="25" min={10} max={60} step={1} onTextChange={setDuration} />
              </div>
              <label className="flex items-center gap-3 text-meta">
                版式
                <Select className="min-w-0 flex-1" value={layout} onChange={e => setLayout(e.target.value as typeof layout)}>
                  <option value="both">两种交替 · 保留横幅优先</option>
                  <option value="cinema_blur">{layouts.cinema_blur}</option>
                  <option value="crop_fill">{layouts.crop_fill}</option>
                </Select>
              </label>
            </fieldset>
          )}
          {all && <p className="text-xs text-(--text-secondary)">同时生成 1 条预告、3 张封面和 1 份发布文案。</p>}
          <button type="submit" disabled={busy || !source || (vertical && (!count || !duration))}
            className="press w-full rounded-lg bg-(--accent-orange) px-3 py-2 text-meta font-medium text-(--on-accent-orange) enabled:cursor-pointer disabled:opacity-40">
            {busy ? '处理中…' : all ? '生成全部派生物' : `生成${deriveTitles[nodeKey]}`}
          </button>
        </form>
      )}
      {pack && (
        <div className="space-y-2">
          <p className="break-all text-xs text-(--text-secondary)">{episode.derivatives?.package_dir || '当前成片暂无已通过的派生物'}</p>
          <SecondaryButton disabled={sending || !episode.derivatives?.package_dir || !visible.length}
            onClick={() => submit(() => api.revealDerive(episode.name))}>
            <FolderOpen className="size-4" />在访达中显示
          </SecondaryButton>
        </div>
      )}
      {review && (
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-medium">{unreviewed} 份待审</h3>
          <SecondaryButton size="sm" onClick={() => onSelect('derive_package')}>查看发布包</SecondaryButton>
        </div>
      )}
      {review && !current.length && (
        <SecondaryButton onClick={() => onSelect('derive_source')}>去设置并生成派生物</SecondaryButton>
      )}
      {visible.length > 0 && (
        <div className="grid grid-cols-2 items-start gap-x-3 gap-y-5 max-[420px]:grid-cols-1">
          {visible.map(item => (
            <ReviewItem key={item.id} item={item} busy={busy}
              review={(status, comment) => submit(
                () => api.reviewDerive(episode.name, { item_id: item.id, status, comment }),
                status === 'approved' ? '已通过并加入发布包' : '已退回，可单独重跑'
              )}
              rerun={() => run({ item_id: item.id })} />
          ))}
        </div>
      )}
    </>
  );
}
