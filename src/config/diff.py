"""Flat JSON-path diff between two config payloads.

One implementation serves two consumers: the C4 permission gate (does this
publish touch a protected path?) and the admin UI's side-by-side view. They must
agree on what "changed" means, so they share the code rather than the intent.
"""

from typing import Any

Diff = list[dict[str, Any]]


def flatten(payload: Any, prefix: str = "") -> dict[str, Any]:
    """Collapse nested dicts into ``a.b.c`` keys.

    Lists are treated as single values: reordering `hard_rules` is one change to
    review, not seven unrelated ones.
    """
    if not isinstance(payload, dict):
        return {prefix: payload}

    flat: dict[str, Any] = {}
    for key, value in payload.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            flat.update(flatten(value, path))
        else:
            flat[path] = value
    return flat


def diff_payloads(old: dict[str, Any] | None, new: dict[str, Any] | None) -> Diff:
    """Ordered list of ``{path, old, new}`` for every differing leaf."""
    flat_old = flatten(old or {})
    flat_new = flatten(new or {})

    changes: Diff = []
    for path in sorted(set(flat_old) | set(flat_new)):
        before = flat_old.get(path)
        after = flat_new.get(path)
        if before != after:
            changes.append({"path": path, "old": before, "new": after})
    return changes


def matches_any(path: str, patterns: set[str]) -> bool:
    """Match a changed path against protected patterns.

    Supports an exact path (``llm.model``) and a prefix wildcard (``payment.*``).
    """
    for pattern in patterns:
        if pattern.endswith(".*"):
            if path == pattern[:-2] or path.startswith(pattern[:-1]):
                return True
        elif path == pattern:
            return True
    return False


def protected_paths_in(changes: Diff, patterns: set[str]) -> list[str]:
    """Which of the changed paths are protected — used verbatim in the 403 message."""
    return [c["path"] for c in changes if matches_any(c["path"], patterns)]
