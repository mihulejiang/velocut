import type { EpisodeDetail, ExportRecord } from './types';

/** The export named by the preview gate, including older episodes with only numbered landscape previews. */
export function currentReviewPreview(episode: EpisodeDetail | null): ExportRecord | undefined {
  const exports = episode?.exports || [];
  const version = episode?.gates?.gate_2_preview?.version;
  if (episode?.workflow === 'climb' && (!version || version !== episode.segment?.preview_version)) return;
  return version
    ? exports.find(item => item.filename === version && ['preview', 'vertical'].includes(item.kind))
    : exports.filter(item => item.kind === 'preview').at(-1);
}
