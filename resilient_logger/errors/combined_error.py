class CombinedError(Exception):
    def __init__(self, msg: str, errors: list[Exception]) -> None:
        self.msg = msg
        self.errors = errors
        super().__init__(self.msg)

    def __str__(self) -> str:
        header = f"{type(self).__name__}: {self.msg}"
        if not self.errors:
            return header
        messages = [str(e) for e in self.errors]
        details = "\n\t".join(messages)
        return f"{header}\n\t{details}"
