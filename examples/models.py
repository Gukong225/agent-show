"""Local model factory loaded only from trusted developer configuration."""
from app.configuration import ModelSettings
from app.contracts import ModelInput, ModelPrediction
from app.models import CallableModelLibrary


def create_model(settings: ModelSettings):
    # Real integration point: load the SDK/weights once here. settings.device,
    # settings.weights_path and settings.options are passed to YOUR implementation.
    # This runnable fixture does not load weights or touch a GPU.
    def predict(inputs: ModelInput) -> ModelPrediction:
        labels = inputs.parameters["classes"]
        return ModelPrediction(
            f"Python 工厂模型 {settings.id} 已执行，设备配置为 {settings.device}；结果为合成示例。",
            {"classes": [{"label": label, "fraction": 1 / len(labels)} for label in labels]},
            synthetic=True,
        )
    return CallableModelLibrary(predict, model_id=settings.id, version=settings.version, mode="mock")
