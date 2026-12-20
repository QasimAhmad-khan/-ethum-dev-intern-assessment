"""Summarize recent webhook delivery failures using Groq chat completions."""

import json
import os
from typing import Any

import httpx

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-oss-20b"
MAX_FAILURES = 20
REQUEST_TIMEOUT_SECONDS = 20.0
FAILURE_FIELDS = ("id", "type", "attempts", "last_error")
# The answer is returned inside JSON, so ask for short plain text rather than Markdown.
SYSTEM_PROMPT = (
    "You summarize webhook delivery failures for an on-call engineer. "
    "In 3 to 5 plain-text sentences, with no Markdown, lists or tables, say what is failing "
    "(group by error), the most likely cause, and the first thing to check."
)


class SummaryUnavailable(RuntimeError):
    """Indicate that the summary service is missing its API key."""


def summarize_failures(failures: list[dict[str, Any]]) -> str:
    """Ask Groq for a short plain-English summary of recent failures.

    Args:
        failures: Failed events, newest first.

    Returns:
        The summary text with leading and trailing whitespace removed.

    Raises:
        SummaryUnavailable: GROQ_API_KEY is missing or empty.
        httpx.HTTPError: The request fails or Groq returns an error status.
        httpx.DecodingError: Groq returns an unexpected response body.
    """
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise SummaryUnavailable("GROQ_API_KEY is not set")

    # Never send the payload because it may contain customer data.
    details = [
        {field: event[field] for field in FAILURE_FIELDS} for event in failures[:MAX_FAILURES]
    ]
    response = httpx.post(
        GROQ_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": os.getenv("GROQ_MODEL", DEFAULT_MODEL),
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(details)},
            ],
        },
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (ValueError, RecursionError, KeyError, IndexError, TypeError) as exc:
        raise httpx.DecodingError("Unexpected LLM response") from exc

    summary = content.strip() if isinstance(content, str) else ""
    if not summary:
        raise httpx.DecodingError("Unexpected LLM response")
    return summary
