"""
WSGI config for cellar_project project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application
from cellar_project.ingress import IngressPrefixMiddleware

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'cellar_project.settings')

application = IngressPrefixMiddleware(get_wsgi_application())
