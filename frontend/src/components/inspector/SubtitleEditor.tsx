import React, { useEffect, useId, useRef, useState } from 'react';
import { FileText, Save, Upload } from 'lucide-react';
import type { EpisodeDetail } from '../../types';
import { api } from '../../api';

export function SubtitleEditor({
  episode,
  onRefresh,
  onToast,
  compact = false,
}: {
  episode: EpisodeDetail;
  onRefresh: () => Promise<void>;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
  compact?: boolean;
}) {
  const fileId = useId();
  const textareaId = useId();
  const fileRef = useRef<HTMLInputElement | null>(null);

  const [content, setContent] = useState('');
  const [source, setSource] = useState<string | null>(null);
  const [cueCount, setCueCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getSubtitles(episode.name)
      .then((res) => {
        if (!active) return;
        setContent(res.content || '');
        setSource(res.source || null);
        setCueCount(res.cue_count || 0);
        setDirty(false);
      })
      .catch(() => {
        if (!active) return;
        setContent('');
        setSource(null);
        setCueCount(0);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [episode.name, episode.subtitles_rel_path]);

  const handleSave = async (nextText?: string) => {
    const payload = nextText !== undefined ? nextText : content;
    setSaving(true);
    try {
      const r = await api.saveSubtitles(episode.name, payload);
      setSource(r.source);
      setCueCount(r.cue_count);
      setDirty(false);
      onToast(`已保存 subtitles.srt（${r.cue_count} 条字幕）`, 'ok');
      await onRefresh();
    } catch (err: any) {
      onToast(`保存字幕失败：${err.message}`, 'err');
    } finally {
      setSaving(false);
    }
  };

  return (
    <details className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/60 p-2 text-xs">
      <summary className="flex items-center justify-between gap-2 cursor-pointer select-none list-none">
        <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
          <FileText className="size-3.5 text-(--accent-emerald-text) shrink-0" />
          <span>SRT 字幕上传与在线编辑</span>
        </span>
        <span className="tabular-nums text-micro text-[var(--text-muted)]">
          {loading ? '读取中…' : source ? `${source} · ${cueCount} 条` : '未上传'}
        </span>
      </summary>

      <div className="mt-2 space-y-2 border-t border-[var(--border-subtle)] pt-2">
        <div className="flex items-center justify-between gap-2">
          <input
            ref={fileRef}
            id={fileId}
            name="srt_file"
            type="file"
            accept=".srt,text/plain"
            disabled={saving}
            onChange={async (e) => {
              const file = e.target.files?.[0];
              e.target.value = '';
              if (!file) return;
              try {
                const txt = await file.text();
                setContent(txt);
                setDirty(true);
                await handleSave(txt);
              } catch (err: any) {
                onToast(`读取字幕文件失败：${err.message}`, 'err');
              }
            }}
            className="visually-hidden"
          />
          <label
            htmlFor={fileId}
            className="inline-flex items-center gap-1 rounded-lg border border-dashed border-(--accent-emerald)/45 bg-[var(--surface-1)] px-2.5 py-1 text-micro font-medium text-(--accent-emerald-text) hover:border-(--accent-emerald) cursor-pointer"
          >
            <Upload className="size-3 shrink-0" />
            <span>上传 .srt 文件</span>
          </label>
          <button
            type="button"
            disabled={saving || (!dirty && Boolean(source === 'subtitles.srt'))}
            onClick={() => handleSave()}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] hover:border-[var(--border-strong)] px-2.5 py-1 text-micro font-medium text-[var(--text-primary)] disabled:opacity-40 cursor-pointer"
          >
            <Save className="size-3" />
            <span>{saving ? '保存中…' : '保存字幕'}</span>
          </button>
        </div>

        <div className="space-y-1">
          <label htmlFor={textareaId} className="sr-only">
            SRT 字幕内容
          </label>
          <textarea
            id={textareaId}
            name="srt_content"
            rows={compact ? 5 : 7}
            value={content}
            onChange={(e) => {
              setContent(e.target.value);
              setDirty(true);
            }}
            placeholder={'1\n00:00:01,000 --> 00:00:04,500\n今天晨光很好，出发爬坡！'}
            className="studio-scroll w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] p-2 font-mono text-micro leading-relaxed text-[var(--text-primary)] resize-y"
          />
        </div>
      </div>
    </details>
  );
}
