"""Floor geometry from drawing lines: walls, spaces and openings (proposals, never quantities).

The reader itself is in ``buildmetric.geometry.floor`` (imported on use, to keep this package
importable from the drawing models without a cycle).
"""

from buildmetric.geometry.models import FloorGeometry

__all__ = ["FloorGeometry"]
