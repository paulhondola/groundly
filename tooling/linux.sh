#!/bin/bash
# Run a command of this workspace on Linux from a Mac, in a container of its own per image. It
# gets a copy of the working tree and no mount, so nothing it runs can touch this checkout or
# the home folder.
#   tooling/linux.sh ubuntu:26.04 pytest tests/sandbox -m slow -q
# Needs Apple's `container` (brew install container; container system start). The first use of an
# image takes a few minutes. PyTorch and its CUDA libraries are left out (6 GB): no test meant
# for this loads a real model. Don't wrap it in `timeout`: a test's own server hears the signal.
# CONTAINER and CONTAINER_USER name an existing container and its user instead.
set -eu
unset SSH_AUTH_SOCK
image=$1
shift
name=${CONTAINER:-groundly-$(echo "$image" | tr ':/' '--')}
user=${CONTAINER_USER:-student}
cd "$(git rev-parse --show-toplevel)"
inside() { container exec --interactive --user "$user" --env "HOME=/home/$user" "$name" "$@"; }
if ! container inspect "$name" 2>/dev/null | grep -q '"id"'; then
    # Each container is a virtual machine of its own. Without its masks over /proc, bubblewrap can
    # mount one, as it can on a real computer.
    container run --detach --name "$name" --init --cpus 4 --memory 4g --cap-add ALL \
        --masked-path NONE --read-only-path NONE "$image" sleep infinity
    container exec "$name" sh -ec '
        apt-get update -qq
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
            bubblewrap ca-certificates curl git >/dev/null
        useradd --create-home --shell /bin/bash "$1"' sh "$user"
    inside sh -c 'curl -LsSf https://astral.sh/uv/install.sh | sh' </dev/null
fi
container start "$name" >/dev/null 2>&1 || true
# Tracked and new files as they are now; what was deleted here is deleted there.
git ls-files -z --cached --others --exclude-standard | while IFS= read -r -d '' f; do
    if [ -e "$f" ]; then printf '%s\0' "$f"; fi
done | COPYFILE_DISABLE=1 tar --null --no-xattrs -T - -cf - | inside sh -ec '
    mkdir -p ~/groundly && cd ~/groundly
    find . -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
    tar -xf -'
inside sh -ec 'cd ~/groundly; PATH=$HOME/.local/bin:$PATH
    skip=$(sed -nE "s/^name = \"(nvidia-.*|torch|torchvision)\"/--no-install-package \1/p" uv.lock)
    uv sync --locked --quiet $skip
    exec uv run --no-sync "$@"' sh "$@" </dev/null
