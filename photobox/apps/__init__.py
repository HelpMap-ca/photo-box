# Photo Box
# Licence: not chosen yet. See docs/DECISIONS.md.
"""Applications that sit on the Box core. Photos is the first."""


def default_apps():
    from .photos import PhotosApp

    return [PhotosApp()]
