class WrappedError(Exception):
    def __init__(self, msg: str, orig_ex: Exception) -> None:
        self.parent = orig_ex
        self.__cause__ = orig_ex
        self.__suppress_context__ = True
        orig_msg = str(orig_ex) or type(orig_ex).__name__
        formatted = f"{msg} | {orig_msg}" if msg else orig_msg
        super().__init__(formatted)
