import multiprocessing
import os

from sc4py.env import env_as_bool

wsgi_app = "wsgi:application"
bind_port = os.getenv("VIRTUAL_PORT", "8000")
bind = f"0.0.0.0:{bind_port}"
default_web_concurrency = multiprocessing.cpu_count() * int(os.getenv("WORKER_PER_CPU", 2)) + 1
workers = int(os.getenv("WEB_CONCURRENCY", default_web_concurrency))
# gthread: cada worker atende várias requisições, então um Moodle lento não prende o worker inteiro.
# Neste modo o WORKER_TIMEOUT só detecta worker travado; o limite por requisição é o
# DJANGO_MOODLE_BATCH_DEADLINE (settings/integrations.py).
worker_class = os.getenv("WORKER_CLASS", "gthread")
# Com threads > 1 o Gunicorn troca "sync" por "gthread" sem avisar: só usa threads no gthread
threads = int(os.getenv("WORKER_THREADS", 4)) if worker_class == "gthread" else 1
worker_tmp_dir = os.getenv("WORKER_TMP_DIR", "/dev/shm")  # noqa S108
loglevel = os.getenv("WORKER_LOG_LEVEL", "info")
timeout = int(os.getenv("WORKER_TIMEOUT", 120))
error_logfile = "-"
errorlog = "-"
accesslog = env_as_bool("DJANGO_DEBUG", False) and "-" or None
access_logfile = env_as_bool("DJANGO_DEBUG", False) and "-" or None
capture_output = False
syslog = False
logger_class = "gunicorn.glogging.Logger"


def child_exit(server, worker):
    from prometheus_client import multiprocess

    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        multiprocess.mark_process_dead(worker.pid)
