# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Production WSGI entry point."""

from app.application import create_app

app = create_app()
