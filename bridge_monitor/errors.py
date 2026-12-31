class BridgeError(Exception):
    status = 400


class ValidationError(BridgeError):
    status = 422


class NotFoundError(BridgeError):
    status = 404


class ConflictError(BridgeError):
    status = 409
