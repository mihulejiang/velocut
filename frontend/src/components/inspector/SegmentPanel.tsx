import { useEffect, useState } from 'react';
import { Activity, Save } from 'lucide-react';
import { api, fmtTime } from '../../api';
import type { BgmTrack, EpisodeDetail, SegmentCandidates, SegmentRequest, SegmentSelection, SegmentStats } from '../../types';
import { SuggestionBox } from '../SuggestionBox';
import { cn, SecondaryButton, Select, SelectOptions, StatusPill } from '../ui';
import { SegmentProfile } from './SegmentProfile';

const demo = import.meta.env.VITE_DEMO === 'true';

interface PanelProps {
  episode: EpisodeDetail;
  bgmTracks: BgmTrack[];
  gate: boolean;
  onRefresh: () => Promise<void>;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
  onCalibrate: () => void;
  onOpenGate: () => void;
}

type Draft = Required<Omit<SegmentRequest, 'preview_only'>>;

function defaultName(stats: SegmentStats) {
  return `${stats.start_elevation_m.toFixed(0)} m → ${stats.end_elevation_m.toFixed(0)} m`;
}

function initialDraft({ candidates, profile }: SegmentCandidates, saved?: SegmentSelection | null): Draft {
  const candidate = candidates[0];
  const inBounds = saved && saved.start_t >= profile[0].t && saved.end_t <= profile[profile.length - 1].t;
  return {
    start_t: inBounds ? saved.start_t : candidate?.start_t ?? profile[0].t,
    end_t: inBounds ? saved.end_t : candidate?.end_t ?? profile[profile.length - 1].t,
    source: inBounds ? saved.source : candidate ? 'auto' : 'manual',
    excluded: inBounds ? saved.clips.filter(c => c.excluded).map(c => c.filename).sort() : [],
    name: saved && saved.name !== defaultName(saved.stats) ? saved.name : '',
    bgm_filename: saved?.bgm_filename ?? '',
  };
}

export function SegmentPanel(props: PanelProps) {
  const { episode, onCalibrate } = props;
  const [data, setData] = useState<SegmentCandidates>();
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setData(undefined);
    setError('');
    api.getSegmentCandidates(episode.name).then(result => {
      if (!active) return;
      const profile = result.profile;
      if (profile.length < 2 || profile[0].t >= profile[profile.length - 1].t) {
        setError('缺少连续的海拔数据，请核对遥测文件。');
      } else {
        setData(result);
      }
    }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [episode.name, episode.raw_dir, episode.telemetry_file, episode.hud_sync?.verified_at,
    episode.hud_sync?.source_id, episode.hud_sync?.offset_sec, episode.telemetry_summary?.analyzed_at,
    episode.freeframe_policy]);

  if (error) return (
    <div className="flex flex-col items-center gap-3 py-10 text-center">
      <Activity className="size-8 text-(--text-muted)" />
      <p role="alert" className="text-meta">{error}</p>
      <SecondaryButton onClick={onCalibrate}>前往体检与校时</SecondaryButton>
    </div>
  );
  if (!data) return <p className="anim-delayed-fade text-meta text-(--text-secondary)">读取赛段候选…</p>;
  return <SegmentEditor key={episode.name} {...props} data={data} />;
}

function SegmentEditor({ episode, data, bgmTracks, gate, onRefresh, onToast, onOpenGate }: PanelProps & {
  data: SegmentCandidates;
}) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<{ key: string; segment?: SegmentSelection; error?: string }>();
  const saved = episode.segment;
  const initial = initialDraft(data, saved);
  const value = draft ?? initial;
  const { source, start_t, end_t, excluded, bgm_filename, name } = value;
  const gate1 = episode.gates.gate_1_shotlist;
  const tracks = bgmTracks.filter(t => t.exists && t.license?.trim());
  const music = tracks.find(t => t.filename === bgm_filename);
  const noTrack = Boolean(bgm_filename && !music);
  const locked = demo || busy || Boolean(episode.active_run_id);
  const stale = !demo && saved && (saved.source_id !== episode.hud_sync?.source_id
    || saved.offset_sec !== episode.hud_sync?.offset_sec || saved.start_t !== initial.start_t || saved.end_t !== initial.end_t);
  const rangeChanged = start_t !== initial.start_t || end_t !== initial.end_t || source !== initial.source
    || JSON.stringify(excluded) !== JSON.stringify(initial.excluded);
  const dirty = !saved || stale || rangeChanged || name.trim() !== initial.name || bgm_filename !== initial.bgm_filename;
  // Edits to a name or music don't affect the profile, coverage or clipping.
  const previewKey = !demo && (!saved || stale || rangeChanged)
    ? JSON.stringify({ source, start_t, end_t, excluded }) : '';

  useEffect(() => {
    if (!previewKey) return;
    let active = true;
    const timer = window.setTimeout(() => {
      api.selectSegment(episode.name, { ...JSON.parse(previewKey), preview_only: true }).then(({ segment }) => {
        if (active) setPreview({ key: previewKey, segment });
      }).catch(err => {
        if (active) setPreview({ key: previewKey, error: err.message });
      });
    }, 120);
    return () => { active = false; window.clearTimeout(timer); };
  }, [episode.name, previewKey]);

  const current = previewKey === preview?.key ? preview : undefined;
  const pending = Boolean(previewKey && !current);
  const segment = previewKey ? current?.segment : saved;
  const stats = segment?.stats;
  const included = segment?.clips.filter(c => !c.excluded).length ?? 0;
  const canSave = !locked && dirty && !noTrack && included > 0;
  const canReview = !locked && !dirty && !noTrack && included > 0 && Boolean(saved?.shotlist_sha256);
  const update = (patch: Partial<Draft>) => setDraft({ ...value, ...patch });

  async function save() {
    if (!canSave) return;
    setBusy(true);
    try {
      await api.selectSegment(episode.name, value);
      await onRefresh();
      setDraft(null);
      onToast('赛段和分镜已保存，请核对后批准', 'ok');
      if (!gate) onOpenGate();
    } catch (err) {
      onToast((err as Error).message, 'err');
    } finally {
      setBusy(false);
    }
  }

  async function review(status: 'approved' | 'revision_requested', comment: string) {
    if (!canReview) throw new Error('请先保存并核对赛段');
    setBusy(true);
    try {
      await api.updateGate(episode.name, 'gate_1_shotlist', { status, comment, version: saved?.shotlist_sha256 });
      await onRefresh();
      onToast(status === 'approved' ? '赛段与入选片段已批准，可渲染预览' : '已退回赛段并记录意见', 'ok');
    } catch (err) {
      onToast((err as Error).message, 'err');
      throw err;
    } finally {
      setBusy(false);
    }
  }

  const metrics = [
    ['距离', stats?.distance_km.toFixed(3), 'km'],
    ['爬升', stats?.ascent_m.toFixed(1), 'm'],
    ['均坡', stats?.avg_grade_pct.toFixed(1), '%'],
    ['用时', fmtTime(end_t - start_t), ''],
  ];

  return (
    <>
      <section className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <StatusPill status={dirty ? 'waiting_gate' : gate1.status} label={dirty ? '待保存' : undefined} />
            <span className="truncate text-meta text-(--text-secondary)">{source === 'auto' ? '自动候选' : '手动范围'}</span>
          </div>
          {!demo && dirty && (
            <div className="flex shrink-0 items-center gap-2">
              {draft && <SecondaryButton size="sm" disabled={locked} onClick={() => setDraft(null)}>还原</SecondaryButton>}
              <SecondaryButton disabled={!canSave} onClick={save}>
                <Save className="size-3.5" />{busy ? '保存中…' : gate ? '保存分镜' : '保存并审阅'}
              </SecondaryButton>
            </div>
          )}
          {!gate && !dirty && <SecondaryButton onClick={onOpenGate}>审阅赛段</SecondaryButton>}
        </div>
        <dl className="grid grid-cols-4 gap-2 tabular-nums" aria-busy={pending}>
          {metrics.map(([label, number, unit]) => (
            <div key={label} className="min-w-0">
              <dt className="text-xs text-(--text-secondary)">{label}</dt>
              <dd className="mt-1 truncate text-metric font-medium" title={number && `${number} ${unit}`}>
                {number ?? '—'} <span className="text-xs font-normal text-(--text-muted)">{number && unit}</span>
              </dd>
            </div>
          ))}
        </dl>
        <label className="flex items-center gap-3 text-meta">
          <span className="text-(--text-secondary)">赛段名</span>
          <input value={name} maxLength={40} disabled={locked} onChange={e => update({ name: e.target.value })}
            placeholder={stats ? defaultName(stats) : '默认使用起止海拔'}
            className="h-[30px] min-w-0 flex-1 rounded-lg border border-(--border-default) bg-(--surface-1) px-2 placeholder:text-(--text-muted) focus-visible:outline-(--accent-orange)" />
        </label>
      </section>

      <SegmentProfile profile={data.profile} range={{ start_t, end_t, source }} disabled={locked} onChange={update} />

      <section className="space-y-1.5">
        <h3 className="text-sm font-medium">爬坡候选 · {data.candidates.length}</h3>
        {!data.candidates.length && <p className="text-xs text-(--text-secondary)">未识别到持续爬坡，可拖动手柄自定范围。</p>}
        <div className="studio-scroll max-h-28 space-y-1 overflow-y-auto">
          {data.candidates.map(({ start_t: a, end_t: b, stats: s }, index) => {
            const selected = source === 'auto' && a === start_t && b === end_t;
            return (
              <button key={a} type="button" disabled={locked} aria-pressed={selected}
                onClick={() => update({ source: 'auto', start_t: a, end_t: b })}
                className={cn('flex w-full flex-wrap items-center justify-between gap-1 rounded-lg border px-2.5 py-1.5 text-meta tabular-nums enabled:cursor-pointer',
                  selected ? 'border-(--accent-orange) bg-(--accent-orange)/10' : 'border-(--border-subtle) enabled:hover:border-(--border-strong)')}>
                <span>{index + 1} · {fmtTime(a)}–{fmtTime(b)}</span>
                <span className="text-xs text-(--text-secondary)">{s.distance_km.toFixed(3)} km · ↑{s.ascent_m.toFixed(1)} m · {s.avg_grade_pct.toFixed(1)}% · {fmtTime(b - a)}</span>
              </button>
            );
          })}
        </div>
      </section>

      <section className="space-y-2" aria-busy={pending}>
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-medium">入选片段 {segment && `· ${included} / ${segment.clips.length}`}</h3>
          <span aria-live="polite" className="text-meta tabular-nums">
            {segment ? <>素材覆盖 <span className="text-metric font-medium">{(segment.coverage_ratio * 100).toFixed(1)}</span> %</> :
              pending && <span className="anim-delayed-fade text-(--text-secondary)">重算中…</span>}
          </span>
        </div>
        {current?.error && <p role="alert" className="text-meta text-(--accent-amber-text)">{current.error}</p>}
        {segment && !included && (
          <p className="text-meta text-(--accent-amber-text)">未选中任何片段，请调整赛段范围或勾选片段。</p>
        )}
        <div className="studio-scroll max-h-44 divide-y divide-(--border-subtle) overflow-y-auto">
          {(segment ?? (pending ? preview?.segment ?? saved : null))?.clips.map(c => (
            <label key={c.filename} className="flex min-h-9 items-center gap-2 text-meta tabular-nums">
              <input type="checkbox" disabled={locked || pending} checked={!excluded.includes(c.filename)}
                onChange={e => update({ excluded: e.target.checked ? excluded.filter(f => f !== c.filename) : [...excluded, c.filename].sort() })} />
              <span className="text-xs text-(--text-secondary)" title="遥测起点">{fmtTime(c.tel_start_t)}</span>
              <span className={cn('min-w-0 flex-1 truncate', excluded.includes(c.filename) && 'text-(--text-muted) line-through')}
                title={c.filename}>{c.filename}</span>
              <span className="text-xs text-(--text-secondary)" title="原片入点与出点">{fmtTime(c.start_sec)}–{fmtTime(c.end_sec)}</span>
            </label>
          ))}
        </div>
        <p className="text-xs text-(--text-muted)">按遥测时间排列，右侧为原片入出点。空档硬切，进度随之跳进。</p>
      </section>

      <section className="space-y-1.5">
        <label className="flex items-center gap-3 text-meta">
          <span className="text-(--text-secondary)">配乐</span>
          <Select value={bgm_filename} disabled={locked} className="min-w-0 flex-1"
            onChange={e => update({ bgm_filename: e.target.value })}>
            <option value="">仅原声</option>
            {noTrack && <option disabled value={bgm_filename}>{bgm_filename} · 已不可用</option>}
            <SelectOptions items={tracks} getValue={t => t.filename} getGroup={t => t.scene_name}
              getLabel={t => `低音量 · ${t.title || t.filename} · ${t.artist || t.license}`} />
          </Select>
        </label>
        {music && <p className="text-xs text-(--text-secondary)">{music.artist} · {music.license}</p>}
        {noTrack && <p className="text-xs text-(--accent-amber-text)">曲目文件或许可缺失，请另选曲目或使用原声。</p>}
      </section>

      {saved && dirty && <p className="text-meta text-(--accent-amber-text)">
        {stale ? '校时或素材已变化，' : ''}保存后需重新审批赛段与预览。
      </p>}
      {gate && !demo && (
        <SuggestionBox episodeName={episode.name} gateLabel="闸门 1" gate={gate1}
          approveLabel="批准赛段与分镜" defaultApproveComment="赛段与入选片段已核对"
          reviewDisabled={!canReview} approveDisabledTitle="请先保存并核对当前赛段、片段和配乐"
          onApprove={comment => review('approved', comment)}
          onReject={comment => review('revision_requested', comment)} />
      )}
    </>
  );
}
