import logging
from queue import Queue
import threading

from corpora.tasks import run_sentiment_analysis


logger = logging.getLogger(__name__)
analysis_queue = Queue()
worker_lock = threading.Lock()
worker_thread = None


def enqueue_sentiment_analysis(run_id, work_ids):
    ensure_worker_started()
    analysis_queue.put((run_id, list(work_ids)))

    return f"local-{run_id}"


def ensure_worker_started():
    global worker_thread

    if worker_thread and worker_thread.is_alive():
        return

    with worker_lock:
        if worker_thread and worker_thread.is_alive():
            return

        worker_thread = threading.Thread(
            target=process_analysis_queue,
            name="sentiment-analysis",
            daemon=True,
        )
        worker_thread.start()


def process_analysis_queue():
    while True:
        run_id, work_ids = analysis_queue.get()

        try:
            run_sentiment_analysis(run_id, work_ids)
        except Exception:
            logger.exception("Фоновый анализ завершился ошибкой")
        finally:
            analysis_queue.task_done()
