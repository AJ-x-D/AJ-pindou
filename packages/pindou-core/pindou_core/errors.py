class PindouError(Exception):
    """Base error carrying the CLI exit code required by the contract."""

    exit_code = 8

    def __init__(self, message: str, *, details: object | None = None):
        super().__init__(message)
        self.message = message
        self.details = details


class ArgumentError(PindouError):
    exit_code = 2


class DependencyError(PindouError):
    exit_code = 3


class InputError(PindouError):
    exit_code = 4


class ConstraintError(PindouError):
    exit_code = 5


class QualityGateError(PindouError):
    exit_code = 6


class ExportError(PindouError):
    exit_code = 7
