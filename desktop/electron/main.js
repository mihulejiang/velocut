// VeloCut desktop shell: runs desktop/launcher.py (the studio server) and shows the app in a native window.
const { app, BrowserWindow, Menu, dialog, session, shell } = require('electron')
const { spawn } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const readline = require('node:readline')

const isMac = process.platform === 'darwin'
const isWin = process.platform === 'win32'
const SHUTDOWN_TIMEOUT_MS = 60_000
// Permissions the frontend needs: navigator.clipboard.writeText and the preview stage's / native video controls'
// fullscreen. Everything else is denied.
const ALLOWED_PERMISSIONS = new Set(['clipboard-sanitized-write', 'fullscreen'])

// `~/Library/Application Support/VeloCut` (macOS) is also the backend data root, so Chromium's profile goes below it.
app.setPath('userData', path.join(app.getPath('appData'), 'VeloCut', 'window'))

let backend = null // launcher child process
let ready = null // {url, data_dir} from the launcher's ready line
let win = null
let shuttingDown = false

// Packaged: the bundled Python and app under Resources/velocut. Unpacked: the repo checkout and its .venv, else the
// Python on PATH (as start_studio.sh does).
function launcherCommand() {
  if (app.isPackaged) {
    const root = path.join(process.resourcesPath, 'velocut')
    return {
      python: isWin ? path.join(root, 'python', 'python.exe') : path.join(root, 'python', 'bin', 'python3'),
      launcher: path.join(root, 'app', 'desktop', 'launcher.py'),
    }
  }
  const repo = path.join(__dirname, '..', '..')
  const venvPython = path.join(repo, '.venv', isWin ? 'Scripts' : 'bin', isWin ? 'python.exe' : 'python')
  return {
    python: fs.existsSync(venvPython) ? venvPython : isWin ? 'python' : 'python3',
    launcher: path.join(repo, 'desktop', 'launcher.py'),
  }
}

function fail(message) {
  dialog.showErrorBox('VeloCut', message)
  app.exit(1)
}

// Starts the launcher and resolves with its ready line; a startup failure shows an error and quits.
function startBackend() {
  const { python, launcher } = launcherCommand()
  const defaultLogs = path.join(isWin ? process.env.LOCALAPPDATA : app.getPath('appData'), 'VeloCut', 'logs')
  const startFailed = `VeloCut could not start.\n\nSee velocut.log in the log folder (default: ${defaultLogs}).`
  return new Promise((resolve) => {
    backend = spawn(python, ['-I', launcher, '--shell'], {
      cwd: path.dirname(launcher),
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    })
    if (app.isPackaged) backend.stderr.resume()
    else backend.stderr.pipe(process.stderr)
    readline.createInterface({ input: backend.stdout }).on('line', (line) => {
      const message = JSON.parse(line)
      if (message.event === 'ready' && !ready) {
        ready = { url: message.url, data_dir: message.data_dir }
        resolve(ready)
      }
    })
    backend.on('error', (error) => {
      console.error(error)
      fail(startFailed)
    })
    backend.on('exit', (code, signal) => {
      if (shuttingDown) return
      if (!ready) fail(startFailed)
      // Exit 0 after ready: the launcher handed over to an already running backend, whose URL the window shows.
      else if (code !== 0) {
        console.error(`launcher exited with code ${code}, signal ${signal}`)
        fail(`VeloCut stopped unexpectedly.\n\nSee velocut.log in ${path.join(ready.data_dir, 'logs')}.`)
      }
    })
  })
}

function createWindow() {
  const origin = new URL(ready.url).origin
  win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 700,
    title: 'VeloCut',
    show: false,
    autoHideMenuBar: true,
    // The frontend's --canvas-bg token (frontend/src/index.css); VeloCut is dark-only.
    backgroundColor: '#07080b',
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true },
  })
  win.once('ready-to-show', () => win.show())
  win.on('closed', () => {
    win = null
  })
  // Only the backend origin loads in the window; other links open in the system browser or mail client.
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (['http:', 'https:', 'mailto:'].includes(new URL(url).protocol)) shell.openExternal(url)
    return { action: 'deny' }
  })
  win.webContents.on('will-navigate', (event, url) => {
    const target = new URL(url)
    if (target.origin === origin) return
    event.preventDefault()
    if (['http:', 'https:'].includes(target.protocol)) shell.openExternal(url)
  })
  win.loadURL(ready.url)
}

function showWindow() {
  if (!ready) return
  if (!win) return createWindow()
  if (win.isMinimized()) win.restore()
  win.show()
  win.focus()
}

function buildMenu() {
  const view = [{ role: 'reload' }, { role: 'forceReload' }]
  if (!app.isPackaged) view.push({ role: 'toggleDevTools' })
  view.push({ type: 'separator' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' })
  view.push({ type: 'separator' }, { role: 'togglefullscreen' })
  const template = [
    {
      label: 'File',
      submenu: [
        { label: 'Open Data Folder', click: () => shell.openPath(ready.data_dir) },
        { type: 'separator' },
        { role: isMac ? 'close' : 'quit' },
      ],
    },
    { role: 'editMenu' },
    { label: 'View', submenu: view },
    { role: 'windowMenu' },
  ]
  if (isMac) template.unshift({ role: 'appMenu' })
  Menu.setApplicationMenu(Menu.buildFromTemplate(template))
}

// Quitting closes the launcher's stdin so it stops the studio server; the app exits once the launcher has.
app.on('before-quit', (event) => {
  if (!backend || backend.exitCode !== null || backend.signalCode !== null) return
  event.preventDefault()
  if (shuttingDown) return
  shuttingDown = true
  for (const window of BrowserWindow.getAllWindows()) window.destroy()
  const timer = setTimeout(() => {
    console.error('launcher did not stop in time; killing it')
    backend.kill()
  }, SHUTDOWN_TIMEOUT_MS)
  backend.once('exit', () => {
    clearTimeout(timer)
    app.exit(0)
  })
  backend.stdin.end()
})

if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance', showWindow)
  // macOS keeps the app and backend running without windows; the Dock icon reopens the window.
  app.on('activate', showWindow)
  app.on('window-all-closed', () => {
    if (!isMac) app.quit()
  })
  const backendReady = startBackend()
  app.whenReady().then(async () => {
    session.defaultSession.setPermissionRequestHandler((_webContents, permission, callback) => {
      callback(ALLOWED_PERMISSIONS.has(permission))
    })
    await backendReady
    buildMenu()
    createWindow()
  })
}
