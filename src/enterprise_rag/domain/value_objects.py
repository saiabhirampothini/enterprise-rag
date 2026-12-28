"""Small immutable value types owned by the document domain."""

import re
from dataclasses import dataclass

from enterprise_rag.domain.errors import DomainValidationError


@dataclass(frozen=True, slots=True)
class TenantSlug:
    """Normalized identifier used as a human-readable tenant business key."""

    value: str

    def __post_init__(self) -> None:
        normalized = self.value.strip().lower()
        if len(normalized) > 100 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", normalized):
            raise DomainValidationError(
                "slug must use lowercase letters, digits, and single hyphens, "
                "with a maximum length of 100 characters"
            )
        object.__setattr__(self, "value", normalized)

    def __str__(self) -> str:
        return self.value
