"""Optional extension example. Enable with config/tools.example.json."""
from .detection import DetectionTool


class BuildingDetectionTool(DetectionTool):
    """A separate implementation for building surveys within the detection capability."""
    def __init__(self, model=None, *, default_parameters=None, timeout_seconds=120):
        parameters = {"targetClasses": ["building"], "confidenceThreshold": 0.9}
        parameters.update(default_parameters or {})
        super().__init__(model, default_parameters=parameters, timeout_seconds=timeout_seconds)
