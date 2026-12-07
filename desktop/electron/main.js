// VeloCut desktop shell: runs desktop/launcher.py (the studio server) and shows the app in a native window.
const { app, BrowserWindow, Menu, dialog, session, shell } = require('electron')
const { spawn } = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const readline = require('node:readline')

const isMac = process.platform === 'darwin'
const isWin = process.platform === 'win32'
const SHUTDOWN_TIMEOUT_MS = 60_000
// Permissions the frontend needs: navigator.clipboard.writeText and the preview stage's / native video controls'
// fullscreen. Everything else is denied.
const ALLOWED_PERMISSIONS = new Set(['clipboard-sanitized-write', 'fullscreen'])
// App links: `<scheme>://open?path=<encoded path>` opens a page in that app's window. The protocol is identical in the
// VeloTrace shell (docs/integrate/velocut-bridge.md there); change both together. Only packaged builds register the
// scheme (build.py on macOS, velocut.iss on Windows); unpacked dev runs register nothing.
const APP_SCHEME = 'velocut'
const PEER_APP = 'velotrace'

// `~/Library/Application Support/VeloCut` (macOS) is also the backend data root, so Chromium's profile goes below it.
app.setPath('userData', path.join(app.getPath('appData'), 'VeloCut', 'window'))

let backend = null // launcher child process
let ready = null // {url, data_dir} from the launcher's ready line
let win = null
let shuttingDown = false
let windowAllowed = false // set once the app and backend are ready and the first window may be created
let pendingPath = null // app-link path received before that; the first window opens it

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

// Shared instance registry, same rules as pipeline/desktop_registry.py.
function registryDir() {
  const override = (process.env.VELO_REGISTRY_DIR || '').trim()
  if (override) return override === '~' || override.startsWith('~/') ? path.join(os.homedir(), override.slice(1)) : override
  let root
  if (isMac) root = path.join(os.homedir(), 'Library', 'Application Support')
  else if (isWin) root = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local')
  else root = process.env.XDG_DATA_HOME || path.join(os.homedir(), '.local', 'share')
  return path.join(root, 'Velo', 'instances')
}

// The peer's registered URL, or null when its record is missing or invalid. No health check: a stale record only
// means the link goes to the peer app, which then starts its own backend.
function peerUrl() {
  try {
    const record = JSON.parse(fs.readFileSync(path.join(registryDir(), `${PEER_APP}.json`), 'utf8'))
    if (!record || record.format !== 'velo.instance' || record.format_version !== 1 || record.app !== PEER_APP) return null
    const url = String(record.url || '')
    return url.startsWith('http://127.0.0.1:') || url.startsWith('http://localhost:') ? url : null
  } catch {
    return null
  }
}

const isLocalHttp = (url) => url.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(url.hostname)
// localhost and 127.0.0.1 count as the same host.
const sameLocalOrigin = (a, b) => isLocalHttp(a) && isLocalHttp(b) && a.port === b.port

// Opens a link outside the window: a page of the peer app opens in the peer's window via its scheme, falling back to
// the system browser when the peer app is not installed; everything else goes to the system browser / mail client.
function openExternal(url, ownOrigin) {
  const target = new URL(url)
  const peer = isLocalHttp(target) && target.origin !== ownOrigin ? peerUrl() : null
  if (peer && sameLocalOrigin(target, new URL(peer))) {
    const link = `${PEER_APP}://open?path=${encodeURIComponent(target.pathname + target.search + target.hash)}`
    shell.openExternal(link).catch(() => shell.openExternal(url))
  } else {
    shell.openExternal(url)
  }
}

// The page path of a `velocut://open?path=...` link, or null. Only same-app page paths: a link from any web page must
// not make the window fire API requests or leave the backend origin.
function appLinkPath(link) {
  let url
  try {
    url = new URL(link)
  } catch {
    return null
  }
  if (url.protocol !== `${APP_SCHEME}:` || url.host !== 'open') return null
  const linkPath = url.searchParams.get('path')
  if (typeof linkPath !== 'string' || !linkPath.startsWith('/')) return null
  if (linkPath.startsWith('//') || linkPath.startsWith('/\\')) return null
  if (linkPath === '/api' || linkPath.startsWith('/api/')) return null
  return linkPath
}

function handleAppLink(link) {
  const linkPath = appLinkPath(link)
  if (!linkPath) {
    console.error(`ignoring invalid app link: ${link}`)
    return
  }
  if (!windowAllowed) {
    pendingPath = linkPath
    return
  }
  if (!win) return createWindow(linkPath)
  win.loadURL(new URL(ready.url).origin + linkPath)
  showWindow()
}

const argvAppLink = (argv) => argv.find((arg) => arg.toLowerCase().startsWith(`${APP_SCHEME}://`))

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

// linkPath: an app-link page path to open instead of the start page.
function createWindow(linkPath = null) {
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
  // Only the backend origin loads in the window; other links open in the peer app, system browser or mail client.
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (['http:', 'https:', 'mailto:'].includes(new URL(url).protocol)) openExternal(url, origin)
    return { action: 'deny' }
  })
  win.webContents.on('will-navigate', (event, url) => {
    const target = new URL(url)
    if (target.origin === origin) return
    event.preventDefault()
    if (['http:', 'https:'].includes(target.protocol)) openExternal(url, origin)
  })
  win.loadURL(linkPath ? origin + linkPath : ready.url)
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
  // Windows passes app links as a command-line argument: process.argv on first launch, argv here afterwards.
  app.on('second-instance', (_event, argv) => {
    const link = argvAppLink(argv)
    if (link) handleAppLink(link)
    else showWindow()
  })
  // macOS delivers app links (also the one that launched the app) through open-url.
  app.on('open-url', (event, url) => {
    event.preventDefault()
    handleAppLink(url)
  })
  const launchLink = argvAppLink(process.argv)
  if (launchLink) handleAppLink(launchLink)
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
    windowAllowed = true
    createWindow(pendingPath)
    pendingPath = null
  })
}
