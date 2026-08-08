from __future__ import annotations

from functools import cache
from typing import Any

from jsonschema import Draft202012Validator

from pindou_core.errors import ArgumentError
from pindou_core.resources import schema_path


@cache
def load_schema(name: str) -> dict[str, Any]:
    import json

    path = schema_path(name)
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise ArgumentError(f"schema 不可读: {path}") from exc


def validate(instance: Any, schema_name: str, *, subject: str = "数据") -> None:
    validator = Draft202012Validator(load_schema(schema_name))
    errors = sorted(validator.iter_errors(instance), key=lambda error: list(error.path))
    if errors:
        first = errors[0]
        location = ".".join(str(part) for part in first.path) or "$"
        raise ArgumentError(f"{subject} 不符合 {schema_name}: {location}: {first.message}", details=[e.message for e in errors])
