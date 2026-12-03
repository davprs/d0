# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Public, non-secret diagnostics for generator failures."""


class D0Error(Exception):
    """An expected generator failure that can be shown without a traceback."""


class ProfileError(D0Error):
    """The Project Profile is invalid or cannot be resolved."""


class ReleaseError(D0Error):
    """The bundled release catalog, locks, or packs are inconsistent."""


class GenerationError(D0Error):
    """The selected packs cannot be materialized safely."""
