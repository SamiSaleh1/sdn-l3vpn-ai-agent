"""Check a VPN service against the YANG modules in yang/."""
from pathlib import Path

from yangson import DataModel
from yangson.enumerations import ContentType, ValidationScope
from yangson.exceptions import RawMemberError, YangsonException
from yangson.instance import RootNode

YANG_DIR = Path(__file__).resolve().parent.parent / "yang"
SERVICE = "ietf-l3vpn-ntw:vpn-service"


class InvalidRequest(Exception):
    """The request does not follow the model."""


def load_model() -> DataModel:
    return DataModel.from_file(str(YANG_DIR / "yang-library.json"), [str(YANG_DIR)])


def read_service(model: DataModel, body: object) -> dict:
    """Return the VPN service found in a request body, or raise InvalidRequest."""
    if not isinstance(body, dict) or list(body) != [SERVICE]:
        raise InvalidRequest(f"The body must contain one member: {SERVICE}")
    services = body[SERVICE]
    if not isinstance(services, list) or len(services) != 1:
        raise InvalidRequest(f"{SERVICE} must be a list with exactly one service")
    try:
        # ContentType.config refuses read-only fields such as oper-status.
        _document(model, services[0]).validate(ValidationScope.all, ContentType.config)
    except RawMemberError as err:
        raise InvalidRequest(f"Unknown or unsupported field: {err}") from err
    except YangsonException as err:
        raise InvalidRequest(str(err)) from err
    return services[0]


def _document(model: DataModel, service: object) -> RootNode:
    """yangson works on complete documents, so put the service back in its parents."""
    return model.from_raw({"ietf-l3vpn-ntw:l3vpn-ntw": {"vpn-services": {"vpn-service": [service]}}})


def change_value(model: DataModel, service: dict, path: str, value: object) -> tuple[object, dict]:
    """Replace one existing value. Return the old value and the new service (not checked yet).

    path: RESTCONF style (RFC 8040), from the service: vpn-nodes/vpn-node=pe2/router-id
    """
    full = f"/ietf-l3vpn-ntw:l3vpn-ntw/vpn-services/vpn-service={service['vpn-id']}/{path.strip('/')}"
    try:
        node = _document(model, service).goto(model.parse_resource_id(full))
        changed = node.update(value, raw=True).top().raw_value()
    except YangsonException as err:
        raise InvalidRequest(f"{path}: {str(err) or type(err).__name__}") from err
    return node.raw_value(), changed["ietf-l3vpn-ntw:l3vpn-ntw"]["vpn-services"]["vpn-service"][0]
