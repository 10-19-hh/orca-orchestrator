"""A small JSON Schema (2020-12) checker for the keywords ``topology-v2.schema.json`` uses. Unknown keywords fail."""

from __future__ import annotations

import re

ANNOTATIONS = {"$schema", "$id", "title", "description", "$defs"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _is(value, name: str) -> bool:
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, TYPES[name])


def errors(value, schema: dict, root: dict | None = None, path: str = "$") -> list[str]:
    root = schema if root is None else root
    out: list[str] = []
    for word, rule in schema.items():
        if word in ANNOTATIONS:
            continue
        if word == "$ref":
            target = root
            for part in rule.removeprefix("#/").split("/"):
                target = target[part]
            out += errors(value, target, root, path)
        elif word == "type":
            if not any(_is(value, n) for n in ([rule] if isinstance(rule, str) else rule)):
                out.append(f"{path}: type {rule}")
        elif word == "const":
            if value != rule or type(value) is not type(rule):
                out.append(f"{path}: const {rule}")
        elif word == "enum":
            if value not in rule:
                out.append(f"{path}: enum {value!r}")
        elif word == "pattern":
            if isinstance(value, str) and not re.search(rule, value):
                out.append(f"{path}: pattern {rule}")
        elif word == "minimum":
            if isinstance(value, int) and not isinstance(value, bool) and value < rule:
                out.append(f"{path}: minimum {rule}")
        elif word == "maxItems":
            if isinstance(value, list) and len(value) > rule:
                out.append(f"{path}: maxItems {rule}")
        elif word == "required":
            if isinstance(value, dict):
                out += [f"{path}: missing {k}" for k in rule if k not in value]
        elif word == "properties":
            if isinstance(value, dict):
                for k, sub in rule.items():
                    if k in value:
                        out += errors(value[k], sub, root, f"{path}.{k}")
        elif word == "additionalProperties":
            if isinstance(value, dict):
                extra = [k for k in value if k not in schema.get("properties", {})]
                if rule is False:
                    out += [f"{path}: unexpected {k}" for k in extra]
                else:
                    for k in extra:
                        out += errors(value[k], rule, root, f"{path}.{k}")
        elif word == "items":
            if isinstance(value, list):
                for i, item in enumerate(value):
                    out += errors(item, rule, root, f"{path}[{i}]")
        elif word == "anyOf":
            if all(errors(value, sub, root, path) for sub in rule):
                out.append(f"{path}: anyOf")
        elif word == "allOf":
            for sub in rule:
                out += errors(value, sub, root, path)
        elif word == "if":
            branch = schema.get("then" if not errors(value, rule, root, path) else "else")
            if branch is not None:
                out += errors(value, branch, root, path)
        elif word not in ("then", "else"):
            raise AssertionError(f"unsupported schema keyword {word}")
    return out
