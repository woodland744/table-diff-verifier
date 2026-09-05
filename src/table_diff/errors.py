"""The engine's one error (R20): the role of the input and a stable code, never a value taken from the input, the data or the
connection. The message is fixed per (role, code), and the underlying exception is not chained."""

EXIT_ERROR = 3


class EngineError(Exception):
    exit_code = EXIT_ERROR

    def __init__(self, role, code):
        self.role, self.code = role, code
        super().__init__(f"{role}: {code}")
