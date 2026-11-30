# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Applications that sit on the Box core. Photos is the first."""


def default_apps():
    from .photos import PhotosApp

    return [PhotosApp()]
