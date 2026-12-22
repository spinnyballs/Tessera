//! Tessera Studio desktop shell (issue #69).
//!
//! Starts the bundled Studio daemon (`backend/tessera-backend[.exe]`, a PyInstaller build of
//! `studio/backend` + `virtual_bench`, with ngspice inside on Windows), shows a splash page while
//! it boots, then points the window at `http://127.0.0.1:<port>/`, which the daemon serves.
//! The web UI is the same build the launcher serves; it needs no Tauri IPC.
//!
//! The daemon gets a pipe on stdin and exits when it closes, so it never outlives the app,
//! even if the app crashes. Its output goes to `backend.log` in the app's log folder.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::{self, File};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use tauri::webview::DownloadEvent;
use tauri::{AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

/// Fixed so the page origin, and with it Studio's localStorage (Sub-CCT plans, import queue),
/// stays the same between launches. Only if another program holds it do we take a random port.
const PREFERRED_PORT: u16 = 47821;
const STARTUP_TIMEOUT: Duration = Duration::from_secs(120);
/// The daemon switches the bench off at once, then closes its connections. It ends itself after
/// about 10 s at the latest (`studio/backend/serve.py`), so killing it is only the last resort.
const STOP_TIMEOUT: Duration = Duration::from_secs(12);
#[cfg(windows)]
const BACKEND_EXE: &str = "tessera-backend.exe";
#[cfg(not(windows))]
const BACKEND_EXE: &str = "tessera-backend";

struct Backend(Mutex<Option<Child>>);

fn main() {
    tauri::Builder::default()
        // A second launch focuses the running window instead of starting a second daemon.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.unminimize();
                let _ = w.show();
                let _ = w.set_focus();
            }
        }))
        .manage(Backend(Mutex::new(None)))
        .setup(|app| {
            let window = create_window(app.handle())?;
            let handle = app.handle().clone();
            thread::spawn(move || start_backend(handle, window));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Tessera Studio")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                stop_backend(app);
            }
        });
}

fn create_window(app: &AppHandle) -> tauri::Result<WebviewWindow> {
    let downloads = app
        .path()
        .download_dir()
        .or_else(|_| app.path().home_dir().map(|h| h.join("Downloads")))
        .ok();
    WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
        .title("Tessera Studio")
        .inner_size(1440.0, 900.0)
        .min_inner_size(1024.0, 640.0)
        .maximized(true)
        // Studio saves projects, decks and reports as blob downloads: put them in Downloads
        // and say where they went (Linux webviews show no download UI of their own).
        .on_download(move |webview, event| {
            match event {
                DownloadEvent::Requested { url, destination } => {
                    let name = destination
                        .file_name()
                        .map(|n| n.to_string_lossy().into_owned())
                        .or_else(|| url.path_segments().and_then(|mut s| s.next_back().map(str::to_owned)))
                        .filter(|n| !n.is_empty())
                        .unwrap_or_else(|| "tessera-download".into());
                    if let Some(dir) = &downloads {
                        if fs::create_dir_all(dir).is_ok() {
                            *destination = unique_path(dir, &name);
                        }
                    }
                }
                DownloadEvent::Finished { path, success, .. } => {
                    let text = match (success, path) {
                        (true, Some(p)) => format!("Saved {}", p.display()),
                        (true, None) => "Download saved".to_string(),
                        (false, _) => "Download failed".to_string(),
                    };
                    let _ = webview.eval(toast_js(&text));
                }
                _ => {}
            }
            true
        })
        .build()
}

/// A small self-removing notice at the bottom of the Studio page.
fn toast_js(text: &str) -> String {
    format!(
        "(() => {{ const d = document.createElement('div'); d.textContent = {}; \
         d.style.cssText = 'position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:99999;' + \
         'background:#222420;color:#e3e5df;border:1px solid #3b3e38;border-radius:6px;padding:8px 14px;' + \
         'font:13px/1.4 system-ui,sans-serif;box-shadow:0 4px 16px rgba(0,0,0,.5)'; \
         document.body.appendChild(d); setTimeout(() => d.remove(), 5000); }})()",
        serde_json::json!(text)
    )
}

/// `name`, or `stem (2).ext` and so on if a file of that name exists.
fn unique_path(dir: &Path, name: &str) -> PathBuf {
    let name = Path::new(name).file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let first = dir.join(&name);
    if !first.exists() {
        return first;
    }
    let p = Path::new(&name);
    let stem = p.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let ext = p.extension().map(|e| format!(".{}", e.to_string_lossy())).unwrap_or_default();
    (2..1000)
        .map(|i| dir.join(format!("{stem} ({i}){ext}")))
        .find(|c| !c.exists())
        .unwrap_or(first)
}

fn start_backend(app: AppHandle, window: WebviewWindow) {
    let started = Instant::now();
    let log_path = app
        .path()
        .app_log_dir()
        .unwrap_or_else(|_| std::env::temp_dir().join("tessera-studio"))
        .join("backend.log");
    match launch(&app, &window, &log_path) {
        Ok(port) => {
            let url = Url::parse(&format!("http://127.0.0.1:{port}/")).expect("valid url");
            if let Err(e) = window.navigate(url) {
                show_error(&window, started, "Could not open the Studio page.", &e.to_string());
            }
        }
        Err(msg) => {
            let detail = format!("{msg}\n\nDaemon log: {}\n\n{}", log_path.display(), log_tail(&log_path, 40));
            show_error(&window, started, "The Studio daemon did not start.", &detail);
        }
    }
}

fn launch(app: &AppHandle, window: &WebviewWindow, log_path: &Path) -> Result<u16, String> {
    let mut cmd = backend_command(app)?;
    let port = pick_port();
    if port != PREFERRED_PORT {
        set_status(window, &format!("Port {PREFERRED_PORT} is busy; starting on port {port}…"));
    }
    if let Some(dir) = log_path.parent() {
        let _ = fs::create_dir_all(dir);
    }
    let log = File::create(log_path).map_err(|e| format!("Cannot write {}: {e}", log_path.display()))?;
    let log_err = log.try_clone().map_err(|e| e.to_string())?;
    cmd.args(["--port", &port.to_string(), "--exit-on-stdin-eof"])
        .env("TESSERA_DESKTOP", "1")
        .env("PYTHONUNBUFFERED", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::from(log))
        .stderr(Stdio::from(log_err));
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    let child = cmd.spawn().map_err(|e| format!("Could not run {:?}: {e}", cmd.get_program()))?;
    *app.state::<Backend>().0.lock().unwrap() = Some(child);

    let begin = Instant::now();
    let mut said_slow = false;
    loop {
        if let Some(status) = app.state::<Backend>().0.lock().unwrap().as_mut().and_then(|c| c.try_wait().ok().flatten()) {
            return Err(format!("The daemon exited during startup ({status})."));
        }
        if health_ok(port) {
            return Ok(port);
        }
        if begin.elapsed() > STARTUP_TIMEOUT {
            return Err(format!("No answer from the daemon on port {port} after {} s.", STARTUP_TIMEOUT.as_secs()));
        }
        if !said_slow && begin.elapsed() > Duration::from_secs(15) {
            said_slow = true;
            set_status(window, "Still starting… the first start after install can take a minute while antivirus scans the new files.");
        }
        thread::sleep(Duration::from_millis(250));
    }
}

/// The bundled daemon, or in a debug build without one, `backend_entry.py` from this checkout.
fn backend_command(app: &AppHandle) -> Result<Command, String> {
    let bundled = app.path().resource_dir().map(|d| d.join("backend").join(BACKEND_EXE));
    if let Ok(exe) = &bundled {
        if exe.is_file() {
            let mut cmd = Command::new(exe);
            if let Some(dir) = exe.parent() {
                cmd.current_dir(dir);
            }
            return Ok(cmd);
        }
    }
    if cfg!(debug_assertions) {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let python = std::env::var("TESSERA_PYTHON").unwrap_or_else(|_| if cfg!(windows) { "python".into() } else { "python3".into() });
        let mut cmd = Command::new(python);
        cmd.arg(repo.join("studio/desktop/backend_entry.py")).current_dir(&repo);
        return Ok(cmd);
    }
    Err(format!(
        "The bundled daemon is missing ({}). Reinstall Tessera Studio.",
        bundled.map(|p| p.display().to_string()).unwrap_or_default()
    ))
}

fn pick_port() -> u16 {
    if TcpListener::bind(("127.0.0.1", PREFERRED_PORT)).is_ok() {
        return PREFERRED_PORT;
    }
    TcpListener::bind(("127.0.0.1", 0))
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(PREFERRED_PORT)
}

fn health_ok(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut s) = TcpStream::connect_timeout(&addr, Duration::from_millis(500)) else {
        return false;
    };
    let _ = s.set_read_timeout(Some(Duration::from_secs(2)));
    let req = format!("GET /api/health HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n");
    if s.write_all(req.as_bytes()).is_err() {
        return false;
    }
    let mut body = String::new();
    let _ = s.read_to_string(&mut body);
    body.starts_with("HTTP/1.1 200") && body.contains("\"status\":\"ok\"")
}

fn stop_backend(app: &AppHandle) {
    let Some(mut child) = app.state::<Backend>().0.lock().unwrap().take() else {
        return;
    };
    drop(child.stdin.take()); // EOF on its stdin: the daemon powers the bench off and exits by itself
    let deadline = Instant::now() + STOP_TIMEOUT;
    while Instant::now() < deadline {
        if let Ok(Some(_)) = child.try_wait() {
            return;
        }
        thread::sleep(Duration::from_millis(50));
    }
    let _ = child.kill();
    let _ = child.wait();
}

fn set_status(window: &WebviewWindow, text: &str) {
    let _ = window.eval(format!("window.tesseraStatus && window.tesseraStatus({})", serde_json::json!(text)));
}

fn show_error(window: &WebviewWindow, started: Instant, title: &str, detail: &str) {
    // Give the splash page time to load its script before we call into it.
    if let Some(wait) = Duration::from_millis(1500).checked_sub(started.elapsed()) {
        thread::sleep(wait);
    }
    let _ = window.eval(format!(
        "window.tesseraError && window.tesseraError({}, {})",
        serde_json::json!(title),
        serde_json::json!(detail)
    ));
}

fn log_tail(path: &Path, lines: usize) -> String {
    let text = fs::read_to_string(path).unwrap_or_default();
    let all: Vec<&str> = text.lines().collect();
    all[all.len().saturating_sub(lines)..].join("\n")
}
