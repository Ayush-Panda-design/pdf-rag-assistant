"""PR B: the frontend's API types are generated from the backend's schemas and kept in step."""

import importlib.util
from pathlib import Path

from fastapi.openapi.utils import get_openapi

from app.api.router import api_router

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "generate_api_types.py"


def _generator():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("generate_api_types", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_generated_frontend_types_are_up_to_date() -> None:
    generator = _generator()
    spec = get_openapi(title="Evidrion API", version="1", routes=api_router.routes)
    expected = generator.render(spec)
    current = generator.TARGET.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert current == expected, (
        "frontend/src/api/schema.gen.ts is out of date. "
        "Run: cd backend && uv run python scripts/generate_api_types.py"
    )


def test_response_fields_are_all_present_and_request_defaults_are_optional() -> None:
    text = _generator().TARGET.read_text(encoding="utf-8")
    assert "  dropped_claims: number;" in text  # a response field with a default
    assert "  conversation_id?: string | null;" in text  # a request field with a default
