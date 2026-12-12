import contextvars
from contextlib import ExitStack

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models.signals import post_save
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django_suap_auth.profile import backends
from django_suap_auth.profile.mappers import ProfileModelUserMapper
from django_suap_auth.profile.models import Perfil, Vinculo

from painel.suap_sync import _SYNC_STATE, _SyncState, install_bulk_vinculos_sync


def _vinculo_insert_queries(captured_queries):
    table_name = Vinculo._meta.db_table
    return [q["sql"] for q in captured_queries if "INSERT INTO" in q["sql"].upper() and table_name in q["sql"]]


def _build_vinculo_item(index, prefix="V"):
    detalhamento = {
        "campus": f"C{index}",
        "codigo": index,
        "extra": f"det-{prefix}-{index}",
    }
    item = {
        "id": 1000 + index,
        "identificador": f"{prefix}{index:04d}",
        "tipo": "Servidor" if index % 2 == 0 else "Aluno",
        "cargo": f"Cargo {index}",
        "categoria": f"Categoria {index}",
        "modalidade": f"Modalidade {index}",
        "nivel_ensino": f"Nivel {index}",
        "curso": f"Curso {index}",
        "ativo": index % 2 == 0,
        "estrangeiro": index % 3 == 0,
        "detalhamento": detalhamento,
    }
    if index % 2 == 0:
        item["campus"] = f"C{index}"
    return item


def _assert_vinculos_match(user, items):
    vinculos = list(user.suap_vinculos.order_by("suap_id"))
    assert len(vinculos) == len(items)
    for vinculo, item in zip(vinculos, sorted(items, key=lambda x: x["id"]), strict=True):
        det = item["detalhamento"]
        assert vinculo.suap_id == item["id"]
        assert vinculo.identificador == item["identificador"]
        assert vinculo.tipo == item["tipo"]
        assert vinculo.campus == (item.get("campus") or det["campus"])
        assert vinculo.cargo == item["cargo"]
        assert vinculo.categoria == item["categoria"]
        assert vinculo.modalidade == item["modalidade"]
        assert vinculo.nivel_ensino == item["nivel_ensino"]
        assert vinculo.curso == item["curso"]
        assert vinculo.ativo is item["ativo"]
        assert vinculo.detalhamento == det
        assert vinculo.estrangeiro is item["estrangeiro"]


def test_painel_config_ready_installs_patch_and_is_idempotent(monkeypatch):
    from django_suap_auth.profile import mappers

    assert getattr(backends.sync_suap_profile, "_painel_bulk_vinculos", False) is True
    assert getattr(backends.Vinculo, "_painel_bulk_vinculos", False) is True
    assert getattr(backends.Perfil, "_painel_bulk_vinculos", False) is True
    assert getattr(Vinculo.objects.create, "_painel_bulk_vinculos", False) is False

    sync_fn = backends.sync_suap_profile
    vinculo_proxy = backends.Vinculo
    perfil_proxy = backends.Perfil

    install_bulk_vinculos_sync()
    install_bulk_vinculos_sync()

    assert backends.sync_suap_profile is sync_fn
    assert backends.Vinculo is vinculo_proxy
    assert backends.Perfil is perfil_proxy
    assert mappers.sync_suap_profile is sync_fn

    monkeypatch.setattr(mappers, "sync_suap_profile", sync_fn.__wrapped__)
    install_bulk_vinculos_sync()
    assert mappers.sync_suap_profile is sync_fn


def test_sync_suap_profile_batches_10_vinculos_in_single_insert(db):
    User = get_user_model()
    user = User.objects.create_user(username="202600010", password="x")
    items = [_build_vinculo_item(i) for i in range(10)]
    raw_info = {"identificacao": user.username, "nome_usual": "Maria", "meus_vinculos": items}

    with CaptureQueriesContext(connection) as ctx:
        backends.sync_suap_profile(user, raw_info)

    assert len(_vinculo_insert_queries(ctx.captured_queries)) == 1
    _assert_vinculos_match(user, items)
    assert _SYNC_STATE.get() is None


def test_suap_profile_auth_backend_create_and_update_use_single_insert(db):
    request = RequestFactory().get("/auth/suap/callback/")
    backend = backends.SuapProfileAuthBackend()

    create_items = [_build_vinculo_item(i, prefix="C") for i in range(10)]
    suap_user_info = {
        "identificacao": "202600001",
        "primeiro_nome": "Joao",
        "ultimo_nome": "Silva",
        "email_preferencial": "joao@ifrn.edu.br",
        "vinculos": {"count": 10, "next": None, "previous": None, "results": create_items},
    }

    with CaptureQueriesContext(connection) as ctx_create:
        user = backend.authenticate(request, suap_user_info=suap_user_info)

    assert user is not None
    assert user.username == "202600001"
    assert len(_vinculo_insert_queries(ctx_create.captured_queries)) == 1
    _assert_vinculos_match(user, create_items)

    update_items = [_build_vinculo_item(i, prefix="U") for i in range(10)]
    suap_user_info_v2 = {
        "identificacao": "202600001",
        "primeiro_nome": "Joao",
        "ultimo_nome": "Silva",
        "email_preferencial": "joao@ifrn.edu.br",
        "vinculos": {"count": 10, "next": None, "previous": None, "results": update_items},
    }

    with CaptureQueriesContext(connection) as ctx_update:
        updated_user = backend.authenticate(request, suap_user_info=suap_user_info_v2)

    assert updated_user.pk == user.pk
    assert len(_vinculo_insert_queries(ctx_update.captured_queries)) == 1
    _assert_vinculos_match(updated_user, update_items)


def test_sync_suap_profile_paginated_response_single_insert(db):
    User = get_user_model()
    user = User.objects.create_user(username="202600020", password="x")
    items = [_build_vinculo_item(i, prefix="P") for i in range(10)]
    raw_info = {
        "identificacao": user.username,
        "meus_vinculos": {"count": 10, "next": None, "previous": None, "results": items},
    }

    with CaptureQueriesContext(connection) as ctx:
        backends.sync_suap_profile(user, raw_info)

    assert len(_vinculo_insert_queries(ctx.captured_queries)) == 1
    _assert_vinculos_match(user, items)


def test_profile_model_user_mapper_uses_single_insert(db):
    User = get_user_model()
    user = User.objects.create_user(username="202600030", password="x")
    items = [_build_vinculo_item(i, prefix="M") for i in range(10)]
    mapper = ProfileModelUserMapper()

    with CaptureQueriesContext(connection) as ctx:
        mapper.map_attributes({"_user": user, "identificacao": user.username, "meus_vinculos": items})

    assert len(_vinculo_insert_queries(ctx.captured_queries)) == 1
    _assert_vinculos_match(user, items)


def test_sync_suap_profile_single_vinculo_dict_fallback(db):
    User = get_user_model()
    user = User.objects.create_user(username="202600077", password="x")
    vinculo_dict = {
        "id": 77,
        "matricula": "202600077",
        "tipo_vinculo": "Servidor",
        "campus": "CNAT",
        "cargo": "Professor",
        "categoria": "Docente",
    }

    with CaptureQueriesContext(connection) as ctx:
        backends.sync_suap_profile(user, {"identificacao": "202600077", "vinculo": vinculo_dict})

    assert len(_vinculo_insert_queries(ctx.captured_queries)) == 1
    assert user.suap_vinculos.count() == 1
    vinculo = user.suap_vinculos.get()
    assert vinculo.suap_id == 77
    assert vinculo.identificador == "202600077"
    assert vinculo.tipo == "Servidor"
    assert vinculo.campus == "CNAT"
    assert vinculo.cargo == "Professor"
    assert vinculo.categoria == "Docente"
    assert vinculo.ativo is True
    assert vinculo.detalhamento == vinculo_dict


def test_sync_suap_profile_empty_vinculos_and_empty_or_none_raw_info(db):
    User = get_user_model()
    user = User.objects.create_user(username="202600040", password="x")
    existing = Vinculo.objects.create(user=user, identificador="EXISTENTE", tipo="Aluno", campus="ZL", ativo=True)

    with CaptureQueriesContext(connection) as ctx_none:
        assert backends.sync_suap_profile(user, None) is None
    assert len(_vinculo_insert_queries(ctx_none.captured_queries)) == 0

    with CaptureQueriesContext(connection) as ctx_empty:
        assert backends.sync_suap_profile(user, {}) is None
    assert len(_vinculo_insert_queries(ctx_empty.captured_queries)) == 0

    with CaptureQueriesContext(connection) as ctx_empty_list:
        backends.sync_suap_profile(user, {"identificacao": user.username, "meus_vinculos": []})
    assert len(_vinculo_insert_queries(ctx_empty_list.captured_queries)) == 0
    assert list(user.suap_vinculos.values_list("pk", flat=True)) == [existing.pk]

    unsaved_user = User(username="nao_salvo")
    assert backends.sync_suap_profile(unsaved_user, None) is None
    assert _SYNC_STATE.get() is None


def test_vinculo_create_outside_sync_and_context_isolation(db):
    User = get_user_model()
    user = User.objects.create_user(username="202600050", password="x")
    other_user = User.objects.create_user(username="202600051", password="x")

    with CaptureQueriesContext(connection) as ctx_direct:
        created = Vinculo.objects.create(user=user, identificador="DIRETO-1", tipo="Servidor", campus="ZL", ativo=True)

    assert len(_vinculo_insert_queries(ctx_direct.captured_queries)) == 1
    assert created.pk is not None
    assert Vinculo.objects.filter(pk=created.pk).exists()

    with ExitStack() as stack:
        state = _SyncState(user_pk=user.pk, stack=stack, buffer=[])
        token = _SYNC_STATE.set(state)
        try:
            with CaptureQueriesContext(connection) as ctx_model_direct:
                direct_during_sync = Vinculo.objects.create(
                    user=user, identificador="DIRETO-SYNC", tipo="Servidor", campus="ZL", ativo=True
                )
            assert len(_vinculo_insert_queries(ctx_model_direct.captured_queries)) == 1
            assert direct_during_sync.pk is not None
            assert state.buffer == []

            with CaptureQueriesContext(connection) as ctx_other:
                other_created = backends.Vinculo.objects.create(
                    user=other_user, identificador="OUTRO-1", tipo="Aluno", campus="ZN", ativo=True
                )
            assert len(_vinculo_insert_queries(ctx_other.captured_queries)) == 1
            assert other_created.pk is not None
            assert state.buffer == []

            with CaptureQueriesContext(connection) as ctx_buffered:
                buffered = backends.Vinculo.objects.create(
                    user_id=user.pk, identificador="BUF-1", tipo="Servidor", campus="ZL", ativo=True
                )
            assert len(_vinculo_insert_queries(ctx_buffered.captured_queries)) == 0
            assert len(state.buffer) == 1
            assert state.buffer[0] is buffered

            isolated_state = contextvars.Context().run(_SYNC_STATE.get)
            assert isolated_state is None
        finally:
            _SYNC_STATE.reset(token)


def test_sync_suap_profile_survives_apps_clear_cache(db):
    User = get_user_model()
    user = User.objects.create_user(username="202600055", password="x")
    items = [_build_vinculo_item(i, prefix="C") for i in range(10)]
    raw_info = {"identificacao": user.username, "nome_usual": "Clara", "meus_vinculos": items}

    apps.clear_cache()

    with CaptureQueriesContext(connection) as ctx:
        backends.sync_suap_profile(user, raw_info)

    assert len(_vinculo_insert_queries(ctx.captured_queries)) == 1
    _assert_vinculos_match(user, items)


def test_sync_suap_profile_preserves_dados_brutos_and_perfil_on_vinculo_error(db, monkeypatch):
    User = get_user_model()
    user = User.objects.create_user(username="202600060", password="x")
    Perfil.objects.create(user=user, nome_usual="Antigo")
    Vinculo.objects.create(user=user, identificador="OLD-1", tipo="Aluno", campus="CNAT", ativo=False)
    Vinculo.objects.create(user=user, identificador="OLD-2", tipo="Servidor", campus="ZL", ativo=True)

    def fail_bulk_create(*args, **kwargs):
        raise RuntimeError("erro no bulk_create")

    monkeypatch.setattr(Vinculo.objects, "bulk_create", fail_bulk_create)
    raw_info = {
        "identificacao": user.username,
        "nome_usual": "Novo Nome",
        "meus_vinculos": [_build_vinculo_item(i) for i in range(10)],
    }

    with pytest.raises(RuntimeError, match="erro no bulk_create"):
        backends.sync_suap_profile(user, raw_info)

    user.refresh_from_db()
    assert user.suap_raw_data.data["nome_usual"] == "Novo Nome"
    assert user.suap_profile.nome_usual == "Novo Nome"
    assert list(user.suap_vinculos.order_by("identificador").values_list("identificador", flat=True)) == [
        "OLD-1",
        "OLD-2",
    ]
    assert _SYNC_STATE.get() is None


def test_sync_suap_profile_atomic_rollback_on_error_after_delete(db, monkeypatch):
    User = get_user_model()
    user = User.objects.create_user(username="202600070", password="x")
    Perfil.objects.create(user=user, nome_usual="Antigo")
    Vinculo.objects.create(user=user, identificador="OLD-1", tipo="Aluno", campus="CNAT", ativo=False)
    Vinculo.objects.create(user=user, identificador="OLD-2", tipo="Servidor", campus="ZL", ativo=True)

    original_to_int = backends.to_int

    def fail_on_boom(val):
        if val == "BOOM":
            raise RuntimeError("erro durante criacao")
        return original_to_int(val)

    monkeypatch.setattr(backends, "to_int", fail_on_boom)
    items = [_build_vinculo_item(i) for i in range(10)]
    items[3]["id"] = "BOOM"
    raw_info = {"identificacao": user.username, "nome_usual": "Atualizado", "meus_vinculos": items}

    with pytest.raises(RuntimeError, match="erro durante criacao"):
        backends.sync_suap_profile(user, raw_info)

    user.refresh_from_db()
    assert user.suap_raw_data.data["nome_usual"] == "Atualizado"
    assert user.suap_profile.nome_usual == "Atualizado"
    assert list(user.suap_vinculos.order_by("identificador").values_list("identificador", flat=True)) == [
        "OLD-1",
        "OLD-2",
    ]
    assert _SYNC_STATE.get() is None


def test_sync_suap_profile_preserves_dados_brutos_on_perfil_save_error(db, monkeypatch):
    User = get_user_model()
    user = User.objects.create_user(username="202600080", password="x")
    Vinculo.objects.create(user=user, identificador="OLD-1", tipo="Aluno", campus="CNAT", ativo=False)

    def fail_save(self, *args, **kwargs):
        raise RuntimeError("erro ao salvar perfil")

    monkeypatch.setattr(Perfil, "save", fail_save)
    raw_info = {
        "identificacao": user.username,
        "nome_usual": "Dados Persistidos",
        "meus_vinculos": [_build_vinculo_item(i) for i in range(3)],
    }

    with pytest.raises(RuntimeError, match="erro ao salvar perfil"):
        backends.sync_suap_profile(user, raw_info)

    assert user.suap_raw_data.data["nome_usual"] == "Dados Persistidos"
    assert list(user.suap_vinculos.values_list("identificador", flat=True)) == ["OLD-1"]
    assert _SYNC_STATE.get() is None


def test_vinculo_create_in_perfil_post_save_signal_is_not_buffered(db):
    User = get_user_model()
    user = User.objects.create_user(username="202600090", password="x")
    other_user = User.objects.create_user(username="202600091", password="x")
    criado_no_sinal = []

    def receiver(sender, instance, **kwargs):
        if instance.user_id == user.pk:
            v = Vinculo.objects.create(user=other_user, identificador="SINAL-1", tipo="Aluno", campus="ZL", ativo=True)
            criado_no_sinal.append(v)

    post_save.connect(receiver, sender=Perfil)
    try:
        items = [_build_vinculo_item(i) for i in range(3)]
        backends.sync_suap_profile(user, {"identificacao": user.username, "meus_vinculos": items})
    finally:
        post_save.disconnect(receiver, sender=Perfil)

    assert len(criado_no_sinal) == 2
    assert all(v.pk is not None and Vinculo.objects.filter(pk=v.pk).exists() for v in criado_no_sinal)
    _assert_vinculos_match(user, items)
