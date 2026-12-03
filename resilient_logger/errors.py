class ResilientLoggerError(Exception):
    """Base exception for all resilient logger errors."""


class MissingContextError(ResilientLoggerError):
    def __init__(self, missing_fields: list[str]):
        self.missing_fields = missing_fields

    def __str__(self):
        entries = ",".join(self.missing_fields)
        return f"Log entry is missing required context entries: [{entries}]"


class WrappedError(ResilientLoggerError):
    def __init__(self, msg: str, orig_ex: Exception) -> None:
        self.orig_ex = orig_ex
        self.__cause__ = orig_ex
        self.__suppress_context__ = True
        orig_msg = str(orig_ex) or type(orig_ex).__name__
        super().__init__(f"{msg} {orig_msg}")