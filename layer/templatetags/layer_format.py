"""The template side of ``layer.formats``. A value these cannot read is shown as it is."""
from decimal import InvalidOperation

from django import template

from layer import formats

register = template.Library()


def _safely(shape, value):
    if value is None or value == "":
        return ""
    try:
        return shape(value)
    except (InvalidOperation, TypeError, ValueError):
        return value


@register.filter
def layer_num(value):
    """A table or record value: numbers are grouped, text is left alone."""
    return _safely(formats.number, value)


@register.filter
def layer_count(value):
    return _safely(formats.whole, value)


@register.filter
def layer_money(value):
    return _safely(formats.money, value)
