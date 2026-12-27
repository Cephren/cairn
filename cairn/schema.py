"""Minimal JSON Schema validator (stdlib only).

Supports the subset used by Cairn schemas: type, required, properties,
additionalProperties, items, enum, const, pattern, minLength, maxLength,
minimum, maximum, minItems, uniqueItems, oneOf, anyOf, and $ref to local
#/$defs or sibling schema files via $id lookup in a registry.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cairn.errors import ValidationError
from cairn.iojson import load_json

_TYPE_MAP = {
    "object": dict,
    "array": list,
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "null": type(None),
}


class SchemaRegistry:
    def __init__(self, schemas_dir: Path | str):
        self.schemas_dir = Path(schemas_dir)
        self._cache: dict[str, Any] = {}

    def get(self, name: str) -> Any:
        if name not in self._cache:
            path = self.schemas_dir / name
            if not path.exists() and not name.endswith(".json"):
                path = self.schemas_dir / f"{name}.schema.json"
            if not path.exists():
                raise ValidationError(f"schema not found: {name}")
            self._cache[name] = load_json(path)
        return self._cache[name]


def _resolve_ref(ref: str, root: Any, registry: SchemaRegistry | None) -> Any:
    if ref.startswith("#/$defs/"):
        key = ref.split("/")[-1]
        return root["$defs"][key]
    if ref.startswith("#/"):
        node = root
        for part in ref[2:].split("/"):
            node = node[part]
        return node
    if registry is None:
        raise ValidationError(f"cannot resolve $ref {ref} without registry")
    return registry.get(ref)


def _is_type(value: Any, expected: str) -> bool:
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    py = _TYPE_MAP.get(expected)
    if py is None:
        return True
    return isinstance(value, py)


def validate(
    instance: Any,
    schema: Any,
    *,
    registry: SchemaRegistry | None = None,
    root: Any | None = None,
    path: str = "$",
) -> list[str]:
    errors: list[str] = []
    if root is None:
        root = schema
    if not isinstance(schema, dict):
        return errors

    if "$ref" in schema:
        target = _resolve_ref(schema["$ref"], root, registry)
        return validate(instance, target, registry=registry, root=root, path=path)

    if "oneOf" in schema:
        matches = 0
        nested: list[str] = []
        for option in schema["oneOf"]:
            sub = validate(instance, option, registry=registry, root=root, path=path)
            if not sub:
                matches += 1
            else:
                nested.extend(sub)
        if matches != 1:
            errors.append(f"{path}: expected exactly one oneOf match, got {matches}")
        return errors

    if "anyOf" in schema:
        if not any(
            not validate(instance, option, registry=registry, root=root, path=path)
            for option in schema["anyOf"]
        ):
            errors.append(f"{path}: matched none of anyOf")
        return errors

    if "allOf" in schema:
        for option in schema["allOf"]:
            errors.extend(validate(instance, option, registry=registry, root=root, path=path))
        # Continue with sibling keywords on this schema node, excluding allOf.
        rest = {k: v for k, v in schema.items() if k != "allOf"}
        if rest:
            errors.extend(validate(instance, rest, registry=registry, root=root, path=path))
        return errors

    expected_type = schema.get("type")
    if expected_type is not None:
        types = expected_type if isinstance(expected_type, list) else [expected_type]
        if not any(_is_type(instance, t) for t in types):
            errors.append(f"{path}: expected type {expected_type}, got {type(instance).__name__}")
            return errors

    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}")

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in enum {schema['enum']}")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{path}: longer than maxLength {schema['maxLength']}")
        if "pattern" in schema:
            import re

            if re.search(schema["pattern"], instance) is None:
                errors.append(f"{path}: does not match pattern {schema['pattern']}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems {schema['minItems']}")
        if schema.get("uniqueItems"):
            seen = []
            for item in instance:
                if item in seen:
                    errors.append(f"{path}: items are not unique")
                    break
                seen.append(item)
        if "items" in schema:
            for i, item in enumerate(instance):
                errors.extend(
                    validate(
                        item,
                        schema["items"],
                        registry=registry,
                        root=root,
                        path=f"{path}[{i}]",
                    )
                )

    if isinstance(instance, dict):
        required = schema.get("required", [])
        for key in required:
            if key not in instance:
                errors.append(f"{path}: missing required property {key}")
        props = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                errors.extend(
                    validate(
                        value,
                        props[key],
                        registry=registry,
                        root=root,
                        path=f"{path}.{key}",
                    )
                )
            elif additional is False:
                errors.append(f"{path}: unexpected property {key}")
            elif isinstance(additional, dict):
                errors.extend(
                    validate(
                        value,
                        additional,
                        registry=registry,
                        root=root,
                        path=f"{path}.{key}",
                    )
                )
    return errors


def validate_or_raise(
    instance: Any,
    schema: Any,
    *,
    registry: SchemaRegistry | None = None,
    label: str = "document",
) -> None:
    errors = validate(instance, schema, registry=registry)
    if errors:
        raise ValidationError(f"{label} failed schema validation:\n" + "\n".join(errors))
