class DomainError(Exception):
    """A rule was broken. REST turns this into an HTTP error, MCP into a tool error.

    `code` is stable and meant for programs. `message` is meant for a person or a model.
    """

    def __init__(self, code: str, message: str, status: int = 400, **details):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details

    def payload(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}
