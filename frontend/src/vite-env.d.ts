/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** `'true'` 时构建在线演示（见 src/demo/）。 */
  readonly VITE_DEMO?: string;
}
