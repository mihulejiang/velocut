import React, { forwardRef, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react';
import { Clapperboard, Loader2, VideoOff } from 'lucide-react';
import { api, mediaUrl } from '../api';
import { shotAt, transitionSec, type DraftShot } from '../draft';

export interface DraftPlayerHandle {
  play: () => void;
  pause: () => void;
  toggle: () => void;
  seek: (t: number) => void;
}

type SlotState = { shotIdx: number; src: string };

const DRIFT_TOLERANCE = 0.25;
const SOURCE_VOLUME = 0.15; // ride sound sits under the music, as in the mix

/**
 * Plays the AI's draft cut straight from the source clips: the shotlist's
 * in/out points in order, with the music on one shared clock. Nothing is
 * rendered; grading, HUD and intro/outro cards only exist in an export.
 */
export const DraftPlayer = forwardRef<
  DraftPlayerHandle,
  {
    episodeName: string;
    shots: DraftShot[];
    total: number;
    bgmUrl?: string;
    bgmStartSec?: number;
    onTime: (t: number) => void;
    /** Every animation frame while time moves (for the playhead; no React state). */
    onFrame?: (t: number) => void;
    onPlayingChange: (playing: boolean) => void;
    /** Offered when the draft can't play, to watch the latest export instead. */
    onShowExport?: () => void;
    /** A frame of the current shot (contact-sheet tile, 140px high): the poster while the clip
     *  loads, and blurred behind the empty / missing states. */
    backdrop?: React.CSSProperties | null;
    /** Offered when there is no draft yet: takes the user to where the shotlist is made. */
    onCreateDraft?: () => void;
  }
>(function DraftPlayer({ episodeName, shots, total, bgmUrl, bgmStartSec = 0, onTime, onFrame, onPlayingChange, onShowExport, backdrop, onCreateDraft }, ref) {
  // The poster is the 140px tile scaled to the player's height (DESIGN.md · Layout: no black block while loading).
  const rootRef = useRef<HTMLDivElement | null>(null);
  const [boxH, setBoxH] = useState(0);
  useEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setBoxH(entry.contentRect.height));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const videoRefs = [useRef<HTMLVideoElement | null>(null), useRef<HTMLVideoElement | null>(null)];
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [slots, setSlots] = useState<[SlotState | null, SlotState | null]>([null, null]);
  const [active, setActive] = useState(0);
  const [fadeSec, setFadeSec] = useState(0);
  const [status, setStatus] = useState<'ok' | 'buffering' | 'proxy' | 'missing'>('ok');

  const tRef = useRef(0);
  const playingRef = useRef(false);
  const clockRef = useRef({ perf: 0, t: 0 });
  const activeRef = useRef(0);
  const slotsRef = useRef<[SlotState | null, SlotState | null]>([null, null]);
  const srcCache = useRef<Record<string, string>>({});
  const proxyTried = useRef<Set<string>>(new Set());
  const proxyInflightRef = useRef<Map<string, Promise<string>>>(new Map());
  const genRef = useRef(0);
  const lastReport = useRef(0);

  const srcFor = useCallback(
    (file: string) => srcCache.current[file] || api.rawClipUrl(episodeName, file),
    [episodeName]
  );

  const setSlot = (slot: number, value: SlotState | null) => {
    const next: [SlotState | null, SlotState | null] = [...slotsRef.current] as any;
    next[slot] = value;
    slotsRef.current = next;
    setSlots(next);
  };

  const applyShotAudio = (v: HTMLVideoElement | null, shot: DraftShot | undefined) => {
    if (!v) return;
    if (shot?.mute) {
      v.muted = true;
      v.volume = 0;
      return;
    }
    v.muted = false;
    const db = typeof shot?.volume_db === 'number' && Number.isFinite(shot.volume_db) ? shot.volume_db : 0;
    const gain = Math.pow(10, db / 20);
    v.volume = Math.min(1, Math.max(0, SOURCE_VOLUME * gain));
  };

  /** Put a shot into a slot, positioned `offset` seconds into the shot. */
  const loadInto = useCallback(
    (slot: number, shot: DraftShot, offset: number) => {
      const v = videoRefs[slot].current;
      const src = srcFor(shot.filename);
      const target = shot.start_sec + Math.max(0, offset);
      applyShotAudio(v, shot);
      if (slotsRef.current[slot]?.src !== src) {
        setSlot(slot, { shotIdx: shot.idx, src });
        if (v) {
          v.src = src;
          v.dataset.seekTo = String(target);
        }
      } else {
        setSlot(slot, { shotIdx: shot.idx, src });
        // A scrub may land in the same file again before loadedmetadata. Keep only the latest seek.
        if (v && v.readyState === 0) v.dataset.seekTo = String(target);
        else if (v && Math.abs(v.currentTime - target) > 0.04) v.currentTime = target;
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [srcFor]
  );

  const activate = (slot: number, shot: DraftShot) => {
    activeRef.current = slot;
    setActive(slot);
    setFadeSec(transitionSec(shot.transition_in));
    applyShotAudio(videoRefs[slot].current, shot);
    const other = videoRefs[1 - slot].current;
    other?.pause();
  };

  const preloadNext = (fromShot: DraftShot) => {
    const next = shots[fromShot.idx + 1];
    if (next) loadInto(1 - activeRef.current, next, 0);
  };

  const showAt = useCallback(
    (t: number) => {
      const shot = shotAt(shots, t);
      if (!shot) return;
      const slot = activeRef.current;
      loadInto(slot, shot, t - shot.tIn);
      activate(slot, shot);
      preloadNext(shot);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [shots, loadInto]
  );

  const report = (t: number, force = false) => {
    onFrame?.(t);
    const now = performance.now();
    if (force || now - lastReport.current > 90) {
      lastReport.current = now;
      onTime(t);
    }
  };

  const pause = useCallback(() => {
    playingRef.current = false;
    videoRefs.forEach((r) => r.current?.pause());
    audioRef.current?.pause();
    onPlayingChange(false);
    report(tRef.current, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [onPlayingChange]);

  const play = useCallback(() => {
    if (!shots.length || status === 'missing') return;
    if (tRef.current >= total - 0.05) {
      tRef.current = 0;
      showAt(0);
    }
    playingRef.current = true;
    clockRef.current = { perf: performance.now(), t: tRef.current };
    void videoRefs[activeRef.current].current?.play().catch(() => {});
    const a = audioRef.current;
    if (a) {
      a.currentTime = bgmStartSec + tRef.current;
      void a.play().catch(() => {});
    }
    onPlayingChange(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shots.length, status, total, bgmStartSec, showAt, onPlayingChange]);

  const seek = useCallback(
    (t: number) => {
      const clamped = Math.max(0, Math.min(total, t));
      tRef.current = clamped;
      clockRef.current = { perf: performance.now(), t: clamped };
      showAt(clamped);
      if (audioRef.current) audioRef.current.currentTime = bgmStartSec + clamped;
      if (playingRef.current) void videoRefs[activeRef.current].current?.play().catch(() => {});
      report(clamped, true);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [total, bgmStartSec, showAt]
  );

  useImperativeHandle(ref, () => ({
    play,
    pause,
    toggle: () => (playingRef.current ? pause() : play()),
    seek,
  }));

  const structSig = useMemo(
    () =>
      shots
        .map((s) => `${s.shot_id}|${s.filename}|${s.start_sec}|${s.end_sec}|${s.tIn}|${s.tOut}|${s.transition_in || ''}`)
        .join(';'),
    [shots]
  );

  const audioSig = useMemo(
    () => shots.map((s) => `${s.mute ? 1 : 0}:${typeof s.volume_db === 'number' ? s.volume_db : 0}`).join(','),
    [shots]
  );

  // Episode changed: drop proxy cache & inflight handles.
  useEffect(() => {
    genRef.current += 1;
    proxyInflightRef.current.clear();
    proxyTried.current = new Set();
    srcCache.current = {};
    setStatus('ok');
  }, [episodeName]);

  // Shotlist structure changed (order / trim / split): reload slots without clearing proxy cache.
  useEffect(() => {
    setStatus('ok');
    slotsRef.current = [null, null];
    setSlots([null, null]);
    if (shots.length) showAt(Math.min(tRef.current, total));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [episodeName, structSig]);

  // Audio-only change (per-shot mute / volume_db): adjust gain in place without black flash or reload.
  useEffect(() => {
    for (const slot of [0, 1] as const) {
      const s = slotsRef.current[slot];
      const shot = s ? shots[s.shotIdx] : undefined;
      if (shot) applyShotAudio(videoRefs[slot].current, shot);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [audioSig]);

  // One clock drives everything; video and music are nudged back when they drift.
  useEffect(() => {
    let raf = 0;
    const tick = () => {
      raf = requestAnimationFrame(tick);
      if (!playingRef.current) return;
      const v = videoRefs[activeRef.current].current;
      const now = performance.now();
      if (v && v.readyState < 3) {
        // Hold the clock while the clip buffers so picture and music stay together.
        clockRef.current = { perf: now, t: tRef.current };
        audioRef.current?.pause();
        if (status === 'ok') setStatus('buffering');
        return;
      }
      if (status === 'buffering') {
        setStatus('ok');
        void audioRef.current?.play().catch(() => {});
      }
      // The music is the master clock while it plays, so cuts land on its beats;
      // otherwise (no music, or past its end) a wall clock carries on from the same point.
      const a = audioRef.current;
      const t =
        a && !a.paused && !a.ended && a.readyState >= 3
          ? a.currentTime - bgmStartSec
          : clockRef.current.t + (now - clockRef.current.perf) / 1000;
      clockRef.current = { perf: now, t };
      if (t >= total) {
        tRef.current = total;
        pause();
        return;
      }
      tRef.current = t;
      const shot = shotAt(shots, t);
      if (!shot) return;
      const slot = activeRef.current;
      if (slotsRef.current[slot]?.shotIdx !== shot.idx) {
        const other = 1 - slot;
        if (slotsRef.current[other]?.shotIdx !== shot.idx) loadInto(other, shot, t - shot.tIn);
        activate(other, shot);
        const nv = videoRefs[other].current;
        if (nv) void nv.play().catch(() => {});
        preloadNext(shot);
      } else if (v) {
        const expected = shot.start_sec + (t - shot.tIn);
        if (Math.abs(v.currentTime - expected) > DRIFT_TOLERANCE) v.currentTime = expected;
        if (v.paused) void v.play().catch(() => {});
      }
      report(t);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shots, total, bgmStartSec, status, loadInto, pause]);

  const onVideoError = async (slot: number) => {
    const gen = genRef.current;
    const s = slotsRef.current[slot];
    const shot = s ? shots[s.shotIdx] : undefined;
    if (!shot) return;
    const file = shot.filename;
    const isActiveSlot = slot === activeRef.current;

    let inflight = proxyInflightRef.current.get(file);
    if (!inflight) {
      if (proxyTried.current.has(file)) {
        if (isActiveSlot) {
          setStatus('missing');
          pause();
        }
        return;
      }
      proxyTried.current.add(file);
      inflight = api
        .makeRawClipProxy(episodeName, file)
        .then((r) => mediaUrl(r.rel_path))
        .finally(() => {
          if (genRef.current === gen) {
            proxyInflightRef.current.delete(file);
          }
        });
      proxyInflightRef.current.set(file, inflight);
    }

    // The browser can't decode this clip (e.g. some HEVC): make an H.264 preview proxy once.
    // Only show blocking status / pause if the currently visible active slot failed;
    // hidden preload slots build proxies silently in the background, and if the active slot
    // catches up to an inflight transcode it reuses the same Promise cleanly.
    if (isActiveSlot) setStatus('proxy');
    try {
      const proxyUrl = await inflight;
      if (genRef.current !== gen) return;
      srcCache.current[file] = proxyUrl;
      const stillActive = slot === activeRef.current;
      if (stillActive) setStatus('ok');
      if (slotsRef.current[slot]?.shotIdx === shot.idx) {
        slotsRef.current[slot] = null;
        loadInto(slot, shot, stillActive ? tRef.current - shot.tIn : 0);
      }
    } catch {
      if (genRef.current !== gen) return;
      if (slot === activeRef.current) {
        setStatus('missing');
        pause();
      }
    }
  };

  return (
    <div ref={rootRef} className="relative size-full overflow-hidden bg-[var(--preview-surround)]">
      {shots.length > 0 && status !== 'missing' && backdrop && boxH > 0 && (
        <span aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
          <span
            style={{ ...backdrop, transform: `translate(-50%, -50%) scale(${boxH / 140})` }}
            className="absolute top-1/2 left-1/2 blur-[2px]"
          />
        </span>
      )}
      {[0, 1].map((slot) => (
        <video
          key={slot}
          ref={videoRefs[slot]}
          muted={false}
          playsInline
          preload="auto"
          onLoadedMetadata={(e) => {
            const v = e.currentTarget;
            // A codec the browser can't decode often still "plays" its audio with no picture
            // and no error event; treat a zero-size video as undecodable.
            if (v.videoWidth === 0) {
              if (slotsRef.current[slot]) void onVideoError(slot);
              return;
            }
            const slotShot = slotsRef.current[slot] ? shots[slotsRef.current[slot]!.shotIdx] : undefined;
            applyShotAudio(v, slotShot);
            const to = Number(v.dataset.seekTo);
            if (Number.isFinite(to)) {
              v.currentTime = to;
              delete v.dataset.seekTo;
            }
          }}
          onError={() => slotsRef.current[slot] && void onVideoError(slot)}
          style={{ transitionDuration: `${slot === active ? fadeSec : 0}s` }}
          className={`absolute inset-0 size-full object-contain transition-opacity ${slot === active ? 'opacity-100' : 'opacity-0'}`}
        />
      ))}
      {bgmUrl && <audio ref={audioRef} src={bgmUrl} preload="auto" />}

      {(status === 'buffering' || status === 'proxy') && (
        <div className="anim-delayed-fade pointer-events-none absolute inset-0 flex items-center justify-center">
          <span className="inline-flex items-center gap-2 rounded-full bg-(--surface-0)/80 px-3 py-1.5 text-xs">
            <Loader2 className="size-3.5 animate-spin" />
            {status === 'proxy' ? '首次播放这段素材，正在生成预览文件…' : '加载中…'}
          </span>
        </div>
      )}
      {(status === 'missing' || !shots.length) && backdrop && (
        <span aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
          <span
            style={{ ...backdrop, transform: 'translate(-50%, -50%) scale(3.2)' }}
            className="absolute top-1/2 left-1/2 opacity-40 blur-2xl saturate-150"
          />
          <span className="absolute inset-0 bg-(--preview-surround)/45" />
        </span>
      )}
      {status === 'missing' && (
        <div className="anim-enter absolute inset-0 flex flex-col items-center justify-center gap-2 px-8 text-center">
          <VideoOff className="size-6 text-[var(--text-muted)]" />
          <p className="text-sm font-medium">找不到这一期的原片，草稿没法直接播放</p>
          <p className="text-xs text-[var(--text-secondary)]">原片目录可能被移动或删除了，把原片放回原位置后刷新即可。</p>
          {onShowExport && (
            <button
              type="button"
              onClick={onShowExport}
              className="press mt-2 rounded-full border border-[var(--border-strong)] px-3 py-1 text-meta font-medium hover:bg-(--text-primary)/10 cursor-pointer"
            >
              看已导出的成片
            </button>
          )}
        </div>
      )}
      {!shots.length && (
        <div className="anim-enter absolute inset-0 flex flex-col items-center justify-center gap-3 px-8 text-center">
          <Clapperboard className="size-8 text-[var(--text-muted)]" />
          <p className="text-sm font-medium">还没有剪辑草稿</p>
          <p className="text-xs text-[var(--text-secondary)]">在 02 视觉编导里生成分镜单后，这里就能直接播放草稿。</p>
          {onCreateDraft && (
            <button
              type="button"
              onClick={onCreateDraft}
              className="press mt-1 rounded-lg bg-(--accent-orange) px-3.5 py-1.5 text-meta font-medium text-[var(--on-accent-orange)] cursor-pointer"
            >
              去生成分镜单
            </button>
          )}
        </div>
      )}
    </div>
  );
});
