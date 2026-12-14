import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Activity, Flag, Pause, Play, RefreshCw } from 'lucide-react';
import type { EpisodeDetail, TelemetrySpeedSeriesResponse } from '../../types';
import { api, mediaUrl } from '../../api';
import { cn, Select } from '../ui';

function parseIsoEpochSec(iso?: string | null): number | null {
  if (!iso) return null;
  let s = String(iso).trim();
  if (!s) return null;
  if (s.includes(' ') && !s.includes('T')) s = s.replace(' ', 'T');
  // 与后端 _parse_iso_epoch 保持一致：无时区后缀按 UTC 解析，避免本地时区（如东八区）引入 28,800s 偏差
  if (!/([zZ]|[+-]\d{2}:?\d{2})$/.test(s)) {
    s = `${s}Z`;
  }
  const ms = Date.parse(s);
  return Number.isFinite(ms) ? ms / 1000 : null;
}

/**
 * Sync-candidate marker. The three event kinds differ by shape (circle = start,
 * square = brake stop, diamond = sharp slow-down), not by state colour, and the
 * candidate chips below the chart repeat the same shape as the legend.
 */
function EventMark({ kind, cx, cy }: { kind: string; cx: number; cy: number }) {
  const common = { fill: 'var(--text-primary)', stroke: 'var(--surface-0)', strokeWidth: 1.2 };
  if (kind === 'start_accel') return <circle cx={cx} cy={cy} r={4} {...common} />;
  if (kind === 'stop_brake') return <rect x={cx - 3.5} y={cy - 3.5} width={7} height={7} rx={1} {...common} />;
  return <path d={`M ${cx} ${cy - 4.5} L ${cx + 4.5} ${cy} L ${cx} ${cy + 4.5} L ${cx - 4.5} ${cy} Z`} {...common} />;
}

export function VisualHudSyncWidget({
  episode,
  onMarkEvent,
  onToast,
}: {
  episode: EpisodeDetail;
  onMarkEvent: (
    slotIndex: 0 | 1,
    payload: {
      clip_filename: string;
      video_t_sec: number;
      estimated_offset_sec: number | null;
      telemetry_t_sec: number | null;
      event_type?: string;
    }
  ) => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const clips = episode.media_inventory?.clips || [];
  const hasTelemetry = Boolean(episode.telemetry_summary || episode.telemetry_file);

  const [selectedClip, setSelectedClip] = useState<string>('');
  const [videoSrc, setVideoSrc] = useState<string>('');
  const [usingProxy, setUsingProxy] = useState(false);
  const [proxyBusy, setProxyBusy] = useState(false);
  const [videoError, setVideoError] = useState<string | null>(null);
  const [videoTime, setVideoTime] = useState(0);
  const [videoDur, setVideoDur] = useState(0);
  const [playing, setPlaying] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const clipReqSeqRef = useRef(0);

  const [seriesData, setSeriesData] = useState<TelemetrySpeedSeriesResponse | null>(null);
  const [seriesLoading, setSeriesLoading] = useState(false);
  const [seriesError, setSeriesError] = useState<string | null>(null);
  const [selectedTelSec, setSelectedTelSec] = useState<number>(0);
  const [selectedEventType, setSelectedEventType] = useState<string | undefined>(undefined);
  const svgRef = useRef<SVGSVGElement | null>(null);

  useEffect(() => {
    if (clips.length > 0) {
      setSelectedClip((prev) => (clips.some((c: any) => c.filename === prev) ? prev : String(clips[0].filename)));
    } else {
      setSelectedClip('');
    }
  }, [episode.name, clips.length]);

  useEffect(() => {
    clipReqSeqRef.current += 1;
    setProxyBusy(false);
    setVideoError(null);
    if (!selectedClip) {
      setVideoSrc('');
      return;
    }
    setVideoSrc(api.rawClipUrl(episode.name, selectedClip));
    setUsingProxy(false);
    setVideoTime(0);
    setVideoDur(0);
    setPlaying(false);
  }, [episode.name, selectedClip]);

  const loadSeries = async () => {
    if (!hasTelemetry) {
      setSeriesData(null);
      return;
    }
    setSeriesLoading(true);
    setSeriesError(null);
    try {
      const res = await api.getTelemetrySpeedSeries(episode.name, 360);
      setSeriesData(res);
      const firstCand = res.sync_candidates?.[0];
      if (firstCand) {
        setSelectedTelSec(firstCand.t_rel_sec);
        setSelectedEventType(
          firstCand.event_type === 'start_accel'
            ? 'start_moving'
            : firstCand.event_type === 'stop_brake'
            ? 'brake_stop'
            : 'corner_decel'
        );
      } else if (res.series.length > 0) {
        setSelectedTelSec(res.series[Math.min(1, res.series.length - 1)].t_rel_sec);
      }
    } catch (e: any) {
      setSeriesData(null);
      setSeriesError(e?.message || '无法加载遥测速度曲线');
    } finally {
      setSeriesLoading(false);
    }
  };

  useEffect(() => {
    void loadSeries();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [episode.name, episode.telemetry_file, episode.telemetry_summary?.analyzed_at]);

  const handleVideoError = async () => {
    if (!selectedClip || proxyBusy) return;
    if (usingProxy) {
      const msg = '兼容代理视频也无法解码播放，请检查该原片是否损坏';
      setVideoError(msg);
      onToast(msg, 'err');
      return;
    }
    const reqSeq = clipReqSeqRef.current;
    const targetClip = selectedClip;
    setProxyBusy(true);
    setVideoError(null);
    try {
      const r = await api.makeRawClipProxy(episode.name, targetClip);
      if (clipReqSeqRef.current !== reqSeq) return;
      setVideoSrc(mediaUrl(r.rel_path));
      setUsingProxy(true);
    } catch (e: any) {
      if (clipReqSeqRef.current !== reqSeq) return;
      const msg = `无法播放原片或生成代理：${e.message}`;
      setVideoError(msg);
      onToast(msg, 'err');
    } finally {
      if (clipReqSeqRef.current === reqSeq) {
        setProxyBusy(false);
      }
    }
  };

  const nudgeVideo = (delta: number) => {
    const v = videoRef.current;
    if (!v) return;
    v.pause();
    const maxT = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : Math.max(videoDur, videoTime + 10);
    const next = Math.max(0, Math.min(maxT, Math.round((v.currentTime + delta) * 100) / 100));
    v.currentTime = next;
    setVideoTime(next);
  };

  const toggleVideoPlay = () => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) void v.play().catch(() => {});
    else v.pause();
  };

  const points = seriesData?.series || [];
  const minRelSec = points.length ? Number(points[0].t_rel_sec || 0) : 0;
  const maxRelSec = points.length
    ? Math.max(minRelSec + 1, Number(points[points.length - 1].t_rel_sec || 0))
    : Math.max(1, seriesData?.duration_sec || 1);
  const relSpan = Math.max(1, maxRelSec - minRelSec);
  const maxSpeed = Math.max(20, seriesData?.max_speed_kmh || 40);

  const svgW = 360;
  const svgH = 118;
  const padL = 26;
  const padR = 8;
  const padT = 10;
  const padB = 18;
  const plotW = svgW - padL - padR;
  const plotH = svgH - padT - padB;

  const xForRelSec = (t: number) => padL + Math.min(1, Math.max(0, (t - minRelSec) / relSpan)) * plotW;

  const { linePath, areaPath } = useMemo(() => {
    if (points.length < 2) return { linePath: '', areaPath: '' };
    const coords = points.map((p) => {
      const x = padL + Math.min(1, Math.max(0, (p.t_rel_sec - minRelSec) / relSpan)) * plotW;
      const y = padT + plotH - (Math.min(maxSpeed, Math.max(0, p.speed_kmh)) / maxSpeed) * plotH;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    const lp = `M${coords.join(' L')}`;
    const ap = `${lp} L${(padL + plotW).toFixed(1)},${(padT + plotH).toFixed(1)} L${padL.toFixed(1)},${(padT + plotH).toFixed(1)} Z`;
    return { linePath: lp, areaPath: ap };
  }, [points, minRelSec, relSpan, maxSpeed, plotW, plotH]);

  const selectedPoint = useMemo(() => {
    if (!points.length) return null;
    let best = points[0];
    let bestDiff = Math.abs(points[0].t_rel_sec - selectedTelSec);
    for (let i = 1; i < points.length; i++) {
      const d = Math.abs(points[i].t_rel_sec - selectedTelSec);
      if (d < bestDiff) {
        best = points[i];
        bestDiff = d;
      }
    }
    return best;
  }, [points, selectedTelSec]);

  const cursorX = xForRelSec(selectedTelSec);

  const pickTelFromClientX = (clientX: number) => {
    const svg = svgRef.current;
    if (!svg || !points.length) return;
    const rect = svg.getBoundingClientRect();
    const relX = ((clientX - rect.left) / rect.width) * svgW;
    const frac = Math.min(1, Math.max(0, (relX - padL) / plotW));
    setSelectedTelSec(Math.round((minRelSec + frac * relSpan) * 10) / 10);
    setSelectedEventType(undefined);
  };

  const activeClipMeta = clips.find((c: any) => c.filename === selectedClip);
  const computeEstimatedOffset = (): number | null => {
    if (!seriesData || !points.length) return null;
    const clipEpoch = parseIsoEpochSec(activeClipMeta?.creation_time);
    const telStartEpoch =
      typeof seriesData.start_epoch_sec === 'number'
        ? seriesData.start_epoch_sec
        : parseIsoEpochSec(seriesData.start_utc);
    if (clipEpoch !== null && telStartEpoch !== null) {
      return Math.round((selectedTelSec - (clipEpoch - telStartEpoch + videoTime)) * 100) / 100;
    }
    return Math.round((selectedTelSec - videoTime) * 100) / 100;
  };

  const estimatedOffset = computeEstimatedOffset();

  if (clips.length === 0) return null;

  return (
    <details className="rounded-lg border border-(--accent-orange)/30 bg-(--accent-orange)/[0.04] p-2.5 text-xs" open={Boolean(hasTelemetry && !episode.hud_sync?.verified)}>
      <summary className="flex items-center justify-between gap-2 cursor-pointer select-none list-none">
        <span className="inline-flex items-center gap-1.5 font-medium text-(--accent-orange-text)">
          <Activity className="size-3.5 shrink-0" />
          <span>可视化联动对表器（原片逐帧 + GPS 速度曲线）</span>
        </span>
        <span className="text-micro text-[var(--text-muted)]">展开 / 收起</span>
      </summary>

      <div className="mt-2.5 space-y-2.5 border-t border-[var(--border-subtle)] pt-2.5">
        {/* Left/Top: Raw Clip Frame Scrubber */}
        <div className="space-y-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)] p-2">
          <div className="flex items-center justify-between gap-1.5">
            <Select
              aria-label="选择对表原片"
              value={selectedClip}
              onChange={(e) => setSelectedClip(e.target.value)}
              className="min-w-0 flex-1 font-mono truncate"
            >
              {clips.map((c: any) => (
                <option key={c.filename} value={c.filename}>
                  {c.rel_path || c.filename} ({Number(c.duration_sec || 0).toFixed(1)}s)
                </option>
              ))}
            </Select>
            <span className="tabular-nums font-mono text-micro text-[var(--text-primary)] shrink-0">
              t = {videoTime.toFixed(2)}s
            </span>
          </div>

          <div className="relative overflow-hidden rounded-md bg-black">
            {videoSrc && (
              <video
                ref={videoRef}
                src={videoSrc}
                playsInline
                preload="metadata"
                onError={handleVideoError}
                onPlay={() => setPlaying(true)}
                onPause={() => setPlaying(false)}
                onLoadedMetadata={(e) => {
                  if (e.currentTarget.videoWidth === 0) {
                    void handleVideoError();
                    return;
                  }
                  setVideoDur(e.currentTarget.duration || 0);
                }}
                onTimeUpdate={(e) => setVideoTime(e.currentTarget.currentTime)}
                className="w-full aspect-video object-contain bg-black"
              />
            )}
            {proxyBusy && (
              <div className="absolute inset-0 grid place-items-center bg-black/70 text-micro text-white/85">
                正在生成兼容 H.264 预览代理…
              </div>
            )}
            {videoError && !proxyBusy && (
              <div className="absolute inset-0 grid place-items-center bg-black/80 px-3 text-center text-micro text-(--accent-rose-text)">
                {videoError}
              </div>
            )}
          </div>

          <div className="flex items-center gap-1.5">
            <input
              type="range"
              aria-label="原片播放进度"
              min={0}
              max={Math.max(0.1, videoDur || Number(activeClipMeta?.duration_sec || 10))}
              step={0.05}
              value={Math.min(videoTime, Math.max(0.1, videoDur || Number(activeClipMeta?.duration_sec || 10)))}
              onChange={(e) => {
                const next = Number(e.target.value);
                if (videoRef.current) videoRef.current.currentTime = next;
                setVideoTime(next);
              }}
              className="min-w-0 flex-1 accent-[var(--accent-orange)] cursor-pointer"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-1 text-micro">
            <div className="flex items-center gap-1">
              {[
                [-1.0, '-1s'],
                [-0.1, '-0.1s'],
              ].map(([d, label]) => (
                <button
                  key={String(label)}
                  type="button"
                  onClick={() => nudgeVideo(Number(d))}
                  className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 py-0.5 tabular-nums hover:border-[var(--border-strong)] cursor-pointer"
                >
                  {label}
                </button>
              ))}
              <button
                type="button"
                onClick={toggleVideoPlay}
                aria-label={playing ? '暂停对表视频' : '播放对表视频'}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-3)] hover:border-[var(--border-strong)] px-2 py-0.5 font-medium text-[var(--text-primary)] cursor-pointer"
              >
                {playing ? <Pause className="size-3" /> : <Play className="size-3 fill-current" />}
                {playing ? '暂停' : '播放'}
              </button>
              {[
                [0.1, '+0.1s'],
                [1.0, '+1s'],
              ].map(([d, label]) => (
                <button
                  key={String(label)}
                  type="button"
                  onClick={() => nudgeVideo(Number(d))}
                  className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 py-0.5 tabular-nums hover:border-[var(--border-strong)] cursor-pointer"
                >
                  {label}
                </button>
              ))}
            </div>
            <span className="text-[var(--text-muted)]">{usingProxy ? '代理流' : '原片流'}</span>
          </div>
        </div>

        {/* Right/Bottom: Interactive GPS Speed Curve SVG */}
        <div className="space-y-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)] p-2">
          <div className="flex items-center justify-between gap-2 text-micro">
            <span className="font-medium text-[var(--text-secondary)]">GPS 速度曲线（点击定位拐点）</span>
            <button
              type="button"
              disabled={seriesLoading}
              onClick={() => void loadSeries()}
              className="inline-flex items-center gap-1 text-(--accent-orange-text) hover:underline disabled:opacity-50 cursor-pointer"
            >
              <RefreshCw className={cn('size-2.5', seriesLoading && 'animate-spin')} />
              刷新曲线
            </button>
          </div>

          {points.length >= 2 ? (
            <>
              <svg
                ref={svgRef}
                viewBox={`0 0 ${svgW} ${svgH}`}
                role="img"
                aria-label="GPS 速度变化曲线，点击选择时间点"
                onClick={(e) => pickTelFromClientX(e.clientX)}
                onMouseMove={(e) => {
                  if (e.buttons === 1) pickTelFromClientX(e.clientX);
                }}
                className="w-full h-28 rounded-md bg-[var(--surface-0)] cursor-crosshair select-none"
              >
                <defs>
                  <linearGradient id="vcSpeedFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="var(--data-speed)" stopOpacity="0.35" />
                    <stop offset="100%" stopColor="var(--data-speed)" stopOpacity="0.02" />
                  </linearGradient>
                </defs>
                {/* Horizontal grid lines */}
                {[0, 0.5, 1].map((frac) => {
                  const y = padT + plotH * (1 - frac);
                  const spdVal = Math.round(maxSpeed * frac);
                  return (
                    <g key={frac}>
                      <line x1={padL} y1={y} x2={svgW - padR} y2={y} stroke="var(--border-subtle)" strokeDasharray="2 3" />
                      <text x={padL - 4} y={y + 3} textAnchor="end" fontSize="11" fill="var(--text-muted)">
                        {spdVal}
                      </text>
                    </g>
                  );
                })}
                <path d={areaPath} fill="url(#vcSpeedFill)" />
                <path d={linePath} fill="none" stroke="var(--data-speed)" strokeWidth="1.6" />

                {/* Inflection candidates (start_accel / stop_brake / sharp_decel) */}
                {(seriesData?.sync_candidates || []).map((cand, idx) => {
                  const cx = xForRelSec(cand.t_rel_sec);
                  const cy =
                    padT +
                    plotH -
                    (Math.min(maxSpeed, Math.max(0, cand.speed_at_event_kmh ?? 0)) / maxSpeed) * plotH;
                  return (
                    <g
                      key={`${cand.event_type}-${idx}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedTelSec(cand.t_rel_sec);
                        setSelectedEventType(
                          cand.event_type === 'start_accel'
                            ? 'start_moving'
                            : cand.event_type === 'stop_brake'
                            ? 'brake_stop'
                            : 'corner_decel'
                        );
                      }}
                      className="cursor-pointer"
                    >
                      <title>{`${cand.description || cand.event_type} @ ${cand.t_rel_sec}s`}</title>
                      <EventMark kind={cand.event_type} cx={cx} cy={cy} />
                    </g>
                  );
                })}

                {/* Active cursor line */}
                <line x1={cursorX} y1={padT} x2={cursorX} y2={padT + plotH} stroke="var(--accent-orange)" strokeWidth="1.4" />
                <text x={padL} y={svgH - 4} fontSize="11" fill="var(--text-muted)">
                  {Math.round(minRelSec)}s
                </text>
                <text x={svgW - padR} y={svgH - 4} textAnchor="end" fontSize="11" fill="var(--text-muted)">
                  {Math.round(maxRelSec)}s
                </text>
              </svg>

              <div className="flex flex-wrap items-center justify-between gap-1 text-micro tabular-nums text-[var(--text-secondary)]">
                <span>
                  遥测 <strong className="text-(--accent-orange-text)">{selectedTelSec.toFixed(1)}s</strong>
                  {selectedPoint && (
                    <>
                      {' '}· 速度 <strong className="text-(--data-speed)">{selectedPoint.speed_kmh.toFixed(1)} km/h</strong>
                      {' '}· 坡度 {selectedPoint.grade_pct >= 0 ? '+' : ''}{selectedPoint.grade_pct.toFixed(1)}%
                    </>
                  )}
                </span>
                {estimatedOffset !== null && (
                  <span className="font-mono text-(--accent-emerald-text)">
                    估算 offset {estimatedOffset >= 0 ? '+' : ''}{estimatedOffset.toFixed(2)}s
                  </span>
                )}
              </div>

              {seriesData?.sync_candidates && seriesData.sync_candidates.length > 0 && (
                <div className="flex flex-wrap gap-1">
                  {seriesData.sync_candidates.slice(0, 6).map((c, idx) => (
                    <button
                      key={`${c.t_rel_sec}-${idx}`}
                      type="button"
                      onClick={() => {
                        setSelectedTelSec(c.t_rel_sec);
                        setSelectedEventType(
                          c.event_type === 'start_accel'
                            ? 'start_moving'
                            : c.event_type === 'stop_brake'
                            ? 'brake_stop'
                            : 'corner_decel'
                        );
                      }}
                      className="inline-flex items-center gap-1 rounded-full border border-[var(--border-default)] bg-(--text-primary)/5 px-1.5 py-0.5 text-micro tabular-nums text-[var(--text-primary)] hover:border-[var(--border-strong)] cursor-pointer transition"
                    >
                      <svg viewBox="0 0 10 10" className="size-2.5" aria-hidden="true">
                        <EventMark kind={c.event_type} cx={5} cy={5} />
                      </svg>
                      {c.event_type === 'start_accel' ? '起步' : c.event_type === 'stop_brake' ? '刹停' : '减速'} {c.t_rel_sec.toFixed(0)}s
                    </button>
                  ))}
                </div>
              )}
            </>
          ) : (
            <div className="rounded-md border border-dashed border-[var(--border-subtle)] py-4 text-center text-micro text-[var(--text-muted)]">
              {seriesLoading ? '加载遥测速度曲线中…' : seriesError || '请先点击上方「解析遥测」以加载 GPS 速度曲线'}
            </div>
          )}
        </div>

        {/* Mark Event 1 / Event 2 Buttons */}
        <div className="grid grid-cols-2 gap-1.5">
          <button
            type="button"
            disabled={!selectedClip}
            onClick={() =>
              onMarkEvent(0, {
                clip_filename: selectedClip,
                video_t_sec: Math.round(videoTime * 100) / 100,
                estimated_offset_sec: estimatedOffset,
                telemetry_t_sec: points.length ? selectedTelSec : null,
                event_type: selectedEventType,
              })
            }
            className="inline-flex items-center justify-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] text-[var(--text-primary)] hover:border-[var(--border-strong)] py-1.5 text-micro font-medium disabled:opacity-45 cursor-pointer"
          >
            <Flag className="size-3" />
            标记为事件点 1
          </button>
          <button
            type="button"
            disabled={!selectedClip}
            onClick={() =>
              onMarkEvent(1, {
                clip_filename: selectedClip,
                video_t_sec: Math.round(videoTime * 100) / 100,
                estimated_offset_sec: estimatedOffset,
                telemetry_t_sec: points.length ? selectedTelSec : null,
                event_type: selectedEventType,
              })
            }
            className="inline-flex items-center justify-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] text-[var(--text-primary)] hover:border-[var(--border-strong)] py-1.5 text-micro font-medium disabled:opacity-45 cursor-pointer"
          >
            <Flag className="size-3" />
            标记为事件点 2
          </button>
        </div>
      </div>
    </details>
  );
}
