from concurrent.futures import ThreadPoolExecutor
import logging

from corpora.tasks import run_sentiment_analysis


logger = logging.getLogger(__name__)
analysis_executor = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="sentiment-analysis",
)


def enqueue_sentiment_analysis(run_id, work_ids):
    future = analysis_executor.submit(
        run_sentiment_analysis,
        run_id,
        list(work_ids),
    )
    future.add_done_callback(log_analysis_failure)

    return f"local-{run_id}"


def log_analysis_failure(future):
    exception = future.exception()

    if exception is not None:
        logger.error(
            "Фоновый анализ завершился ошибкой",
            exc_info=(type(exception), exception, exception.__traceback__),
        )
