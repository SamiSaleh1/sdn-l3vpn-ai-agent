# The controller in Docker

The image contains Python, the libraries in `requirements-controller.txt`, `controller/`
and `yang/`. The tools, the tests and the lab are not in it, and neither is the library for
NETCONF: the API uses only gNMI.

It contains no password, no certificate and no VPN service. They are given when the
container starts:

| What | How | In the container |
|---|---|---|
| Password of the routers | variable `SDN_PASSWORD` | the same variable |
| Certificate that signed the routers' certificates | file, read-only | `/certs/ca.pem` |
| List of VPN services (SQLite) | volume `sdn-data` | `/data/sdn.db` |

## Build

    docker build -t sdn-controller:1.0 .

## Run on the machine of the lab

`clab` is the Docker network that Containerlab creates. In this network, the controller
finds the routers by their names (`clab-sdn-pe1`, `clab-sdn-pe2`). Containerlab 0.83 puts the
address of an SR Linux router on a helper container named `clab-sdn-pe1-netns`, so the short
name must be declared with `aliases` in `lab/sdn.clab.yml`.

    docker run -d --name sdn-controller --network clab \
      -p 127.0.0.1:8000:8000 \
      -e SDN_PASSWORD \
      -v "$PWD/lab/clab-sdn/.tls/ca/ca.pem:/certs/ca.pem:ro" \
      -v sdn-data:/data \
      sdn-controller:1.0

The API has no login. For this reason, port 8000 is open only on the machine itself
(`127.0.0.1`), not on the Internet.

`docker logs sdn-controller` shows the messages of the controller.
`docker rm -f sdn-controller` removes the container; the VPN services stay in the volume.
