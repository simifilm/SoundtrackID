// Prevents an additional console window on Windows in release mode.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use tauri::Manager;

fn find_free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .expect("no free port available")
        .local_addr()
        .unwrap()
        .port()
}

/// In production: return path to the bundled fiwi-server binary inside the .app.
/// In dev: return None so we fall back to spawning via Python.
fn find_bundled_server(app: &tauri::App) -> Option<PathBuf> {
    let bin = app
        .path()
        .resource_dir()
        .ok()?
        .join("fiwi-server")
        .join("fiwi-server");
    if bin.exists() { Some(bin) } else { None }
}

fn find_python() -> String {
    if let Ok(p) = std::env::var("FIWI_PYTHON") {
        return p;
    }
    #[cfg(target_os = "windows")]
    let venv = std::path::Path::new(".venv/Scripts/python.exe");
    #[cfg(not(target_os = "windows"))]
    let venv = std::path::Path::new(".venv/bin/python");
    if venv.exists() {
        return venv.to_str().unwrap().to_owned();
    }
    if cfg!(target_os = "windows") { "python".to_owned() } else { "python3".to_owned() }
}

/// Ask where to save a file from the page (results JSON/CSV, VIAN/MAVA exports) and
/// write it there; the webview would otherwise drop downloads straight into
/// Downloads. Returns `false` if the user cancelled the dialog.
#[tauri::command]
async fn save_file(
    window: tauri::WebviewWindow,
    filename: String,
    contents: Vec<u8>,
) -> Result<bool, String> {
    use tauri_plugin_dialog::DialogExt;
    let Some(path) = window
        .dialog()
        .file()
        .set_parent(&window)
        .set_file_name(filename)
        .blocking_save_file()
    else {
        return Ok(false);
    };
    let path = path.into_path().map_err(|e| e.to_string())?;
    std::fs::write(path, contents).map_err(|e| e.to_string())?;
    Ok(true)
}

fn wait_for_server(port: u16) -> bool {
    use std::net::TcpStream;
    let addr = format!("127.0.0.1:{}", port);
    let deadline = Instant::now() + Duration::from_secs(60);
    while Instant::now() < deadline {
        if TcpStream::connect(addr.as_str()).is_ok() {
            thread::sleep(Duration::from_millis(300));
            return true;
        }
        thread::sleep(Duration::from_millis(200));
    }
    false
}

fn main() {
    let port = find_free_port();

    // We need to know the resource dir before spawning, but Tauri's path resolver
    // isn't available until after Builder::build(). Work around this by checking
    // the standard macOS bundle layout directly.
    let bundled_bin: Option<PathBuf> = {
        if let Ok(exe) = std::env::current_exe() {
            #[cfg(target_os = "macos")]
            // Inside a .app: exe is at Contents/MacOS/, resources at Contents/Resources/
            let candidate = exe
                .parent()
                .and_then(|p| p.parent())
                .map(|p| p.join("Resources").join("fiwi-server").join("fiwi-server"))
                .filter(|p| p.exists());

            #[cfg(target_os = "windows")]
            // On Windows (NSIS/MSI), Tauri places resources in the install dir alongside the exe
            let candidate = exe
                .parent()
                .map(|p| p.join("fiwi-server").join("fiwi-server.exe"))
                .filter(|p| p.exists());

            #[cfg(not(any(target_os = "macos", target_os = "windows")))]
            let candidate: Option<PathBuf> = None;

            candidate
        } else {
            None
        }
    };

    let mut cmd = if let Some(ref bin) = bundled_bin {
        let mut c = Command::new(bin);
        c.args(["--port", &port.to_string(), "--host", "127.0.0.1"]);
        c
    } else {
        // Dev fallback: spawn via Python interpreter
        let python = find_python();
        let mut c = Command::new(&python);
        c.args(["-m", "soundtrackid", "--port", &port.to_string(), "--host", "127.0.0.1"]);
        c
    };

    // The server stops itself once the app has ended: a crash or Force Quit
    // leaves the app no chance to stop it (server.py).
    cmd.args(["--parent-pid", &std::process::id().to_string()]);
    cmd.stdout(Stdio::inherit()).stderr(Stdio::inherit());

    // The release app has no console (see windows_subsystem above), so Windows
    // would open a separate console window for the server process.
    #[cfg(all(target_os = "windows", not(debug_assertions)))]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    let proc = match cmd.spawn() {
        Ok(p) => p,
        Err(e) => {
            eprintln!("Failed to start server: {}", e);
            eprintln!("Set FIWI_PYTHON=/path/to/venv/bin/python and try again.");
            std::process::exit(1);
        }
    };

    let child: Arc<Mutex<Option<Child>>> = Arc::new(Mutex::new(Some(proc)));
    let child_for_event = child.clone();

    if !wait_for_server(port) {
        eprintln!("Server did not become ready within 60 seconds.");
        if let Some(mut p) = child.lock().unwrap().take() {
            let _ = p.kill();
        }
        std::process::exit(1);
    }

    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![save_file])
        .setup(move |app| {
            let _ = find_bundled_server(app); // satisfies the Manager import
            tauri::WebviewWindowBuilder::new(
                app,
                "main",
                tauri::WebviewUrl::External(
                    format!("http://127.0.0.1:{}/", port)
                        .parse()
                        .expect("invalid server URL"),
                ),
            )
            .title("SoundtrackID")
            .inner_size(1280.0, 860.0)
            .min_inner_size(900.0, 600.0)
            .disable_drag_drop_handler()
            .on_navigation(|url| {
                if url.host_str() == Some("127.0.0.1") {
                    return true;
                }
                // Open external links (Spotify, Apple Music, YouTube) in the system browser
                #[cfg(target_os = "macos")]
                let _ = std::process::Command::new("open").arg(url.as_str()).spawn();
                // Not `cmd /c start`: cmd cuts the URL at `&` and flashes a console window.
                #[cfg(target_os = "windows")]
                let _ = std::process::Command::new("rundll32")
                    .args(["url.dll,FileProtocolHandler", url.as_str()])
                    .spawn();
                false
            })
            .build()?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error building tauri application")
        // Every way of quitting ends here: Cmd+Q on macOS too, which closes no
        // window first, so a window's end would leave the server running.
        .run(move |_app, event| {
            if let tauri::RunEvent::Exit = event {
                if let Some(mut proc) = child_for_event.lock().unwrap().take() {
                    let _ = proc.kill();
                }
            }
        });
}
