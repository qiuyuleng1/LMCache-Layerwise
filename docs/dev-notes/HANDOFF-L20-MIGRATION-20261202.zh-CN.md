# 交接文档：从 `h8263-6000d` 迁移至 8×L20（`qiuyu@10.239.23.130`）继续推进跨进程 Intel DSA 阶段 3 / 阶段 4（2026-12-02）

你正在 8×L20 机器（`qiuyu@10.239.23.130`）上接手用户 qiuyu 的专题开发任务。原机器 `h8263-6000d`（8×RTX 6000D）因物理槽位 `Slot 806`（原 GPU 2，`0000:48:00.0`）发生硬件掉卡（`Xid 79`，`Aux Power Cycle` 后 BIOS 仍报 `PresDet-`）需移交 lab 同事断电拆机，因此将全部代码、文档、记忆文件与历史会话日志迁移至本机继续完成 **Sub-step `3.4` 与 `4.1`**。

**接手前必读**：
1. 用户沟通规范已同步至本机 Copilot 用户记忆目录 `/home/qiuyu/.vscode-server/data/User/globalStorage/github.copilot-chat/memory-tool/memories/communication.md`（禁止代词与回指、每条结论标注信息来源、用大白话讲底层、路径放 ```text 代码块、表格逐列解释、多交互不埋头做事、长任务丢 tmux 不阻塞对话框）。
2. 完整设计、评审修订与已完成的全部验收记录都在总设计文档：
   `/home/qiuyu/lmcache-upstream/gdrcopy-cross-proc-bypass-design.zh-CN.md`（开头已有可跳转目录，重点看目录中的总进度表第 `9.3` 节、评审修订总表第 `10.10.8` 节、PoC Fail-Fast 拍板规则第 `10.10.10` 节，以及第 `10.11`–`10.13` 节实测记录）。
3. 原机器完整逐轮聊天记录已备份到 `/home/qiuyu/lmcache-upstream/session-transcript-6000d-20261202.jsonl`，如遇细节疑问可按需检索查阅。

---

## 1. 截至 2026-12-02 已拍板的硬性路线与约束（不得推翻）

1. **坚持 `lmcache_driven` 路线**：不建议转回 `engine_driven`；采用 **变种 2（Intel DSA 替换整条路径，跨进程 `gdrdrv_xproc.ko` 直读/直写 vLLM worker 的 paged KV 显存，取消 `_TempGPUBuffer` 与 GPU scatter/gather kernel）**。
2. **代码边界红线**：
   - `vLLM` 仓库：**0 行改动**；
   - `LMCache` 主仓库：**0 行改动**；
   - 宿主机 `nvidia.ko`：**0 行改动**；
   - 宿主机原版 `gdrdrv.ko` 与 `/usr/src/gdrdrv-2.6/`：**0 行改动**，测试期继续以独立并存模块 `gdrdrv_xproc.ko`（`/dev/gdrdrv_xproc`）与原版 `gdrdrv.ko`（`/dev/gdrdrv`）并存加载，不用时保持卸载；
   - 全部用户态代码收敛在 `/home/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/`，通过只读挂载覆盖服务容器内的 `/usr/local/lib/python3.12/dist-packages/lmcache_layerwise` 生效。
3. **PoC Fail-Fast 原则（第 `10.10.10` 节用户拍板）**：
   - `dsa_enable=False` 时走原 `LMCache-Layerwise` CUDA `kernel` 路径；
   - `dsa_enable=True` 时，**严禁任何静默回退到 `kernel` 路径**（除非用户显式设置了正数 `dsa_h2d_crossover_kb` / `dsa_d2h_crossover_kb` 且命中阈值）；C++ 遇到超时、子描述符失败、越界、对齐或驱动错误一律打印诊断后 `std::abort()`，Python 遇到偏离既定 Intel DSA 路径的情况一律打印诊断后 `os.abort()`。
4. **当前明确不做相邻连续块合并**：每个 `(chunk, layer, kv_plane, block)` 固定生成 1 条 `DSA_OPCODE_MEMMOVE` 描述符。
5. **单进程 `lmcache server` 多卡要求**：必须传 `--max-gpu-workers $TP`，且当 `lmcache server` 容器带 `--privileged` 并只用部分 GPU 时，务必同时传 `-e CUDA_VISIBLE_DEVICES="${GPU}"`，防止在宿主机 GPU 0 上意外创建 CUDA 上下文。

---

## 2. 已在 `h8263-6000d` 全部完成的成果汇总

| 阶段 / Sub-step | 完成状态 | 核心实测证据（详见 `gdrcopy-cross-proc-bypass-design.zh-CN.md`） |
| --- | --- | --- |
| 阶段 1（`1.1`–`1.3`） | 已完成 | `gdrdrv-2.6-work/` 实现 `gdrdrv_xproc.ko`（`GDRDRV_IOC_EXPORT_MR` + `kref` + `gdrdrv_export_fops` + 零 `BUG_ON` + `/proc` 计数），在 6000D 上零告警编过并 CRC 校验一致（**注意：到 L20 需按 L20 内核重新编译**） |
| 阶段 2（`2.1`–`2.4`） | 已完成 | 双进程探针 `X0`–`X6` 7/7 全部通过（安全边界、跨进程 DSA 读写、200/200 轮 GPU kernel 内存序、64 层多 MR、正反退出顺序、worker/server `kill -9` 零错误归零） |
| Sub-step `3.1` | 已完成 | 在 `LMCache-Layerwise-dsa-work/` 实现纯 C++ 零 CUDA 依赖扩展 `lmcache_layerwise._dsa`；纯 CPU 4/4 + 真实 GPU/DSA 4/4（含 `torch.cuda.Event.synchronize()` 释放 GIL、62.93 GiB 单块 + CUDA IPC 共存、单服双卡双线程并发）全部通过 |
| Sub-step `3.2` | 已完成 | 新增 `dsa_fd_channel.py`、`dsa_wq_manager.py`、`dsa_transfer.py` 控制面，打通底层存储去重导出、亲和 RPC `layerwise.register_dsa_bar`、地址差校验、每实例 `dsa_lock`；已有非 CUDA 回归 99/99 + 控制面纯 CPU 6/6 + 真实双进程 `MPCacheServer` 6/6 场景全部通过 |
| Sub-step `3.3` | 已完成 | 接通整段 Intel DSA `store`（D2H）与按 `batch_layers` 逐批推进的 `layerwise retrieve`（H2D）、`hold_imported_event()` 复用原生 `synchronize_event()`、`DSA_READY_LEADER = -2` 跳过 GPU stream wait；双进程数据面 64 层 GPU `torch.equal` 逐字节全过；真实双容器 `vLLM` + `lmcache server`（`Qwen2.5-7B-Instruct` TP=1）冷热轮 100% 命中（29,184/29,184 token）、0 stream wait、H2D 最高 43.04 GB/s、批间 Python 间隔仅 0.074–0.114 ms、全文无乱码 |
| Sub-step `3.4` & `4.1` | **待在 L20 上完成** | 多卡 TP=2 / TP=8（或按 L20 48 GB 显存适配模型与 TP 配置）正确性 + `lmcache bench engine` 精确 TTFT 对比基准 |

表格逐列说明：`阶段 / Sub-step` = 总体阶段与细粒度步骤编号；`完成状态` = 截至 2026-12-02 搬迁时的实际状态；`核心实测证据` = 已通过的验收项与实测关键数据。

---

## 3. 已从 `h8263-6000d` 同步到 L20 的全部文件清单

```text
主工作目录（完整 rsync，267 MB）: /home/qiuyu/lmcache-upstream
总设计文档（含目录与 10.1–10.13 全部记录）: /home/qiuyu/lmcache-upstream/gdrcopy-cross-proc-bypass-design.zh-CN.md
本交接文档: /home/qiuyu/lmcache-upstream/HANDOFF-L20-MIGRATION-20261202.zh-CN.md
6000D 完整逐轮会话日志: /home/qiuyu/lmcache-upstream/session-transcript-6000d-20261202.jsonl
修改后的插件工作目录: /home/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work
端到端校验客户端备份: /home/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/tests/client_check.py
内核驱动源码工作目录: /home/qiuyu/lmcache-upstream/gdrdrv-2.6-work
LMCache 10-30 源码（f7a4efb）: /home/qiuyu/lmcache-upstream/LMCache-pr5806-1030
LMCache-Layerwise 11-01 源码（8675b2f）: /home/qiuyu/lmcache-upstream/LMCache-Layerwise-1101
镜像构建目录与脚本: /home/qiuyu/lmcache-upstream/layerwise-image
Copilot 用户记忆目录（含 communication.md、coding-style.md）: /home/qiuyu/.vscode-server/data/User/globalStorage/github.copilot-chat/memory-tool/memories
```

---

## 4. L20（`sm_89`）Docker 镜像编译指南（无需从 6000D 传 35.5 GB 镜像）

### 4.1 为什么不搬运 6000D 的 `qiuyu/vllm-openai-lmcache:...chunkfix` 镜像
1. 实测确认本机 L20 上 **已经存在 35.4 GB 的官方基础镜像 `vllm/vllm-openai:v0.33.0`**（`vllm/_C_stable_libtorch.abi3.so` 原生包含 `sm_89`，PyTorch 包含 `sm_86` 兼容 `sm_89`）。
2. 6000D 上基于 `vllm/vllm-openai:v0.33.0` 编出来的 `qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix` 仅额外编译了两层（LMCache `cuda_ops*.so` 与插件 `_C*.so`），且这两层用 `CUDA_ARCH=12.0` 编译，经 `cuobjdump` 实测**只含 `sm_120` ELF、无 PTX**，拿到 L20（`sm_89`）上根本无法执行。
3. 因此直接在 L20 上基于本机已有的 `vllm/vllm-openai:v0.33.0` 用 `CUDA_ARCH=8.9` 重编这两层即可，只需几分钟，省去跨机传 35.5 GB 镜像。

### 4.2 在 L20 上编译 `sm_89` 镜像与更新插件 `_C` 扩展的完整命令

注意：`layerwise-image/build_layerwise_image.sh` 原版调用 `docker build` 时没有传递 `--build-arg CUDA_ARCH`，因此不能直接无参运行原版脚本，须按下面步骤显式传入 `--build-arg CUDA_ARCH=8.9`：

```bash
cd /home/qiuyu/lmcache-upstream/layerwise-image

# 1. 用 git archive 打包 LMCache 10-30 与 LMCache-Layerwise 11-01 源码
rm -rf build-context && mkdir -p build-context
git -C /home/qiuyu/lmcache-upstream/LMCache-pr5806-1030 archive --format=tar -o build-context/lmcache-src.tar HEAD
git -C /home/qiuyu/lmcache-upstream/LMCache-Layerwise-1101 archive --format=tar -o build-context/layerwise-src.tar HEAD

# 2. 基于 L20 本机已有的 vllm/vllm-openai:v0.33.0 编译 sm_89 版镜像
LMCACHE_COMMIT=$(git -C /home/qiuyu/lmcache-upstream/LMCache-pr5806-1030 rev-parse --short=8 HEAD)
LMCACHE_VER="0.5.7.dev0+pr5806.g${LMCACHE_COMMIT}"
TARGET_IMAGE="qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix-sm89"

docker build -f Dockerfile.vllm-0.33.0-layerwise \
    --build-arg http_proxy --build-arg https_proxy --build-arg no_proxy \
    --build-arg BASE_IMAGE=vllm/vllm-openai:v0.33.0 \
    --build-arg CUDA_ARCH=8.9 \
    --build-arg LMCACHE_VERSION="${LMCACHE_VER}" \
    -t "${TARGET_IMAGE}" build-context

# 3. 核验新镜像内 LMCache 与插件均已编入 sm_89
docker run --rm --entrypoint bash "${TARGET_IMAGE}" -c '
for so in /usr/local/lib/python3.12/dist-packages/lmcache/cuda_ops*.so /usr/local/lib/python3.12/dist-packages/lmcache_layerwise/_C*.so; do
    echo "--- $(basename "$so") ---"
    /usr/local/cuda/bin/cuobjdump --list-elf "$so" | grep -oE "sm_[0-9a-z]+" | sort -u
done
'

# 4. 将新编出的 sm_89 版 _C 扩展拷入 LMCache-Layerwise-dsa-work（替换来自 6000D 的 sm_120 版 _C）
docker run --rm \
    -v /home/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise:/out \
    --entrypoint bash "${TARGET_IMAGE}" -c \
    "cp -a /usr/local/lib/python3.12/dist-packages/lmcache_layerwise/_C.cpython-312-x86_64-linux-gnu.so /out/ && chown $(id -u):$(id -g) /out/_C.cpython-312-x86_64-linux-gnu.so"

# 5. （可选）在 L20 容器内重新编译纯 C++ 扩展 _dsa（零 CUDA 依赖，约 3 秒）
docker run --rm \
    -v /home/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work:/work -w /work \
    -e LMCACHE_LAYERWISE_BUILD_DSA_ONLY=1 \
    --entrypoint bash "${TARGET_IMAGE}" -c \
    "python3 setup.py build_ext --inplace && chown -R $(id -u):$(id -g) /work/build /work/lmcache_layerwise/_dsa*.so"
```

---

## 5. L20 上接手后的推进顺序与路径适配清单

### 5.1 推进顺序（先和用户沟通每一步，不要埋头连跑）
1. **L20 宿主机环境核查**：
   - 检查 CPU Intel DSA 队列（`/sys/bus/dsa/devices/`、`/dev/dsa/wq*`）与是否已配为 `dedicated` + `block_on_fault=1`；
   - 检查 PCIe ACS 状态（`lspci -vvv | grep -c 'ACSCtl:.*SrcValid+'`）；
   - 检查 L20 显卡显存（48 GB）与 **PCIe BAR1 窗口容量**（`nvidia-smi -q -i 0 -d MEMORY | grep -A3 "BAR1 Memory Usage"`，确认已开大 BAR1 / Resizable BAR，不是 256 MiB）；
   - 检查 L20 内核版本、内核头文件、NVIDIA 驱动版本与 `Module.symvers`、原版 `gdrdrv` 状态；
   - 检查本地模型路径（`Qwen3-32B` 等）。
2. **在 L20 上重新编译 `gdrdrv_xproc.ko`**：
   - 切勿直接 `insmod` 从 6000D 拷过来的 `gdrdrv-2.6-work/gdrdrv_xproc.ko`（内核版本与 NVIDIA 符号 CRC 必须匹配 L20 宿主机）；
   - 进入 `/home/qiuyu/lmcache-upstream/gdrdrv-2.6-work/`，按 L20 的 `NVIDIA_SRC_DIR`、`NVIDIA_SYMVERS`、`NVIDIA_IS_OPENSOURCE` 执行 `make clean && make build`，核对 `modinfo` 与 5 个 `nvidia_p2p_*` 符号 CRC 与 L20 原版 `gdrdrv.ko` 一致。
3. **编译 L20 的 `sm_89` Docker 镜像并更新 `LMCache-Layerwise-dsa-work/lmcache_layerwise/_C*.so`**（按第 4.2 节命令）。
4. **更新测试脚本中的宿主机路径与默认镜像名**（见第 5.2 节），先跑 `tests/run_substep_3_1_hw.sh` 冒烟确认 L20 上 `gdrdrv_xproc.ko` + Intel DSA 畅通。
5. **在 L20 上完成 Sub-step `3.4` + `4.1`（TP=2 / TP=8 正确性与 `lmcache bench engine` 精确 TTFT 基准对比）**：
   - 注意 L20 单卡显存为 48 GB（RTX 6000D 为 85 GB），`Qwen3-32B` 权重约 64 GB，在 L20 上 TP=2 每卡权重约 32 GB、KV 显存余量较紧（需适当调小 `max-model-len` 或直接用 TP=4 / TP=8）。

### 5.2 迁移后需要注意的路径对照
6000D 上的路径前缀为 `/home/pese/qiuyu/lmcache-upstream`，L20 上已改为 `/home/qiuyu/lmcache-upstream`。以下测试脚本内有默认路径指向 `/home/pese/qiuyu/...`，在 L20 上运行前需覆盖环境变量或修改默认值：
- `LMCache-Layerwise-dsa-work/tests/run_substep_3_1_hw.sh`：`IMAGE`、`KO_PATH`、`RESULT_DIR`
- `LMCache-Layerwise-dsa-work/tests/run_substep_3_2_hw.sh`：`IMAGE`、`KO_PATH`、`RESULT_DIR`
- `LMCache-Layerwise-dsa-work/tests/run_substep_3_3_dataplane_hw.sh`：`IMAGE`、`KO_PATH`、`RESULT_DIR`
- `LMCache-Layerwise-dsa-work/tests/run_substep_3_3_e2e_vllm.sh`：`IMAGE`、`KO_PATH`、`CLIENT_CHECK`（可用同目录的 `tests/client_check.py`）、`MODEL_PATH`、`RESULT_DIR`
