"""Maxathlon coaching core.

Layering (see docs/ARCHITECTURE.md):

- ``maxathlon.domain``: pure entities, value objects, calculations, and rules.
  No I/O, no framework, no provider SDK imports.
- ``maxathlon.application``: use cases and ports (protocols) the domain needs.
- ``maxathlon.infrastructure``: adapters implementing ports (DB, queue, providers).
"""

__version__ = "0.0.0"
