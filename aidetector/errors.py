"""Error types shared by the detection engines."""


class AIDetectorError(Exception):
    """Base error with a stable code and a user-facing Chinese message."""

    def __init__(self, code: str, message: str, *, detail: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_dict(self) -> dict:
        out = {"code": self.code, "message": self.message}
        if self.detail:
            out["detail"] = self.detail
        return out


class InputError(AIDetectorError):
    """The selected file cannot be analysed."""


class EngineError(AIDetectorError):
    """One optional evidence source failed; the rest of the scan can continue."""


class ConfigError(AIDetectorError):
    """The local configuration or a model file is invalid."""

