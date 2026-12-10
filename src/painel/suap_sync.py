"""Agrupa a criação de vínculos SUAP em um único bulk_create atômico por login.

Contorna o padrão N+1 de `django_suap_auth.profile.backends.sync_suap_profile`
(Sentry AVA-PAINEL-1C3) sem alterar `AUTHENTICATION_BACKENDS` nem duplicar o
mapeamento de `Perfil`.
"""

import sys
from contextvars import ContextVar
from functools import wraps

from django.db import transaction

_VINCULOS_BUFFER: ContextVar[tuple[object, list] | None] = ContextVar("painel_suap_vinculos_buffer", default=None)


def install_bulk_vinculos_sync() -> None:
    """Instala de forma idempotente o agrupamento de INSERTs de Vinculo em sync_suap_profile."""
    from django_suap_auth.profile import backends
    from django_suap_auth.profile.models import Vinculo

    if not getattr(Vinculo.objects.create, "_painel_bulk_vinculos", False):
        original_create = Vinculo.objects.create

        @wraps(original_create)
        def buffered_create(**kwargs):
            state = _VINCULOS_BUFFER.get()
            if state is not None:
                target_pk, buffer = state
                if kwargs.get("user_id") == target_pk or getattr(kwargs.get("user"), "pk", None) == target_pk:
                    vinculo = Vinculo(**kwargs)
                    buffer.append(vinculo)
                    return vinculo
            return original_create(**kwargs)

        buffered_create._painel_bulk_vinculos = True
        Vinculo.objects.create = buffered_create

    if not getattr(backends.sync_suap_profile, "_painel_bulk_vinculos", False):
        original_sync = backends.sync_suap_profile

        @wraps(original_sync)
        def bulk_sync_suap_profile(user, raw_info):
            if getattr(user, "pk", None) is None or not isinstance(raw_info, dict) or not raw_info:
                return original_sync(user, raw_info)

            buffer: list[Vinculo] = []
            with transaction.atomic():
                token = _VINCULOS_BUFFER.set((user.pk, buffer))
                try:
                    result = original_sync(user, raw_info)
                    if buffer:
                        Vinculo.objects.bulk_create(buffer)
                    return result
                finally:
                    _VINCULOS_BUFFER.reset(token)

        bulk_sync_suap_profile._painel_bulk_vinculos = True
        backends.sync_suap_profile = bulk_sync_suap_profile

    mappers_module = sys.modules.get("django_suap_auth.profile.mappers")
    if mappers_module is not None and not getattr(
        getattr(mappers_module, "sync_suap_profile", None), "_painel_bulk_vinculos", False
    ):
        mappers_module.sync_suap_profile = backends.sync_suap_profile
