from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, override_settings

from painel.middleware import AuthMobileUserMiddleware

BACKENDS = [
    "django_suap_auth.profile.backends.SuapProfileAuthBackend",
    "django.contrib.auth.backends.ModelBackend",
]


@pytest.mark.django_db
@override_settings(AUTHENTICATION_BACKENDS=BACKENDS)
def test_token_de_usuario_autentica_com_varios_backends(rf: RequestFactory) -> None:
    user = get_user_model().objects.create_user(username="1756858", password="x")
    vistos: list[str] = []

    def get_response(request: HttpRequest) -> HttpResponse:
        vistos.append(request.user.username)
        return HttpResponse("ok")

    request = rf.get("/api/v1/qualquer/", HTTP_AUTHORIZATION="Bearer token-usuario")
    SessionMiddleware(get_response).process_request(request)
    request.user = AnonymousUser()

    with patch("painel.middleware.token_broker.verify", return_value=user.username):
        response = AuthMobileUserMiddleware(get_response)(request)

    assert response.status_code == 200
    assert vistos == ["1756858"]
