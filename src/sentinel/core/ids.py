"""Short, prefixed, random identifiers."""

from uuid import uuid4


def new_id(prefix: str) -> str:
    """Return an ID such as ``task_3f9a1c2b7d10``."""
    return f"{prefix}_{uuid4().hex[:12]}"
