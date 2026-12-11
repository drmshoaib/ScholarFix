"""OpenAI-backed rewriting helpers."""

from __future__ import annotations

import logging
import os

import openai

from config import OPENAI_MODEL

LOGGER = logging.getLogger(__name__)


class RewriteError(RuntimeError):
    """Raised when a rewrite cannot be produced."""


def get_client() -> openai.OpenAI:
    """Create an OpenAI client from the local environment."""
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY is not set. Check your .env file.")
    return openai.OpenAI(api_key=api_key)


def suggest_rewording(
    text: str,
    scope: str = "full",
    tone: str = "Neutral",
    audience: str = "specialists in the field",
    model: str | None = None,
    max_chars: int = 3000,
    temperature: float = 0.5,
    instruction: str = "",
    client=None,
) -> str:
    """Rewrite a manuscript excerpt while preserving technical meaning.

    ``instruction`` adds guidance on how far the rewrite may go. ``client`` is
    an OpenAI client to reuse; one is created from the environment if omitted.
    Raises ``RewriteError`` if the request fails or returns no text.
    """
    trimmed = text[:max_chars]
    part = "passage" if scope == "full" else f"{scope} section"

    prompt = (
        "You are an expert academic editor.\n\n"
        f"Rewrite the following {part} of an academic manuscript.\n"
        f"Write for {audience}, in a {tone.lower()} tone.\n"
        "Improve grammar, clarity, sentence structure and academic style, while keeping all "
        "technical meaning, numbers, citations and notation unchanged.\n"
        f"{instruction}\n"
        "Return only the rewritten text.\n\n"
        f"---\n{trimmed}\n---"
    )

    try:
        client = client or get_client()
        response = client.chat.completions.create(
            model=model or OPENAI_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=temperature,
            max_tokens=2000,
        )
    except Exception as exc:
        LOGGER.exception("OpenAI rewrite request failed")
        raise RewriteError(str(exc)) from exc

    content = (response.choices[0].message.content or "").strip()
    if not content:
        raise RewriteError("The model returned an empty rewrite.")
    return content
