from __future__ import annotations

import re

_REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_COMMIT_PATTERN = re.compile(r"^[0-9a-fA-F]{1,64}$")


def is_valid_repo(value: object) -> bool:
    """Return True for an ``owner/name`` slug that is safe to put in an API URL path."""
    if not isinstance(value, str) or not _REPO_PATTERN.match(value):
        return False
    return all(part not in {".", ".."} for part in value.split("/"))


def validate_repo(value: str) -> str:
    if not is_valid_repo(value):
        raise ValueError(f"Invalid repository {value!r}; expected 'owner/name'")
    return value


def is_valid_commit(value: object) -> bool:
    return isinstance(value, str) and bool(_COMMIT_PATTERN.match(value))
