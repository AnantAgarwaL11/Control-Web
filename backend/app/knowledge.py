"""Knowledge base — stores personal/professional info used for form filling."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

KB_FILE = Path(__file__).parent.parent / "knowledge_base.json"

_DEFAULT: dict[str, Any] = {
    "personal": {
        "first_name": "",
        "last_name": "",
        "full_name": "",
        "email": "",
        "phone": "",
        "date_of_birth": "",
        "nationality": "",
        "address": "",
        "city": "",
        "state": "",
        "postal_code": "",
        "country": "India",
    },
    "professional": {
        "job_title": "",
        "current_company": "",
        "years_of_experience": "",
        "linkedin_url": "",
        "github_url": "",
        "portfolio_url": "",
        "resume_summary": "",
        "skills": "",
        "education": "",
        "university": "",
        "degree": "",
        "graduation_year": "",
    },
    "custom": {},
}


def load() -> dict[str, Any]:
    if KB_FILE.exists():
        try:
            return json.loads(KB_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return _DEFAULT.copy()


def save(kb: dict[str, Any]) -> None:
    KB_FILE.write_text(json.dumps(kb, indent=2, ensure_ascii=False), encoding="utf-8")


def get_flat() -> dict[str, str]:
    """Return a flat key→value dict for injection into the agent prompt."""
    kb = load()
    flat: dict[str, str] = {}
    for section, values in kb.items():
        if isinstance(values, dict):
            for k, v in values.items():
                if v:
                    flat[f"{section}.{k}"] = str(v)
    return flat


def upsert(key: str, value: str) -> None:
    """Set a key (dot-notation like 'personal.phone' or 'custom.cover_letter')."""
    kb = load()
    if "." in key:
        section, field = key.split(".", 1)
        kb.setdefault(section, {})[field] = value
    else:
        kb.setdefault("custom", {})[key] = value
    save(kb)


def to_prompt_block() -> str:
    """Format the KB as a readable block for injection into the system prompt."""
    flat = get_flat()
    if not flat:
        return "(Knowledge base is empty — ask the user for their details before filling forms.)"
    lines = [f"  {k}: {v}" for k, v in flat.items()]
    return "\n".join(lines)
