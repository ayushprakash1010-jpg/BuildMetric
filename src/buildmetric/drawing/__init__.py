"""Drawing reader: vector PDF -> schedule, tags, room labels and scale -> draft model entries.

Nothing here produces a quantity. The reader proposes model entries with CAD provenance; the
takeoff engine computes quantities from the model once a human has reviewed it.
"""

from buildmetric.drawing.draft import DraftConflict, apply_extraction
from buildmetric.drawing.extract import extract_drawing
from buildmetric.drawing.models import DrawingExtraction
from buildmetric.drawing.pdf import render_png

__all__ = [
    "DraftConflict",
    "DrawingExtraction",
    "apply_extraction",
    "extract_drawing",
    "render_png",
]
