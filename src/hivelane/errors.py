class DomainError(Exception):
    """Application failure; transports decide how to represent it."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
