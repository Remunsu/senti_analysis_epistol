import importlib.util
import logging
import os
from pathlib import Path
from queue import Empty, Queue
import socket
import sys
import threading
import time
import webbrowser


IS_FROZEN = bool(getattr(sys, "frozen", False))
SOURCE_ROOT = Path(__file__).resolve().parents[1]
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", SOURCE_ROOT))
INSTALL_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else SOURCE_ROOT
BACKEND_DIR = RESOURCE_ROOT / "backend" if IS_FROZEN else SOURCE_ROOT / "backend"
SINGLE_INSTANCE_HANDLE = None
RUNTIME_STREAM = None


def get_app_data_dir():
    if IS_FROZEN:
        return INSTALL_DIR / "data"

    if sys.platform == "win32":
        base_dir = Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base_dir = Path.home() / "Library" / "Application Support"
    else:
        base_dir = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local" / "share"))

    return base_dir / "SentimentAnalysis"


def configure_logging(app_data_dir):
    logs_dir = app_data_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=logs_dir / "application.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def configure_standard_streams(app_data_dir):
    global RUNTIME_STREAM

    if sys.stdout is not None and sys.stderr is not None:
        return

    logs_dir = app_data_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    RUNTIME_STREAM = (logs_dir / "runtime.log").open(
        "a",
        encoding="utf-8",
        buffering=1,
    )

    if sys.stdout is None:
        sys.stdout = RUNTIME_STREAM

    if sys.stderr is None:
        sys.stderr = RUNTIME_STREAM


def acquire_single_instance():
    global SINGLE_INSTANCE_HANDLE

    if sys.platform != "win32":
        return True

    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, "Local\\SentimentAnalysisDesktopApp")

    if not handle:
        raise OSError("Не удалось создать блокировку приложения")

    if kernel32.GetLastError() == 183:
        kernel32.CloseHandle(handle)
        ctypes.windll.user32.MessageBoxW(
            0,
            "Приложение уже запущено.",
            "Sentiment Analysis",
            0x40,
        )
        return False

    SINGLE_INSTANCE_HANDLE = handle

    return True


def get_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_server(port, timeout=20):
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)

    raise RuntimeError("Локальный сервер не запустился")


def prepare_django(app_data_dir):
    sys.path.insert(0, str(BACKEND_DIR))
    from dotenv import load_dotenv

    load_dotenv(BACKEND_DIR / ".env")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.environ["APP_DATA_DIR"] = str(app_data_dir)
    os.environ.setdefault("FRONTEND_DIST", str(RESOURCE_ROOT / "frontend" / "dist"))
    os.environ.setdefault("DEBUG", "False")

    import django

    django.setup()

    from django.core.management import call_command
    from corpora.models import SentimentAnalysisRun

    call_command("migrate", interactive=False, verbosity=0)
    SentimentAnalysisRun.objects.filter(status="running").update(
        status="failed",
        error_message="Анализ был прерван закрытием приложения",
    )


def run_server(port):
    from config.wsgi import application
    from waitress import serve

    serve(application, host="127.0.0.1", port=port, threads=4)


def ensure_local_models(app_data_dir):
    try:
        from model_manager import configure_model_environment, ensure_models, models_are_ready
    except ImportError:
        from scripts.model_manager import (
            configure_model_environment,
            ensure_models,
            models_are_ready,
        )

    paths = configure_model_environment(app_data_dir)

    if models_are_ready(paths):
        return

    if sys.platform == "win32":
        try:
            download_models_with_window(paths, ensure_models)
            return
        except ImportError:
            pass

    ensure_models(paths, progress=lambda message: print(message, flush=True))


def download_models_with_window(paths, ensure_models):
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("Подготовка Sentiment Analysis")
    root.geometry("520x190")
    root.resizable(False, False)
    root.protocol("WM_DELETE_WINDOW", lambda: None)

    frame = ttk.Frame(root, padding=24)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="Первоначальная настройка", font=("Segoe UI", 14, "bold")).pack(
        anchor="w"
    )
    status = tk.StringVar(value="Подготовка загрузки моделей...")
    ttk.Label(frame, textvariable=status, wraplength=460).pack(anchor="w", pady=(14, 12))
    progress_bar = ttk.Progressbar(frame, mode="indeterminate")
    progress_bar.pack(fill="x")
    progress_bar.start(12)
    ttk.Label(
        frame,
        text="Это требуется только при первом запуске. Не закрывайте приложение.",
    ).pack(anchor="w", pady=(12, 0))

    events = Queue()

    def report(message):
        events.put(("progress", message))

    def download():
        try:
            ensure_models(paths, progress=report)
            events.put(("done", None))
        except Exception as error:
            events.put(("error", error))

    threading.Thread(target=download, name="model-downloader", daemon=True).start()
    result = {"error": None}

    def process_events():
        try:
            while True:
                event, value = events.get_nowait()
                if event == "progress":
                    status.set(value)
                elif event == "done":
                    progress_bar.stop()
                    root.destroy()
                    return
                elif event == "error":
                    result["error"] = value
                    progress_bar.stop()
                    root.destroy()
                    return
        except Empty:
            root.after(100, process_events)

    root.after(100, process_events)
    root.mainloop()

    if result["error"]:
        raise result["error"]


def native_webview_available():
    if not sys.platform.startswith("linux"):
        return True

    return any(
        importlib.util.find_spec(module_name) is not None
        for module_name in ("gi", "qtpy")
    )


def open_in_browser(url, server_thread):
    print(f"Приложение доступно по адресу: {url}")
    if not webbrowser.open(url):
        print("Не удалось открыть браузер автоматически. Откройте адрес вручную.")

    print("Для остановки приложения нажмите Ctrl+C.")
    try:
        while server_thread.is_alive():
            server_thread.join(timeout=1)
    except KeyboardInterrupt:
        print("\nПриложение остановлено.")


def main():
    if not acquire_single_instance():
        return

    app_data_dir = get_app_data_dir()
    app_data_dir.mkdir(parents=True, exist_ok=True)
    configure_standard_streams(app_data_dir)
    configure_logging(app_data_dir)
    ensure_local_models(app_data_dir)
    prepare_django(app_data_dir)
    port = get_free_port()
    server_thread = threading.Thread(
        target=run_server,
        args=(port,),
        name="local-web-server",
        daemon=True,
    )
    server_thread.start()
    wait_for_server(port)
    url = f"http://127.0.0.1:{port}"

    if "--browser" in sys.argv or not native_webview_available():
        open_in_browser(url, server_thread)
        return

    try:
        import webview
    except ImportError:
        open_in_browser(url, server_thread)
        return

    try:
        webview.create_window(
            "Анализ тональности",
            url,
            width=1400,
            height=900,
            min_size=(960, 640),
        )
        webview.start()
    except Exception as error:
        print(f"Не удалось открыть отдельное окно: {error}")
        open_in_browser(url, server_thread)


def show_fatal_error(error):
    message = f"Не удалось запустить приложение.\n\n{error}"
    logging.error(
        "Application startup failed",
        exc_info=(type(error), error, error.__traceback__),
    )
    print(message)

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, "Sentiment Analysis", 0x10)
        except Exception:
            pass


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        show_fatal_error(error)
        raise SystemExit(1)
