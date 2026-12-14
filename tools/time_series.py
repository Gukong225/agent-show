"""time_series: a standalone tool module; shared execution lives in base.py."""
from app.models import ModelLibrary, MockModelLibrary
from .base import RemoteSensingTool


class TimeSeriesTool(RemoteSensingTool):
    def __init__(self, model: ModelLibrary | None = None, **options):
        super().__init__("time_series", model or MockModelLibrary(), **options)
