import importlib.util
import os
from pathlib import Path
import socket
import sys
import threading
import time
import webbrowser


SOURCE_ROOT = Path(__file__).resolve().parents[1]
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", SOURCE_ROOT))
INSTALL_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else SOURCE_ROOT
BACKEND_DIR = SOURCE_ROOT / "backend"


def get_app_data_dir():
    if sys.platform == "win32":
        base_dir = Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base_dir = Path.home() / "Library" / "Application Support"
    else:
        base_dir = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local" / "share"))

    return base_dir / "SentimentAnalysis"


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


def prepare_django():
    sys.path.insert(0, str(BACKEND_DIR))
    from dotenv import load_dotenv

    load_dotenv(BACKEND_DIR / ".env")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.environ.setdefault("APP_DATA_DIR", str(get_app_data_dir()))
    os.environ.setdefault("FRONTEND_DIST", str(RESOURCE_ROOT / "frontend" / "dist"))
    os.environ.setdefault("SENTIMENT_MODEL_PATH", str(INSTALL_DIR / "models" / "sentiment"))
    os.environ.setdefault("RECIPIENT_GLINER_MODEL_PATH", str(INSTALL_DIR / "models" / "gliner"))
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
    prepare_django()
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


if __name__ == "__main__":
    main()
