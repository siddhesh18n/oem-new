"""Small slug helpers shared by admin modules."""

from django.utils.text import slugify


def unique_slug(value, model, field='slug', max_length=140):
    """Return a unique slug for ``model``, appending -2, -3, ... if needed."""
    base = slugify(value or 'integration')[:max_length].strip('-') or 'integration'
    candidate = base
    suffix = 2
    while model.objects.filter(**{f'{field}__exact': candidate}).exists():
        tail = f'-{suffix}'
        candidate = base[:max_length - len(tail)].rstrip('-') + tail
        suffix += 1
    return candidate
