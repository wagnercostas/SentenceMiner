import ctypes
import datetime
import inspect
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

import requests
import uvicorn
import webview

try:
    import pystray
    from PIL import Image, ImageDraw, ImageFont
except Exception:
    pystray = None
    Image = None
    ImageDraw = None
    ImageFont = None

APP_HOST = "127.0.0.1"
APP_PORT = 8000
APP_URL = f"http://{APP_HOST}:{APP_PORT}"
ANKI_CONNECT_URL = "http://127.0.0.1:8766"
APP_DATA_DIR = Path(os.getenv("APPDATA", ".")) / "SentenceMiner"
CONFIG_PATH = APP_DATA_DIR / "config.json"
LOG_PATH = APP_DATA_DIR / "desktop.log"

SW_SHOWMINIMIZED = 2
SW_MINIMIZE = 6
SW_SHOWMINNOACTIVE = 7
SW_RESTORE = 9


def _ensure_safe_stdio() -> None:
    try:
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    if sys.stdout is None:
        try:
            sys.stdout = open(LOG_PATH, "a", encoding="utf-8")
        except Exception:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        try:
            sys.stderr = open(LOG_PATH, "a", encoding="utf-8")
        except Exception:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")


_ensure_safe_stdio()

from app import (  # noqa: E402
    app as fastapi_app,
    get_auto_manage_anki,
    get_resource_path,
    is_autostart_enabled,
    set_anki_launched_by_sm,
    set_autostart_enabled,
    set_auto_manage_anki,
)

anki_launched_by_sm = False
anki_started_by_us = False  # backward-compatible alias kept in sync with anki_launched_by_sm
_anki_pid: Optional[int] = None
_closing_handled = False
_allow_real_exit = False
_uvicorn_server: Optional[uvicorn.Server] = None
_webview_window = None
_tray_icon = None


def log_event(message: str) -> None:
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {message}\n"
    try:
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(line)
    except Exception:
        pass


def is_anki_running() -> bool:
    try:
        response = requests.post(
            ANKI_CONNECT_URL,
            json={"action": "version", "version": 6},
            timeout=1.5,
        )
        if response.status_code != 200:
            return False
        data = response.json()
        return data.get("error") is None and data.get("result") is not None
    except Exception:
        return False


def _load_config() -> dict:
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_config(data: dict) -> None:
    try:
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as exc:
        log_event(f"Falha ao salvar config.json: {exc}")


def _prompt_for_anki_exe() -> Optional[str]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        selected = filedialog.askopenfilename(
            title="Selecione o executável do Anki (anki.exe)",
            filetypes=[("Executável do Anki", "anki.exe"), ("Executáveis", "*.exe")],
        )
        root.destroy()
        if selected and os.path.isfile(selected):
            cfg = _load_config()
            cfg["anki_path"] = selected
            _save_config(cfg)
            log_event(f"Caminho do Anki selecionado pelo usuário: {selected}")
            return selected
    except Exception as exc:
        log_event(f"Não foi possível abrir seletor do Anki: {exc}")
    return None


def _find_anki_executable(allow_prompt: bool = True) -> Optional[str]:
    cfg = _load_config()
    saved_path = str(cfg.get("anki_path") or "").strip()
    if saved_path and os.path.isfile(saved_path):
        return saved_path

    candidates = [
        os.path.join(os.getenv("LOCALAPPDATA", ""), "Programs", "Anki", "anki.exe"),
        r"C:\Program Files\Anki\anki.exe",
        r"C:\Program Files (x86)\Anki\anki.exe",
    ]
    which_anki = shutil.which("anki")
    if which_anki:
        candidates.append(which_anki)

    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            cfg["anki_path"] = candidate
            _save_config(cfg)
            return candidate

    if allow_prompt:
        return _prompt_for_anki_exe()
    return None


# --- Win32 Window Helpers for Silent Anki Background Control ---


def _is_anki_window_title(title: str) -> bool:
    clean = (title or "").strip()
    if not clean:
        return False
    lower = clean.lower()
    return lower == "anki" or lower.endswith("- anki") or lower.endswith("– anki")


def _find_anki_hwnds(
    anki_pid: Optional[int] = None, visible_only: bool = True
) -> list[int]:
    if sys.platform != "win32":
        return []
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        matched: list[int] = []

        def _enum_cb(hwnd, _lparam):
            try:
                if visible_only and not user32.IsWindowVisible(hwnd):
                    return True
                pid = ctypes.c_ulong(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pid_match = bool(anki_pid and pid.value == anki_pid)

                length = user32.GetWindowTextLengthW(hwnd)
                title = ""
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = buf.value

                if pid_match or _is_anki_window_title(title):
                    if title or pid_match:
                        matched.append(int(hwnd))
            except Exception:
                pass
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        return matched
    except Exception as exc:
        log_event(f"Falha ao enumerar janelas Win32 do Anki: {exc}")
        return []


def force_minimize_anki_windows(
    anki_pid: Optional[int],
    duration_seconds: float = 8.0,
    interval: float = 0.25,
) -> int:
    """Monitor Anki windows via Win32 API and keep them minimized without stealing focus."""
    if sys.platform != "win32":
        return 0

    user32 = ctypes.windll.user32
    minimized_hwnds: set[int] = set()
    deadline = time.monotonic() + max(0.5, duration_seconds)
    anki_ready_at: Optional[float] = None

    while time.monotonic() < deadline:
        hwnds = _find_anki_hwnds(anki_pid=anki_pid, visible_only=True)
        for hwnd in hwnds:
            try:
                if not user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, SW_MINIMIZE)
                    if not user32.IsIconic(hwnd):
                        user32.ShowWindow(hwnd, SW_SHOWMINIMIZED)
                minimized_hwnds.add(hwnd)
            except Exception:
                pass

        if minimized_hwnds and is_anki_running():
            if anki_ready_at is None:
                anki_ready_at = time.monotonic()
            # Keep monitoring briefly (0.5s) for any secondary Qt popup, then exit early
            elif time.monotonic() - anki_ready_at >= 0.5:
                break

        time.sleep(interval)

    if minimized_hwnds:
        log_event(
            f"Janelas do Anki minimizadas silenciosamente via Win32 ({len(minimized_hwnds)} janela(s))."
        )
    return len(minimized_hwnds)


def show_anki_windows() -> None:
    """Restore/focus Anki Desktop window from the tray menu, or launch Anki if closed."""
    hwnds = _find_anki_hwnds(anki_pid=_anki_pid, visible_only=False)
    if hwnds and sys.platform == "win32":
        user32 = ctypes.windll.user32
        for hwnd in hwnds:
            try:
                user32.ShowWindow(hwnd, SW_RESTORE)
                user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
        log_event("Janela do Anki Desktop restaurada pela bandeja.")
        return

    if not is_anki_running():
        anki_exe = _find_anki_executable(allow_prompt=False)
        if anki_exe:
            try:
                subprocess.Popen([anki_exe], close_fds=True)
                log_event(f"Anki Desktop aberto pelo menu da bandeja: {anki_exe}")
            except Exception as exc:
                log_event(f"Falha ao abrir Anki Desktop: {exc}")


def _set_anki_launched_flag(launched: bool) -> None:
    global anki_launched_by_sm, anki_started_by_us
    anki_launched_by_sm = bool(launched)
    anki_started_by_us = anki_launched_by_sm
    try:
        set_anki_launched_by_sm(anki_launched_by_sm)
    except Exception:
        pass


def is_auto_manage_anki_enabled() -> bool:
    cfg = _load_config()
    if "auto_manage_anki" in cfg:
        return bool(cfg["auto_manage_anki"])
    try:
        return bool(get_auto_manage_anki())
    except Exception:
        return True


def start_anki_background(allow_prompt: bool = False) -> bool:
    global _anki_pid

    if is_anki_running():
        _set_anki_launched_flag(False)
        log_event("Anki já estava em execução. Mantendo controle com o usuário (anki_launched_by_sm=False).")
        return True

    if not is_auto_manage_anki_enabled():
        _set_anki_launched_flag(False)
        log_event("Gerenciamento automático do Anki desativado (auto_manage_anki=False); mantendo Anki fechado.")
        return False

    anki_exe = _find_anki_executable(allow_prompt=allow_prompt)
    if not anki_exe:
        _set_anki_launched_flag(False)
        log_event("anki.exe não encontrado nos caminhos padrão; continuando sem iniciar o Anki.")
        return False

    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = SW_SHOWMINNOACTIVE
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        proc = subprocess.Popen(
            [anki_exe],
            startupinfo=startupinfo,
            creationflags=creationflags,
            close_fds=True,
        )
        _anki_pid = proc.pid
        _set_anki_launched_flag(True)
        log_event(f"Anki iniciado em segundo plano (PID {proc.pid}, anki_launched_by_sm=True): {anki_exe}")
    except Exception as exc:
        _set_anki_launched_flag(False)
        _anki_pid = None
        log_event(f"Erro ao iniciar Anki em segundo plano: {exc}")
        return False

    monitor_thread = threading.Thread(
        target=force_minimize_anki_windows,
        args=(_anki_pid, 8.0, 0.25),
        name="AnkiSilentMinimizer",
        daemon=True,
    )
    monitor_thread.start()
    return True


def sync_ankiweb_now() -> bool:
    if not is_anki_running():
        log_event("Sincronização manual ignorada: AnkiConnect indisponível.")
        return False
    try:
        sync_resp = requests.post(
            ANKI_CONNECT_URL,
            json={"action": "sync", "version": 6},
            timeout=30,
        )
        log_event(
            f"Sincronização AnkiWeb concluída: HTTP {sync_resp.status_code} {sync_resp.text[:200]}"
        )
        return sync_resp.status_code == 200
    except Exception as exc:
        log_event(f"Falha ao sincronizar com AnkiWeb: {exc}")
        return False


def _is_backend_up() -> bool:
    try:
        resp = requests.get(f"{APP_URL}/api/extension/health", timeout=1.0)
        return resp.status_code == 200
    except Exception:
        return False


def _start_uvicorn_thread() -> None:
    global _uvicorn_server

    if _is_backend_up():
        log_event("Backend já está ativo em http://127.0.0.1:8000; reutilizando.")
        return

    config = uvicorn.Config(
        fastapi_app,
        host=APP_HOST,
        port=APP_PORT,
        log_config=None,
    )
    _uvicorn_server = uvicorn.Server(config)

    def _run() -> None:
        try:
            _uvicorn_server.run()
        except Exception as exc:
            log_event(f"Erro no servidor Uvicorn embutido: {exc}")

    thread = threading.Thread(target=_run, name="SentenceMinerServer", daemon=True)
    thread.start()
    log_event("Thread Uvicorn iniciada em 127.0.0.1:8000.")


def _wait_for_backend(timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _is_backend_up():
            log_event("Servidor FastAPI pronto na porta 8000.")
            return True
        time.sleep(0.25)
    log_event("Tempo limite aguardando o servidor FastAPI subir.")
    return False


# --- Silent Startup Maintenance (Audio Cache Cleanup & Online SQLite Backup) ---

AUDIO_CACHE_MAX_AGE_SECONDS = 7 * 86400
MUSIC_CACHE_MAX_BYTES = 500 * 1024 * 1024
MUSIC_CACHE_MIN_AGE_SECONDS = 3 * 86400
MAX_DB_BACKUPS = 5


def run_startup_maintenance(app_data_dir: Optional[Path] = None) -> dict:
    """Clean stale audio_cache MP3 files (>7d) and maintain 5 rotating daily SQLite backups."""
    base_dir = Path(app_data_dir) if app_data_dir is not None else APP_DATA_DIR
    audio_cache_dir = base_dir / "audio_cache"
    backups_dir = base_dir / "backups"
    db_path = base_dir / "vocab.db"

    summary = {
        "cleaned_audio_count": 0,
        "backup_created": False,
        "backup_path": "",
        "pruned_backups": 0,
    }

    # 1. Clean stale temporary .mp3 files (> 7 days old) in audio_cache/
    try:
        if audio_cache_dir.is_dir():
            now_ts = time.time()
            for entry in list(audio_cache_dir.iterdir()):
                if not entry.is_file():
                    continue
                if entry.suffix.lower() != ".mp3":
                    continue
                try:
                    age = now_ts - entry.stat().st_mtime
                    if age > AUDIO_CACHE_MAX_AGE_SECONDS:
                        entry.unlink()
                        summary["cleaned_audio_count"] += 1
                        # Also remove paired boundary json cache if present
                        paired_json = entry.with_suffix(".json")
                        if paired_json.is_file():
                            try:
                                paired_json.unlink()
                            except OSError:
                                pass
                except OSError:
                    # Ignore files currently locked/in use
                    continue
            if summary["cleaned_audio_count"] > 0:
                log_event(
                    f"Manutenção silenciosa: {summary['cleaned_audio_count']} arquivo(s) MP3 antigo(s) removido(s) de audio_cache."
                )
    except Exception as exc:
        log_event(f"Falha silenciosa na limpeza de audio_cache: {exc}")

    # 1b. Enforce configurable size cap (500 MB) on music_cache/ preserving recent tracks (< 3 days)
    try:
        music_cache_dir = base_dir / "music_cache"
        if music_cache_dir.is_dir():
            now_ts = time.time()
            media_entries = []
            total_bytes = 0
            for entry in list(music_cache_dir.iterdir()):
                if not entry.is_file():
                    continue
                try:
                    st = entry.stat()
                    total_bytes += st.st_size
                    if entry.suffix.lower() in {".m4a", ".mp3", ".mp4", ".webm"} and (now_ts - st.st_mtime) > MUSIC_CACHE_MIN_AGE_SECONDS:
                        media_entries.append((st.st_mtime, st.st_size, entry))
                except OSError:
                    continue
            if total_bytes > MUSIC_CACHE_MAX_BYTES and media_entries:
                media_entries.sort(key=lambda t: t[0])
                for _mtime, fsize, entry in media_entries:
                    if total_bytes <= MUSIC_CACHE_MAX_BYTES:
                        break
                    try:
                        entry.unlink()
                        total_bytes -= fsize
                    except OSError:
                        continue
    except Exception as exc:
        log_event(f"Falha silenciosa na limpeza de music_cache: {exc}")

    # 2. Rotating safe online SQLite backup (max 1 per day, keep 5 most recent)
    try:
        backups_dir.mkdir(parents=True, exist_ok=True)
        if db_path.is_file() and db_path.stat().st_size > 0:
            now_dt = datetime.datetime.now()
            today_prefix = f"vocab_backup_{now_dt.strftime('%Y%m%d')}_"
            existing_today = list(backups_dir.glob(f"{today_prefix}*.db"))

            if not existing_today:
                backup_name = f"vocab_backup_{now_dt.strftime('%Y%m%d_%H%M%S')}.db"
                backup_path = backups_dir / backup_name
                src_conn = None
                dst_conn = None
                try:
                    src_conn = sqlite3.connect(str(db_path), timeout=10.0)
                    dst_conn = sqlite3.connect(str(backup_path))
                    src_conn.backup(dst_conn)
                    summary["backup_created"] = True
                    summary["backup_path"] = str(backup_path)
                    log_event(f"Backup diário online do banco criado: {backup_name}")
                finally:
                    if dst_conn is not None:
                        try:
                            dst_conn.close()
                        except Exception:
                            pass
                    if src_conn is not None:
                        try:
                            src_conn.close()
                        except Exception:
                            pass

            # Keep only the 5 most recent backups
            all_backups = sorted(
                (p for p in backups_dir.glob("vocab_backup_*.db") if p.is_file()),
                key=lambda p: (p.name, p.stat().st_mtime),
                reverse=True,
            )
            for stale_backup in all_backups[MAX_DB_BACKUPS:]:
                try:
                    stale_backup.unlink()
                    summary["pruned_backups"] += 1
                except OSError:
                    continue
            if summary["pruned_backups"] > 0:
                log_event(
                    f"Rotação de backups: {summary['pruned_backups']} backup(s) antigo(s) removido(s)."
                )
    except Exception as exc:
        log_event(f"Falha silenciosa no backup do banco SQLite: {exc}")

    return summary


# --- System Tray Icon & Lifecycle ---


def _resolve_asset_path(rel_path: str) -> Optional[Path]:
    candidates = [
        Path(get_resource_path(rel_path)),
        Path(__file__).resolve().parent / rel_path,
        Path(sys.executable).resolve().parent / rel_path,
        Path(sys.executable).resolve().parent / "_internal" / rel_path,
    ]
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except Exception:
            continue
    return None


def create_tray_icon_image():
    """Load the official geometric Sentence Miner logo for the Windows System Tray."""
    if Image is None or ImageDraw is None:
        return None

    for rel in ("assets/tray-dark.png", "assets/app.ico", "static/favicon-128.png"):
        asset = _resolve_asset_path(rel)
        if asset is not None:
            try:
                with Image.open(asset) as loaded:
                    return loaded.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
            except Exception:
                continue

    # Pure-Pillow fallback matching the exact Sentence Miner geometric dark tray symbol
    size = 64
    scale = 4
    canvas = size * scale
    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    def sc(val: float) -> float:
        return (val / 128.0) * canvas

    bg = (26, 32, 44, 255)          # #1A202C
    pill = (242, 155, 94, 255)      # #F29B5E
    mined = (245, 243, 238, 255)    # #F5F3EE

    draw.rounded_rectangle(
        [(sc(4), sc(4)), (canvas - sc(4), canvas - sc(4))],
        radius=sc(28),
        fill=bg,
        outline=(242, 155, 94, 220),
        width=max(1, int(round(sc(3)))),
    )

    def draw_pill(x: float, y: float, w: float, h: float, color) -> None:
        draw.rounded_rectangle(
            [(sc(x), sc(y)), (sc(x + w), sc(y + h))],
            radius=sc(h / 2.0),
            fill=color,
        )

    draw_pill(24, 30, 54, 15, pill)
    draw_pill(24, 56.5, 18, 15, pill)
    draw_pill(48, 56.5, 38, 15, mined)
    draw_pill(92, 56.5, 14, 15, pill)
    draw_pill(24, 83, 76, 15, pill)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def show_main_window() -> None:
    if _webview_window is None:
        return
    try:
        _webview_window.show()
    except Exception as exc:
        log_event(f"Falha em window.show(): {exc}")
    try:
        _webview_window.restore()
    except Exception:
        pass


def shutdown_managed_anki() -> None:
    """Sync AnkiWeb and gracefully close Anki via AnkiConnect ONLY if launched by SentenceMiner.

    NEVER uses taskkill or terminate() on anki.exe so .anki2 saving and exit sync complete cleanly.
    """
    if not anki_launched_by_sm:
        log_event("Anki não foi iniciado pelo SentenceMiner (anki_launched_by_sm=False); mantendo aberto.")
        return

    url = ANKI_CONNECT_URL
    try:
        # 1. Força sincronização completa (cards + áudios) com o AnkiWeb antes de fechar
        sync_resp = requests.post(url, json={"action": "sync", "version": 6}, timeout=15)
        log_event(f"Sincronização AnkiWeb antes de sair: HTTP {sync_resp.status_code}")
    except Exception as exc:
        log_event(f"Falha ao sincronizar AnkiWeb antes de sair: {exc}")

    try:
        # 2. Encerra o Anki de forma limpa via AnkiConnect (sem matar o processo anki.exe à força)
        exit_resp = requests.post(url, json={"action": "guiExitAnki", "version": 6}, timeout=5)
        log_event(f"Encerramento limpo do Anki solicitado via guiExitAnki: HTTP {exit_resp.status_code}")
    except Exception as exc:
        log_event(f"Falha ao solicitar guiExitAnki: {exc}")


def perform_real_shutdown() -> None:
    global _closing_handled
    if _closing_handled:
        return
    _closing_handled = True

    log_event("Encerrando Sentence Miner via menu da bandeja...")
    shutdown_managed_anki()

    if _tray_icon is not None:
        try:
            _tray_icon.stop()
        except Exception:
            pass

    if _uvicorn_server is not None:
        _uvicorn_server.should_exit = True


def on_window_closing() -> bool:
    """Intercept the window 'X' button to hide to the System Tray instead of exiting."""
    if _allow_real_exit:
        perform_real_shutdown()
        return True

    if _webview_window is not None:
        try:
            _webview_window.hide()
            log_event(
                "Janela minimizada para a bandeja do sistema (FastAPI ativo em http://127.0.0.1:8000)."
            )
        except Exception as exc:
            log_event(f"Falha ao ocultar janela para a bandeja: {exc}")
    return False


def _on_tray_open(_icon, _item) -> None:
    show_main_window()


def _on_tray_open_anki(_icon, _item) -> None:
    threading.Thread(target=show_anki_windows, daemon=True).start()


def _on_tray_sync_anki(_icon, _item) -> None:
    threading.Thread(target=sync_ankiweb_now, daemon=True).start()


def _on_tray_toggle_autostart(icon, _item) -> None:
    try:
        next_state = not is_autostart_enabled()
        set_autostart_enabled(next_state)
        log_event(f"Autostart com o Windows alterado via bandeja: {next_state}")
        try:
            icon.update_menu()
        except Exception:
            pass
    except Exception as exc:
        log_event(f"Erro ao alternar autostart via bandeja: {exc}")


def _on_tray_toggle_auto_manage_anki(icon, _item) -> None:
    try:
        next_state = not is_auto_manage_anki_enabled()
        set_auto_manage_anki(next_state)
        log_event(f"Gerenciamento automático do Anki alterado via bandeja: {next_state}")
        try:
            icon.update_menu()
        except Exception:
            pass
    except Exception as exc:
        log_event(f"Erro ao alternar gerenciamento automático do Anki: {exc}")


def _on_tray_quit(_icon, _item) -> None:
    global _allow_real_exit
    _allow_real_exit = True

    def _shutdown_worker() -> None:
        perform_real_shutdown()
        if _webview_window is not None:
            try:
                _webview_window.destroy()
            except Exception as exc:
                log_event(f"Falha ao destruir janela WebView: {exc}")
        time.sleep(0.3)
        os._exit(0)

    threading.Thread(target=_shutdown_worker, name="SentenceMinerExit", daemon=True).start()


def start_system_tray() -> None:
    global _tray_icon
    if pystray is None:
        log_event("pystray indisponível; bandeja do sistema desabilitada.")
        return

    icon_image = create_tray_icon_image()
    if icon_image is None:
        log_event("Pillow indisponível; bandeja do sistema desabilitada.")
        return

    menu = pystray.Menu(
        pystray.MenuItem("Abrir Sentence Miner", _on_tray_open, default=True),
        pystray.MenuItem("Abrir Anki Desktop", _on_tray_open_anki),
        pystray.MenuItem("Sincronizar AnkiWeb agora", _on_tray_sync_anki),
        pystray.MenuItem(
            "Iniciar com o Windows",
            _on_tray_toggle_autostart,
            checked=lambda _item: is_autostart_enabled(),
        ),
        pystray.MenuItem(
            "Gerenciar Anki automaticamente",
            _on_tray_toggle_auto_manage_anki,
            checked=lambda _item: is_auto_manage_anki_enabled(),
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Sair (Sincronizar e Encerrar)", _on_tray_quit),
    )

    _tray_icon = pystray.Icon(
        "SentenceMiner",
        icon_image,
        "Sentence Miner (127.0.0.1:8000)",
        menu=menu,
    )
    _tray_icon.run_detached()
    log_event("Ícone na bandeja do sistema (System Tray) iniciado.")


def parse_start_minimized(argv: Optional[list[str]] = None) -> bool:
    args = argv if argv is not None else sys.argv[1:]
    return any(str(arg).strip().lower() in ("--minimized", "--background") for arg in args)


def main() -> None:
    global _webview_window
    start_minimized = parse_start_minimized()
    log_event(
        f"=== Iniciando Sentence Miner Desktop (minimized={start_minimized}) ==="
    )

    _start_uvicorn_thread()
    threading.Thread(
        target=run_startup_maintenance,
        name="StartupMaintenance",
        daemon=True,
    ).start()
    threading.Thread(
        target=start_anki_background,
        kwargs={"allow_prompt": False},
        name="AnkiAutoLauncher",
        daemon=True,
    ).start()
    _wait_for_backend(timeout=15.0)

    _webview_window = webview.create_window(
        "Sentence Miner",
        APP_URL,
        width=1360,
        height=880,
        text_select=True,
        hidden=start_minimized,
    )
    _webview_window.events.closing += on_window_closing

    start_system_tray()
    start_kwargs = {}
    ico_path = _resolve_asset_path("assets/app.ico")
    if ico_path is not None:
        try:
            sig = inspect.signature(webview.start)
            if "icon" in sig.parameters:
                start_kwargs["icon"] = str(ico_path)
        except Exception:
            pass
    webview.start(**start_kwargs)

    if _allow_real_exit:
        perform_real_shutdown()
    log_event("=== Sentence Miner Desktop encerrado ===")


if __name__ == "__main__":
    main()
