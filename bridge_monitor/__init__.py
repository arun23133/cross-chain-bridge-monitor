"""Cross-chain bridge monitoring/risk platform (stdlib only).

Demo data is simulated and labelled; nothing here connects to a live chain.
"""
from .errors import BridgeError, ConflictError, NotFoundError, ValidationError
from .service import BridgeService
from .store import JsonStore

__version__ = "1.0.0"
__all__ = ["BridgeService", "JsonStore", "BridgeError", "ValidationError",
           "NotFoundError", "ConflictError", "__version__"]
