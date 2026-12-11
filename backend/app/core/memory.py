"""The process's peak memory, for the logs (the free server is killed above 512 MB)."""

from __future__ import annotations

import sys


def peak_rss_mb() -> float | None:
    """Highest resident memory of this process so far, in MB; None where unavailable (Windows)."""
    try:
        import resource
    except ImportError:  # Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports kilobytes, macOS bytes.
    divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
    return round(peak / divisor, 1)
