"""Vision-based checkpoint verification.

Confirms a freshly captured replay screenshot region still matches the
reference snip captured during training (e.g. the same logged-in account is
showing), using the same AI_PROVIDER / AI_FALLBACK_PROVIDER chain as the rest
of the app — so it respects whatever provider order is configured in .env.
"""

from __future__ import annotations

import base64

from app.config import settings

_PROMPT = (
    "Image A is a reference snip captured during training of a browser automation. "
    "Image B was just captured during an automated replay of the same step. "
    "Do they show the same content/context (e.g. same logged-in account, same page "
    "section, same key text)? Minor rendering differences (fonts, ads, timestamps) "
    "do not count as a mismatch. Respond with only 'yes' or 'no' followed by a "
    "one-sentence reason."
)


async def verify_checkpoint(reference_b64: str, candidate_b64: str) -> tuple[bool, str]:
    """Returns (matches, reason). Tries providers in AI_PROVIDER/AI_FALLBACK_PROVIDER order."""
    from app.main import _active_providers  # local import avoids a circular import

    providers = await _active_providers()
    last_err: Exception | None = None

    for provider in providers:
        try:
            if provider == "gemini":
                if not settings.gemini_api_key:
                    raise RuntimeError("GEMINI_API_KEY is not set")
                return await _verify_with_gemini(reference_b64, candidate_b64)
            if provider == "groq":
                if not settings.groq_api_key:
                    raise RuntimeError("GROQ_API_KEY is not set")
                return await _verify_with_groq(reference_b64, candidate_b64)
            if provider == "ollama":
                return await _verify_with_ollama(reference_b64, candidate_b64)
        except Exception as e:
            last_err = e
            continue

    raise RuntimeError(f"No vision provider available (tried {providers}): {last_err}")


async def _verify_with_gemini(reference_b64: str, candidate_b64: str) -> tuple[bool, str]:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=settings.gemini_api_key)
    response = await client.aio.models.generate_content(
        model=settings.gemini_model,
        contents=[types.Content(role="user", parts=[
            types.Part.from_text(text=_PROMPT),
            types.Part.from_text(text="Image A (reference):"),
            types.Part.from_bytes(data=base64.b64decode(reference_b64), mime_type="image/png"),
            types.Part.from_text(text="Image B (replay candidate):"),
            types.Part.from_bytes(data=base64.b64decode(candidate_b64), mime_type="image/png"),
        ])],
    )
    return _parse_verdict((response.text or "").strip())


async def _verify_with_groq(reference_b64: str, candidate_b64: str) -> tuple[bool, str]:
    import httpx

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            json={
                "model": settings.groq_model,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _PROMPT},
                        {"type": "text", "text": "Image A (reference):"},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{reference_b64}"}},
                        {"type": "text", "text": "Image B (replay candidate):"},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{candidate_b64}"}},
                    ],
                }],
                "max_tokens": 100,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        text = (data["choices"][0]["message"]["content"] or "").strip()
    return _parse_verdict(text)


async def _verify_with_ollama(reference_b64: str, candidate_b64: str) -> tuple[bool, str]:
    import httpx

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            f"{settings.ollama_base_url}/api/generate",
            json={
                "model": settings.ollama_vision_model,
                "prompt": _PROMPT,
                "images": [reference_b64, candidate_b64],
                "stream": False,
            },
        )
        resp.raise_for_status()
        text = (resp.json().get("response") or "").strip()
    return _parse_verdict(text)


def _parse_verdict(text: str) -> tuple[bool, str]:
    lowered = text.lower().strip()
    matches = lowered.startswith("yes")
    return matches, text or ("Matched" if matches else "Did not match")
