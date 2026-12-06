"""The monitor window now lives in `drift_engine` (drift design section 11). Kept so old imports fail loudly rather than silently."""
from .drift_engine import sweep_windows  # noqa: F401
