class DocumentError(Exception):
    """Public errors carry fixed messages, never credentials or subprocess stderr."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

    def to_dict(self) -> dict:
        return {"code": self.code, "message": str(self)}
