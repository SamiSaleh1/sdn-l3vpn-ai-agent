# The controller on Kubernetes (kind)

Kubernetes starts containers, checks that they answer, and starts them again if they stop.
kind runs a Kubernetes cluster in one Docker container.

| File | Content |
|---|---|
| `k8s/kind.yaml` | The cluster: one node, and port 8000 open on this computer only |
| `k8s/controller.yaml` | The controller: storage, Deployment (what to run) and Service (its fixed address) |

The password of the routers and the certificate are in a Kubernetes Secret, created with a
command. They are not in the repository. A Secret is not encrypted by default: anyone with
administrator access to the cluster can read it.

## Choices

- **One controller only.** It makes one change at a time and keeps its list in one SQLite
  file. Two controllers at the same time would need another database and a shared lock.
- **The old controller stops before the new one starts** (`Recreate`), for the same reason.
  The API does not answer for a few seconds during a replacement.
- **180 seconds to stop**, so that a change on the routers can finish.
- **The health check reads `/openapi.json`.** It shows that the controller answers. It does
  not depend on the routers: restarting the controller would not repair a router.

## Names of the routers

`docker network connect clab sdn-control-plane` connects the node to the network of the lab.
The controller asks Kubernetes for the name `clab-sdn-pe1`; Kubernetes does not know it and
asks Docker, which knows it because of the `aliases` in `lab/sdn.clab.yml`.

## Run on the machine of the lab

The lab must be running, and the image must be built (see `docs/docker.md`). `kind` and `kubectl` must be installed
(tested with versions 0.33.0 and 1.37.4). On the machine of the lab, this Linux limit was also raised before creating
the cluster, because kind needs many file watchers:

    sudo sysctl fs.inotify.max_user_instances=512

    kind create cluster --config k8s/kind.yaml
    docker network connect clab sdn-control-plane
    kind load docker-image sdn-controller:1.0 --name sdn
    kubectl create secret generic sdn-controller \
      --from-literal=password="$SDN_PASSWORD" \
      --from-file=ca.pem=lab/clab-sdn/.tls/ca/ca.pem
    kubectl apply -f k8s/controller.yaml
    kubectl rollout status deployment/sdn-controller

`kind delete cluster --name sdn` removes the cluster **and the list of VPN services**.
Delete the VPNs first, or they stay on the routers without being known by the controller.

Delete the cluster before restarting the lab: Containerlab then creates new certificates,
and the Secret would still contain the old one.
