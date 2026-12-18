"""Version identifiers refer to the research method, not the package release."""

DEFAULT_VERSION = "1.3"
VERSIONS = ("1.1", "1.2", "1.3")


def check_version(value):
    if value not in VERSIONS:
        raise ValueError(f"Unknown GovAgent version: {value!r}")
    return value
