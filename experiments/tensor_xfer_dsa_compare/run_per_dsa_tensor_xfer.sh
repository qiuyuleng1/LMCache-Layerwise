#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=/home/pese/qiuyu/intel-accel-for-llm-1119
IMAGE=${IMAGE:-vllm-iaxl-dev-pr70:1.6.0}
OUT_DIR=${OUT_DIR:-$SCRIPT_DIR}
FRAG_SIZES=${FRAG_SIZES:-"1K,4K,8K,16K,32K,64K,128K,256K,512K,1M,2M"}

for used_mib in $(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | tr -d ' '); do
    if (( used_mib > 1024 )); then
        echo "FAIL: a GPU already uses ${used_mib} MiB" >&2
        exit 1
    fi
done

mkdir -p "$OUT_DIR"

MOUNT_ARGS=(
    -v "${REPO_ROOT}:${REPO_ROOT}:ro"
    -v "${OUT_DIR}:${OUT_DIR}"
)
if [[ "$SCRIPT_DIR" != "$OUT_DIR" ]]; then
    MOUNT_ARGS+=(-v "${SCRIPT_DIR}:${SCRIPT_DIR}:ro")
fi

docker run --rm --gpus all --ipc host --privileged \
    -v /dev:/dev -v /sys:/sys \
    "${MOUNT_ARGS[@]}" \
    -w "${REPO_ROOT}" \
    --entrypoint python3 "$IMAGE" \
    "${SCRIPT_DIR}/run_and_plot_per_dsa.py" \
    --output-dir "$OUT_DIR" \
    --frag-sizes "$FRAG_SIZES"

docker run --rm -v "${OUT_DIR}:/out" --entrypoint chown "$IMAGE" \
    -R "$(id -u):$(id -g)" /out
