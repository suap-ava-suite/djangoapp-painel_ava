"""Agrupa a criação de vínculos SUAP em um único bulk_create atômico por login.

Contorna o padrão N+1 de `django_suap_auth.profile.backends.sync_suap_profile`
(Sentry AVA-PAINEL-1C3) sem alterar `AUTHENTICATION_BACKENDS` nem duplicar o
mapeamento de `Perfil`. Os proxies atuam apenas no módulo
`django_suap_auth.profile.backends` (imunes a `apps.clear_cache()`), e a
transação atômica cobre exclusivamente `delete` e `bulk_create` dos vínculos.
Por usar `bulk_create`, sinais `pre_save`/`post_save` de `Vinculo` não são
disparados durante o sync (na `django-suap-auth==1.8.17` o modelo não define
`save()` customizado nem receivers).
"""

import sys
from contextlib import ExitStack
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps

from django.db import transaction


@dataclass
class _SyncState:
    user_pk: object
    stack: ExitStack
    buffer: list
    atomic_entered: bool = False


_SYNC_STATE: ContextVar[_SyncState | None] = ContextVar("painel_suap_sync_state", default=None)


class _ModelProxy:
    """Delega atributos e instanciação ao model sem fixar cópia do manager."""

    _painel_bulk_vinculos = True

    def __init__(self, model, manager_proxy_cls):
        self._model = model
        self._manager_proxy_cls = manager_proxy_cls

    @property
    def objects(self):
        return self._manager_proxy_cls(self._model)

    def __call__(self, *args, **kwargs):
        return self._model(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._model, name)


class _BufferedVinculoManagerProxy:
    def __init__(self, vinculo_model):
        self._model = vinculo_model

    def create(self, **kwargs):
        state = _SYNC_STATE.get()
        if state is not None and (
            kwargs.get("user_id") == state.user_pk or getattr(kwargs.get("user"), "pk", None) == state.user_pk
        ):
            vinculo = self._model(**kwargs)
            state.buffer.append(vinculo)
            return vinculo
        return self._model.objects.create(**kwargs)

    def __getattr__(self, name):
        return getattr(self._model.objects, name)


class _SyncPerfilManagerProxy:
    def __init__(self, perfil_model):
        self._model = perfil_model

    def get_or_create(self, *args, **kwargs):
        perfil, created = self._model.objects.get_or_create(*args, **kwargs)
        state = _SYNC_STATE.get()
        if state is not None and getattr(perfil, "user_id", None) == state.user_pk:
            orig_save = perfil.save

            def save_and_begin_vinculos_tx(*save_args, **save_kwargs):
                try:
                    del perfil.save
                except AttributeError:
                    pass
                result = orig_save(*save_args, **save_kwargs)
                if not state.atomic_entered:
                    state.stack.enter_context(transaction.atomic())
                    state.atomic_entered = True
                return result

            perfil.save = save_and_begin_vinculos_tx
        return perfil, created

    def __getattr__(self, name):
        return getattr(self._model.objects, name)


def install_bulk_vinculos_sync() -> None:
    """Instala de forma idempotente o agrupamento de INSERTs de Vinculo em sync_suap_profile."""
    from django_suap_auth.profile import backends
    from django_suap_auth.profile.models import Perfil, Vinculo

    if not getattr(backends.Vinculo, "_painel_bulk_vinculos", False):
        backends.Vinculo = _ModelProxy(Vinculo, _BufferedVinculoManagerProxy)

    if not getattr(backends.Perfil, "_painel_bulk_vinculos", False):
        backends.Perfil = _ModelProxy(Perfil, _SyncPerfilManagerProxy)

    if not getattr(backends.sync_suap_profile, "_painel_bulk_vinculos", False):
        original_sync = backends.sync_suap_profile

        @wraps(original_sync)
        def bulk_sync_suap_profile(user, raw_info):
            if getattr(user, "pk", None) is None or not isinstance(raw_info, dict) or not raw_info:
                return original_sync(user, raw_info)

            with ExitStack() as stack:
                state = _SyncState(user_pk=user.pk, stack=stack, buffer=[])
                token = _SYNC_STATE.set(state)
                try:
                    result = original_sync(user, raw_info)
                    if state.buffer:
                        if not state.atomic_entered:
                            stack.enter_context(transaction.atomic())
                            state.atomic_entered = True
                        Vinculo.objects.bulk_create(state.buffer)
                    return result
                finally:
                    _SYNC_STATE.reset(token)

        bulk_sync_suap_profile._painel_bulk_vinculos = True
        backends.sync_suap_profile = bulk_sync_suap_profile

    mappers_module = sys.modules.get("django_suap_auth.profile.mappers")
    if mappers_module is not None and not getattr(
        getattr(mappers_module, "sync_suap_profile", None), "_painel_bulk_vinculos", False
    ):
        mappers_module.sync_suap_profile = backends.sync_suap_profile
