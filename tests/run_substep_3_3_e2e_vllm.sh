#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WORK_DIR=$(cd "$SCRIPT_DIR/.." && pwd)
UPSTREAM_DIR=$(cd "$WORK_DIR/.." && pwd)

IMAGE=${IMAGE:-qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix}
KO_PATH=${KO_PATH:-/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/gdrdrv_xproc.ko}
GPU=${GPU:-6}
TP=${TP:-1}
MODEL_PATH=${MODEL_PATH:-/media/model-space/Qwen2.5-7B-Instruct}
MODEL_NAME=${MODEL_NAME:-Qwen2.5-7B-Instruct}
BATCH_LAYERS=${BATCH_LAYERS:-4}
DSA_BAR1_FLUSH=${DSA_BAR1_FLUSH:-true}
DSA_WQS=${DSA_WQS:-auto}
L1_SIZE_GB=${L1_SIZE_GB:-40}
MAX_MODEL_LEN=${MAX_MODEL_LEN:-18000}
GPU_MEM_UTIL=${GPU_MEM_UTIL:-0.8}
LMCACHE_PORT=${LMCACHE_PORT:-5576}
FRAMES_PORT=${FRAMES_PORT:-5577}
LMCACHE_HTTP_PORT=${LMCACHE_HTTP_PORT:-8176}
VLLM_PORT=${VLLM_PORT:-8177}
DRY_RUN=${DRY_RUN:-0}
TAG=${TAG:-s33-tp1}
STAMP=${STAMP:-$(date +%Y%m%d-%H%M%S)}

CLIENT_CHECK=/home/pese/qiuyu/LMCache_v0.5.6/qiuyu_exp/qwen38_hybrid/client_check.py
DOCS_ROOT=${UPSTREAM_DIR}/LMCache-pr5806/docs/source
RESULT_DIR=${RESULT_DIR:-${UPSTREAM_DIR}/layerwise-image/results/${STAMP}-e2e-dsa-${MODEL_NAME}-tp${TP}-b${BATCH_LAYERS}-${TAG}}
SERVER_CONTAINER=qiuyu-lw-dsa-server-${TAG}
VLLM_CONTAINER=qiuyu-lw-dsa-vllm-${TAG}

SERVER_MODULE_SPEC="{\"module_path\":\"lmcache_layerwise.v1.multiprocess.modules.layerwise_transfer\",\"config\":{\"batch_layers\":${BATCH_LAYERS},\"frames_port\":${FRAMES_PORT},\"dsa_enable\":true,\"gdrdrv_dev\":\"/dev/gdrdrv_xproc\",\"dsa_wqs\":\"${DSA_WQS}\",\"dsa_bar1_flush\":${DSA_BAR1_FLUSH}}}"
KV_TRANSFER_CONFIG="{\"kv_connector\":\"LMCacheLayerwiseMPConnector\",\"kv_connector_module_path\":\"lmcache_layerwise.integration.vllm.lmcache_mp_connector\",\"kv_role\":\"kv_both\",\"kv_load_failure_policy\":\"recompute\",\"kv_connector_extra_config\":{\"lmcache.mp.host\":\"tcp://127.0.0.1\",\"lmcache.mp.port\":${LMCACHE_PORT}}}"

SERVER_COMMAND="lmcache server --host 127.0.0.1 --port ${LMCACHE_PORT} \
--http-host 127.0.0.1 --http-port ${LMCACHE_HTTP_PORT} \
--l1-size-gb ${L1_SIZE_GB} --chunk-size 256 --eviction-policy LRU \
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
    echo "SERVER_MODULE_SPEC=$SERVER_MODULE_SPEC"
    echo "KV_TRANSFER_CONFIG=$KV_TRANSFER_CONFIG"
    echo "SERVER_COMMAND=$SERVER_COMMAND"
    echo "VLLM_COMMAND=$VLLM_COMMAND"
    exit 0
fi

mkdir -p "$RESULT_DIR"
exec > >(tee -a "${RESULT_DIR}/runner.log") 2>&1

log() {
    echo "[dsa-e2e] $(date +'%F %T %Z') $*"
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
    docker stop -t 20 "$VLLM_CONTAINER" >/dev/null 2>&1 || true
    docker rm -f "$VLLM_CONTAINER" >/dev/null 2>&1 || true
    docker stop -t 20 "$SERVER_CONTAINER" >/dev/null 2>&1 || true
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
    log "GPU ${GPU} memory and BAR1 after cleanup:"
    nvidia-smi -i "$GPU" --query-gpu=index,memory.used,utilization.gpu --format=csv || true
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
        sleep 3
        waited=$((waited + 3))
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
    echo "l1_size_gb=$L1_SIZE_GB max_model_len=$MAX_MODEL_LEN gpu_mem_util=$GPU_MEM_UTIL"
    echo "SERVER_MODULE_SPEC=$SERVER_MODULE_SPEC"
    echo "KV_TRANSFER_CONFIG=$KV_TRANSFER_CONFIG"
} > "${RESULT_DIR}/run_info.txt"

log "starting lmcache server ($SERVER_CONTAINER)"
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

log "starting vLLM ($VLLM_CONTAINER)"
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
wait_http_ok "$VLLM_CONTAINER" "http://127.0.0.1:${VLLM_PORT}/health" 900 || { EXIT_STATUS=1; exit 1; }

log "running client_check.py (cold -> reset_prefix_cache -> hit)"
python3 "$CLIENT_CHECK" \
    --vllm-url "http://127.0.0.1:${VLLM_PORT}" \
    --lmcache-metrics-url "http://127.0.0.1:${LMCACHE_HTTP_PORT}/metrics" \
    --model "$MODEL_NAME" \
    --docs-root "$DOCS_ROOT" \
    --output-dir "${RESULT_DIR}/requests" 2>&1 | tee "${RESULT_DIR}/client.log"
client_rc=${PIPESTATUS[0]}
if (( client_rc != 0 )); then
    log "FAIL: client_check.py exited with $client_rc"
    EXIT_STATUS=$client_rc
    exit "$EXIT_STATUS"
fi

sleep 5

{
    echo "=== DSA BAR1 attachment ==="
    grep "Attached DSA BAR1 backend" "${RESULT_DIR}/lmcache_server.log" || true
    echo "=== First Intel DSA D2H / H2D ==="
    grep "First Intel DSA" "${RESULT_DIR}/lmcache_server.log" || true
    echo "=== layerwise-dsa[group counts ==="
    echo "D2H lines: $(grep -c 'layerwise-dsa\[group .* D2H:' "${RESULT_DIR}/lmcache_server.log" || true)"
    echo "H2D lines: $(grep -c 'layerwise-dsa\[group .* H2D:' "${RESULT_DIR}/lmcache_server.log" || true)"
    grep "layerwise-dsa\[group" "${RESULT_DIR}/lmcache_server.log" | head -10 || true
    echo "=== vLLM layerwise-wait lines ==="
    grep "layerwise-wait:" "${RESULT_DIR}/vllm.log" | head -10 || true
    echo "=== FATAL / fallback check ==="
    grep -iE "FATAL|SIGABRT|fallback|aborted" "${RESULT_DIR}/lmcache_server.log" "${RESULT_DIR}/vllm.log" || echo "(none)"
} | tee "${RESULT_DIR}/dsa_evidence.txt"

python3 - "${RESULT_DIR}/requests" <<'PYEOF' 2>&1 | tee "${RESULT_DIR}/outputs_preview.txt"
import json
import os
import re
import sys

request_dir = sys.argv[1]
files = sorted(os.listdir(request_dir))
cold_map = {}
hit_map = {}
for name in files:
    if not name.endswith(".json"):
        continue
    if name.startswith("cold_"):
        cold_map[name[5:]] = json.load(open(os.path.join(request_dir, name)))
    elif name.startswith("hit_"):
        hit_map[name[4:]] = json.load(open(os.path.join(request_dir, name)))

for key in sorted(cold_map):
    c_text = cold_map[key]["response"]["choices"][0]["message"].get("content") or ""
    h_text = hit_map[key]["response"]["choices"][0]["message"].get("content") or ""
    exact = (c_text == h_text)
    rep_c = bool(re.search(r"(.)\1{29,}", c_text))
    rep_h = bool(re.search(r"(.)\1{29,}", h_text))
    print(f"doc={key} exact_match={exact} cold_len={len(c_text)} hit_len={len(h_text)} rep_c={rep_c} rep_h={rep_h}")
    print(f"  cold[:100]={c_text[:100]!r}")
    print(f"  hit[:100] ={h_text[:100]!r}")
PYEOF

EXIT_STATUS=0
exit 0
