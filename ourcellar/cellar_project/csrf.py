import logging

from django.views.csrf import csrf_failure as default_csrf_failure

logger = logging.getLogger(__name__)


def csrf_failure(request, reason=''):
    logger.warning('CSRF verification failed: %s', reason)
    return default_csrf_failure(request, reason)