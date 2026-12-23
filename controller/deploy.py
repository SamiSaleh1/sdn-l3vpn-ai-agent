"""Change several routers together: all of them, or none.

1. Every router applies its change, but only for a limited time.
2. If all of them accepted, every router is told to keep the change (confirm).
   If one of them failed, every router is told to undo it (cancel).

If the controller stops in the middle, the routers undo the change by themselves.
"""
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from controller.gnmi import RouterError


@dataclass
class Change:
    """What one router must do, and how to undo it once it is confirmed."""

    address: str
    replace: dict[str, dict] = field(default_factory=dict)
    delete: list[str] = field(default_factory=list)
    undo_replace: dict[str, dict] = field(default_factory=dict)
    undo_delete: list[str] = field(default_factory=list)


class DeployError(Exception):
    """The change failed. "uncertain" lists the routers that may still have it."""

    def __init__(self, message: str, uncertain: list[str]) -> None:
        super().__init__(message)
        self.uncertain = uncertain


def deploy(changes: dict[str, Change], send: Callable) -> None:
    """Apply the changes ({PE name: change}). Raise DeployError if one fails."""
    commit_id = uuid.uuid4().hex
    touched = []
    try:
        for name, change in changes.items():
            # Listed before the request: a router can apply it and lose the answer.
            touched.append(name)
            send(change.address, change.replace, change.delete, commit=("apply", commit_id))
    except RouterError as err:
        for done in touched:
            _cancel(changes[done], commit_id, send)
        # An unreachable router cannot be cancelled, but it undoes the change itself.
        raise DeployError(str(err), []) from err
    try:
        for change in changes.values():
            send(change.address, commit=("confirm", commit_id))
    except RouterError as err:
        uncertain = [name for name, change in changes.items() if not _undo(change, commit_id, send)]
        raise DeployError(str(err), uncertain) from err


def _cancel(change: Change, commit_id: str, send: Callable) -> bool:
    try:
        send(change.address, commit=("cancel", commit_id))
    except RouterError:
        return False
    return True


def _undo(change: Change, commit_id: str, send: Callable) -> bool:
    """Undo a change that is perhaps already confirmed. Return True if it worked."""
    if _cancel(change, commit_id, send):
        return True
    try:
        send(change.address, change.undo_replace, change.undo_delete)
    except RouterError:
        return False
    return True
