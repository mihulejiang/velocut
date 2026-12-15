/**
 * 在线演示模式（`VITE_DEMO=true` 构建，发布在 GitHub Pages）。
 *
 * 演示是纯静态页面：所有 `/api/*` 请求由 `demo/fixtures/` 里录制的响应应答，
 * 数据来自隔离环境中用合成素材、遥测和配乐生成的混剪与爬坡示例。
 * 媒体文件作为静态文件随站点发布（见 `mediaUrl`）。读请求回放录制结果，写请求一律拒绝。
 */

interface FixtureEntry {
  f: string;
  s: number;
  ct: string;
}

type Manifest = Record<string, FixtureEntry>;

const READ_ONLY_MESSAGE = '在线演示只读：下载桌面版后即可导入自己的素材并剪辑。';
const BADGE_TEXT = '在线演示 · 合成示例素材 · 返回介绍页';

/** 不连接的 EventSource：实时日志流在演示里保持静默，也不触发重连。 */
class IdleEventSource extends EventTarget {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  readonly readyState = 0;
  readonly withCredentials = false;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  constructor(readonly url: string) {
    super();
  }
  close(): void {}
}

/** 左下角的演示标识，可返回介绍页；写操作被拒时在这里短暂提示。 */
function showBadge(): (notice: string) => void {
  const badge = document.createElement('a');
  badge.href = import.meta.env.BASE_URL.replace(/demo\/$/, '');
  badge.textContent = BADGE_TEXT;
  Object.assign(badge.style, {
    position: 'fixed',
    left: '12px',
    bottom: '12px',
    zIndex: '9999',
    padding: '6px 12px',
    borderRadius: '999px',
    border: '1px solid var(--border-strong)',
    background: 'var(--surface-glass-strong)',
    color: 'var(--text-secondary)',
    font: '12px/1.4 -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif',
    textDecoration: 'none',
    boxShadow: 'var(--shadow-floating)',
  });
  document.body.appendChild(badge);
  let timer: number | undefined;
  return (notice) => {
    badge.textContent = notice;
    window.clearTimeout(timer);
    timer = window.setTimeout(() => (badge.textContent = BADGE_TEXT), 5000);
  };
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

/** 安装演示网络层，必须在应用发出任何请求之前调用。 */
export async function installDemo(): Promise<void> {
  const flash = showBadge();
  window.EventSource = IdleEventSource as unknown as typeof EventSource;

  const base = `${import.meta.env.BASE_URL}demo-data/`;
  const realFetch = window.fetch.bind(window);
  const manifest: Manifest = await realFetch(`${base}manifest.json`).then((r) => r.json());

  // Seed only the synthetic episode, once. Keep user notes and an explicitly cleared list intact.
  const demo = Object.keys(manifest).find(key => /^GET \/api\/episodes\/[^/?]+$/.test(key));
  if (demo) {
    const key = `velocut-suggestions:${decodeURIComponent(demo.slice(demo.lastIndexOf('/') + 1))}`;
    try {
      if (localStorage.getItem(key) === null) {
        localStorage.setItem(key, JSON.stringify([{
          id: 'demo-cut', text: '示例建议：这里再多留一拍原声。', time_sec: 12.8, shot_id: 'C05',
          version: '剪辑草稿', created_at: '2026-12-04T20:23:00-08:00',
        }]));
      }
    } catch {
      // Storage may be disabled in an embedded demo. Playback still works.
    }
  }

  // 录制按「路径+查询」区分；没录到的查询退回同一路径的任一录制结果。
  const byPath = new Map<string, FixtureEntry>();
  for (const [key, entry] of Object.entries(manifest)) {
    if (!key.startsWith('GET ') || entry.s >= 400) continue;
    const path = key.slice(4).split('?')[0];
    if (!byPath.has(path)) byPath.set(path, entry);
  }

  async function serve(entry: FixtureEntry): Promise<Response> {
    const body = await realFetch(`${base}${entry.f}.json`).then((r) => r.arrayBuffer());
    return new Response(body, { status: entry.s, headers: { 'Content-Type': entry.ct || 'application/json' } });
  }

  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const raw = input instanceof Request ? input.url : String(input);
    const url = new URL(raw, window.location.href);
    if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/')) return realFetch(input, init);

    const method = (init?.method ?? (input instanceof Request ? input.method : 'GET')).toUpperCase();
    if (method !== 'GET' && method !== 'HEAD') {
      flash(READ_ONLY_MESSAGE);
      return json(403, { error: READ_ONLY_MESSAGE });
    }
    const exact = manifest[`GET ${url.pathname}${url.search}`];
    if (exact) return serve(exact);
    const standIn = byPath.get(url.pathname);
    console.info(`[demo] ${standIn ? 'stand-in' : 'missing'}: GET ${url.pathname}${url.search}`);
    return standIn ? serve(standIn) : json(404, { error: '演示数据中没有这一项' });
  };
}
