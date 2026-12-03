#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WORK_DIR=$(cd "$SCRIPT_DIR/.." && pwd)
UPSTREAM_DIR=$(cd "$WORK_DIR/.." && pwd)

IMAGE=${IMAGE:-qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix}
KO_PATH=${KO_PATH:-/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/gdrdrv_xproc.ko}
GPU=${GPU:-0,1,2,3,4,5,6,7}
TP=8
MODEL_PATH=${MODEL_PATH:-/media/model-space/Qwen3-32B}
MODEL_NAME=${MODEL_NAME:-Qwen3-32B}
MAX_MODEL_LEN=${MAX_MODEL_LEN:-36000}
GPU_MEMORY_UTILIZATION=${GPU_MEMORY_UTILIZATION:-0.9}
L1_SIZE_GB=${L1_SIZE_GB:-280}
L1_PER_NUMA_GB=${L1_PER_NUMA_GB:-140}
L1_INIT_SIZE_GB=${L1_INIT_SIZE_GB:-20}
CHUNK_SIZE=${CHUNK_SIZE:-256}
DOC_LENGTH=${DOC_LENGTH:-32000}
KV_CACHE_VOLUME_GB=${KV_CACHE_VOLUME_GB:-192}
TOKENS_PER_GB_KVCACHE=4096
INFLIGHT_SPECS=${INFLIGHT_SPECS:-"1:1 8:2 16:2 32:3 48:4"}
DSA_WQS=${DSA_WQS:-auto}
DSA_BAR1_FLUSH=${DSA_BAR1_FLUSH:-true}
CONFIGS=${CONFIGS:-"lmcache-layerwise-dsa-b4-unpinned lmcache-layerwise-dsa-b4-numa lmcache-layerwise-dsa-b1-unpinned lmcache-layerwise-dsa-b1-numa"}

LMCACHE_PORT=${LMCACHE_PORT:-5570}
FRAMES_PORT=${FRAMES_PORT:-5571}
LMCACHE_HTTP_PORT=${LMCACHE_HTTP_PORT:-8170}
VLLM_PORT=${VLLM_PORT:-8171}
START_AT=${START_AT:-""}
WAIT_GPU_FREE_SECONDS=${WAIT_GPU_FREE_SECONDS:-600}
DRY_RUN=${DRY_RUN:-0}
STAMP=${STAMP:-$(date +%Y%m%d-%H%M%S)}

CLIENT_CHECK=/home/pese/qiuyu/LMCache_v0.5.6/qiuyu_exp/qwen38_hybrid/client_check.py
DOCS_ROOT=${UPSTREAM_DIR}/LMCache-pr5806/docs/source
RESULT_DIR=${RESULT_DIR:-${UPSTREAM_DIR}/layerwise-image/bench-results/${STAMP}-qwen3-32b-tp8-32k-dsa-numa}
SERVER_CONTAINER=qiuyu-lw-dsa-tp8-server
VLLM_CONTAINER=qiuyu-lw-dsa-tp8-vllm

log() {
    echo "[tp8-dsa] $(date +'%F %T %Z') $*"
}

config_params() {
    local config=$1
    case "$config" in
        lmcache-layerwise-dsa-b4-unpinned)
            CELL_BATCH_LAYERS=4
            CELL_NUMA=0
            CELL_RUN_CLIENT_CHECK=1
            ;;
        lmcache-layerwise-dsa-b4-numa)
            CELL_BATCH_LAYERS=4
            CELL_NUMA=1
            CELL_RUN_CLIENT_CHECK=1
            ;;
        lmcache-layerwise-dsa-b1-unpinned)
            CELL_BATCH_LAYERS=1
            CELL_NUMA=0
            CELL_RUN_CLIENT_CHECK=0
            ;;
        lmcache-layerwise-dsa-b1-numa)
            CELL_BATCH_LAYERS=1
            CELL_NUMA=1
            CELL_RUN_CLIENT_CHECK=0
            ;;
        *)
            log "FAIL: unknown config '$config'"
            return 1
            ;;
    esac
}

build_cell_commands() {
    local batch_layers=$1
    local use_numa=$2
    local pin_threads="false"
    if (( use_numa == 1 )); then
        pin_threads="true"
    fi

    SERVER_MODULE_SPEC="{\"module_path\":\"lmcache_layerwise.v1.multiprocess.modules.layerwise_transfer\",\"config\":{\"batch_layers\":${batch_layers},\"frames_port\":${FRAMES_PORT},\"dsa_enable\":true,\"gdrdrv_dev\":\"/dev/gdrdrv_xproc\",\"dsa_wqs\":\"${DSA_WQS}\",\"dsa_bar1_flush\":${DSA_BAR1_FLUSH},\"dsa_pin_affinity_threads\":${pin_threads}}}"
    KV_TRANSFER_CONFIG="{\"kv_connector\":\"LMCacheLayerwiseMPConnector\",\"kv_connector_module_path\":\"lmcache_layerwise.integration.vllm.lmcache_mp_connector\",\"kv_role\":\"kv_both\",\"kv_load_failure_policy\":\"recompute\",\"kv_connector_extra_config\":{\"lmcache.mp.host\":\"tcp://127.0.0.1\",\"lmcache.mp.port\":${LMCACHE_PORT}}}"

    if (( use_numa == 1 )); then
        L1_MGR_NUMA0="{\"type\":\"DRAM\",\"tag\":\"numa0\",\"size_gb\":${L1_PER_NUMA_GB},\"init_size_gb\":${L1_INIT_SIZE_GB},\"use_lazy\":true}"
        L1_MGR_NUMA1="{\"type\":\"DRAM\",\"tag\":\"numa1\",\"size_gb\":${L1_PER_NUMA_GB},\"init_size_gb\":${L1_INIT_SIZE_GB},\"use_lazy\":true}"
        SERVER_COMMAND="python3 -m lmcache_layerwise.v1.multiprocess.numa_server server --host 127.0.0.1 --port ${LMCACHE_PORT} --http-host 127.0.0.1 --http-port ${LMCACHE_HTTP_PORT} --l1-manager '${L1_MGR_NUMA0}' --l1-manager '${L1_MGR_NUMA1}' --chunk-size ${CHUNK_SIZE} --eviction-policy LRU --supported-transfer-mode lmcache_driven --max-gpu-workers ${TP} --server-module \"\$SERVER_MODULE_SPEC\" 2>&1 | tee /results/lmcache_server.log"
    else
        SERVER_COMMAND="lmcache server --host 127.0.0.1 --port ${LMCACHE_PORT} --http-host 127.0.0.1 --http-port ${LMCACHE_HTTP_PORT} --l1-size-gb ${L1_SIZE_GB} --chunk-size ${CHUNK_SIZE} --eviction-policy LRU --supported-transfer-mode lmcache_driven --max-gpu-workers ${TP} --server-module \"\$SERVER_MODULE_SPEC\" 2>&1 | tee /results/lmcache_server.log"
    fi

    VLLM_COMMAND="vllm serve /model --served-model-name ${MODEL_NAME} --host 127.0.0.1 --port ${VLLM_PORT} --tensor-parallel-size ${TP} --gpu-memory-utilization ${GPU_MEMORY_UTILIZATION} --max-model-len ${MAX_MODEL_LEN} --no-enable-prefix-caching --kv-transfer-config \"\$KV_TRANSFER_CONFIG\" 2>&1 | tee /results/vllm.log"
}

if [[ "$DRY_RUN" == "1" ]]; then
    echo "RESULT_DIR=$RESULT_DIR"
    echo "START_AT=${START_AT:-immediate} WAIT_GPU_FREE_SECONDS=$WAIT_GPU_FREE_SECONDS"
    echo "GPU=$GPU TP=$TP MODEL=$MODEL_PATH ($MODEL_NAME)"
    echo "MAX_MODEL_LEN=$MAX_MODEL_LEN GPU_MEMORY_UTILIZATION=$GPU_MEMORY_UTILIZATION"
    echo "L1_SIZE_GB=$L1_SIZE_GB L1_PER_NUMA_GB=$L1_PER_NUMA_GB L1_INIT_SIZE_GB=$L1_INIT_SIZE_GB CHUNK_SIZE=$CHUNK_SIZE"
    echo "DOC_LENGTH=$DOC_LENGTH KV_CACHE_VOLUME_GB=$KV_CACHE_VOLUME_GB INFLIGHT_SPECS=$INFLIGHT_SPECS"
    echo "CONFIGS=$CONFIGS"
    for cfg in $CONFIGS; do
        config_params "$cfg" || exit 1
        build_cell_commands "$CELL_BATCH_LAYERS" "$CELL_NUMA"
        echo "=== $cfg (batch_layers=$CELL_BATCH_LAYERS numa=$CELL_NUMA client_check=$CELL_RUN_CLIENT_CHECK) ==="
        echo "SERVER_MODULE_SPEC=$SERVER_MODULE_SPEC"
        echo "KV_TRANSFER_CONFIG=$KV_TRANSFER_CONFIG"
        echo "SERVER_COMMAND=$SERVER_COMMAND"
        echo "VLLM_COMMAND=$VLLM_COMMAND"
    done
    exit 0
fi

mkdir -p "$RESULT_DIR"
exec > >(tee -a "${RESULT_DIR}/console.log") 2>&1

MODULE_LOADED=0
DMESG_BEFORE=0
EXIT_STATUS=0

container_running() {
    [[ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" == "true" ]]
}

gpus_free() {
    local used_mib
    for used_mib in $(nvidia-smi -i "$GPU" --query-gpu=memory.used --format=csv,noheader,nounits | tr -d ' '); do
        if (( used_mib > 1024 )); then
            log "FAIL: a GPU in $GPU already uses ${used_mib} MiB"
            return 1
        fi
    done
    return 0
}

stop_cell_containers() {
    local cell_dir=$1
    local name waited failed=0

    for name in "$VLLM_CONTAINER" "$SERVER_CONTAINER"; do
        if docker inspect "$name" >/dev/null 2>&1; then
            if [[ "$name" == "$SERVER_CONTAINER" ]]; then
                docker stop -t 90 "$name" >/dev/null 2>&1 || true
            else
                docker stop -t 60 "$name" >/dev/null 2>&1 || true
            fi
        fi
        waited=0
        while docker inspect "$name" >/dev/null 2>&1; do
            docker rm -f "$name" >/dev/null 2>&1 || true
            if ! docker inspect "$name" >/dev/null 2>&1; then
                break
            fi
            if (( waited >= 300 )); then
                log "FAIL: container $name still exists after ${waited}s"
                failed=1
                break
            fi
            sleep 2
            waited=$((waited + 2))
        done
    done

    if [[ -n "$cell_dir" && -d "$cell_dir" ]]; then
        docker run --rm -v "${cell_dir}:/r" --entrypoint chown "$IMAGE" \
            -R "$(id -u):$(id -g)" /r >/dev/null 2>&1 || true
    fi

    if [[ -f /proc/driver/gdrdrv_xproc/params ]]; then
        local nv_ref exp_cnt
        nv_ref=$(awk '/^nv_get_pages_refcount:/ {print $2}' /proc/driver/gdrdrv_xproc/params)
        exp_cnt=$(awk '/^active_export_count:/ {print $2}' /proc/driver/gdrdrv_xproc/params)
        log "gdrdrv_xproc counts after cell stop: nv_get_pages_refcount=${nv_ref} active_export_count=${exp_cnt}"
        if [[ "$nv_ref" != "0" || "$exp_cnt" != "0" ]]; then
            log "FAIL: gdrdrv_xproc leaked refs (nv_ref=${nv_ref}, exp_cnt=${exp_cnt})"
            failed=1
        fi
    fi

    return "$failed"
}

cleanup() {
    local rc=$?
    if (( EXIT_STATUS == 0 && rc != 0 )); then
        EXIT_STATUS=$rc
    fi
    log "cleanup start (exit_status=$EXIT_STATUS)"
    stop_cell_containers "$RESULT_DIR" || true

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
    log "GPU memory and BAR1 after cleanup:"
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

wait_l1_fully_expanded() {
    local server_log=$1 expected_pools=$2 timeout_seconds=240
    local waited=0 count=0
    while (( waited < timeout_seconds )); do
        count=$(grep -c "(100.0%)" "$server_log" 2>/dev/null || true)
        if (( count >= expected_pools )); then
            log "L1 lazy expansion complete (${count}/${expected_pools} pool(s) at 100.0%)"
            return 0
        fi
        if ! container_running "$SERVER_CONTAINER"; then
            log "FAIL: $SERVER_CONTAINER exited during L1 expansion"
            return 1
        fi
        sleep 3
        waited=$((waited + 3))
    done
    log "WARN: L1 expansion saw ${count}/${expected_pools} pools at 100.0% after ${timeout_seconds}s"
    return 0
}

verify_numa_and_dsa() {
    local cell=$1 use_numa=$2
    local out="${cell}/numa_verify.txt"
    docker exec "$SERVER_CONTAINER" python3 - "$use_numa" "/results/lmcache_server.log" <<'PYEOF' | tee "$out"
import os
import re
import sys

use_numa = int(sys.argv[1])
log_path = sys.argv[2]

server_pid = None
for entry in os.listdir("/proc"):
    if not entry.isdigit():
        continue
    pid = int(entry)
    if pid == os.getpid():
        continue
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            raw_bytes = handle.read()
    except OSError:
        continue
    parts = []
    for raw_part in raw_bytes.split(b"\x00"):
        if raw_part:
            parts.append(raw_part.decode("utf-8", errors="replace"))
    if not parts:
        continue
    exe = os.path.basename(parts[0])
    if exe in ("bash", "sh", "tee"):
        continue
    joined = " ".join(parts)
    if ("python" in exe or exe == "lmcache") and "lmcache" in joined and "server" in parts:
        server_pid = pid
        break

if server_pid is None:
    raise RuntimeError("Could not locate running lmcache server PID inside container")

with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
    log_text = handle.read()

print(f"server_pid={server_pid} use_numa={use_numa}")

with open(f"/proc/{server_pid}/numa_maps", "r", encoding="utf-8") as handle:
    numa_lines = handle.readlines()

if use_numa == 1:
    alloc_matches = re.findall(
        r"Allocated NUMA-bound DRAM L1 pool on numa(\d+) \(use_lazy=\w+, size_bytes=(\d+), base_ptr=(0x[0-9a-fA-F]+)\)",
        log_text,
    )
    print(f"numa_alloc_log_matches={len(alloc_matches)}")
    assert len(alloc_matches) == 2, f"Expected 2 NUMA pools, found {alloc_matches}"
    seen_nodes = set()
    for node_str, size_str, ptr_hex in alloc_matches:
        node = int(node_str)
        size_bytes = int(size_str)
        base_addr = int(ptr_hex, 16)
        end_addr = base_addr + size_bytes
        seen_nodes.add(node)

        matched_vmas = []
        node_pages = {0: 0, 1: 0}
        for line in numa_lines:
            start_addr = int(line.split()[0], 16)
            if base_addr <= start_addr < end_addr:
                stripped = line.strip()
                matched_vmas.append(stripped)
                for n_id, pages_str in re.findall(r"N(\d+)=(\d+)", stripped):
                    n_int = int(n_id)
                    node_pages[n_int] = node_pages.get(n_int, 0) + int(pages_str)

        assert matched_vmas, f"No numa_maps VMA found in [{ptr_hex}, {end_addr:#x})"
        print(
            f"numa_maps[numa{node}] size={size_bytes} ptr={ptr_hex} "
            f"vmas={len(matched_vmas)} pages_by_node={node_pages}"
        )
        for vma_idx in range(len(matched_vmas)):
            vma_line = matched_vmas[vma_idx]
            if vma_idx < 4:
                print(f"  {vma_line}")
            assert f"bind:{node}" in vma_line, f"Missing bind:{node} in {vma_line}"
        other_node = 1 - node
        assert node_pages.get(node, 0) > 0, f"Zero pages on N{node}: {node_pages}"
        assert node_pages.get(other_node, 0) == 0, (
            f"Unexpected remote pages on N{other_node}: {node_pages}"
        )
    assert seen_nodes == {0, 1}, f"Expected NUMA nodes {{0, 1}}, got {seen_nodes}"

    pin_matches = re.findall(
        r"Pinned affinity thread (\S+) \(tid=(\d+)\) for cuda:(\d+) to NUMA (\d+) \((\d+) CPUs\)",
        log_text,
    )
    print(f"pinned_affinity_threads={len(pin_matches)}")
    numa_counts = {0: 0, 1: 0}
    for tname, tid, gpu_idx, numa_str, cpu_cnt in pin_matches:
        print(f"  thread={tname} tid={tid} cuda:{gpu_idx} -> NUMA {numa_str} ({cpu_cnt} CPUs)")
        numa_counts[int(numa_str)] = numa_counts.get(int(numa_str), 0) + 1
    assert len(pin_matches) == 8, f"Expected 8 pinned affinity threads, got {len(pin_matches)}"
    assert numa_counts[0] == 4 and numa_counts[1] == 4, (
        f"Expected 4 NUMA0 + 4 NUMA1 affinity threads, got {numa_counts}"
    )
    print("[PASS] Verified 100% NUMA-local L1 pools and 8 pinned affinity threads")
else:
    large_anon = []
    for line in numa_lines:
        m_anon = re.search(r"anon=(\d+)", line)
        if m_anon is not None and int(m_anon.group(1)) >= 1000000:
            large_anon.append(line.strip())
    print(f"unpinned_large_anon_regions={len(large_anon)}")
    for line in large_anon:
        print(f"  {line}")

wq_matches = re.findall(r"Assigned DSA WQ (\S+) to cuda:(\d+) \(numa=(\d+)\)", log_text)
print(f"assigned_dsa_wqs={len(wq_matches)}")
for wq_name, gpu_idx, numa_str in wq_matches:
    print(f"  cuda:{gpu_idx} -> {wq_name} (numa={numa_str})")
assert len(wq_matches) == 8, f"Expected 8 assigned DSA WQs, got {len(wq_matches)}"
PYEOF
    return "${PIPESTATUS[0]}"
}

collect_dsa_evidence() {
    local cell=$1
    local srv_log="${cell}/lmcache_server.log"
    local vllm_log="${cell}/vllm.log"
    {
        echo "=== DSA BAR1 attachment ==="
        [[ -f "$srv_log" ]] && grep "Attached DSA BAR1 backend" "$srv_log" || true
        echo "=== Assigned DSA WQs ==="
        [[ -f "$srv_log" ]] && grep "Assigned DSA WQ" "$srv_log" || true
        echo "=== Pinned affinity threads ==="
        [[ -f "$srv_log" ]] && grep "Pinned affinity thread" "$srv_log" || true
        echo "=== First Intel DSA D2H / H2D ==="
        [[ -f "$srv_log" ]] && grep "First Intel DSA" "$srv_log" || true
        echo "=== layerwise-dsa counts ==="
        if [[ -f "$srv_log" ]]; then
            echo "D2H lines: $(grep -c 'layerwise-dsa\[group .* D2H:' "$srv_log" || true)"
            echo "H2D lines: $(grep -c 'layerwise-dsa\[group .* H2D:' "$srv_log" || true)"
        else
            echo "D2H lines: 0"
            echo "H2D lines: 0"
        fi
        echo "=== sample H2D lines ==="
        [[ -f "$srv_log" ]] && grep "layerwise-dsa\[group .* H2D:" "$srv_log" | tail -8 || true
        echo "=== sample vLLM layerwise-wait lines ==="
        [[ -f "$vllm_log" ]] && grep "layerwise-wait:" "$vllm_log" | tail -8 || true
        echo "=== FATAL / fallback check ==="
        local -a log_files=()
        [[ -f "$srv_log" ]] && log_files+=("$srv_log")
        [[ -f "$vllm_log" ]] && log_files+=("$vllm_log")
        if (( ${#log_files[@]} > 0 )); then
            grep -iE "FATAL|SIGABRT|aborted" "${log_files[@]}" || echo "(none)"
        else
            echo "(no log files)"
        fi
    } > "${cell}/dsa_evidence.txt"
}

run_cell() {
    local config=$1
    config_params "$config" || return 1
    build_cell_commands "$CELL_BATCH_LAYERS" "$CELL_NUMA"

    local cell="${RESULT_DIR}/${config}"
    mkdir -p "$cell"

    {
        echo "config=$config"
        echo "image=$IMAGE"
        docker image inspect -f '{{.Id}}' "$IMAGE"
        echo "gpu=$GPU tp=$TP model=$MODEL_PATH model_name=$MODEL_NAME"
        echo "batch_layers=$CELL_BATCH_LAYERS use_numa=$CELL_NUMA run_client_check=$CELL_RUN_CLIENT_CHECK"
        echo "dsa_bar1_flush=$DSA_BAR1_FLUSH dsa_wqs=$DSA_WQS"
        echo "l1_size_gb=$L1_SIZE_GB l1_per_numa_gb=$L1_PER_NUMA_GB l1_init_size_gb=$L1_INIT_SIZE_GB"
        echo "chunk_size=$CHUNK_SIZE max_model_len=$MAX_MODEL_LEN gpu_memory_utilization=$GPU_MEMORY_UTILIZATION"
        echo "doc_length=$DOC_LENGTH kv_cache_volume_gb=$KV_CACHE_VOLUME_GB inflight_specs=$INFLIGHT_SPECS"
        echo "SERVER_MODULE_SPEC=$SERVER_MODULE_SPEC"
        echo "KV_TRANSFER_CONFIG=$KV_TRANSFER_CONFIG"
        echo "SERVER_COMMAND=$SERVER_COMMAND"
        echo "VLLM_COMMAND=$VLLM_COMMAND"
    } > "${cell}/run_info.txt"

    gpus_free || return 1
    for port in "$LMCACHE_HTTP_PORT" "$VLLM_PORT"; do
        if curl -s -o /dev/null "http://127.0.0.1:${port}/"; then
            log "FAIL: port $port already in use before $config"
            return 1
        fi
    done

    log "=== [${config}] stage 1: starting lmcache server ==="
    docker run -d --name "$SERVER_CONTAINER" \
        --gpus "\"device=${GPU}\"" --network host --ipc host --privileged \
        --device /dev/gdrdrv_xproc \
        -v "${WORK_DIR}/lmcache_layerwise:/usr/local/lib/python3.12/dist-packages/lmcache_layerwise:ro" \
        -v "${cell}:/results" \
        -e CUDA_VISIBLE_DEVICES="${GPU}" \
        -e LMCACHE_LAYERWISE_DEBUG=1 \
        -e SERVER_MODULE_SPEC="$SERVER_MODULE_SPEC" \
        --entrypoint bash "$IMAGE" -c "$SERVER_COMMAND" >/dev/null || return 1
    wait_http_ok "$SERVER_CONTAINER" "http://127.0.0.1:${LMCACHE_HTTP_PORT}/healthcheck" 600 || return 1

    log "=== [${config}] stage 2: starting vLLM TP=8 ==="
    local -a vllm_extra_env=()
    if (( CELL_RUN_CLIENT_CHECK == 1 )); then
        vllm_extra_env=(-e VLLM_SERVER_DEV_MODE=1)
    fi
    docker run -d --name "$VLLM_CONTAINER" \
        --gpus "\"device=${GPU}\"" --network host --ipc host \
        --device /dev/gdrdrv_xproc \
        -v "${WORK_DIR}/lmcache_layerwise:/usr/local/lib/python3.12/dist-packages/lmcache_layerwise:ro" \
        -v "${MODEL_PATH}:/model:ro" \
        -v "${cell}:/results" \
        -e LMCACHE_LAYERWISE_DEBUG=1 \
        -e KV_TRANSFER_CONFIG="$KV_TRANSFER_CONFIG" \
        "${vllm_extra_env[@]}" \
        --entrypoint bash "$IMAGE" -c "$VLLM_COMMAND" >/dev/null || return 1
    wait_http_ok "$VLLM_CONTAINER" "http://127.0.0.1:${VLLM_PORT}/health" 1800 || return 1

    local expected_pools=1
    if (( CELL_NUMA == 1 )); then
        expected_pools=2
    fi
    wait_l1_fully_expanded "${cell}/lmcache_server.log" "$expected_pools" || return 1

    log "=== [${config}] stage 3: verifying NUMA placement and DSA bindings ==="
    verify_numa_and_dsa "$cell" "$CELL_NUMA" || return 1

    if (( CELL_RUN_CLIENT_CHECK == 1 )); then
        log "=== [${config}] stage 4: running client_check.py ==="
        python3 "$CLIENT_CHECK" \
            --vllm-url "http://127.0.0.1:${VLLM_PORT}" \
            --lmcache-metrics-url "http://127.0.0.1:${LMCACHE_HTTP_PORT}/metrics" \
            --model "$MODEL_NAME" \
            --docs-root "$DOCS_ROOT" \
            --output-dir "${cell}/client_check" 2>&1 | tee "${cell}/client_check.log"
        if (( PIPESTATUS[0] != 0 )); then
            log "FAIL: client_check.py failed for $config"
            return 1
        fi
    fi

    curl -s "http://127.0.0.1:${VLLM_PORT}/metrics" | grep -E "^vllm:(external_)?prefix_cache_(queries|hits)_total" \
        > "${cell}/metrics-before-bench.txt" || true

    log "=== [${config}] stage 5: running lmcache bench engine (${INFLIGHT_SPECS}) ==="
    local spec inflight queries_per_doc bench_rc summary_ttft cell_failed=0
    for spec in $INFLIGHT_SPECS; do
        IFS=: read -r inflight queries_per_doc <<<"$spec"
        log "lmcache bench: ${config} inflight=${inflight} queries_per_doc=${queries_per_doc}"
        docker run --rm --network host -v "${cell}:/results" --entrypoint lmcache "$IMAGE" \
            bench engine --engine-url "http://127.0.0.1:${VLLM_PORT}" --model "$MODEL_NAME" \
            --workload long-doc-qa --ldqa-document-length "$DOC_LENGTH" \
            --ldqa-query-per-document "$queries_per_doc" \
            --ldqa-num-inflight-requests "$inflight" \
            --kv-cache-volume "$KV_CACHE_VOLUME_GB" --tokens-per-gb-kvcache "$TOKENS_PER_GB_KVCACHE" \
            --seed 42 --output-dir "/results/inflight${inflight}" --json --quiet \
            > "${cell}/bench-inflight${inflight}.log" 2>&1
        bench_rc=$?
        summary_ttft=$(grep -o '"mean_ttft_ms": [0-9.]*' "${cell}/inflight${inflight}/bench_summary.json" 2>/dev/null || true)
        log "lmcache bench ${config} inflight=${inflight} exit=${bench_rc} (${summary_ttft})"
        curl -s "http://127.0.0.1:${VLLM_PORT}/metrics" | grep -E "^vllm:(external_)?prefix_cache_(queries|hits)_total" \
            > "${cell}/metrics-after-inflight${inflight}.txt" || true
        if (( bench_rc != 0 )); then
            cell_failed=1
            log "FAIL: lmcache bench failed (${config} inflight=${inflight} rc=${bench_rc})"
            if ! container_running "$SERVER_CONTAINER" || ! container_running "$VLLM_CONTAINER"; then
                log "WARN: service container exited during ${config} inflight=${inflight}; aborting remaining inflights for ${config} and moving to next config"
                break
            fi
            log "WARN: service containers still running; continuing to next inflight for ${config}"
        fi
    done

    sleep 5
    return "$cell_failed"
}
wait_until_start_at() {
    if [[ -z "$START_AT" ]]; then
        return 0
    fi
    local target_epoch now_epoch wait_seconds
    target_epoch=$(date -d "$START_AT" +%s) || {
        log "FAIL: invalid START_AT='$START_AT'"
        return 1
    }
    now_epoch=$(date +%s)
    wait_seconds=$((target_epoch - now_epoch))
    if (( wait_seconds > 0 )); then
        log "scheduled start at ${START_AT}; sleeping ${wait_seconds}s"
        sleep "$wait_seconds"
    fi
    log "start window reached (${START_AT})"
    return 0
}

wait_for_gpus_free() {
    local waited=0
    while ! gpus_free; do
        if (( waited >= WAIT_GPU_FREE_SECONDS )); then
            log "FAIL: GPUs still busy after waiting ${waited}s"
            return 1
        fi
        log "waiting 15s for GPUs to become free (${waited}/${WAIT_GPU_FREE_SECONDS}s)"
        sleep 15
        waited=$((waited + 15))
    done
    return 0
}

if [[ ! -f "$KO_PATH" ]]; then
    log "FAIL: missing $KO_PATH"
    EXIT_STATUS=1
    exit 1
fi
log "result_dir=$RESULT_DIR"
wait_until_start_at || { EXIT_STATUS=1; exit 1; }
wait_for_fi
gpus_free || { EXIT_STATUS=1; exit 1; }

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

PASSED_CONFIGS=()
FAILED_CONFIGS=()

for cfg in $CONFIGS; do
    if run_cell "$cfg"; then
        PASSED_CONFIGS+=("$cfg")
        log "CELL PASSED: $cfg"
    else
        FAILED_CONFIGS+=("$cfg")
        log "CELL FAILED: $cfg (will clean up and continue to next config)"
    fi
    collect_dsa_evidence "${RESULT_DIR}/${cfg}"
    if ! stop_cell_containers "${RESULT_DIR}/${cfg}"; then
        log "WARN: cleanup after $cfg had errors; continuing to next config"
    fi
done

log "summary: passed=[${PASSED_CONFIGS[*]:-none}] failed=[${FAILED_CONFIGS[*]:-none}]"
python3 "${SCRIPT_DIR}/summarize_tp8_dsa_bench.py" "$RESULT_DIR" | tee "${RESULT_DIR}/summary.md"

if (( ${#FAILED_CONFIGS[@]} > 0 )); then
    EXIT_STATUS=1
else
    EXIT_STATUS=0
fi
exit "$EXIT_STATUS"
