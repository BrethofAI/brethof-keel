#!/bin/bash
# BRETHOF KEEL: start Keel on this machine with one command:
#
#   curl -fsSL https://downloads.brethof.ai/keel/get.sh | bash
#
# Or read it first, then run it:
#
#   curl -fsSLO https://downloads.brethof.ai/keel/get.sh
#   less get.sh && bash get.sh
#
# It makes ./keel (or $KEEL_DIR), downloads the embedding model (2.2 GB, once) and Keel's two images, writes your
# settings with a key made here, starts Keel, and prints the settings page address and the command that connects
# your agent app. Run it again to upgrade: your data and your settings stay.
#
# SIGNED: every file it downloads is listed in the release's SHA256SUMS, and SHA256SUMS is signed with Brethof's
# release key (below). The signature is checked with ssh-keygen (OpenSSH 8 or newer) BEFORE any checksum is trusted;
# nothing is loaded or run if it fails.
set -euo pipefail
DL="${KEEL_DL_URL:-https://downloads.brethof.ai}"
BASE="$DL/keel"
DIR="${KEEL_DIR:-$PWD/keel}"
MODEL_FILE=embeddinggemma-300m-fp32.tar.gz
RELEASE_KEY="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAMWziP5j9pewkjleK92idMEFPVblSDObzMUkXm9S8p0"
say()  { printf '\n== %s\n' "$*"; }
fail() { echo "INSTALL FAILED: $*" >&2; exit 1; }
sum()  { if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
signed_ok() {  # $1 = local file, $2 = its name in SHA256SUMS
  local want; want=$(awk -v f="$2" '$2==f {print $1}' SHA256SUMS)
  [ -n "$want" ] || fail "$2 is not in the signed SHA256SUMS"
  [ "$(sum "$1")" = "$want" ] || fail "$2 does not match the signed checksum; it is not installed"
}

mkdir -p "$DIR" && cd "$DIR"

say "runtime"
COMPOSE_VER=v2.29.7
IS_PODMAN=""
if command -v docker >/dev/null && docker compose version >/dev/null 2>&1; then
  ENGINE=docker; COMPOSE="docker compose"
  case "$(docker --version 2>&1)" in *[Pp]odman*) IS_PODMAN=1 ;; esac
elif command -v podman >/dev/null; then
  ENGINE=podman; IS_PODMAN=1
  systemctl --user enable --now podman.socket >/dev/null 2>&1 || fail "cannot start podman.socket (systemctl --user)"
  export DOCKER_HOST="unix://${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/podman/podman.sock"
  if command -v docker-compose >/dev/null; then
    COMPOSE="docker-compose"
  else
    case "$(uname -m)" in
      x86_64) ARCH=x86_64; SUM=383ce6698cd5d5bbf958d2c8489ed75094e34a77d340404d9f32c4ae9e12baf0 ;;
      aarch64|arm64) ARCH=aarch64; SUM=6e9fbd5daa20dca5d7d89145081ae8155d68ef2928b497d9f85b54fe0f9dbb2c ;;
      *) fail "no compose for $(uname -m)" ;;
    esac
    if [ ! -x bin/docker-compose ]; then
      mkdir -p bin
      curl -fsSL -o bin/docker-compose.new \
        "https://github.com/docker/compose/releases/download/$COMPOSE_VER/docker-compose-linux-$ARCH" || fail "compose download"
      [ "$(sum bin/docker-compose.new)" = "$SUM" ] || fail "compose checksum MISMATCH"
      chmod +x bin/docker-compose.new && mv bin/docker-compose.new bin/docker-compose
    fi
    COMPOSE="$PWD/bin/docker-compose"
  fi
else
  fail "Keel needs Docker with the compose plugin (Docker Desktop has it), or Podman"
fi
if [ -n "$IS_PODMAN" ] && [ "$(loginctl show-user "$(id -un)" -p Linger --value 2>/dev/null)" != yes ]; then
  loginctl enable-linger "$(id -un)" 2>/dev/null \
    || echo "NOTE: run 'sudo loginctl enable-linger $(id -un)', or Keel stops when you log out and stays down after a reboot"
fi
echo "using $ENGINE ($COMPOSE)${IS_PODMAN:+, podman underneath}"

VERSION="${KEEL_VERSION:-$(curl -fsSL "$BASE/latest.txt" || true)}"
[ -n "$VERSION" ] || fail "no version is published yet (set KEEL_VERSION to try a build)"
echo "version $VERSION into $DIR"

say "release signature"
curl -fsSL -o SHA256SUMS "$BASE/$VERSION/SHA256SUMS" || fail "download SHA256SUMS"
curl -fsSL -o SHA256SUMS.sig "$BASE/$VERSION/SHA256SUMS.sig" || fail "download SHA256SUMS.sig"
if command -v ssh-keygen >/dev/null; then
  printf 'release@brethof.ai %s\n' "$RELEASE_KEY" > allowed_signers
  ssh-keygen -Y verify -f allowed_signers -I release@brethof.ai -n brethof-release \
    -s SHA256SUMS.sig < SHA256SUMS >/dev/null 2>&1 \
    || fail "the release signature does NOT verify: these files were not published by Brethof. Nothing was installed."
  rm -f allowed_signers
  echo "signed by Brethof's release key: OK"
elif [ -n "${KEEL_SKIP_SIGNATURE:-}" ]; then
  echo "WARNING: ssh-keygen not found and KEEL_SKIP_SIGNATURE is set: checking checksums WITHOUT the signature"
else
  fail "ssh-keygen (OpenSSH) is needed to check the release signature. Install openssh-client, or set KEEL_SKIP_SIGNATURE=1 to skip it."
fi

say "the pack"
curl -fsSL -o docker-compose.yml.new "$BASE/$VERSION/docker-compose.yml" || fail "download docker-compose.yml"
signed_ok docker-compose.yml.new docker-compose.yml
mv docker-compose.yml.new docker-compose.yml
EMBEDDER_VERSION=$(awk '$2=="embedder.version" {print $1}' SHA256SUMS)
[ -n "$EMBEDDER_VERSION" ] || fail "the release does not name its embedder"

say "embedding model (search by meaning runs on this machine; your text never leaves it)"
if [ -d model/embeddinggemma-300m-onnx ]; then
  echo "already present"
else
  mkdir -p model
  curl -fL -C - -o "model/$MODEL_FILE" "$DL/brain/models/$MODEL_FILE" || fail "model download"
  signed_ok "model/$MODEL_FILE" "models/$MODEL_FILE"
  tar xzf "model/$MODEL_FILE" -C model && rm -f "model/$MODEL_FILE"
fi

say "images"
if $ENGINE image inspect "downloads.brethof.ai/keel:$VERSION" >/dev/null 2>&1 \
   && $ENGINE image inspect "downloads.brethof.ai/keel-embedder:$EMBEDDER_VERSION" >/dev/null 2>&1; then
  echo "already loaded"
else
  B="keel-images-$VERSION.tar.gz"
  curl -fL -C - -o "$B" "$BASE/$VERSION/$B" || fail "images download"
  signed_ok "$B" "$B"
  gunzip -c "$B" | $ENGINE load >/dev/null || fail "image load"
  rm -f "$B"
fi

say "settings"
NAME="${KEEL_NAME:-$( (grep '^KEEL_NAME=' .env 2>/dev/null || true) | cut -d= -f2)}"; NAME="${NAME:-keel}"
# another Keel already on this machine under the same name must never be replaced by this one
OTHER=$($ENGINE inspect "$NAME" --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' 2>/dev/null || true)
if [ -n "$OTHER" ] && [ "$OTHER" != "$DIR" ]; then
  fail "a Keel named '$NAME' already runs on this machine, from $OTHER. To upgrade it, run this in its folder's parent (KEEL_DIR=$OTHER). For a second Keel, give it its own name and port: KEEL_NAME=keel2 KEEL_PORT=8701"
fi
if [ ! -f .env ]; then
  umask 077
  KEY=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
  mkdir -p data
  cat > .env <<ENV
# Brethof Keel: this install's settings. KEEL_KEY is the owner's key: it reaches everything. Keep this file private.
KEEL_VERSION=$VERSION
EMBEDDER_VERSION=$EMBEDDER_VERSION
KEEL_KEY=$KEY
KEEL_DATA=$DIR/data
KEEL_MODEL_DIR=$DIR/model/embeddinggemma-300m-onnx
KEEL_PORT=${KEEL_PORT:-8700}
KEEL_NAME=$NAME
ENV
  printf '%s' "$KEY" > key
  echo "written: $DIR/.env and $DIR/key (the owner's key, made on this machine)"
else
  # an upgrade: only the versions move
  T=$(mktemp); awk -v v="$VERSION" -v e="$EMBEDDER_VERSION" -F= '
    $1=="KEEL_VERSION" {print "KEEL_VERSION=" v; next} $1=="EMBEDDER_VERSION" {print "EMBEDDER_VERSION=" e; next} {print}' .env > "$T"
  cat "$T" > .env; rm -f "$T"
  [ -f key ] || (umask 077; grep '^KEEL_KEY=' .env | cut -d= -f2- | tr -d '\n' > key)
  echo "kept: your settings and your key; the version is now $VERSION"
fi

say "starting"
$COMPOSE up -d >/dev/null || fail "compose up"
if [ -n "$IS_PODMAN" ] && command -v systemctl >/dev/null; then
  # podman starts nothing by itself after a reboot: a small unit of your own does
  UNIT="brethof-keel-$NAME.service"
  mkdir -p "$HOME/.config/systemd/user"
  cat > "$HOME/.config/systemd/user/$UNIT" <<UNITEOF
[Unit]
Description=Brethof Keel ($DIR): starts Keel at boot
Wants=network-online.target
After=network-online.target podman.socket

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=$DIR
Environment=DOCKER_HOST=unix://%t/podman/podman.sock
ExecStart=/bin/sh -c '$COMPOSE up -d'
ExecStop=/bin/sh -c '$COMPOSE stop -t 30'

[Install]
WantedBy=default.target
UNITEOF
  systemctl --user daemon-reload && systemctl --user enable "$UNIT" >/dev/null 2>&1 \
    || echo "NOTE: could not enable $UNIT: Keel will not start by itself after a reboot"
fi
PORT=$( (grep '^KEEL_PORT=' .env || true) | cut -d= -f2); PORT=${PORT:-8700}
for _ in $(seq 1 150); do curl -fs "http://127.0.0.1:$PORT/health" >/dev/null && break; sleep 2; done
curl -fs "http://127.0.0.1:$PORT/health" >/dev/null || fail "Keel did not come up; see: cd $DIR && $COMPOSE logs keel"

cat <<TXT

  Brethof Keel $VERSION is running.

  Settings page:  http://127.0.0.1:$PORT/settings
  Your key:       in the file $DIR/key (the owner's key; it opens the settings page and reaches everything)

  Connect your agent app, on this machine (pick yours):
      curl -fsS http://127.0.0.1:$PORT/install/claude-code | python3 - --key-file $DIR/key
      curl -fsS http://127.0.0.1:$PORT/install/hermes      | python3 - --key-file $DIR/key
      curl -fsS http://127.0.0.1:$PORT/install/grok        | python3 - --key-file $DIR/key
      curl -fsS http://127.0.0.1:$PORT/install/pi          | python3 - --key-file $DIR/key
      curl -fsS http://127.0.0.1:$PORT/install/dsh         | python3 - --key-file $DIR/key

  Everything Keel keeps is in $DIR/data: that folder is your backup.
  To upgrade later, run this command again. To stop Keel: cd $DIR && $COMPOSE down
  Free for private use; a business needs the commercial licence: https://brethof.ai/keel/
TXT
