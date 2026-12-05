from django.apps import AppConfig


class LabsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.labs"
    verbose_name = "Labs"

    def ready(self):
        from django.conf import settings

        from .services import simulation_adapter

        # A lab worker's labs carry its number in their ids (see
        # services/lab_workers.py).
        if settings.LAB_WORKER_INDEX is not None:
            simulation_adapter.SESSION_ID_PREFIX = f"w{settings.LAB_WORKER_INDEX}-"
