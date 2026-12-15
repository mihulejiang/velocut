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

export function isPendingReview(status?: string) {
  return status === 'pending_review' || status === 'pending'
    || status === 'waiting_gate' || status === 'pending_user_acceptance';
}

/** A finished agent can still be waiting for a decision on its output. */
export function pendingApproval(episode: EpisodeDetail | null): 'gate_1_shotlist' | 'qa_publisher' | null {
  const gate1 = episode?.gates?.gate_1_shotlist?.status;
  if (isPendingReview(gate1) && episode?.shotlist?.shots?.length && (episode.workflow !== 'climb' || episode.segment)) {
    return 'gate_1_shotlist';
  }
  if (gate1 === 'approved' && isPendingReview(episode?.gates?.gate_2_preview?.status) && currentReviewPreview(episode)) {
    return 'qa_publisher';
  }
  return null;
}
