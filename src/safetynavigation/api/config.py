"""Local pilot settings and fixed resource limits."""

from dataclasses import dataclass, field
from os import environ
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    root: Path = field(default_factory=lambda: Path(environ.get("SAFETYNAV_ROOT", ".")))
    max_concurrent_comparisons: int = 2
    max_body_bytes: int = 4096
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")

    include_expanded: bool = field(default_factory=lambda: environ.get("SAFETYNAV_EXPANDED") == "1")

    max_pending_comparisons: int | None = None

    def __post_init__(self):
        if not 1 <= self.max_concurrent_comparisons <= 4:
            raise ValueError("Use one to four comparison slots")
        if self.max_pending_comparisons is not None and not 0 <= self.max_pending_comparisons <= 4:
            raise ValueError("Use zero to four waiting comparisons")
        if not 512 <= self.max_body_bytes <= 16384:
            raise ValueError("Invalid route request size limit")
        if "*" in self.cors_origins:
            raise ValueError("CORS origins must be explicit")
