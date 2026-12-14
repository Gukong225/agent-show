"""detection: a standalone tool module; shared execution lives in base.py."""
from app.models import ModelLibrary, MockModelLibrary
from .base import RemoteSensingTool


class DetectionTool(RemoteSensingTool):
    def __init__(self, model: ModelLibrary | None = None, **options):
        super().__init__("detection", model or MockModelLibrary(), **options)
