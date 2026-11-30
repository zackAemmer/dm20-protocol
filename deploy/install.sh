#!/bin/bash
# Install or update dm20 on an Amazon Linux 2023 instance. Idempotent; run as root.
#   install.sh             install/update everything and start the services
#   install.sh --no-start  the same, without starting services (used at boot)
#
# The hosting platform clones this repo to /opt/dm20/app and runs this script on first
# boot with these environment variables (they are saved to /etc/dm20/config.env):
#   COPS_SSM_PREFIX    SSM Parameter Store path holding the settings and secrets
#   COPS_REGION        AWS region of that path
#   COPS_IDLE_MINUTES  power off after this long without an MCP tool call (default 90)
#   COPS_REPO_URL, COPS_REPO_BRANCH   where this code came from (for updates at boot)
set -euo pipefail

APP=/opt/dm20/app
DATA=/var/lib/dm20
export UV_PYTHON_INSTALL_DIR=/opt/dm20/python
export UV_CACHE_DIR=/opt/dm20/uv-cache
export HOME=${HOME:-/root}

if [ -n "${COPS_SSM_PREFIX:-}" ]; then
    install -d -m 755 /etc/dm20
    cat > /etc/dm20/config.env <<CONFIG
# Non-secret configuration, written by deploy/install.sh. Secrets are never stored here.
DM20_SSM_PREFIX=$COPS_SSM_PREFIX
DM20_REGION=${COPS_REGION:-us-west-2}
DM20_IDLE_MINUTES=${COPS_IDLE_MINUTES:-90}
DM20_REPO_URL=${COPS_REPO_URL:-$(git -C "$APP" remote get-url origin)}
DM20_REPO_BRANCH=${COPS_REPO_BRANCH:-$(git -C "$APP" rev-parse --abbrev-ref HEAD)}
CONFIG
fi
[ -f /etc/dm20/config.env ] || { echo "Set COPS_SSM_PREFIX (see the top of this script)." >&2; exit 1; }
source /etc/dm20/config.env

# --- packages -------------------------------------------------------------------
dnf install -y -q git tar gzip openssh-clients
if ! command -v cloudflared >/dev/null; then
    curl -fsSL https://pkg.cloudflare.com/cloudflared.repo -o /etc/yum.repos.d/cloudflared.repo
    dnf install -y -q cloudflared
fi
if [ ! -x /usr/local/bin/uv ]; then
    curl -LsSf https://astral.sh/uv/install.sh |
        env UV_INSTALL_DIR=/usr/local/bin INSTALLER_NO_MODIFY_PATH=1 sh
fi

# --- user and data directory -------------------------------------------------------
# The server runs as the unprivileged user dm20. The code and virtualenv belong to
# root, so the server cannot change what root runs at boot.
id dm20 >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /sbin/nologin dm20
install -d -o dm20 -g dm20 -m 750 "$DATA"

# --- python environment --------------------------------------------------------------
cd "$APP"
/usr/local/bin/uv sync --frozen --no-dev --compile-bytecode --quiet
chmod -R a+rX /opt/dm20

# --- pixel art: Node and pxl (optional) ----------------------------------------------------
# draw_picture builds pictures with pxl (github.com/crsolver/claude-pxl, MIT), a Node
# program with no dependencies of its own. Both are pinned. If this step fails the server
# still runs; draw_picture then refuses and the DM draws in the workspace instead.
NODE_VERSION=22.23.5        # pxl needs Node >= 22.18
NODE_SHA256_arm64=2babb9eb5264860d540849f4b064a6fbdebcdc323657d9d382ce23d313fd5e09
NODE_SHA256_x64=cdeb8670a0c81f51b4dc4ac61919f9b1ad917b304bf8221eb939570663d240f8
PXL_REPO=https://github.com/crsolver/claude-pxl.git
PXL_COMMIT=21fee41f7ecce00bc868d7567f24ffd0f3acc8fa   # the pin in docs/project/pixel-art-guide.md (21fee41)

install_art_tools() {
    local arch sum tarball tmp
    case "$(uname -m)" in
        aarch64 | arm64) arch=arm64; sum=$NODE_SHA256_arm64 ;;
        x86_64) arch=x64; sum=$NODE_SHA256_x64 ;;
        *) echo "unsupported machine type $(uname -m)" >&2; return 1 ;;
    esac
    if [ "$(/opt/dm20/node/bin/node --version 2>/dev/null)" != "v$NODE_VERSION" ]; then
        dnf install -y -q xz || return 1
        tarball="node-v$NODE_VERSION-linux-$arch.tar.xz"
        tmp=$(mktemp -d) || return 1
        curl -fsSL --retry 3 "https://nodejs.org/dist/v$NODE_VERSION/$tarball" -o "$tmp/$tarball" &&
            echo "$sum  $tmp/$tarball" | sha256sum -c --quiet - &&
            rm -rf /opt/dm20/node.new && mkdir -p /opt/dm20/node.new &&
            tar -xJf "$tmp/$tarball" -C /opt/dm20/node.new --strip-components=1 &&
            rm -rf /opt/dm20/node && mv /opt/dm20/node.new /opt/dm20/node ||
            { rm -rf "$tmp" /opt/dm20/node.new; return 1; }
        rm -rf "$tmp"
    fi
    if [ "$(git -C /opt/dm20/pxl rev-parse HEAD 2>/dev/null)" != "$PXL_COMMIT" ]; then
        rm -rf /opt/dm20/pxl.new
        git init -q /opt/dm20/pxl.new &&
            git -C /opt/dm20/pxl.new fetch -q --depth 1 "$PXL_REPO" "$PXL_COMMIT" &&
            git -C /opt/dm20/pxl.new checkout -q FETCH_HEAD &&
            rm -rf /opt/dm20/pxl && mv /opt/dm20/pxl.new /opt/dm20/pxl ||
            { rm -rf /opt/dm20/pxl.new; return 1; }
    fi
    # Prove it runs on this machine: build pxl's own example.
    tmp=$(mktemp -d) || return 1
    /opt/dm20/node/bin/node /opt/dm20/pxl/bin/pxl.js build /opt/dm20/pxl/examples/basics.px.js \
        --out "$tmp" --no-preview >/dev/null || { rm -rf "$tmp"; return 1; }
    rm -rf "$tmp"
    chmod -R a+rX /opt/dm20/node /opt/dm20/pxl
}
if install_art_tools; then
    echo "dm20 install: pixel-art tools ready (node $(/opt/dm20/node/bin/node --version), pxl ${PXL_COMMIT:0:7})"
else
    echo "dm20 install: pixel-art tools NOT installed; draw_picture will refuse until this is fixed" >&2
fi

# --- systemd units -----------------------------------------------------------------------
install -m 644 "$APP"/deploy/systemd/*.service "$APP"/deploy/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q dm20-boot.service dm20.service dm20-cloudflared.service dm20-idle.timer

if [ "${1:-}" != "--no-start" ]; then
    systemctl start dm20-boot.service
    systemctl start --no-block dm20.service dm20-cloudflared.service
    systemctl start dm20-idle.timer
fi
echo "dm20 install finished: $(git -C "$APP" rev-parse --short HEAD)"
