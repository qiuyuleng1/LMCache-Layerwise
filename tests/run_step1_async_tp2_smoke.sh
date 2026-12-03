#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WORK_DIR=$(cd "$SCRIPT_DIR/.." && pwd)
UPSTREAM_DIR=$(cd "$WORK_DIR/.." && pwd)

IMAGE=${IMAGE:-qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix}
KO_PATH=${KO_PATH:-${UPSTREAM_DIR}/gdrdrv-2.6-work/gdrdrv_xproc.ko}
GPU=${GPU:-0,1}
TP=2
MODEL_PATH=${MODEL_PATH:-/media/model-space/Qwen3-32B}
MODEL_NAME=${MODEL_NAME:-Qwen3-32B}
BATCH_LAYERS=${BATCH_LAYERS:-4}
ASYNC_LOAD_THRESHOLD=${ASYNC_LOAD_THRESHOLD:-3}
DSA_BAR1_FLUSH=${DSA_BAR1_FLUSH:-true}
DSA_WQS=${DSA_WQS:-auto}
L1_SIZE_GB=${L1_SIZE_GB:-32}
CHUNK_SIZE=${CHUNK_SIZE:-256}
MAX_MODEL_LEN=${MAX_MODEL_LEN:-18000}
GPU_MEM_UTIL=${GPU_MEM_UTIL:-0.8}
DOC_LENGTH=${DOC_LENGTH:-10000}
KV_CACHE_VOLUME_GB=${KV_CACHE_VOLUME_GB:-20}
TOKENS_PER_GB_KVCACHE=4096
INFLIGHT_SPECS=${INFLIGHT_SPECS:-"1:1 8:2"}
LMCACHE_PORT=${LMCACHE_PORT:-5574}
FRAMES_PORT=${FRAMES_PORT:-5575}
LMCACHE_HTTP_PORT=${LMCACHE_HTTP_PORT:-8174}
VLLM_PORT=${VLLM_PORT:-8175}
DRY_RUN=${DRY_RUN:-0}
STAMP=${STAMP:-$(date +%Y%m%d-%H%M%S)}

CLIENT_CHECK=/home/pese/qiuyu/LMCache_v0.5.6/qiuyu_exp/qwen38_hybrid/client_check.py
DOCS_ROOT=${UPSTREAM_DIR}/LMCache-pr5806/docs/source
RESULT_DIR=${RESULT_DIR:-${UPSTREAM_DIR}/layerwise-image/results/${STAMP}-step1-async-tp2-smoke}
SERVER_CONTAINER=qiuyu-step1-async-tp2-server
VLLM_CONTAINER=qiuyu-step1-async-tp2-vllm

SERVER_MODULE_SPEC="{\"module_path\":\"lmcache_layerwise.v1.multiprocess.modules.layerwise_transfer\",\"config\":{\"batch_layers\":${BATCH_LAYERS},\"frames_port\":${FRAMES_PORT},\"dsa_enable\":true,\"gdrdrv_dev\":\"/dev/gdrdrv_xproc\",\"dsa_wqs\":\"${DSA_WQS}\",\"dsa_bar1_flush\":${DSA_BAR1_FLUSH},\"dsa_pin_affinity_threads\":false}}"
KV_TRANSFER_CONFIG="{\"kv_connector\":\"LMCacheLayerwiseMPConnector\",\"kv_connector_module_path\":\"lmcache_layerwise.integration.vllm.lmcache_mp_connector\",\"kv_role\":\"kv_both\",\"kv_load_failure_policy\":\"recompute\",\"kv_connector_extra_config\":{\"lmcache.mp.host\":\"tcp://127.0.0.1\",\"lmcache.mp.port\":${LMCACHE_PORT},\"lmcache.layerwise.async_load_threshold\":${ASYNC_LOAD_THRESHOLD}}}"

SERVER_COMMAND="lmcache server --host 127.0.0.1 --port ${LMCACHE_PORT} --http-host 127.0.0.1 --http-port ${LMCACHE_HTTP_PORT} --l1-size-gb ${L1_SIZE_GB} --chunk-size ${CHUNK_SIZE} --eviction-policy LRU --supported-transfer-mode lmcache_driven --max-gpu-workers ${TP} --server-module \"\$SERVER_MODULE_SPEC\" 2>&1 | tee /results/lmcache_server.log"

VLLM_COMMAND="vllm serve /model --served-model-name ${MODEL_NAME} --host 127.0.0.1 --port ${VLLM_PORT} --tensor-parallel-size ${TP} --gpu-memory-utilization ${GPU_MEM_UTIL} --max-model-len ${MAX_MODEL_LEN} --no-enable-prefix-caching --kv-transfer-config \"\$KV_TRANSFER_CONFIG\" 2>&1 | tee /results/vllm.log"

if [[ "$DRY_RUN" == "1" ]]; then
    echo "RESULT_DIR=$RESULT_DIR"
    echo "GPU=$GPU TP=$TP MODEL=$MODEL_PATH ($MODEL_NAME)"
    echo "L1_SIZE_GB=$L1_SIZE_GB ASYNC_LOAD_THRESHOLD=$ASYNC_LOAD_THRESHOLD INFLIGHT_SPECS=$INFLIGHT_SPECS"
    echo "SERVER_MODULE_SPEC=$SERVER_MODULE_SPEC"
    echo "KV_TRANSFER_CONFIG=$KV_TRANSFER_CONFIG"
    echo "SERVER_COMMAND=$SERVER_COMMAND"
    echo "VLLM_COMMAND=$VLLM_COMMAND"
    exit 0
fi

mkdir -p "$RESULT_DIR"
exec > >(tee -a "${RESULT_DIR}/console.log") 2>&1

log() {
    echo "[step1-tp2] $(date +'%F %T %Z') $*"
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
    for name in "$VLLM_CONTAINER" "$SERVER_CONTAINER"; do
        if docker inspect "$name" >/dev/null 2>&1; then
            docker stop -t 45 "$name" >/dev/null 2>&1 || true
        fi
        local waited=0
        while docker inspect "$name" >/dev/null 2>&1; do
            docker rm -f "$name" >/dev/null 2>&1 || true
            if ! docker inspect "$name" >/dev/null 2>&1; then
                break
            fi
            if (( waited >= 180 )); then
                log "WARN: container $name still exists after ${waited}s"
                break
            fi
            sleep 2
            waited=$((waited + 2))
        done
    done
    docker run --rm -v "${RESULT_DIR}:/results" --entrypoint chown "$IMAGE" \
        -R "$(id -u):$(id -g)" /results >/dev/null 2>&1 || true

    if [[ -f /proc/driver/gdrdrv_xproc/params ]]; then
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
    fi
    nvidia-smi -i "$GPU" --query-gpu=index,memory.used,utilization.gpu --format=csv || true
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
    if curl -s -o /dev/null "http://127.0.0.1:${port}/"; then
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
log "loaded gdrdrv_xproc (major=$MAJOR); result_dir=$RESULT_DIR"

{
    echo "image=$IMAGE"
    echo "gpu=$GPU tp=$TP model=$MODEL_PATH model_name=$MODEL_NAME"
    echo "batch_layers=$BATCH_LAYERS async_load_threshold=$ASYNC_LOAD_THRESHOLD"
    echo "l1_size_gb=$L1_SIZE_GB chunk_size=$CHUNK_SIZE doc_length=$DOC_LENGTH kv_cache_volume_gb=$KV_CACHE_VOLUME_GB"
    echo "inflight_specs=$INFLIGHT_SPECS"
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

log "stage 2/4: starting vLLM TP=2 ($VLLM_CONTAINER)"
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

log "stage 4/4: running lmcache bench engine (${INFLIGHT_SPECS})"
for spec in $INFLIGHT_SPECS; do
    IFS=: read -r inflight queries_per_doc <<<"$spec"
    log "lmcache bench: inflight=${inflight} queries_per_doc=${queries_per_doc}"
    docker run --rm --network host -v "${RESULT_DIR}:/results" --entrypoint lmcache "$IMAGE" \
        bench engine --engine-url "http://127.0.0.1:${VLLM_PORT}" --model "$MODEL_NAME" \
        --workload long-doc-qa --ldqa-document-length "$DOC_LENGTH" \
        --ldqa-query-per-document "$queries_per_doc" \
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

sleep 3

log "verifying sync vs async evidence in vllm.log and bench_results.csv"
python3 - "$RESULT_DIR" <<'PYEOF' | tee "${RESULT_DIR}/verify_sync_async.txt"
import csv
import datetime
import os
import re
import statistics
import sys

result_dir = sys.argv[1]
vllm_log = os.path.join(result_dir, "vllm.log")
srv_log = os.path.join(result_dir, "lmcache_server.log")

ansi_re = re.compile(r"\x1b\[[0-9;]*m")
ts_re = re.compile(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3})\]")
wait_re = re.compile(
    r"layerwise-wait: (\d+) call\(s\), (\d+) stream wait\(s\), "
    r"(\d+) blocked for ([0-9.]+) ms, total ([0-9.]+) ms"
)

def parse_ts(line: str) -> float | None:
    m = ts_re.search(ansi_re.sub("", line))
    if m is None:
        return None
    dt = datetime.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp() + int(m.group(2)) / 1000.0

with open(vllm_log, "r", encoding="utf-8", errors="replace") as f:
    vllm_lines = f.readlines()

init_lines = [l.strip() for l in vllm_lines if "async_load_threshold=" in l]
print("Connector init lines:", init_lines)
assert len(init_lines) >= 1, "Missing async_load_threshold init log"

windows: dict[int, tuple[float, float]] = {}
for inf in (1, 8):
    csv_path = os.path.join(result_dir, f"inflight{inf}", "bench_results.csv")
    rows = list(csv.DictReader(open(csv_path, encoding="utf-8")))
    ok_rows = [r for r in rows if r.get("successful") == "True"]
    assert len(ok_rows) == len(rows) and len(rows) > 0, f"inflight={inf} failures"
    ttfts = [float(r["ttft"]) * 1000.0 for r in ok_rows]
    submits = [float(r["submit_time"]) for r in ok_rows]
    finishes = [float(r["finish_time"]) for r in ok_rows]
    windows[inf] = (min(submits), max(finishes))
    print(
        f"inflight={inf}: ok={len(ok_rows)}/{len(rows)} "
        f"mean_ttft={statistics.mean(ttfts):.2f}ms "
        f"p50_ttft={statistics.median(ttfts):.2f}ms"
    )

counts_by_inf: dict[int, dict[str, int]] = {
    1: {"sync_64": 0, "async_0": 0, "other": 0, "stream_waits": 0},
    8: {"sync_64": 0, "async_0": 0, "other": 0, "stream_waits": 0},
}
for line in vllm_lines:
    if "layerwise-wait:" not in line:
        continue
    ts = parse_ts(line)
    if ts is None:
        continue
    m = wait_re.search(ansi_re.sub("", line))
    if m is None:
        continue
    calls = int(m.group(1))
    sw = int(m.group(2))
    for inf, (t0, t1) in windows.items():
        if t0 - 1.0 <= ts <= t1 + 2.0:
            counts_by_inf[inf]["stream_waits"] += sw
            if calls == 64:
                counts_by_inf[inf]["sync_64"] += 1
            elif calls == 0:
                counts_by_inf[inf]["async_0"] += 1
            else:
                counts_by_inf[inf]["other"] += 1
            break

print("layerwise-wait call counts by inflight:", counts_by_inf)
assert counts_by_inf[1]["sync_64"] > 0 and counts_by_inf[1]["async_0"] == 0, (
    f"Expected inflight=1 to run sync layerwise (64 calls), got {counts_by_inf[1]}"
)
assert counts_by_inf[8]["async_0"] > 0, (
    f"Expected inflight=8 to switch to async load (0 wait calls), got {counts_by_inf[8]}"
)
assert counts_by_inf[1]["stream_waits"] == 0 and counts_by_inf[8]["stream_waits"] == 0, (
    f"Expected 0 CUDA stream waits under Intel DSA, got {counts_by_inf}"
)

with open(srv_log, "r", encoding="utf-8", errors="replace") as f:
    srv_text = f.read()
assert "FATAL" not in srv_text and "SIGABRT" not in srv_text, "Server fatal error"
h2d_count = srv_text.count("layerwise-dsa[group 0] H2D:")
print(f"Server Intel DSA H2D lines: {h2d_count}")
assert h2d_count > 0, "No Intel DSA H2D transfers recorded"
print("[PASS] Verified TP=2 Step-1 sync (inflight=1) + async (inflight=8) switch!")
PYEOF
verify_rc=${PIPESTATUS[0]}
if (( verify_rc != 0 )); then
    log "FAIL: sync/async verification failed (rc=${verify_rc})"
    EXIT_STATUS=$verify_rc
    exit "$EXIT_STATUS"
fi

EXIT_STATUS=0
exit 0
