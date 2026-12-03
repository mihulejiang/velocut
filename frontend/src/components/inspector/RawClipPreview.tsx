import React, { useEffect, useRef, useState } from 'react';
import { LogIn, LogOut, Play } from 'lucide-react';
import { api, mediaUrl } from '../../api';

/** 分镜卡片内的只读原片预览：拖动 / 播放后一键把当前时刻设为入点或出点。 */
export function RawClipPreview({
  episodeName,
  filename,
  startSec,
  endSec,
  onSetIn,
  onSetOut,
  onToast,
}: {
  episodeName: string;
  filename: string;
  startSec: number;
  endSec: number;
  onSetIn: (sec: number) => void;
  onSetOut: (sec: number) => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [src, setSrc] = useState(() => api.rawClipUrl(episodeName, filename));
  const [usingProxy, setUsingProxy] = useState(false);
  const [proxyBusy, setProxyBusy] = useState(false);
  const [now, setNow] = useState(0);
  const stopAtRef = useRef<number | null>(null);

  useEffect(() => {
    setSrc(api.rawClipUrl(episodeName, filename));
    setUsingProxy(false);
    stopAtRef.current = null;
  }, [episodeName, filename]);

  // 浏览器解码不了原片（如部分 HEVC）时，自动生成 H.264 预览代理
  const handleError = async () => {
    if (usingProxy || proxyBusy) {
      onToast('原片和预览代理都无法播放', 'err');
      return;
    }
    setProxyBusy(true);
    try {
      const r = await api.makeRawClipProxy(episodeName, filename);
      setSrc(mediaUrl(r.rel_path));
      setUsingProxy(true);
    } catch (e: any) {
      onToast(e.message, 'err');
    } finally {
      setProxyBusy(false);
    }
  };

  const seekTo = (sec: number) => {
    const v = videoRef.current;
    if (v) v.currentTime = Math.max(0, sec);
  };

  const playShot = () => {
    const v = videoRef.current;
    if (!v) return;
    v.currentTime = Math.max(0, startSec);
    stopAtRef.current = endSec;
    void v.play();
  };

  const round2 = (x: number) => Math.round(x * 100) / 100;

  return (
    <div className="space-y-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)] p-1.5">
      <div className="relative">
        <video
          ref={videoRef}
          src={src}
          controls
          preload="metadata"
          playsInline
          onError={handleError}
          onLoadedMetadata={(e) => {
            // Undecodable codecs can load with audio only and no error: fall back to the proxy.
            if (e.currentTarget.videoWidth === 0) {
              void handleError();
              return;
            }
            seekTo(startSec);
          }}
          onTimeUpdate={(e) => {
            const t = e.currentTarget.currentTime;
            setNow(t);
            if (stopAtRef.current != null && t >= stopAtRef.current) {
              e.currentTarget.pause();
              stopAtRef.current = null;
            }
          }}
          className="w-full rounded-lg bg-black aspect-video"
        />
        {proxyBusy && (
          <div className="absolute inset-0 grid place-items-center rounded-lg bg-black/60 text-xs text-[var(--text-secondary)]">
            浏览器无法直接解码原片，正在生成预览代理…
          </div>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-micro">
        <span className="tabular-nums text-[var(--text-muted)]">
          当前 {now.toFixed(2)}s{usingProxy ? ' · 预览代理' : ' · 原片'}
        </span>
        <span className="flex-1" />
        <button
          type="button"
          onClick={() => onSetIn(round2(now))}
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] px-2 py-0.5 hover:border-(--accent-emerald) cursor-pointer"
        >
          <LogIn className="size-3" />
          设为入点
        </button>
        <button
          type="button"
          onClick={() => onSetOut(round2(now))}
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] px-2 py-0.5 hover:border-(--accent-rose) cursor-pointer"
        >
          <LogOut className="size-3" />
          设为出点
        </button>
        <button
          type="button"
          onClick={playShot}
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] px-2 py-0.5 hover:border-(--accent-cyan) cursor-pointer"
        >
          <Play className="size-3" />
          试看本镜
        </button>
      </div>
    </div>
  );
}
