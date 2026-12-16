# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""ASGI entry point: uvicorn openepi.api.main:app"""

from openepi.api.app import create_app

app = create_app()
