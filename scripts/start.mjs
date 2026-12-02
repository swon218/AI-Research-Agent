import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url))
const windows = process.platform === 'win32'
const backend = join(root, 'backend')
const frontend = join(root, 'frontend')
const python = join(backend, '.venv', windows ? 'Scripts/python.exe' : 'bin/python')
const vite = join(frontend, 'node_modules/vite/bin/vite.js')

if (!existsSync(python) || !existsSync(vite)) {
  console.error('설치가 필요합니다. README.md의 처음 설치 명령을 실행해 주세요.')
  process.exit(1)
}

let stopping = false
const children = []
const apiOrigin = 'http://127.0.0.1:8000'

function launch({ name, command, args, cwd, env }) {
  const child = spawn(command, args, { cwd, env, stdio: 'inherit' })
  children.push(child)
  child.on('error', error => {
    console.error(`${name} 시작 실패 (${error.code || error.name})`)
    stop(1)
  })
  child.on('exit', (code, signal) => {
    if (stopping) return
    // Windows delivers the console interrupt to each process in the group.
    if (windows && (code === 0xc000013a || code === -1073741510 || signal === 'SIGINT')) {
      stop(0, true)
      return
    }
    console.error(`${name} 종료 (${signal || code})`)
    stop(code || 1)
  })
}

function stop(code, consoleInterrupt = false) {
  if (stopping) return
  stopping = true
  process.exitCode = code
  if (!consoleInterrupt) {
    for (const child of children) child.kill('SIGTERM')
  }
  setTimeout(() => {
    for (const child of children) {
      if (child.exitCode === null && child.signalCode === null) child.kill('SIGKILL')
    }
  }, 8000).unref()
}

process.on('SIGINT', () => stop(0, windows))
process.on('SIGTERM', () => stop(0))

launch({
  name: '백엔드',
  command: python,
  args: ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000', '--timeout-graceful-shutdown', '5'],
  cwd: backend,
})

const deadline = Date.now() + 60_000
while (!stopping && Date.now() < deadline) {
  const health = await fetch(`${apiOrigin}/api/health`, { signal: AbortSignal.timeout(1000) })
    .then(response => response.ok ? response.json() : null)
    .catch(() => null)
  if (stopping) break
  if (health?.status === 'ok') {
    launch({
      name: '웹',
      command: process.execPath,
      args: [vite, '--host', '127.0.0.1', '--port', '5173', '--strictPort'],
      cwd: frontend,
      env: { ...process.env, DEV_API_TARGET: apiOrigin, VITE_API_BASE_URL: '' },
    })
    break
  }
  await delay(250)
}
if (!stopping && children.length === 1) {
  console.error('백엔드가 60초 안에 응답하지 않았습니다. 위의 백엔드 로그를 확인해 주세요.')
  stop(1)
}
