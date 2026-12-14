"""Per-tool-call validation feedback loop; three failed results open the circuit."""
from copy import deepcopy
import asyncio
from dataclasses import replace

from .contracts import now
from validators.base import OutputValidationError, ValidationCircuitOpen

MAX_ATTEMPTS = 3  # Includes the initial call: at most two retries.


async def execute_validated(tool, validators, request, *, on_attempt=None):
    history = []
    parameters = {**tool.default_parameters, **request.parameters}

    def publish(record):
        if on_attempt is not None:
            on_attempt(deepcopy(record))

    for attempt in range(1, MAX_ATTEMPTS + 1):
        context = {"attempt": attempt, "maxAttempts": MAX_ATTEMPTS,
                   "previousFailures": deepcopy(history),
                   "instruction": "按原有输入和约束生成结果。" if not history else "根据 previousFailures 中的校验错误修正模型输出并重新执行；保持原有数据、参数和校验约束，不得绕过校验。"}
        current = replace(request, retry_context=context)
        started = now()
        publish({"attempt": attempt, "status": "running", "startedAt": started})
        try:
            result = await tool.execute(current)
            report = validators.validate(current, result, parameters)
        except OutputValidationError as exc:
            failure = {"attempt": attempt, "status": "failed", "startedAt": started,
                       "finishedAt": now(), "validation": deepcopy(exc.validation)}
            history.append(failure)
            publish(failure)
            if attempt == MAX_ATTEMPTS:
                raise ValidationCircuitOpen({**deepcopy(exc.validation), "attemptCount": attempt,
                                             "circuitState": "open", "attempts": deepcopy(history)}) from exc
            continue
        except asyncio.CancelledError:
            publish({"attempt": attempt, "status": "cancelled", "startedAt": started,
                     "finishedAt": now(), "error": {"code": "EXECUTION_CANCELLED", "message": "调用被取消或总执行时间已到"}})
            raise
        except Exception as exc:
            # SDK errors, basic contract errors and timeouts are not validator feedback.
            publish({"attempt": attempt, "status": "failed", "startedAt": started,
                     "finishedAt": now(), "error": {"code": getattr(exc, "code", "MODEL_EXECUTION_FAILED"), "message": str(exc)}})
            raise
        record = {"attempt": attempt, "status": "succeeded", "startedAt": started,
                  "finishedAt": now(), "validation": deepcopy(report)}
        history.append(record)
        publish(record)
        return replace(result, validation={**report, "attemptCount": attempt, "circuitState": "closed", "attempts": deepcopy(history)})
