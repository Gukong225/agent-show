"""change_detection: a standalone tool module; shared execution lives in base.py."""
from app.models import ModelLibrary, MockModelLibrary
from .base import RemoteSensingTool


class ChangeDetectionTool(RemoteSensingTool):
    def __init__(self, model: ModelLibrary | None = None, **options):
        super().__init__("change_detection", model or MockModelLibrary(), **options)
