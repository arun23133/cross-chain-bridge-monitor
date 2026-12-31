import json
import os
import threading
from pathlib import Path


class JsonStore:
    """Thread-safe JSON persistence with atomic replace."""

    _SHAPE = {"chains": dict, "routes": dict, "transfers": dict,
              "validators": dict, "reserves": dict, "alert_rules": dict,
              "incidents": dict, "counters": dict}

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.lock = threading.RLock()
        self.data = {k: {} for k in self._SHAPE}
        if self.path and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError(
                    f"cannot load bridge data from {self.path}: {exc}") from exc
            if not isinstance(loaded, dict):
                raise ValueError(f"bridge data in {self.path} must be a JSON object")
            for key, kind in self._SHAPE.items():
                value = loaded.get(key, self.data[key])
                if not isinstance(value, kind):
                    raise ValueError(
                        f"bridge data field {key!r} in {self.path} has the wrong type")
                self.data[key] = value

    def save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(
            f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(self.data, indent=2, sort_keys=True))
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(self.path)
