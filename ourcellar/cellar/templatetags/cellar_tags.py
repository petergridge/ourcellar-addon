from django import template
from django.conf import settings

register = template.Library()

# settings value
@register.simple_tag
def setting_value(name):
    return getattr(settings, name, "")


@register.simple_tag
def define(val=None):
  return val

