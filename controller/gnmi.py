"""Send configuration to a router with gNMI.

Settings are read from environment variables:
SDN_PASSWORD  password of the router (required)
SDN_USER      user name (default: admin)
SDN_CA_FILE   certificate that signed the routers' certificates
              (default: the file created by Containerlab)
"""
import logging
import os
from pathlib import Path

import grpc
from pygnmi.client import gNMIclient, gNMIException

PORT = 57400
CA_FILE = Path(__file__).resolve().parent.parent / "lab" / "clab-sdn" / ".tls" / "ca" / "ca.pem"

# pygnmi prints its errors itself; here they are raised as RouterError instead.
logging.getLogger("pygnmi").setLevel(logging.CRITICAL + 1)


class RouterError(Exception):
    """The router cannot be reached, or it refused the request."""


def send(address: str, replace: dict[str, dict], delete: list[str], port: int = PORT) -> None:
    """Change the configuration of one router with one gNMI Set request.

    The router applies the whole request or nothing at all.
    """
    password = os.environ.get("SDN_PASSWORD")
    if not password:
        raise RouterError("The variable SDN_PASSWORD is not set")
    ca_file = os.environ.get("SDN_CA_FILE", str(CA_FILE))
    if not Path(ca_file).is_file():
        raise RouterError(f"The certificate file {ca_file} does not exist")
    try:
        with gNMIclient(
            target=(address, port),
            username=os.environ.get("SDN_USER", "admin"),
            password=password,
            path_cert=ca_file,
        ) as client:
            client.set(replace=list(replace.items()), delete=delete, encoding="json_ietf")
    except grpc.FutureTimeoutError as err:
        raise RouterError(f"{address}: no secure connection on port {port}") from err
    except grpc.RpcError as err:
        raise RouterError(f"{address}: {err.details()}") from err
    except (gNMIException, OSError) as err:
        raise RouterError(str(err)) from err
