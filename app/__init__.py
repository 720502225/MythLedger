"""MythLedger application package.

The app package is intentionally light at import time: configuration and
persistence modules are imported lazily by the FastAPI factory created in
``app.main`` so that unit tests can import individual layers in isolation.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "1.0.0"
