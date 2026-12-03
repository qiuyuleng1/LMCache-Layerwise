#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WORK_DIR=$(cd "$SCRIPT_DIR/.." && pwd)
IMAGE=${IMAGE:-qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix}
KO_PATH=${KO_PATH:-/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/gdrdrv_xproc.ko}
GPU1=${GPU1:-6}
WQ1=${WQ1:-wq12.0}
GPU2=${GPU2:-7}
WQ2=${WQ2:-wq14.0}
STAMP=${STAMP:-$(date +%Y%m%d-%H%M%S)}
RESULT_DIR=${RESULT_DIR:-/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/${STAMP}-substep-3-1-dsa-unit}

mkdir -p "$RESULT_DIR"
LOG_FILE="${RESULT_DIR}/run.log"
exec > >(tee -a "$LOG_FILE") 2>&1

log() {
    echo "[substep-3.1] $(date +'%F %T %Z') $*"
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
        cat "${RESULT_DIR}/dmesg_delta.log"
    fi
    log "lsmod gdrdrv after cleanup:"
    lsmod | grep gdrdrv || true
    log "GPU ${GPU1} & ${GPU2} memory and BAR1 after cleanup:"
    nvidia-smi -i "${GPU1},${GPU2}" --query-gpu=index,memory.used,utilization.gpu --format=csv || true
    nvidia-smi -i "${GPU1}" -q -d MEMORY | grep -A3 "BAR1 Memory Usage" || true
    nvidia-smi -i "${GPU2}" -q -d MEMORY | grep -A3 "BAR1 Memory Usage" || true
    echo "exit_code=${EXIT_STATUS} finished_at=$(date +'%F %T %Z')" > "${RESULT_DIR}/DONE"
    log "ALL DONE (exit_code=${EXIT_STATUS}) result_dir=${RESULT_DIR}"
}
trap cleanup EXIT INT TERM

if [[ ! -f "$KO_PATH" ]]; then
    log "FAIL: missing $KO_PATH"
    EXIT_STATUS=1
    exit 1
fi

for gpu in "$GPU1" "$GPU2"; do
    used_mib=$(nvidia-smi -i "$gpu" --query-gpu=memory.used --format=csv,noheader,nounits | tr -d ' ')
    if (( used_mib > 1024 )); then
        log "FAIL: GPU $gpu is busy (${used_mib} MiB used)"
        EXIT_STATUS=1
        exit 1
    fi
done

DMESG_BEFORE=$(sudo -n dmesg | wc -l)
log "dmesg baseline=$DMESG_BEFORE, target GPUs=${GPU1}/${GPU2}, WQs=${WQ1}/${WQ2}"

if lsmod | awk '{print $1}' | grep -qx gdrdrv_xproc; then
    log "gdrdrv_xproc already loaded"
else
    sudo -n insmod "$KO_PATH"
    if [[ $? -ne 0 ]]; then
        log "FAIL: insmod failed"
        EXIT_STATUS=1
        exit 1
    fi
    MODULE_LOADED=1
fi

MAJOR=$(awk '$2=="gdrdrv_xproc" {print $1}' /proc/devices)
if [[ -z "$MAJOR" ]]; then
    log "FAIL: major not found for gdrdrv_xproc"
    EXIT_STATUS=1
    exit 1
fi
sudo -n rm -f /dev/gdrdrv_xproc
sudo -n mknod /dev/gdrdrv_xproc c "$MAJOR" 0
sudo -n chmod 0666 /dev/gdrdrv_xproc
log "created /dev/gdrdrv_xproc (major=$MAJOR)"
cat /proc/driver/gdrdrv_xproc/params

log "launching container test_dsa_xproc_unit.py --mode full"
docker run --rm --gpus all --ipc host --privileged \
    --device /dev/gdrdrv_xproc \
    -v "${WORK_DIR}/lmcache_layerwise:/usr/local/lib/python3.12/dist-packages/lmcache_layerwise:ro" \
    -v "${WORK_DIR}/tests:/tests:ro" \
    --entrypoint python3 "$IMAGE" \
    /tests/test_dsa_xproc_unit.py \
    --mode full \
    --dev-path /dev/gdrdrv_xproc \
    --gpu "$GPU1" --wq "$WQ1" \
    --gpu2 "$GPU2" --wq2 "$WQ2"
EXIT_STATUS=$?
log "container exit_code=${EXIT_STATUS}"
exit "$EXIT_STATUS"
