"""Network settings for direct market-data connections."""

from __future__ import annotations

import os
from collections.abc import Iterable


def bypass_environment_proxies(hosts: Iterable[str]) -> None:
    """Add hostnames to both proxy bypass variables used by HTTP clients."""
    additions = {host.strip().lower() for host in hosts if host.strip()}
    if not additions:
        return

    existing: set[str] = set()
    for variable in ("NO_PROXY", "no_proxy"):
        existing.update(
            item.strip().lower()
            for item in os.environ.get(variable, "").split(",")
            if item.strip()
        )

    bypass_list = ",".join(sorted(existing | additions))
    os.environ["NO_PROXY"] = bypass_list
    os.environ["no_proxy"] = bypass_list
