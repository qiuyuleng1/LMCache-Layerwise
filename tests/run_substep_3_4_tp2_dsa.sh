#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WORK_DIR=$(cd "$SCRIPT_DIR/.." && pwd)
UPSTREAM_DIR=$(cd "$WORK_DIR/.." && pwd)

IMAGE=${IMAGE:-qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix}
KO_PATH=${KO_PATH:-/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/gdrdrv_xproc.ko}
GPU=${GPU:-6,7}
TP=2
MODEL_PATH=${MODEL_PATH:-/media/model-space/Qwen3-32B}
MODEL_NAME=${MODEL_NAME:-Qwen3-32B}
BATCH_LAYERS=${BATCH_LAYERS:-4}
DSA_BAR1_FLUSH=${DSA_BAR1_FLUSH:-true}
DSA_WQS=${DSA_WQS:-auto}
L1_SIZE_GB=${L1_SIZE_GB:-60}
CHUNK_SIZE=${CHUNK_SIZE:-256}
MAX_MODEL_LEN=${MAX_MODEL_LEN:-18000}
GPU_MEM_UTIL=${GPU_MEM_UTIL:-0.8}
DOC_LENGTH=${DOC_LENGTH:-10000}
KV_CACHE_VOLUME_GB=${KV_CACHE_VOLUME_GB:-30}
TOKENS_PER_GB_KVCACHE=4096
INFLIGHTS=${INFLIGHTS:-"1 4"}
LMCACHE_PORT=${LMCACHE_PORT:-5570}
FRAMES_PORT=${FRAMES_PORT:-5571}
LMCACHE_HTTP_PORT=${LMCACHE_HTTP_PORT:-8170}
VLLM_PORT=${VLLM_PORT:-8171}
DRY_RUN=${DRY_RUN:-0}
STAMP=${STAMP:-$(date +%Y%m%d-%H%M%S)}

CLIENT_CHECK=/home/pese/qiuyu/LMCache_v0.5.6/qiuyu_exp/qwen38_hybrid/client_check.py
DOCS_ROOT=${UPSTREAM_DIR}/LMCache-pr5806/docs/source
RESULT_DIR=${RESULT_DIR:-${UPSTREAM_DIR}/layerwise-image/results/${STAMP}-s34-tp2-dsa-qwen3-32b-b${BATCH_LAYERS}}
SERVER_CONTAINER=qiuyu-lw-dsa-tp2-server
VLLM_CONTAINER=qiuyu-lw-dsa-tp2-vllm

SERVER_MODULE_SPEC="{\"module_path\":\"lmcache_layerwise.v1.multiprocess.modules.layerwise_transfer\",\"config\":{\"batch_layers\":${BATCH_LAYERS},\"frames_port\":${FRAMES_PORT},\"dsa_enable\":true,\"gdrdrv_dev\":\"/dev/gdrdrv_xproc\",\"dsa_wqs\":\"${DSA_WQS}\",\"dsa_bar1_flush\":${DSA_BAR1_FLUSH}}}"
KV_TRANSFER_CONFIG="{\"kv_connector\":\"LMCacheLayerwiseMPConnector\",\"kv_connector_module_path\":\"lmcache_layerwise.integration.vllm.lmcache_mp_connector\",\"kv_role\":\"kv_both\",\"kv_load_failure_policy\":\"recompute\",\"kv_connector_extra_config\":{\"lmcache.mp.host\":\"tcp://127.0.0.1\",\"lmcache.mp.port\":${LMCACHE_PORT}}}"

SERVER_COMMAND="lmcache server --host 127.0.0.1 --port ${LMCACHE_PORT} \
--http-host 127.0.0.1 --http-port ${LMCACHE_HTTP_PORT} \
--l1-size-gb ${L1_SIZE_GB} --chunk-size ${CHUNK_SIZE} --eviction-policy LRU \
--supported-transfer-mode lmcache_driven --max-gpu-workers ${TP} \
--server-module \"\$SERVER_MODULE_SPEC\" \
2>&1 | tee /results/lmcache_server.log"

VLLM_COMMAND="vllm serve /model --served-model-name ${MODEL_NAME} \
--host 127.0.0.1 --port ${VLLM_PORT} \
--tensor-parallel-size ${TP} --gpu-memory-utilization ${GPU_MEM_UTIL} \
--max-model-len ${MAX_MODEL_LEN} --no-enable-prefix-caching \
--kv-transfer-config \"\$KV_TRANSFER_CONFIG\" \
2>&1 | tee /results/vllm.log"

if [[ "$DRY_RUN" == "1" ]]; then
    echo "RESULT_DIR=$RESULT_DIR"
    echo "GPU=$GPU TP=$TP MODEL=$MODEL_PATH ($MODEL_NAME)"
    echo "INFLIGHTS=$INFLIGHTS DOC_LENGTH=$DOC_LENGTH KV_CACHE_VOLUME_GB=$KV_CACHE_VOLUME_GB"
    echo "SERVER_MODULE_SPEC=$SERVER_MODULE_SPEC"
    echo "KV_TRANSFER_CONFIG=$KV_TRANSFER_CONFIG"
    echo "SERVER_COMMAND=$SERVER_COMMAND"
    echo "VLLM_COMMAND=$VLLM_COMMAND"
    exit 0
fi

mkdir -p "$RESULT_DIR"
exec > >(tee -a "${RESULT_DIR}/runner.log") 2>&1

log() {
    echo "[s34-tp2] $(date +'%F %T %Z') $*"
}

MODULE_LOADED=0
DMESG_BEFORE=0
EXIT_STATUS=0

cleanup() {
    local rc=$?
    if (( EXIT_STATUS == 0 && rc != 0 )); then
        EXIT_STATUS=$rc
    fi
    log "cleanup start (exit_status=$EXIT_STATUS)"
    docker stop -t 25 "$VLLM_CONTAINER" >/dev/null 2>&1 || true
    docker rm -f "$VLLM_CONTAINER" >/dev/null 2>&1 || true
    docker stop -t 25 "$SERVER_CONTAINER" >/dev/null 2>&1 || true
    docker rm -f "$SERVER_CONTAINER" >/dev/null 2>&1 || true
    docker run --rm -v "${RESULT_DIR}:/results" --entrypoint chown "$IMAGE" \
        -R "$(id -u):$(id -g)" /results >/dev/null 2>&1 || true

    if [[ -f /proc/driver/gdrdrv_xproc/params ]]; then
        log "proc params before unload:"
        cat /proc/driver/gdrdrv_xproc/params | tee "${RESULT_DIR}/proc_params.txt"
    fi
    if (( MODULE_LOADED == 1 )); then
        sudo -n rm -f /dev/gdrdrv_xproc || true
        if lsmod | awk '{print $1}' | grep -qx gdrdrv_xproc; then
            sudo -n rmmod gdrdrv_xproc || true
        fi
        MODULE_LOADED=0
    fi
    if (( DMESG_BEFORE > 0 )); then
        sudo -n dmesg | tail -n +$((DMESG_BEFORE + 1)) > "${RESULT_DIR}/dmesg_delta.log" 2>&1 || true
        log "dmesg delta lines: $(wc -l < "${RESULT_DIR}/dmesg_delta.log")"
    fi
    log "lsmod gdrdrv after cleanup:"
    lsmod | grep gdrdrv || true
    log "GPU 0,${GPU} memory and BAR1 after cleanup:"
    nvidia-smi -i "0,${GPU}" --query-gpu=index,memory.used,utilization.gpu --format=csv || true
    IFS=',' read -ra gpu_arr <<< "$GPU"
    for g in "${gpu_arr[@]}"; do
        echo "--- GPU $g BAR1 ---"
        nvidia-smi -i "$g" -q -d MEMORY | grep -A3 "BAR1 Memory Usage" || true
    done
    echo "exit_code=${EXIT_STATUS} finished_at=$(date +'%F %T %Z')" > "${RESULT_DIR}/DONE"
    log "ALL DONE (exit_code=${EXIT_STATUS}) result_dir=${RESULT_DIR}"
}
trap cleanup EXIT INT TERM

container_running() {
    [[ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" == "true" ]]
}

wait_http_ok() {
    local container=$1 url=$2 timeout_seconds=$3
    local waited=0
    until curl -sf -o /dev/null "$url"; do
        if ! container_running "$container"; then
            log "FAIL: $container exited before $url was ready"
            return 1
        fi
        if (( waited >= timeout_seconds )); then
            log "FAIL: $url not ready after ${timeout_seconds}s"
            return 1
        fi
        sleep 5
        waited=$((waited + 5))
    done
    log "ready: $url (${waited}s)"
}

if [[ ! -f "$KO_PATH" ]]; then
    log "FAIL: missing $KO_PATH"
    EXIT_STATUS=1
    exit 1
fi
for used_mib in $(nvidia-smi -i "$GPU" --query-gpu=memory.used --format=csv,noheader,nounits | tr -d ' '); do
    if (( used_mib > 1024 )); then
        log "FAIL: a GPU in $GPU already uses ${used_mib} MiB"
        EXIT_STATUS=1
        exit 1
    fi
done
for port in "$LMCACHE_HTTP_PORT" "$VLLM_PORT"; do
    if curl -s -o /dev/null "http://127.0.0.1:$port/"; then
        log "FAIL: port $port already in use"
        EXIT_STATUS=1
        exit 1
    fi
done

DMESG_BEFORE=$(sudo -n dmesg | wc -l)
if ! lsmod | awk '{print $1}' | grep -qx gdrdrv_xproc; then
    sudo -n insmod "$KO_PATH" || { EXIT_STATUS=1; exit 1; }
    MODULE_LOADED=1
fi
MAJOR=$(awk '$2=="gdrdrv_xproc" {print $1}' /proc/devices)
if [[ -z "$MAJOR" ]]; then
    log "FAIL: gdrdrv_xproc major number not found"
    EXIT_STATUS=1
    exit 1
fi
sudo -n rm -f /dev/gdrdrv_xproc
sudo -n mknod /dev/gdrdrv_xproc c "$MAJOR" 0
sudo -n chmod 0666 /dev/gdrdrv_xproc
log "loaded gdrdrv_xproc (major=$MAJOR)"

{
    echo "image=$IMAGE"
    echo "gpu=$GPU tp=$TP model=$MODEL_PATH model_name=$MODEL_NAME"
    echo "batch_layers=$BATCH_LAYERS dsa_bar1_flush=$DSA_BAR1_FLUSH dsa_wqs=$DSA_WQS"
    echo "l1_size_gb=$L1_SIZE_GB chunk_size=$CHUNK_SIZE max_model_len=$MAX_MODEL_LEN gpu_mem_util=$GPU_MEM_UTIL"
    echo "doc_length=$DOC_LENGTH kv_cache_volume_gb=$KV_CACHE_VOLUME_GB inflights=$INFLIGHTS"
    echo "SERVER_MODULE_SPEC=$SERVER_MODULE_SPEC"
    echo "KV_TRANSFER_CONFIG=$KV_TRANSFER_CONFIG"
} > "${RESULT_DIR}/run_info.txt"

log "stage 1/4: starting lmcache server ($SERVER_CONTAINER)"
docker run -d --name "$SERVER_CONTAINER" \
    --gpus "\"device=${GPU}\"" --network host --ipc host --privileged \
    --device /dev/gdrdrv_xproc \
    -v "${WORK_DIR}/lmcache_layerwise:/usr/local/lib/python3.12/dist-packages/lmcache_layerwise:ro" \
    -v "${RESULT_DIR}:/results" \
    -e CUDA_VISIBLE_DEVICES="${GPU}" \
    -e LMCACHE_LAYERWISE_DEBUG=1 \
    -e SERVER_MODULE_SPEC="$SERVER_MODULE_SPEC" \
    --entrypoint bash "$IMAGE" -c "$SERVER_COMMAND" >/dev/null
wait_http_ok "$SERVER_CONTAINER" "http://127.0.0.1:${LMCACHE_HTTP_PORT}/healthcheck" 300 || { EXIT_STATUS=1; exit 1; }

log "stage 2/4: starting vLLM ($VLLM_CONTAINER)"
docker run -d --name "$VLLM_CONTAINER" \
    --gpus "\"device=${GPU}\"" --network host --ipc host \
    --device /dev/gdrdrv_xproc \
    -v "${WORK_DIR}/lmcache_layerwise:/usr/local/lib/python3.12/dist-packages/lmcache_layerwise:ro" \
    -v "${MODEL_PATH}:/model:ro" \
    -v "${RESULT_DIR}:/results" \
    -e LMCACHE_LAYERWISE_DEBUG=1 \
    -e VLLM_SERVER_DEV_MODE=1 \
    -e KV_TRANSFER_CONFIG="$KV_TRANSFER_CONFIG" \
    --entrypoint bash "$IMAGE" -c "$VLLM_COMMAND" >/dev/null
wait_http_ok "$VLLM_CONTAINER" "http://127.0.0.1:${VLLM_PORT}/health" 1200 || { EXIT_STATUS=1; exit 1; }

log "check host GPU 0 memory while TP=2 runs on GPU ${GPU}:"
nvidia-smi -i "0,${GPU}" --query-gpu=index,memory.used,utilization.gpu --format=csv

log "stage 3/4: running client_check.py (cold -> reset_prefix_cache -> hit)"
python3 "$CLIENT_CHECK" \
    --vllm-url "http://127.0.0.1:${VLLM_PORT}" \
    --lmcache-metrics-url "http://127.0.0.1:${LMCACHE_HTTP_PORT}/metrics" \
    --model "$MODEL_NAME" \
    --docs-root "$DOCS_ROOT" \
    --output-dir "${RESULT_DIR}/client_check" 2>&1 | tee "${RESULT_DIR}/client_check.log"
client_rc=${PIPESTATUS[0]}
if (( client_rc != 0 )); then
    log "FAIL: client_check.py exited with $client_rc"
    EXIT_STATUS=$client_rc
    exit "$EXIT_STATUS"
fi

log "stage 4/4: running lmcache bench engine (inflights: ${INFLIGHTS}, 10k docs, 30GB KV, thinking=on)"
for inflight in $INFLIGHTS; do
    log "lmcache bench: inflight=${inflight}"
    docker run --rm --network host -v "${RESULT_DIR}:/results" --entrypoint lmcache "$IMAGE" \
        bench engine --engine-url "http://127.0.0.1:${VLLM_PORT}" --model "$MODEL_NAME" \
        --workload long-doc-qa --ldqa-document-length "$DOC_LENGTH" \
        --ldqa-num-inflight-requests "$inflight" \
        --kv-cache-volume "$KV_CACHE_VOLUME_GB" --tokens-per-gb-kvcache "$TOKENS_PER_GB_KVCACHE" \
        --seed 42 --output-dir "/results/inflight${inflight}" --json --quiet \
        > "${RESULT_DIR}/bench-inflight${inflight}.log" 2>&1
    bench_rc=$?
    summary_ttft=$(grep -o '"mean_ttft_ms": [0-9.]*' "${RESULT_DIR}/inflight${inflight}/bench_summary.json" 2>/dev/null || true)
    log "lmcache bench inflight=${inflight} exit=${bench_rc} (${summary_ttft})"
    curl -s "http://127.0.0.1:${VLLM_PORT}/metrics" | grep -E "^vllm:(external_)?prefix_cache_(queries|hits)_total" \
        > "${RESULT_DIR}/metrics-after-inflight${inflight}.txt" || true
    if (( bench_rc != 0 )); then
        log "FAIL: lmcache bench inflight=${inflight} exited with ${bench_rc}"
        EXIT_STATUS=$bench_rc
        exit "$EXIT_STATUS"
    fi
done

sleep 5

{
    echo "=== DSA BAR1 attachment ==="
    grep "Attached DSA BAR1 backend" "${RESULT_DIR}/lmcache_server.log" || true
    echo "=== Assigned DSA WQs ==="
    grep "Assigned DSA WQ" "${RESULT_DIR}/lmcache_server.log" || true
    echo "=== First Intel DSA D2H / H2D ==="
    grep "First Intel DSA" "${RESULT_DIR}/lmcache_server.log" || true
    echo "=== layerwise-dsa counts ==="
    echo "D2H lines: $(grep -c 'layerwise-dsa\[group .* D2H:' "${RESULT_DIR}/lmcache_server.log" || true)"
    echo "H2D lines: $(grep -c 'layerwise-dsa\[group .* H2D:' "${RESULT_DIR}/lmcache_server.log" || true)"
    echo "=== sample H2D lines ==="
    grep "layerwise-dsa\[group .* H2D:" "${RESULT_DIR}/lmcache_server.log" | tail -8 || true
    echo "=== sample vLLM layerwise-wait lines ==="
    grep "layerwise-wait:" "${RESULT_DIR}/vllm.log" | tail -8 || true
    echo "=== FATAL / fallback check ==="
    grep -iE "FATAL|SIGABRT|aborted" "${RESULT_DIR}/lmcache_server.log" "${RESULT_DIR}/vllm.log" || echo "(none)"
} | tee "${RESULT_DIR}/dsa_evidence.txt"

EXIT_STATUS=0
exit 0
