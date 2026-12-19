import runpy
from pathlib import Path

import pytest

CONF = Path(__file__).parent / "gunicorn.conf.py"


def _carregar(monkeypatch, **env):
    for nome in ("WORKER_CLASS", "WORKER_THREADS", "WORKER_TIMEOUT", "WORKER_LOG_LEVEL"):
        monkeypatch.delenv(nome, raising=False)
    for nome, valor in env.items():
        monkeypatch.setenv(nome, valor)
    return runpy.run_path(str(CONF))


def test_padrao_e_gthread_com_threads(monkeypatch):
    conf = _carregar(monkeypatch)
    assert conf["worker_class"] == "gthread"
    assert conf["threads"] == 4
    assert conf["timeout"] == 120
    assert conf["loglevel"] == "info"


@pytest.mark.parametrize("threads", [None, "8"])
def test_worker_sync_fica_com_uma_thread(monkeypatch, threads):
    """Com threads > 1 o Gunicorn troca sync por gthread sem avisar; WORKER_CLASS=sync precisa valer."""
    env = {"WORKER_CLASS": "sync"} | ({"WORKER_THREADS": threads} if threads else {})
    conf = _carregar(monkeypatch, **env)
    assert conf["worker_class"] == "sync"
    assert conf["threads"] == 1


def test_variaveis_do_chart_sao_lidas(monkeypatch):
    conf = _carregar(monkeypatch, WORKER_TIMEOUT="30", WORKER_THREADS="2", WORKER_LOG_LEVEL="debug")
    assert (conf["timeout"], conf["threads"], conf["loglevel"]) == (30, 2, "debug")
