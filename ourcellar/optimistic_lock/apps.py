from django.apps import AppConfig


class OptimisticLockConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'optimistic_lock'
