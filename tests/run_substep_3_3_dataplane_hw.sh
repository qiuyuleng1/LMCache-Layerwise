#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WORK_DIR=$(cd "$SCRIPT_DIR/.." && pwd)
IMAGE=${IMAGE:-qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix}
KO_PATH=${KO_PATH:-/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/gdrdrv_xproc.ko}
GPU=${GPU:-6}
STAMP=${STAMP:-$(date +%Y%m%d-%H%M%S)}
RESULT_DIR=${RESULT_DIR:-/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/${STAMP}-substep-3-3-dsa-dataplane}

mkdir -p "$RESULT_DIR"
LOG_FILE="${RESULT_DIR}/run.log"
exec > >(tee -a "$LOG_FILE") 2>&1

log() {
    echo "[substep-3.3-dp] $(date +'%F %T %Z') $*"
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
    lsmod | grep gdrdrv || true
    nvidia-smi -i "$GPU" --query-gpu=index,memory.used,utilization.gpu --format=csv || true
    nvidia-smi -i "$GPU" -q -d MEMORY | grep -A3 "BAR1 Memory Usage" || true
    echo "exit_code=${EXIT_STATUS} finished_at=$(date +'%F %T %Z')" > "${RESULT_DIR}/DONE"
    log "ALL DONE (exit_code=${EXIT_STATUS}) result_dir=${RESULT_DIR}"
}
trap cleanup EXIT INT TERM

used_mib=$(nvidia-smi -i "$GPU" --query-gpu=memory.used --format=csv,noheader,nounits | tr -d ' ')
if (( used_mib > 1024 )); then
    log "FAIL: GPU $GPU is busy (${used_mib} MiB used)"
    EXIT_STATUS=1
    exit 1
fi

DMESG_BEFORE=$(sudo -n dmesg | wc -l)
if ! lsmod | awk '{print $1}' | grep -qx gdrdrv_xproc; then
    sudo -n insmod "$KO_PATH" || { EXIT_STATUS=1; exit 1; }
    MODULE_LOADED=1
fi
MAJOR=$(awk '$2=="gdrdrv_xproc" {print $1}' /proc/devices)
sudo -n rm -f /dev/gdrdrv_xproc
sudo -n mknod /dev/gdrdrv_xproc c "$MAJOR" 0
sudo -n chmod 0666 /dev/gdrdrv_xproc

docker run --rm --gpus all --ipc host --privileged \
    --device /dev/gdrdrv_xproc \
    -v "${WORK_DIR}/lmcache_layerwise:/usr/local/lib/python3.12/dist-packages/lmcache_layerwise:ro" \
    -v "${WORK_DIR}/tests:/tests:ro" \
    --entrypoint python3 "$IMAGE" \
    /tests/test_dsa_data_plane.py \
    --mode full \
    --dev-path /dev/gdrdrv_xproc \
    --gpu "$GPU"
EXIT_STATUS=$?
exit "$EXIT_STATUS"
