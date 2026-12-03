class BatchSubmissionError(Exception):
    """Logged when one or more required log entries fail submission."""

    def __init__(self, errors: list[str], message: str | None = None) -> None:
        self.errors = errors
        self.message = (
            message if message is not None else "One or more log entries failed"
        )
        super().__init__(self.message)

    def __str__(self) -> str:
        header = f"{type(self).__name__}: {self.message}"
        if not self.errors:
            return header
        details = "\n -".join(self.errors)
        return f"{header}\n - {details}"
