from __future__ import annotations

import re

from slugify import slugify


def make_branch_name(bug_id: str, bug_title: str, existing_branches: list[str] | None = None) -> str:
    """
    Produces a git branch name in the form:
        bugfix/BUG-{bug_id}-{slug}

    Rules applied to the slug:
    - Non-ASCII characters are transliterated (via python-slugify / unidecode)
    - Only alphanumeric chars and hyphens; no consecutive hyphens
    - Truncated to 50 chars at a word boundary
    - If the resulting branch already exists in `existing_branches`, appends -v2, -v3, …
    """
    slug = slugify(
        bug_title,
        max_length=50,
        word_boundary=True,
        separator="-",
        lowercase=True,
        regex_pattern=r"[^a-z0-9-]",
    )

    # Remove leading/trailing hyphens that slugify may leave
    slug = slug.strip("-")

    # Collapse consecutive hyphens
    slug = re.sub(r"-{2,}", "-", slug)

    if not slug:
        slug = "fix"

    base = f"bugfix/BUG-{bug_id}-{slug}"

    if not existing_branches:
        return base

    if base not in existing_branches:
        return base

    for version in range(2, 100):
        candidate = f"{base}-v{version}"
        if candidate not in existing_branches:
            return candidate

    raise ValueError(f"Could not generate unique branch name from base '{base}'")
