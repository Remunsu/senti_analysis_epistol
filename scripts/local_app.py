import importlib
import importlib.util
from contextlib import closing
from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import sqlite3
import sys
import threading
import time
from urllib.request import build_opener, ProxyHandler
import webbrowser


IS_FROZEN = bool(getattr(sys, "frozen", False))
SOURCE_ROOT = Path(__file__).resolve().parents[1]
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", SOURCE_ROOT))
INSTALL_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else SOURCE_ROOT
BACKEND_DIR = RESOURCE_ROOT / "backend" if IS_FROZEN else SOURCE_ROOT / "backend"
SINGLE_INSTANCE_HANDLE = None
RUNTIME_STREAM = None
LOCAL_SERVER = None


def get_app_data_dir():
    configured_dir = os.getenv("APP_DATA_DIR")

    if configured_dir:
        return Path(configured_dir).expanduser().resolve()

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
    handler = RotatingFileHandler(
        logs_dir / "application.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[handler],
    )


def configure_standard_streams(app_data_dir):
    global RUNTIME_STREAM

    if sys.stdout is not None and sys.stderr is not None:
        return

    logs_dir = app_data_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    runtime_log_path = logs_dir / "runtime.log"

    if runtime_log_path.exists() and runtime_log_path.stat().st_size > 5 * 1024 * 1024:
        previous_log_path = logs_dir / "runtime.log.1"
        previous_log_path.unlink(missing_ok=True)
        runtime_log_path.replace(previous_log_path)

    RUNTIME_STREAM = runtime_log_path.open(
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


def run_self_check(url):
    check_runtime_dependencies()
    opener = build_opener(ProxyHandler({}))

    for path in ("/", "/api/works/?page=1"):
        with opener.open(f"{url}{path}", timeout=15) as response:
            if response.status != 200:
                raise RuntimeError(f"Self-check failed for {path}: HTTP {response.status}")

    print("Self-check completed successfully", flush=True)


def check_runtime_dependencies():
    for module_name in (
        "gliner",
        "huggingface_hub",
        "lxml",
        "onnxruntime",
        "pypdf",
        "torch",
        "transformers",
        "webview",
    ):
        importlib.import_module(module_name)

    import pymorphy3

    if not pymorphy3.MorphAnalyzer().parse("Штелину"):
        raise RuntimeError("Словари pymorphy3 недоступны")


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
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    from corpora.models import SentimentAnalysisRun

    migration_executor = MigrationExecutor(connection)
    migration_targets = migration_executor.loader.graph.leaf_nodes()

    if migration_executor.migration_plan(migration_targets):
        backup_sqlite_database(app_data_dir)

    call_command("migrate", interactive=False, verbosity=0)
    SentimentAnalysisRun.objects.filter(status="running").update(
        status="failed",
        error_message="Анализ был прерван закрытием приложения",
    )


def backup_sqlite_database(app_data_dir, keep=5):
    database_path = app_data_dir / "database.sqlite3"

    if not database_path.is_file() or database_path.stat().st_size == 0:
        return None

    backups_dir = app_data_dir / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_path = backups_dir / f"database-{timestamp}.sqlite3"
    try:
        with (
            closing(sqlite3.connect(database_path)) as source_connection,
            closing(sqlite3.connect(backup_path)) as backup_connection,
        ):
            source_connection.backup(backup_connection)
    except Exception:
        backup_path.unlink(missing_ok=True)
        raise

    old_backups = sorted(backups_dir.glob("database-*.sqlite3"), reverse=True)
    for old_backup in old_backups[keep:]:
        old_backup.unlink(missing_ok=True)

    return backup_path


def configure_model_paths(app_data_dir):
    from dotenv import load_dotenv

    load_dotenv(BACKEND_DIR / ".env")
    models_dir = app_data_dir / "models"
    sentiment_model_path = models_dir / "rubert-base-cased-russian-sentiment"
    os.environ.setdefault("SENTIMENT_MODEL_PATH", str(sentiment_model_path))
    os.environ.setdefault(
        "RECIPIENT_GLINER_MODEL_PATH",
        str(models_dir / "gliner_multi-v2.1"),
    )
    os.environ.setdefault("HF_HOME", str(models_dir / ".cache"))
    os.environ["HF_HUB_DISABLE_XET"] = "1"


def run_server(port):
    global LOCAL_SERVER

    from config.wsgi import application
    from waitress import create_server

    LOCAL_SERVER = create_server(application, host="127.0.0.1", port=port, threads=4)
    LOCAL_SERVER.run()


def stop_server():
    if LOCAL_SERVER is not None:
        LOCAL_SERVER.close()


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
        stop_server()


def main():
    if not acquire_single_instance():
        return

    app_data_dir = get_app_data_dir()
    app_data_dir.mkdir(parents=True, exist_ok=True)
    configure_standard_streams(app_data_dir)
    configure_logging(app_data_dir)
    configure_model_paths(app_data_dir)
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

    try:
        if "--self-check" in sys.argv:
            run_self_check(url)
            return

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
            if IS_FROZEN and "--browser" not in sys.argv:
                raise RuntimeError(
                    "Не удалось открыть окно приложения. Проверьте установку WebView2 Runtime."
                ) from error
            print(f"Не удалось открыть отдельное окно: {error}")
            open_in_browser(url, server_thread)
    finally:
        stop_server()
        server_thread.join(timeout=5)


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
