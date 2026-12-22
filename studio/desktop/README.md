# Tessera Studio desktop app

Studio as an installable app (issue #69): no Python, Node.js or ngspice setup on the machine that runs it.

| Piece | What it is |
|---|---|
| `src-tauri/` | [Tauri 2](https://tauri.app) shell (Rust). Shows `splash/` while the daemon starts, then loads `http://127.0.0.1:47821/` in its window. |
| `backend_entry.py`, `tessera-backend.spec` | The Studio daemon (`studio/backend` + `virtual_bench`) frozen with PyInstaller into one folder, with the built web UI and the iverilog RTL inside. |
| `scripts/fetch_ngspice.py` | Windows only: downloads the official ngspice 47 build (pinned by SHA-256) and bundles `ngspice_con.exe` with its libraries. |
| `scripts/build_backend.py` | Builds the web UI, fetches ngspice, runs PyInstaller. Tauri runs it before packaging. |
| `scripts/smoke_test.py` | Drives a built or installed daemon through the dual-fan preset, an ngspice scope lab, import, split and evaluate. |
| `.github/workflows/desktop.yml` | Builds the Windows installer (NSIS) and Linux `.deb` / `.AppImage`, smoke-tests each before and after installing, and uploads them as run artifacts. Runs on PRs that change the desktop build, by hand, and inside Full CI ([`docs/testing/ci.md`](../../docs/testing/ci.md)). |

The web UI is the same `studio/web` build the launcher serves, and it needs no Tauri APIs, so the browser workflow (`tessera-studio.bat`, `npm run dev`) is unchanged.

## Installing

Download the `tessera-studio-windows` (or `-linux`) artifact from the latest green **Full CI** run on GitHub Actions (weekly), or start **Studio desktop app** by hand on `main` (Actions > Studio desktop app > Run workflow) and take it from that run. Unzip it, and run:

- **Windows:** `Tessera Studio_<version>_x64-setup.exe`. It installs for the current user (no admin), into `%LOCALAPPDATA%\Tessera Studio`, and adds a Start menu entry. The installer is not code-signed yet, so SmartScreen says "Windows protected your PC": choose **More info → Run anyway**. WebView2 ships with Windows 10/11; the installer fetches it if it is missing.
- **Linux:** `sudo apt install ./Tessera\ Studio_<version>_amd64.deb` (pulls in ngspice, recommends iverilog), or run the `.AppImage` with ngspice on `PATH`.

## How it runs

- The app starts `backend/tessera-backend` with `--port 47821 --exit-on-stdin-eof` and keeps a pipe on its stdin. When the app closes, or crashes, the pipe closes: the daemon switches the bench off at once and then exits, so it never keeps the port (`studio/backend/serve.py`).
- The port is fixed so the page origin, and with it what Studio keeps in `localStorage` (Sub-CCT plans, the import queue), stays the same between launches. If another program holds 47821, the app uses a random free port and says so on the splash page (that session starts with empty `localStorage`).
- A second launch focuses the open window instead of starting another daemon.
- Saved projects, decks and reports go to your Downloads folder; a note at the bottom of the window says where.
- The daemon log is `backend.log` in the app's log folder: `%LOCALAPPDATA%\io.github.spinnyballs.tessera-studio\logs\` on Windows, `~/.local/share/io.github.spinnyballs.tessera-studio/logs/` on Linux. If the daemon does not start, the splash page shows the error and the end of this log.

### Simulators

| Tool | Windows app | Linux app |
|---|---|---|
| ngspice | bundled (ngspice 47) | the `ngspice` package (a `.deb` dependency) |
| iverilog / vvp | from `PATH` if installed | from `PATH` (`iverilog` package) |
| yosys | from `PATH` (`yosys` or `yowasp-yosys`) | same |

`NGSPICE_BIN` still wins over the bundled ngspice, so you can point the app at another build. Only the logic analyzer needs iverilog; everything else works without it. The bundled ngspice is version 47, while CI's Linux jobs use Ubuntu's ngspice 42; the smoke test runs the dual-fan design on both.

## Building it yourself

Needs Python 3.10+, Node.js 20+, and Rust (stable) plus the [Tauri prerequisites](https://tauri.app/start/prerequisites/) (on Windows: the MSVC build tools and WebView2; on Linux: `libwebkit2gtk-4.1-dev librsvg2-dev patchelf`).

```bash
cd studio/desktop
npm ci
npm run build          # builds web UI + daemon, then the installer
```

`npm run build` runs `scripts/build_backend.py` with `TESSERA_PYTHON`, else the repo's `.venv` (the one `tessera-studio.bat` makes), else `py -3` / `python3` / `python`, and installs PyInstaller (and `py7zr` on Windows) into it if missing. Installers land in `src-tauri/target/release/bundle/`.

Quicker loops:

```bash
python studio/desktop/scripts/build_backend.py --skip-web      # re-freeze the daemon only
python studio/desktop/scripts/smoke_test.py studio/desktop/build/backend/tessera-backend/tessera-backend
cd studio/desktop && npm run dev                               # debug shell, no installer
```

A debug shell (`npm run dev`) uses the frozen daemon if it has been built, otherwise it runs `backend_entry.py` from this checkout with `TESSERA_PYTHON` (or `python`/`python3`).

## Not done yet

- Code signing (Windows SmartScreen warning) and auto-update.
- macOS build (Tauri supports it; ngspice would come from Homebrew).
- iverilog is not bundled on Windows.
