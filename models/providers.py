"""Text-only providers. No tool calls or model-supplied destinations are dispatched."""

import asyncio
import hashlib
import json
from dataclasses import dataclass

import httpx

from .budget import ModelError


class ProviderUnavailable(ModelError):
    """The configured provider failed; an explicitly permitted fallback may run."""


class ProviderIdentityError(ModelError):
    """A strict local response did not identify the selected model."""


def _strict_response_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ProviderIdentityError("The strict local response contained ambiguous fields")
    return fields


@dataclass(frozen=True)
class Reply:
    text: str
    input_tokens: int
    output_tokens: int
    estimated: bool = False
    truncated: bool = False


def _trim_utf8(text: str, size: int):
    return text.encode("utf-8")[:size].decode("utf-8", errors="ignore")


async def mock_reply(agent, system, prompt, max_output, input_estimate, delay):
    await asyncio.sleep(delay)
    prompt_sample = prompt
    try:
        envelope = json.loads(prompt)
        if isinstance(envelope, dict):
            for key in ("task", "objective", "request", "prompt", "instruction"):
                if isinstance(envelope.get(key), str):
                    prompt_sample = envelope[key]
                    break
    except (ValueError, RecursionError):
        pass
    excerpt = " ".join(prompt_sample.split())[:120]
    digest = hashlib.sha256(prompt.encode()).hexdigest()[:12]
    if "Response schema: agent-report-v1" in system:
        report = {
            "summary": f"Simulated {agent} report.",
            "findings": [f"Input sample: {excerpt}", f"Input fingerprint: {digest}"],
            "limitations": ["Deterministic offline fixture; no inference performed."],
        }
        if "delegate_objective" in system:
            report.update(delegate_role="Fixture evidence reviewer",
                          delegate_objective="Check the input fingerprint in the parent findings.")
        text = json.dumps(report, ensure_ascii=False)
    else:
        text = f"[Mock · {agent}] {excerpt} ({digest})"
    # Mock tokenizer defines one unit per four bytes, rounded up, reproducibly.
    text = _trim_utf8(text, max_output * 4)
    return Reply(text, input_estimate, (len(text.encode("utf-8")) + 3) // 4, True)


def _token_value(value):
    if type(value) is not int or not 0 <= value <= 100_000_000:
        raise ValueError("Invalid usage")
    return value


def chat_payload(model, system, prompt, max_output, *, external, json_object=False, stream=False):
    """The exact JSON object submitted to the provider, also used for owner review."""
    payload = {
        "model": model, "stream": stream,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        ("max_completion_tokens" if external else "max_tokens"): max_output,
    }
    if not external and model == "qwen3.6:27b":
        # Keep Relay's bounded output allowance available for the final response.
        payload["reasoning_effort"] = "none"
    if stream:
        payload["stream_options"] = {"include_usage": True}
    if json_object:
        payload.update(response_format={"type": "json_object"}, temperature=0.1)
    return payload


async def _event_data(response):
    """Frame SSE before decoding so a split UTF-8 sequence never leaks half a character."""
    pending = bytearray()
    fields = []
    received = 0
    async for chunk in response.aiter_bytes():
        received += len(chunk)
        if received > 512 * 1024:
            raise ProviderUnavailable("Model response exceeded the byte limit")
        lines = chunk.split(b"\n")
        for line in lines[:-1]:
            pending.extend(line)
            field = bytes(pending).removesuffix(b"\r")
            pending.clear()
            if not field:
                if fields:
                    yield b"\n".join(fields).decode("utf-8")
                    fields.clear()
            elif field.startswith(b"data:"):
                fields.append(field[5:].removeprefix(b" "))
        pending.extend(lines[-1])


async def _stream_reply(response, model, require_response_model, max_output, input_estimate, on_delta):
    parts = []
    size = 0
    finish = None
    usage = None
    async for event in _event_data(response):
        if event == "[DONE]":
            break
        frame = json.loads(event, object_pairs_hook=_strict_response_fields if require_response_model else None)
        if require_response_model and frame.get("model") != model:
            raise ProviderIdentityError("The local provider did not confirm the requested model identity")
        if frame.get("usage") is not None:
            usage = frame["usage"]
        choices = frame["choices"]
        if not choices:
            continue  # Final usage-only frame.
        choice = choices[0]
        if choice.get("index", 0) != 0 or len(choices) != 1 or finish is not None:
            raise ValueError("Unexpected model stream choice")
        fragment = choice["delta"].get("content")
        if fragment is not None:
            if not isinstance(fragment, str):
                raise ValueError("Invalid model stream text")
            size += len(fragment.encode())
            if size > 128 * max_output:
                raise ValueError("Invalid response text")
            if fragment:
                parts.append(fragment)
                await on_delta(fragment)
        finish = choice.get("finish_reason")
    else:
        raise ProviderUnavailable("Model answer was interrupted")
    text = "".join(parts)
    if finish not in ("stop", "length") or not text.strip():
        raise ProviderUnavailable("Model answer was interrupted")
    if usage is None:
        return Reply(text, input_estimate, max_output, True, finish == "length")
    return Reply(text, _token_value(usage["prompt_tokens"]), _token_value(usage["completion_tokens"]),
                 truncated=finish == "length")


async def chat_reply(*, url, model, key, system, prompt, max_output, input_estimate,
                     timeout, transport, external, json_object=False, require_response_model=False, on_delta=None):
    headers = {"Accept-Encoding": "identity"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    payload = chat_payload(model, system, prompt, max_output, external=external, json_object=json_object,
                           stream=on_delta is not None)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False,
                                     transport=transport) as client:
            async with client.stream("POST", url + "/chat/completions", headers=headers, json=payload) as response:
                if response.status_code != 200:
                    raise ProviderUnavailable(f"Model provider returned HTTP {response.status_code}")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ProviderUnavailable("Unexpected model response encoding")
                media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                if on_delta is not None and media_type == "text/event-stream":
                    return await _stream_reply(response, model, require_response_model, max_output,
                                               input_estimate, on_delta)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 512 * 1024:
                        raise ProviderUnavailable("Model response exceeded the byte limit")
                    body.extend(chunk)
        data = json.loads(body, object_pairs_hook=_strict_response_fields if require_response_model else None)
        if require_response_model and data.get("model") != model:
            raise ProviderIdentityError("The local provider did not confirm the requested model identity")
        choice = data["choices"][0]
        truncated = choice.get("finish_reason") == "length"
        text = choice["message"]["content"]
        if not isinstance(text, str) or not text.strip() or len(text.encode()) > 128 * max_output:
            raise ValueError("Invalid response text")
        if on_delta is not None:
            await on_delta(text)
        usage = data.get("usage")
        if usage is None:
            # Charge the entire reservation if a compatible server omits usage.
            return Reply(text, input_estimate, max_output, True, truncated)
        return Reply(text, _token_value(usage["prompt_tokens"]), _token_value(usage["completion_tokens"]), truncated=truncated)
    except httpx.HTTPError:
        raise ProviderUnavailable("Model provider connection failed") from None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RecursionError):
        raise ProviderUnavailable("Model provider returned an invalid response") from None
