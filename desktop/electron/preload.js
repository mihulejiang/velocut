// Secure preload bridge exposing minimal native folder/file picker APIs to the renderer.
const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('velocutDesktop', {
  platform: process.platform,
  pickDirectory: (options = {}) => ipcRenderer.invoke('velocut:pick-directory', options),
  pickFile: (options = {}) => ipcRenderer.invoke('velocut:pick-file', options),
})
