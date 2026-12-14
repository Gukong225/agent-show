"""preprocessing: a standalone tool module; shared execution lives in base.py."""
from app.models import ModelLibrary, MockModelLibrary
from .base import RemoteSensingTool


class PreprocessingTool(RemoteSensingTool):
    def __init__(self, model: ModelLibrary | None = None, **options):
        super().__init__("preprocessing", model or MockModelLibrary(), **options)
