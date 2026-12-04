"""Server-side chat configuration and streaming/non-streaming generation."""
import json
import os
import re
from contextvars import ContextVar
from urllib.error import HTTPError
from urllib.request import Request, urlopen


workspace_key = ContextVar("workspace_openrouter_key", default=None)
workspace_model = ContextVar("workspace_openrouter_model", default=None)
workspace_provider = ContextVar("workspace_chat_provider", default=None)
last_resolved_model = ContextVar("last_resolved_model", default=None)

_HTTP_REASONS = {
    400: "Model rejected the request",
    401: "API key rejected",
    403: "Provider denied access",
    404: "Model or endpoint unavailable",
    429: "Provider quota or rate limit reached",
}


class ProviderError(Exception):
    """A diagnostic safe to return to the client."""


def resolved_model():
    """Return the underlying resolved model name from the latest generation in this context."""
    return last_resolved_model.get()


def allow_paid_models():
    """Return True when paid OpenRouter models are explicitly opted into."""
    return os.getenv("FOLIO_ALLOW_PAID_MODELS", "").strip().lower() in ("1", "true", "yes", "on")


def _is_free_openrouter_model(model):
    return model == "openrouter/free" or model.endswith(":free")


def _http_error_detail(exc):
    raw = b""
    if getattr(exc, "fp", None) is not None:
        try:
            raw = exc.read(4096) or b""
        except Exception:
            raw = b""
        finally:
            try:
                exc.close()
            except Exception:
                pass
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return ""
    detail = ""
    try:
        payload = json.loads(text)
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                meta = err.get("metadata") if isinstance(err.get("metadata"), dict) else {}
                detail = str(err.get("message") or meta.get("raw") or err.get("code") or "")
            elif isinstance(err, str):
                detail = err
            else:
                detail = str(payload.get("message") or payload.get("detail") or "")
    except ValueError:
        if not text.lstrip().startswith("<"):
            detail = text
    detail = " ".join(detail.split())
    detail = re.sub(r"sk-[A-Za-z0-9_-]{8,}", "[redacted]", detail)
    return detail[:180]


def _raise_http_error(exc, detail=None):
    if detail is None:
        detail = _http_error_detail(exc)
    reason = _HTTP_REASONS.get(exc.code, "Provider request failed")
    suffix = f": {detail}" if detail else ""
    raise ProviderError(f"{reason} (HTTP {exc.code}){suffix}") from None


def _send(url, body, headers):
    req = Request(url, data=json.dumps(body).encode(), headers=headers)
    with urlopen(req, timeout=90) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ProviderError("Model response exceeded the 2 MiB limit.")
        return json.loads(raw)


def configuration():
    or_chat_model = os.getenv("OPENROUTER_CHAT_MODEL", "").strip()
    atlas_model = os.getenv("ATLAS_CHAT_MODEL", "").strip()

    w_prov = (workspace_provider.get() or "").strip().lower()
    if w_prov:
        w_model = (workspace_model.get() or "").strip()
        if w_prov == "off":
            return "off", ""
        if w_prov == "ollama":
            return "ollama", w_model or atlas_model or "qwen3.5:4b"
        if w_prov == "openrouter":
            return "openrouter", w_model or or_chat_model or "openrouter/free"
        return w_prov, w_model

    if workspace_key.get():
        w_model = (workspace_model.get() or "").strip()
        if w_model:
            return "openrouter", w_model
        if or_chat_model and (_is_free_openrouter_model(or_chat_model) or allow_paid_models()):
            return "openrouter", or_chat_model
        return "openrouter", "openrouter/free"

    provider = os.getenv("ATLAS_CHAT_PROVIDER", "").strip().lower()
    if not provider:
        if os.getenv("OPENROUTER_API_KEY", "").strip():
            provider = "openrouter"
        else:
            provider = "ollama"

    if provider == "ollama":
        model = atlas_model or "qwen3.5:4b"
    elif provider == "openai":
        model = atlas_model or os.getenv("OPENAI_MODEL", "").strip()
    elif provider == "openrouter":
        model = atlas_model or or_chat_model or "openrouter/free"
    else:
        model = atlas_model
    return provider, model


def _prepare_request(messages, stream=False):
    provider, model = configuration()
    if provider == "off":
        raise ProviderError("Chat generation is disabled")
    if provider not in ("openai", "ollama", "openrouter"):
        raise ProviderError("Unknown ATLAS_CHAT_PROVIDER")

    headers = {"Content-Type": "application/json"}
    body = {"model": model, "messages": messages, "stream": bool(stream)}

    if provider == "openai":
        key = os.getenv("OPENAI_API_KEY", "").strip()
        if not key:
            raise ProviderError("Missing OPENAI_API_KEY")
        headers["Authorization"] = "Bearer " + key
        url = "https://api.openai.com/v1/chat/completions"
        body["store"] = False
    elif provider == "openrouter":
        if not _is_free_openrouter_model(model) and not allow_paid_models():
            raise ProviderError("Select a free OpenRouter model (or set FOLIO_ALLOW_PAID_MODELS=1)")
        key = workspace_key.get() or os.getenv("OPENROUTER_API_KEY", "").strip()
        if not key:
            raise ProviderError("Missing OPENROUTER_API_KEY")
        headers["Authorization"] = "Bearer " + key
        url = "https://openrouter.ai/api/v1/chat/completions"
    else:
        url = "http://127.0.0.1:11434/api/chat"
        body["think"] = False
        body["options"] = {"num_ctx": 8192}

    if not model:
        raise ProviderError("Missing chat model name")
    return provider, model, url, body, headers


def _extract_non_stream_answer(provider, data):
    resolved = data.get("model") if isinstance(data, dict) else None
    if isinstance(resolved, str) and resolved.strip():
        last_resolved_model.set(resolved.strip())
    message = data["message"] if provider == "ollama" else data["choices"][0]["message"]
    answer = message["content"]
    if not isinstance(answer, str):
        raise ProviderError("Unexpected model response format")
    answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.DOTALL).strip()
    if not answer:
        raise ProviderError("Empty model response")
    return answer


def generate(messages):
    last_resolved_model.set(None)
    provider, _, url, body, headers = _prepare_request(messages, stream=False)
    try:
        try:
            data = _send(url, body, headers)
        except HTTPError as exc:
            detail = _http_error_detail(exc)
            if provider == "ollama" and exc.code == 400 and "think" in body and "think" in detail.lower():
                retry_body = {k: v for k, v in body.items() if k != "think"}
                data = _send(url, retry_body, headers)
            else:
                _raise_http_error(exc, detail)
        return _extract_non_stream_answer(provider, data)
    except ProviderError:
        raise
    except HTTPError as exc:
        _raise_http_error(exc)
    except OSError:
        raise ProviderError("Provider unreachable or timed out") from None
    except (ValueError, TypeError, IndexError, KeyError):
        raise ProviderError("Unexpected model response format") from None


_ORIGINAL_GENERATE = generate


class _ThinkStripper:
    """Incrementally strip <think>...</think> reasoning blocks from streamed chunks."""

    def __init__(self):
        self.buf = ""
        self.in_think = False
        self.started = False

    def _emit(self, text):
        if not text:
            return ""
        if not self.started:
            text = text.lstrip()
            if not text:
                return ""
            self.started = True
        return text

    def feed(self, text):
        if not text:
            return ""
        self.buf += text
        out = []
        while self.buf:
            if self.in_think:
                end_idx = self.buf.find("</think>")
                if end_idx != -1:
                    self.buf = self.buf[end_idx + len("</think>"):]
                    self.in_think = False
                    continue
                tail_keep = len("</think>") - 1
                if len(self.buf) > tail_keep:
                    self.buf = self.buf[-tail_keep:]
                break
            start_idx = self.buf.find("<think>")
            if start_idx != -1:
                piece = self._emit(self.buf[:start_idx])
                if piece:
                    out.append(piece)
                self.buf = self.buf[start_idx + len("<think>"):]
                self.in_think = True
                continue
            hold = 0
            tag = "<think>"
            max_check = min(len(self.buf), len(tag) - 1)
            for k in range(max_check, 0, -1):
                if self.buf.endswith(tag[:k]):
                    hold = k
                    break
            emit_part = self.buf[:-hold] if hold else self.buf
            self.buf = self.buf[-hold:] if hold else ""
            piece = self._emit(emit_part)
            if piece:
                out.append(piece)
            break
        return "".join(out)

    def flush(self):
        if self.in_think:
            self.buf = ""
            return ""
        piece = self._emit(self.buf)
        self.buf = ""
        return piece


def _extract_stream_chunk(provider, obj):
    if not isinstance(obj, dict):
        raise ValueError("Non-dict stream payload")
    if "error" in obj and obj["error"]:
        err = obj["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise ProviderError(msg or "Provider returned stream error")
    resolved = obj.get("model")
    if isinstance(resolved, str) and resolved.strip():
        last_resolved_model.set(resolved.strip())

    if "choices" in obj:
        choices = obj["choices"]
        if not isinstance(choices, list) or not choices:
            return None
        choice = choices[0] or {}
        delta = choice.get("delta")
        if isinstance(delta, dict) and "content" in delta:
            return delta.get("content") or ""
        msg = choice.get("message")
        if isinstance(msg, dict) and "content" in msg:
            return msg.get("content") or ""
        return ""
    if "message" in obj and isinstance(obj["message"], dict):
        return obj["message"].get("content") or ""
    if "response" in obj and isinstance(obj["response"], str):
        return obj["response"]
    if obj.get("done") is True:
        return ""
    if provider == "ollama":
        return ""
    return None


def stream_generate(messages):
    """Yield incremental text deltas via SSE/NDJSON streaming with graceful fallback."""
    if generate is not _ORIGINAL_GENERATE:
        answer = generate(messages)
        if answer:
            yield answer
        return

    last_resolved_model.set(None)
    provider, _, url, body, headers = _prepare_request(messages, stream=True)
    req = Request(url, data=json.dumps(body).encode(), headers=headers)

    try:
        try:
            response = urlopen(req, timeout=90)
        except HTTPError as exc:
            detail = _http_error_detail(exc)
            if provider == "ollama" and exc.code == 400 and "think" in body and "think" in detail.lower():
                retry_body = {k: v for k, v in body.items() if k != "think"}
                response = urlopen(Request(url, data=json.dumps(retry_body).encode(), headers=headers), timeout=90)
            elif exc.code == 400 and "stream" in detail.lower():
                yield _ORIGINAL_GENERATE(messages)
                return
            else:
                _raise_http_error(exc, detail)

        stripper = _ThinkStripper()
        emitted_any = False
        saw_structured_stream = False
        fallback_lines = []

        with response:
            for raw_line in response:
                line = raw_line.decode("utf-8", "replace").strip()
                if not line:
                    continue
                if line.startswith(":"):
                    continue
                if line.startswith(("event:", "id:", "retry:")):
                    saw_structured_stream = True
                    continue
                if line.startswith("data:"):
                    saw_structured_stream = True
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    if not data_str:
                        continue
                    obj = json.loads(data_str)
                    piece = _extract_stream_chunk(provider, obj)
                    if piece is None:
                        raise ProviderError("Unexpected model response format")
                    cleaned = stripper.feed(piece)
                    if cleaned:
                        emitted_any = True
                        yield cleaned
                    continue

                if line.startswith("{"):
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        fallback_lines.append(line)
                        continue
                    saw_structured_stream = True
                    piece = _extract_stream_chunk(provider, obj)
                    if piece is None:
                        raise ProviderError("Unexpected model response format")
                    cleaned = stripper.feed(piece)
                    if cleaned:
                        emitted_any = True
                        yield cleaned
                else:
                    fallback_lines.append(line)

        if fallback_lines and not saw_structured_stream:
            data = json.loads("\n".join(fallback_lines))
            answer = _extract_non_stream_answer(provider, data)
            emitted_any = True
            yield answer
            return

        tail = stripper.flush()
        if tail and tail.strip():
            emitted_any = True
            yield tail.rstrip()
        elif not emitted_any:
            raise ProviderError("Empty model response")
    except ProviderError:
        raise
    except HTTPError as exc:
        _raise_http_error(exc)
    except OSError:
        raise ProviderError("Provider unreachable or timed out") from None
    except (ValueError, TypeError, IndexError, KeyError):
        raise ProviderError("Unexpected model response format") from None


def list_ollama_models(base_url="http://127.0.0.1:11434"):
    """Probe local Ollama /api/tags and return reachable status + available models."""
    url = f"{str(base_url).rstrip('/')}/api/tags"
    req = Request(url, headers={"Accept": "application/json"})
    try:
        with urlopen(req, timeout=1.5) as response:
            data = json.load(response)
        models = []
        for entry in (data.get("models") or []):
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or entry.get("model") or "").strip()
            if not name:
                continue
            raw_size = entry.get("size")
            size = raw_size if isinstance(raw_size, int) and not isinstance(raw_size, bool) else None
            details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
            param_size = str(details.get("parameter_size") or entry.get("parameter_size") or "").strip()
            models.append({"name": name, "size": size, "parameter_size": param_size})
        return {"reachable": True, "models": models, "error": ""}
    except HTTPError as exc:
        detail = _http_error_detail(exc) or f"HTTP {exc.code}"
        return {"reachable": False, "models": [], "error": detail}
    except (OSError, ValueError, TypeError) as exc:
        return {"reachable": False, "models": [], "error": str(exc)[:180]}


def check():
    provider, model = configuration()
    status = {"provider": provider, "model": model, "ready": False, "resolved_model": None}
    try:
        generate([{"role": "user", "content": "Connection test. Reply OK."}])
        status["ready"] = True
        status["resolved_model"] = last_resolved_model.get()
    except ProviderError as exc:
        status["reason"] = str(exc)
    return status


if __name__ == "__main__":
    result = check()
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ready"] else 1)
