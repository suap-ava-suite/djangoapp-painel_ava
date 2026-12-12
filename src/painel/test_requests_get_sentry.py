import logging
from contextlib import contextmanager
from http.client import HTTPException
from unittest.mock import MagicMock, patch

import pytest
import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport

from painel import diagnostico
from painel.models import Ambiente
from painel.v1.services import get_json_api, requests_get


class TransporteColetor(Transport):
    def __init__(self, eventos):
        super().__init__()
        self.eventos = eventos

    def capture_envelope(self, envelope):
        self.eventos.append(envelope)


@contextmanager
def _sentry_logging_client():
    eventos = []
    client = sentry_sdk.Client(
        dsn="http://k@localhost/1",
        integrations=[LoggingIntegration(level=logging.INFO, event_level=logging.ERROR)],
        default_integrations=False,
        auto_enabling_integrations=False,
        transport=TransporteColetor(eventos),
    )
    try:
        with sentry_sdk.new_scope() as scope:
            scope.set_client(client)
            yield eventos
        client.flush()
    finally:
        client.close()


def _resposta(status: int, corpo: str = "erro", reason: str = "Internal Server Error") -> MagicMock:
    resp = MagicMock()
    resp.ok = 200 <= status < 300
    resp.status_code = status
    resp.reason = reason
    resp.content = corpo.encode("utf-8")
    resp.headers = {"Content-Type": "text/html"}
    return resp


def _ambiente_teste() -> Ambiente:
    return Ambiente.objects.create(
        nome="Moodle de Teste",
        url="https://projetos.ava.ifrn.edu.br",
        token="token123",
        cor_mestra="#ffffff",
    )


@pytest.mark.parametrize(
    "status, reason",
    [
        (500, "Internal Server Error"),
        (502, "Bad Gateway"),
        (503, "Service Unavailable"),
        (504, "Gateway Timeout"),
    ],
)
def test_requests_get_erro_http_loga_warning_e_nao_error(status, reason):
    url = "https://projetos.ava.ifrn.edu.br/admin/tool/painelava/api/?get_diarios&username=x&segredo=abc"
    with (
        patch("painel.v1.services.requests.get", return_value=_resposta(status, "<html>erro</html>", reason)),
        patch("painel.v1.services.logger") as log,
        pytest.raises(HTTPException) as exc_info,
    ):
        requests_get(url)

    exc = exc_info.value
    assert exc.status == status
    assert exc.reason == reason
    assert exc.body == "<html>erro</html>"
    assert exc.url == url
    assert exc.headers == {"Content-Type": "text/html"}

    log.warning.assert_called_once()
    mensagem = log.warning.call_args.args[0]
    assert "https://projetos.ava.ifrn.edu.br/admin/tool/painelava/api/" in mensagem
    assert f"{status} - {reason}" in mensagem
    assert "?" not in mensagem
    assert "segredo" not in mensagem
    log.error.assert_not_called()
    log.info.assert_not_called()


def test_requests_get_404_continua_logando_info():
    url = "https://projetos.ava.ifrn.edu.br/admin/tool/painelava/api/?get_diarios&username=x&segredo=abc"
    corpo = '{"error": {"message": "Usuário não encontrado.", "code": 404}}'
    with (
        patch("painel.v1.services.requests.get", return_value=_resposta(404, corpo, "Not Found")),
        patch("painel.v1.services.logger") as log,
        pytest.raises(HTTPException) as exc_info,
    ):
        requests_get(url)

    exc = exc_info.value
    assert exc.status == 404
    assert exc.reason == "Not Found"
    assert exc.body == corpo
    assert exc.url == url

    log.info.assert_called_once()
    mensagem = log.info.call_args.args[0]
    assert "https://projetos.ava.ifrn.edu.br/admin/tool/painelava/api/" in mensagem
    assert "404 - Not Found" in mensagem
    assert "?" not in mensagem
    assert "segredo" not in mensagem
    log.warning.assert_not_called()
    log.error.assert_not_called()


@pytest.mark.parametrize(
    "status, reason",
    [
        (400, "Bad Request"),
        (401, "Unauthorized"),
        (403, "Forbidden"),
    ],
)
def test_requests_get_4xx_nao_404_continua_logando_error(status, reason):
    url = "https://projetos.ava.ifrn.edu.br/admin/tool/painelava/api/?get_diarios&username=x&segredo=abc"
    with (
        patch("painel.v1.services.requests.get", return_value=_resposta(status, "<html>erro</html>", reason)),
        patch("painel.v1.services.logger") as log,
        pytest.raises(HTTPException) as exc_info,
    ):
        requests_get(url)

    exc = exc_info.value
    assert exc.status == status
    assert exc.reason == reason

    log.error.assert_called_once()
    mensagem = log.error.call_args.args[0]
    assert "https://projetos.ava.ifrn.edu.br/admin/tool/painelava/api/" in mensagem
    assert f"{status} - {reason}" in mensagem
    assert "?" not in mensagem
    assert "segredo" not in mensagem
    log.warning.assert_not_called()
    log.info.assert_not_called()


@pytest.mark.parametrize(
    "status, reason",
    [
        (500, "Internal Server Error"),
        (502, "Bad Gateway"),
    ],
)
def test_requests_get_erro_http_nao_vira_evento_pelo_logging_integration(status, reason):
    with _sentry_logging_client() as eventos:
        with (
            patch("painel.v1.services.requests.get", return_value=_resposta(status, "erro", reason)),
            pytest.raises(HTTPException),
        ):
            requests_get("https://projetos.ava.ifrn.edu.br/admin/tool/painelava/api/?get_diarios&username=x")

    assert eventos == []


@pytest.mark.parametrize(
    "status, reason",
    [
        (401, "Unauthorized"),
        (403, "Forbidden"),
    ],
)
def test_requests_get_4xx_nao_404_gera_evento_pelo_logging_integration(status, reason):
    with _sentry_logging_client() as eventos:
        with (
            patch("painel.v1.services.requests.get", return_value=_resposta(status, "erro", reason)),
            pytest.raises(HTTPException),
        ):
            requests_get("https://projetos.ava.ifrn.edu.br/admin/tool/painelava/api/?get_diarios&username=x")

    assert len(eventos) == 1


@pytest.mark.django_db
def test_diagnostico_chamar_moodle_http_500_nao_envia_ao_sentry():
    ava = _ambiente_teste()
    with _sentry_logging_client() as eventos:
        with (
            patch(
                "painel.v1.services.requests.get",
                return_value=_resposta(500, "Internal Server Error", "Internal Server Error"),
            ),
            pytest.raises(diagnostico.MoodleIndisponivel) as exc_info,
        ):
            diagnostico._chamar_moodle(ava, "get_diagnostico_usuario", username="x")

    assert exc_info.value.status == diagnostico.STATUS_ERRO
    assert exc_info.value.detalhe == "HTTP 500"
    assert eventos == []


@pytest.mark.django_db
def test_get_json_api_http_500_nao_loga_error():
    ava = _ambiente_teste()
    with (
        patch(
            "painel.v1.services.requests.get",
            return_value=_resposta(500, "Internal Server Error", "Internal Server Error"),
        ),
        patch("painel.v1.services.sentry_sdk.capture_message"),
        patch("painel.v1.services.logger") as log,
    ):
        resultado = get_json_api(ava, "get_progresso", username="x")

    assert resultado is None
    log.error.assert_not_called()
    assert log.warning.called
    assert any(
        "Error fetching https://projetos.ava.ifrn.edu.br/admin/tool/painelava/api/: 500 - Internal Server Error"
        in c.args[0]
        for c in log.warning.call_args_list
    )
