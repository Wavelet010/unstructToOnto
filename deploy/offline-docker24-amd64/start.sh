#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
IMAGE_REF="unstruct-to-onto:b16ac4e-amd64"
IMAGE_ARCHIVE="$SCRIPT_DIR/image.tar.gz"
CONFIG_FILE="$SCRIPT_DIR/config.env"
CONTAINER_NAME="${CONTAINER_NAME:-unstruct-to-onto}"
BIND_HOST="${BIND_HOST:-0.0.0.0}"
HOST_PORT="${HOST_PORT:-9623}"
STARTUP_WAIT_SECONDS="${STARTUP_WAIT_SECONDS:-300}"

if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: docker command was not found." >&2
    exit 1
fi

if [ ! -f "$CONFIG_FILE" ]; then
    echo "ERROR: $CONFIG_FILE does not exist." >&2
    echo "Copy config.env.example to config.env and fill in both OpenAI-compatible endpoints." >&2
    exit 1
fi

required_config() {
    key="$1"
    value=$(sed -n "s/^${key}=//p" "$CONFIG_FILE" | tail -n 1 | tr -d '\r')
    if [ -z "$value" ] || echo "$value" | grep -q "replace-with-"; then
        echo "ERROR: configure a real value for $key in $CONFIG_FILE." >&2
        exit 1
    fi
}

for key in \
    LLM_BINDING_HOST LLM_MODEL \
    EMBEDDING_BINDING_HOST EMBEDDING_MODEL EMBEDDING_DIM
do
    required_config "$key"
done

if docker container inspect "$CONTAINER_NAME" >/dev/null 2>&1; then
    echo "ERROR: container '$CONTAINER_NAME' already exists." >&2
    echo "Run: sh $SCRIPT_DIR/stop.sh" >&2
    exit 1
fi

if ! docker image inspect "$IMAGE_REF" >/dev/null 2>&1; then
    if [ ! -f "$IMAGE_ARCHIVE" ]; then
        echo "ERROR: neither image '$IMAGE_REF' nor $IMAGE_ARCHIVE exists." >&2
        exit 1
    fi
    echo "Loading offline image (this may take a few minutes)..."
    docker image load --input "$IMAGE_ARCHIVE"
fi

mkdir -p \
    "$SCRIPT_DIR/data/rag_storage" \
    "$SCRIPT_DIR/data/inputs" \
    "$SCRIPT_DIR/data/prompts"

echo "Starting $CONTAINER_NAME on $BIND_HOST:$HOST_PORT..."
docker run -d \
    --name "$CONTAINER_NAME" \
    --restart unless-stopped \
    --pull never \
    --add-host host.docker.internal:host-gateway \
    --env-file "$CONFIG_FILE" \
    -e AUTH_ACCOUNTS= \
    -e LIGHTRAG_API_KEY= \
    -e HOST=0.0.0.0 \
    -e PORT=9621 \
    -e WORKING_DIR=/app/data/rag_storage \
    -e INPUT_DIR=/app/data/inputs \
    -e PROMPT_DIR=/app/data/prompts \
    -p "$BIND_HOST:$HOST_PORT:9621" \
    -v "$SCRIPT_DIR/data/rag_storage:/app/data/rag_storage" \
    -v "$SCRIPT_DIR/data/inputs:/app/data/inputs" \
    -v "$SCRIPT_DIR/data/prompts:/app/data/prompts" \
    "$IMAGE_REF" >/dev/null

elapsed=0
while [ "$elapsed" -lt "$STARTUP_WAIT_SECONDS" ]; do
    if docker exec "$CONTAINER_NAME" python -c \
        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9621/health', timeout=3).read()" \
        >/dev/null 2>&1; then
        if [ "$BIND_HOST" = "0.0.0.0" ]; then
            echo "Service is ready for LAN access: http://<offline-machine-IP>:$HOST_PORT"
            echo "API documentation: http://<offline-machine-IP>:$HOST_PORT/docs"
        else
            echo "Service is ready: http://$BIND_HOST:$HOST_PORT"
            echo "API documentation: http://$BIND_HOST:$HOST_PORT/docs"
        fi
        exit 0
    fi

    if [ "$(docker inspect --format '{{.State.Running}}' "$CONTAINER_NAME" 2>/dev/null || true)" != "true" ]; then
        echo "ERROR: container stopped during startup." >&2
        docker logs --tail 200 "$CONTAINER_NAME" >&2 || true
        exit 1
    fi

    sleep 2
    elapsed=$((elapsed + 2))
done

echo "ERROR: service did not become healthy within ${STARTUP_WAIT_SECONDS}s." >&2
docker logs --tail 200 "$CONTAINER_NAME" >&2 || true
exit 1
