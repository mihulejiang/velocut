import React from 'react';
import ReactDOM from 'react-dom/client';
import '@fontsource-variable/inter';
import App from './App';
import './index.css';

async function bootstrap(): Promise<void> {
  // 在线演示用录制的合成数据应答所有接口，须在应用发出请求前装好。
  if (import.meta.env.VITE_DEMO === 'true') {
    const { installDemo } = await import('./demo/install');
    await installDemo();
  }
  ReactDOM.createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <App />
    </React.StrictMode>
  );
}

void bootstrap();
