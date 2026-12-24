"""The applications that must not be read yet (see docs/phase2.md).

They are kept unseen so that a later predictor can be tested on them once. This
is the only list: every importer of public records checks it.
"""

# Every form of telecom in both sources, and software engineering.
LOCKED_APPS = frozenset({"swebench", "telecom", "telecom-workflow", "tau2_telecom"})


class LockedApplication(ValueError):
    """A locked application was asked for without saying so."""


def check_unlocked(app: str, allow_locked: bool) -> None:
    """Raise an error for a locked application, unless the caller allows it."""
    if app in LOCKED_APPS and allow_locked is not True:
        raise LockedApplication(
            f"{app!r} is locked for a later test. Pass allow_locked=True only if the owner "
            "has approved reading it."
        )
