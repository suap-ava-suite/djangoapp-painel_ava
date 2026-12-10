from django.apps import AppConfig


class PainelConfig(AppConfig):
    name = "painel"
    verbose_name = "Painel"
    icon = "fa fa-edit"

    def ready(self):
        from .suap_sync import install_bulk_vinculos_sync

        install_bulk_vinculos_sync()
