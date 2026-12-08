/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** `'true'` 时构建在线演示（见 src/demo/）。 */
  readonly VITE_DEMO?: string;
}

interface VeloCutDesktopBridge {
  platform: string;
  pickDirectory: (options?: { title?: string; defaultPath?: string }) => Promise<string | null>;
  pickFile: (options?: {
    title?: string;
    defaultPath?: string;
    filters?: Array<{ name: string; extensions: string[] }>;
  }) => Promise<string | null>;
}

interface Window {
  velocutDesktop?: VeloCutDesktopBridge;
}
