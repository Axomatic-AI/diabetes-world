"""Errors raised by the public interface. Every error has a machine-readable ``code``."""


class DiabetesWorldError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message

    def __reduce__(self):
        return type(self), (self.code, self.message)


class InvalidAction(DiabetesWorldError):
    """The action is not an Action member or its exact name."""


class EpisodeOver(DiabetesWorldError):
    """The episode has ended; call reset() to start another."""


class NoMatchingPatient(DiabetesWorldError):
    """No stored patient matches the filters."""


class UnknownPatient(DiabetesWorldError):
    """No stored patient has this id."""


class NotAvailable(DiabetesWorldError):
    """The request is not possible for this case or at this point of the episode."""
