"""Error types. Each maps to its own exit code so callers can tell failures apart."""


class ArchiveError(Exception):
    exit_code = 1


class ConfigError(ArchiveError):
    """Missing or invalid configuration, or invalid user input."""

    exit_code = 2


class NotFoundError(ArchiveError):
    """A recording, session or topic that is not in the archive."""

    exit_code = 3


class StorageError(ArchiveError):
    """B2 refused or failed an operation, or could not be reached."""

    exit_code = 4


class RecordingError(ArchiveError):
    """A recording that is not valid MCAP, or that fails its integrity checks."""

    exit_code = 5
