// Runs a Python script with the right interpreter, for Tauri's beforeBuildCommand (issue #69).
// Order: TESSERA_PYTHON, the repo's .venv (made by tessera-studio.bat/.sh), then py -3 / python3 / python.
import { spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')
const win = process.platform === 'win32'
const candidates = []
if (process.env.TESSERA_PYTHON) candidates.push([process.env.TESSERA_PYTHON])
const venv = join(root, '.venv', win ? 'Scripts/python.exe' : 'bin/python')
if (existsSync(venv)) candidates.push([venv])
if (win) candidates.push(['py', '-3'])
candidates.push(['python3'], ['python'])

for (const [cmd, ...pre] of candidates) {
  const probe = spawnSync(cmd, [...pre, '-c', 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'])
  if (probe.status !== 0) continue
  const run = spawnSync(cmd, [...pre, ...process.argv.slice(2)], { stdio: 'inherit' })
  process.exit(run.status ?? 1)
}
console.error('[tessera] Python 3.10+ not found. Set TESSERA_PYTHON to its path.')
process.exit(1)
