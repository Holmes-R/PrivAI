"""Policy gate, deadline and provider adapters for all Django generation actions."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from threading import BoundedSemaphore, Lock
from time import monotonic, sleep
from urllib.parse import quote

import requests
from django.conf import settings

from .metrics import observe_provider


@dataclass
class GenerationInput:
    instruction: str
    evidence: str
    sources: list = field(default_factory=list)
    history: str = ""
    cloud_permission: Callable[[], bool] | None = None


class GenerationError(Exception):
    def __init__(self, outcome):
        self.outcome = outcome


def remaining(deadline):
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


@lru_cache(maxsize=1)
def _local_model(path):
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
    model = AutoModelForSeq2SeqLM.from_pretrained(path, local_files_only=True)
    return tokenizer, model.eval()


_local_lock = Lock()


def local_generate(data, deadline):
    if not _local_lock.acquire(timeout=remaining(deadline)):
        raise TimeoutError
    try:
        import torch

        tokenizer, model = _local_model(settings.LOCAL_GENERATION_MODEL)
        # The instruction includes the complete question. Trim evidence and history separately.
        prefix = tokenizer.encode(data.instruction + "\n", add_special_tokens=False)
        context = tokenizer.encode(data.evidence, add_special_tokens=False)
        budget = max(128, 510 - len(prefix))
        history = (
            tokenizer.encode(data.history, add_special_tokens=False)
            if data.history
            else []
        )
        recent = history[-min(128, budget // 3) :]
        ids = tokenizer.build_inputs_with_special_tokens(
            prefix + context[: budget - len(recent)] + recent
        )
        with torch.inference_mode():
            output = model.generate(
                torch.tensor([ids]),
                max_new_tokens=128,
                do_sample=False,
                max_time=remaining(deadline),
            )
        return tokenizer.decode(output[0], skip_special_tokens=True)
    finally:
        _local_lock.release()


def cloud_generate(data, deadline):
    model = quote(settings.GEMINI_MODEL, safe="")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    prompt = "\n\n".join((data.instruction, data.evidence, data.history))
    body = {"contents": [{"parts": [{"text": prompt}]}]}
    for attempt in range(2):
        if data.cloud_permission and not data.cloud_permission():
            raise GenerationError("policy_denied")
        try:
            response = requests.post(
                url,
                headers={"x-goog-api-key": settings.GEMINI_API_KEY},
                json=body,
                timeout=remaining(deadline),
                allow_redirects=False,
            )
            if response.ok and not response.is_redirect:
                parts = response.json()["candidates"][0]["content"]["parts"]
                return "".join(
                    part.get("text", "") for part in parts if not part.get("thought")
                )
            if response.status_code not in (408, 429, 500, 502, 503, 504):
                raise GenerationError("provider_unavailable")
            outcome = (
                "timeout"
                if response.status_code in (408, 504)
                else "provider_unavailable"
            )
        except requests.Timeout:
            outcome = "timeout"
        except requests.ConnectionError:
            outcome = "provider_unavailable"
        if attempt == 0:
            sleep(min(0.2, remaining(deadline)))
    raise GenerationError(outcome)


# Bound outstanding native model loads/inference even if they outlive a request.
_pool = ThreadPoolExecutor(max_workers=2)
_slots = BoundedSemaphore(2)


def generate(mode, prepare, deadline, action="answer", cloud_allowed=None):
    if mode == "cloud" and not settings.ALLOW_CLOUD_GENERATION:
        raise GenerationError("policy_denied")

    def run():
        remaining(deadline)
        data = prepare()
        remaining(deadline)
        if not data.evidence.strip():
            raise GenerationError("no_evidence")

        if mode == "local":
            provider = local_generate
        elif mode == "cloud" and settings.ALLOW_CLOUD_GENERATION:
            if cloud_allowed is not None:
                data.cloud_permission = lambda: cloud_allowed(data)
                if not data.cloud_permission():
                    raise GenerationError("policy_denied")
            if not settings.GEMINI_MODEL or not settings.GEMINI_API_KEY:
                raise GenerationError("provider_unavailable")
            provider = cloud_generate
        else:
            raise GenerationError("policy_denied")

        started = monotonic()
        try:
            text = provider(data, deadline)
        except GenerationError as exc:
            observe_provider(mode, action, exc.outcome, monotonic() - started)
            raise
        except TimeoutError:
            observe_provider(mode, action, "timeout", monotonic() - started)
            raise
        except Exception:
            observe_provider(mode, action, "provider_unavailable", monotonic() - started)
            raise
        observe_provider(mode, action, "success", monotonic() - started)
        remaining(deadline)
        if not text or not text.strip():
            raise GenerationError("provider_unavailable")
        return text.strip(), data.sources

    if not _slots.acquire(blocking=False):
        raise GenerationError("provider_unavailable")
    future = _pool.submit(run)
    future.add_done_callback(lambda _: _slots.release())
    try:
        return future.result(timeout=remaining(deadline))
    except GenerationError:
        raise
    except TimeoutError:
        future.cancel()
        raise GenerationError("timeout") from None
    except Exception:
        # Provider exceptions may contain request text or credentials.
        raise GenerationError("provider_unavailable") from None
