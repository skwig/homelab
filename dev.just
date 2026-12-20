set shell := ["bash", "-euo", "pipefail", "-c"]
set script-interpreter := ["bash", "-euo", "pipefail"]

set default-list := true

talos_version := "v1.10.4"
kubernetes_version := "1.33.1"

[script]
_docker_host:
    # Talos reads DOCKER_HOST, while the Docker CLI also reads its current context.
    if [[ -n "${DOCKER_HOST:-}" && -z "${DOCKER_CONTEXT:-}" ]]; then
      endpoint="$DOCKER_HOST"
    else
      endpoint="$(docker context inspect "$(docker context show)" --format '{{{{.Endpoints.docker.Host}}')"
    fi
    if [[ "$endpoint" != unix:///* ]]; then
      echo "Dev requires a local Docker daemon reached over a Unix socket." >&2
      exit 1
    fi
    printf '%s\n' "$endpoint"

[script]
_snapshot:
    REPO_ROOT="$(realpath "$(git rev-parse --show-toplevel)")"
    STATE_DIR="$(realpath -m "$XDG_CACHE_HOME/homelab-dev")"
    if [[ "$STATE_DIR/" == "$REPO_ROOT/"* || "$REPO_ROOT/" == "$STATE_DIR/"* ]]; then
      echo "The dev cache and repository must be separate." >&2
      exit 1
    fi
    worktree="$STATE_DIR/worktree"
    filelist="$STATE_DIR/files.list"

    echo "Creating dev snapshot from the current working tree..." >&2
    rm -rf "$worktree"
    mkdir -p "$worktree"
    mkdir -p "$STATE_DIR"
    git -C "$REPO_ROOT" ls-files -co --exclude-standard -z \
      | while IFS= read -r -d '' path; do
        if [[ -e "$REPO_ROOT/$path" || -L "$REPO_ROOT/$path" ]]; then
          printf '%s\0' "$path"
        fi
      done >"$filelist"
    rsync -a --files-from="$filelist" --from0 "$REPO_ROOT/" "$worktree/"
    (
      cd "$REPO_ROOT"
      xargs -0 -r sha1sum <"$filelist"
    ) | LC_ALL=C sort | sha1sum | cut -d ' ' -f1

[script]
_publish:
    STATE_DIR="$XDG_CACHE_HOME/homelab-dev"

    revision="$(just dev _snapshot | tail -n1)"
    echo "Publishing dev snapshot to local OCI registry..."
    flux push artifact "oci://localhost:5001/homelab:dev" \
      --path="$STATE_DIR/worktree" \
      --source="local://homelab" \
      --revision="dev@sha1:${revision}" \
      --insecure-registry >/dev/null
    echo "Published localhost:5001/homelab:dev (${revision})"

# Create Talos, start the local registry and test storage, and install Flux
[script]
up:
    CLUSTER_NAME="homelab-dev"
    STATE_DIR="$(realpath -m "$XDG_CACHE_HOME/homelab-dev")"
    REPO_ROOT="$(realpath "$(git rev-parse --show-toplevel)")"
    if [[ "$STATE_DIR/" == "$REPO_ROOT/"* || "$REPO_ROOT/" == "$STATE_DIR/"* ]]; then
      echo "The dev cache and repository must be separate." >&2
      exit 1
    fi

    DOCKER_HOST="$(just dev _docker_host)"
    unset DOCKER_CONTEXT
    export DOCKER_HOST
    export KUBECONFIG="$STATE_DIR/kubeconfig"

    if [[ -d "$STATE_DIR/clusters/$CLUSTER_NAME" ]]; then
      echo "Talos cluster $CLUSTER_NAME has existing state; use 'just dev sync' or 'just dev down'." >&2
      exit 1
    fi
    networks="$(docker network ls -q --filter label=talos.owned=true --filter "label=talos.cluster.name=$CLUSTER_NAME")"
    if [[ -n "$networks" ]]; then
      echo "Talos cluster $CLUSTER_NAME already exists; use its original dev cache to run 'just dev down'." >&2
      exit 1
    fi

    umask 077
    mkdir -p "$STATE_DIR"
    # Talos 1.10 expects these overlay mounts; newer Docker provisioners omit them.
    talosctl cluster create docker \
      --name "$CLUSTER_NAME" \
      --state "$STATE_DIR/clusters" \
      --talosconfig-destination "$STATE_DIR/talosconfig" \
      --image ghcr.io/siderolabs/talos:{{ talos_version }} \
      --kubernetes-version {{ kubernetes_version }} \
      --workers 0 \
      --mount type=volume,destination=/etc/cni \
      --mount type=volume,destination=/etc/kubernetes \
      --mount type=volume,destination=/usr/libexec/kubernetes \
      --config-patch-controlplanes @talos/dev.patch.yaml \
      --memory-controlplanes 8GiB

    docker compose -p homelab-dev -f compose.dev.yaml up -d
    just dev _publish

    echo "Installing Flux controllers..."
    flux install
    flux create source oci flux-system \
      --namespace flux-system \
      --url oci://dev-registry:5000/homelab \
      --tag dev \
      --interval 10s \
      --insecure
    flux create kustomization flux-system \
      --namespace flux-system \
      --source OCIRepository/flux-system \
      --path ./kubernetes/clusters/dev \
      --prune \
      --interval 10s \
      --retry-interval 10s \
      --health-check-timeout 10m

    echo
    echo "Dev cluster started from a local working-tree OCI artifact."
    echo "Update:  just dev sync"
    echo "Remove:  just dev down"

# Publish the current working tree and reconcile Flux
[script]
sync:
    STATE_DIR="$XDG_CACHE_HOME/homelab-dev"
    export KUBECONFIG="$STATE_DIR/kubeconfig"

    [[ -s "$KUBECONFIG" ]] || {
      echo "Dev kubeconfig is missing; run 'just dev up'." >&2
      exit 1
    }
    just dev _publish
    flux reconcile source oci flux-system -n flux-system
    flux reconcile kustomization flux-system -n flux-system --with-source

# Destroy the dev cluster and local dev state
[script]
down:
    CLUSTER_NAME="homelab-dev"
    STATE_DIR="$(realpath -m "$XDG_CACHE_HOME/homelab-dev")"
    REPO_ROOT="$(realpath "$(git rev-parse --show-toplevel)")"
    if [[ "$STATE_DIR/" == "$REPO_ROOT/"* || "$REPO_ROOT/" == "$STATE_DIR/"* ]]; then
      echo "The dev cache and repository must be separate." >&2
      exit 1
    fi

    DOCKER_HOST="$(just dev _docker_host)"
    unset DOCKER_CONTEXT
    export DOCKER_HOST

    cluster_state="$STATE_DIR/clusters"
    filters=(--filter label=talos.owned=true --filter "label=talos.cluster.name=$CLUSTER_NAME")
    networks="$(docker network ls -q "${filters[@]}")"
    nodes="$(docker container ls -aq "${filters[@]}")"

    if [[ ! -d "$cluster_state/$CLUSTER_NAME" ]]; then
      if [[ -n "$networks" || -n "$nodes" ]]; then
        echo "Talos cluster $CLUSTER_NAME belongs to another dev cache; refusing to remove it." >&2
        exit 1
      fi
      rm -rf "$STATE_DIR"
      echo "No Talos dev cluster to remove."
      exit 0
    fi

    # Let the node unmount storage while the Compose services are reachable.
    docker container ls -q "${filters[@]}" | xargs -r docker container stop --timeout 30
    # Talos owns the Docker network and cannot remove it while Compose is attached.
    docker compose -p homelab-dev -f compose.dev.yaml down -v --remove-orphans
    export TALOSCONFIG="$STATE_DIR/talosconfig"
    if talosctl cluster show --name "$CLUSTER_NAME" --state "$cluster_state" >/dev/null 2>&1; then
      talosctl cluster destroy --name "$CLUSTER_NAME" --state "$cluster_state"
    else
      # Talos state can be absent or incomplete if provisioning was interrupted.
      xargs -r docker container rm -fv <<<"$nodes"
      xargs -r docker network rm <<<"$networks"
    fi
    rm -rf "$STATE_DIR"
    echo "Removed dev cluster, local OCI registry, snapshot, and fake storage data."

# Show Flux sources, Kustomizations, and HelmReleases
[script]
status:
    STATE_DIR="$XDG_CACHE_HOME/homelab-dev"
    export KUBECONFIG="$STATE_DIR/kubeconfig"

    [[ -s "$KUBECONFIG" ]] || {
      echo "Dev kubeconfig is missing; run 'just dev up'." >&2
      exit 1
    }

    echo "== sources =="
    flux get sources oci -A || true
    echo
    echo "== kustomizations =="
    flux get kustomizations -A || true
    echo
    echo "== helm releases =="
    flux get helmreleases -A || true
