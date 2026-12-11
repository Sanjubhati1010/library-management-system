from django.apps import AppConfig
from django.db.models.signals import post_delete, post_save


class CirculationConfig(AppConfig):
    name = 'circulation'

    def ready(self):
        from config.cache_utils import invalidate_library_caches

        from .models import Issue, Reservation

        for model in (Issue, Reservation):
            post_save.connect(invalidate_library_caches, sender=model, dispatch_uid=f'cache_inv_save_{model.__name__}')
            post_delete.connect(invalidate_library_caches, sender=model, dispatch_uid=f'cache_inv_del_{model.__name__}')
