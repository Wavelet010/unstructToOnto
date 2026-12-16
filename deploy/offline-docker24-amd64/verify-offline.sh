#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
IMAGE_REF="unstruct-to-onto:b16ac4e-amd64"
IMAGE_ARCHIVE="$SCRIPT_DIR/image.tar.gz"
VERIFY_CONTAINER="unstruct-to-onto-offline-verify-$$"
STARTUP_WAIT_SECONDS="${STARTUP_WAIT_SECONDS:-180}"

cleanup() {
    docker container rm --force "$VERIFY_CONTAINER" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: docker command was not found." >&2
    exit 1
fi

if [ -f "$SCRIPT_DIR/SHA256SUMS" ] && command -v sha256sum >/dev/null 2>&1; then
    (cd "$SCRIPT_DIR" && sha256sum -c SHA256SUMS)
fi

if ! docker image inspect "$IMAGE_REF" >/dev/null 2>&1; then
    if [ ! -f "$IMAGE_ARCHIVE" ]; then
        echo "ERROR: image archive was not found: $IMAGE_ARCHIVE" >&2
        exit 1
    fi
    docker image load --input "$IMAGE_ARCHIVE"
fi

platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$IMAGE_REF")
if [ "$platform" != "linux/amd64" ]; then
    echo "ERROR: image platform is '$platform'; expected linux/amd64." >&2
    exit 1
fi

echo "Checking Python dependencies and all tiktoken tables with --network none..."
docker run --rm \
    --pull never \
    --network none \
    --entrypoint python \
    "$IMAGE_REF" \
    -c "import fastapi, faiss, numpy, pyparsing, rdflib, tiktoken, lightrag, unstruct_to_onto; [tiktoken.get_encoding(name).encode('offline-check') for name in ('cl100k_base','o200k_base','p50k_base','r50k_base')]; print('offline imports and tokenizer tables: OK')"

echo "Starting the actual server with container networking disabled..."
docker run -d \
    --name "$VERIFY_CONTAINER" \
    --pull never \
    --network none \
    --tmpfs /app/data/rag_storage:uid=1000,gid=1000 \
    --tmpfs /app/data/inputs:uid=1000,gid=1000 \
    --tmpfs /app/data/prompts:uid=1000,gid=1000 \
    -e HOST=127.0.0.1 \
    -e PORT=9621 \
    -e WORKING_DIR=/app/data/rag_storage \
    -e INPUT_DIR=/app/data/inputs \
    -e PROMPT_DIR=/app/data/prompts \
    -e LLM_BINDING=openai \
    -e LLM_BINDING_HOST=http://127.0.0.1:9/v1 \
    -e LLM_BINDING_API_KEY=offline-verification \
    -e LLM_MODEL=offline-verification \
    -e EMBEDDING_BINDING=openai \
    -e EMBEDDING_BINDING_HOST=http://127.0.0.1:9/v1 \
    -e EMBEDDING_BINDING_API_KEY=offline-verification \
    -e EMBEDDING_MODEL=offline-verification \
    -e EMBEDDING_DIM=1024 \
    -e RERANK_BINDING=null \
    -e RERANK_BY_DEFAULT=false \
    "$IMAGE_REF" >/dev/null

elapsed=0
while [ "$elapsed" -lt "$STARTUP_WAIT_SECONDS" ]; do
    if docker exec "$VERIFY_CONTAINER" python -c \
        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9621/health', timeout=3).read()" \
        >/dev/null 2>&1; then
        echo "Offline startup verification passed."
        echo "No registry pull or runtime download was possible during this test."
        exit 0
    fi

    if [ "$(docker inspect --format '{{.State.Running}}' "$VERIFY_CONTAINER" 2>/dev/null || true)" != "true" ]; then
        echo "ERROR: verification container stopped during startup." >&2
        docker logs --tail 200 "$VERIFY_CONTAINER" >&2 || true
        exit 1
    fi

    sleep 2
    elapsed=$((elapsed + 2))
done

echo "ERROR: server did not become healthy during offline verification." >&2
docker logs --tail 200 "$VERIFY_CONTAINER" >&2 || true
exit 1
