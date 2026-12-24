"""Show what a change would do on the routers, without applying it."""
import re
from collections.abc import Callable

from controller.deploy import Change
from controller.jsonrpc import Refused


def without_modules(value: object) -> object:
    """Remove the names of Nokia's YANG modules: srl_nokia-common:ipv4-unicast -> ipv4-unicast."""
    if isinstance(value, dict):
        return {without_modules(name): without_modules(child) for name, child in value.items()}
    if isinstance(value, list):
        return [without_modules(child) for child in value]
    if isinstance(value, str):
        return re.sub(r"^srl_nokia-[\w-]+:", "", value)
    return value


def dry_run(changes: dict[str, Change], read: Callable, validate: Callable) -> dict[str, dict]:
    """Return, for each PE, the differences and if the router would accept the change.

    Raise RouterError if a router does not answer: the result is then unknown.
    """
    return {pe: _dry_run_one(change, read, validate) for pe, change in changes.items()}


def _dry_run_one(change: Change, read: Callable, validate: Callable) -> dict:
    differences = []
    for path, new in {**dict.fromkeys(change.delete), **change.replace}.items():
        # One path at a time: a path that the router does not have gives no value.
        values = read(change.address, [path], config_only=True)
        now = without_modules(values[0]) if values else None
        if isinstance(now, dict):
            # The router can repeat the key of the path, for example "name", in the value.
            keys = dict(re.findall(r"\[([\w-]+)=([^\]]+)\]$", path))
            now = {name: value for name, value in now.items() if str(value) != keys.get(name)}
        differences += compare(path, now, new)
    result = {"differences": differences, "accepted": True}
    try:
        validate(change.address, change.replace, change.delete)
    except Refused as err:
        result |= {"accepted": False, "reason": str(err)}
    return result


def compare(path: str, now: object, new: object) -> list[dict]:
    """List the values that differ. None means that the value does not exist."""
    if isinstance(now, dict) and isinstance(new, dict):
        names = list(dict.fromkeys([*new, *now]))
        return [d for name in names for d in compare(f"{path}/{name}", now.get(name), new.get(name))]
    if _is_list_of_objects(now) and _is_list_of_objects(new):
        key = next(iter(new[0]))  # translate() writes the key of the list first
        old_entries = {str(entry.get(key)): entry for entry in now}
        new_entries = {str(entry[key]): entry for entry in new}
        names = list(dict.fromkeys([*new_entries, *old_entries]))
        return [
            d
            for name in names
            for d in compare(f"{path}[{key}={name}]", old_entries.get(name), new_entries.get(name))
        ]
    if _text(now) == _text(new):
        return []
    if "/authentication" in path or "authentication" in _text(now):
        now = "(hidden)"  # login data must not leave the router
    return [{"path": path, "now": now, "new": new}]


def _is_list_of_objects(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(entry, dict) for entry in value)


def _text(value: object) -> str:
    """Compare as text: a router can write the number 100 as "100", and a list in another order."""
    return str(sorted(map(str, value)) if isinstance(value, list) else value)
