# KVShrink 能力集成进 LMCache：待深入调研事项清单（Todo）

- 记录时间：2026-11-27（11-30 更新：补录 GDRCopy 跨进程 CUDA IPC / VMM / `dma-buf` 实测、原生 `engine_driven` SHM TP=2 与 TP=8 32k 实测、Qwen3.8-27B hybrid 实测，并新增“修改 GPUDirect RDMA / `gdrdrv` 源码绕过跨进程限制”与“评估 QAT 压缩 PR 全部放入 `LMCache-Layerwise` 仓库”两项 TODO）
- 最终目标：评估并推动将 KVShrink 的核心能力（尤其是 QAT 硬件压缩、Intel DSA 拷贝、逐层加载流水线）更好地集成到 LMCache。让 LMCache 支持逐层加载是第一步，用来让模型 forward 计算时间盖住 KV cache 加载与解压时间。
- 状态标记：`[DONE]` = 已完成并得出明确结论；`[部分 DONE]` = 核心实测或部分子项已完成，仍有后续子项待调研；`[TODO]` = 尚未开始深入调研。
- 来源标签说明：
  - 【实测】：本机实际运行日志或 benchmark 结果。
  - 【原文】：已有设计文档、交接文档、PR 进度文档或技术问答文档明确写出的内容。
  - 【源代码】：已直接读过的 LMCache 10-30 版本、LMCache 主仓库、`LMCache-Layerwise` 插件或 IAXL 源代码。
  - 【源代码推断】/【实测日志推断】：基于已读源码或已保存日志推算，尚未单独做对照验证。
  - 【推断（未验证）】/【不确定】：架构判断或尚未核查代码的未知项。

---

## 一、核心待深入调研问题（6 项，原第 4 与第 7 项已合并）

### 1. [TODO] LMCache 对 vLLM KV 形状做 reshape（布局转换 / 分散写）的性能损失有多大

- **问题背景**：LMCache 的 `kernel` 拷贝路径先把 CPU 内存里的 `object` 拷到 GPU 临时缓冲区，再启动 CUDA kernel `multi_layer_block_kv_transfer` 把数据按 vLLM 分页 KV 的形状分散写进各个 KV block（store 方向则先收集进临时缓冲区再拷回 CPU）【原文：LMCache 拷贝路径中文设计文档；源代码：LMCache 10-30 版本】。需要搞清楚单是布局转换和分散写这一步，究竟带来多大的时间损失。
- **已有浅层结果**：
  - LMCache 团队在 H200 上的实测表明：当单个 block 很大而数量很少时（例如 Kimi Linear 的 1024-token MLA 分页，每个 chunk 只有 7 个 1.1 MB 的 block），`multi_layer_block_kv_transfer` 只启动 7 个 CUDA thread block，数据搬运速率约 24 GB/s（约拷贝引擎线速的一半），成为传输瓶颈；改走不做 kernel 转换的 `direct` 路径后，128k token 存储耗时从每 rank 26.6 ms 降到 19.7 ms【原文：LMCache 拷贝路径中文设计文档】。
  - `LMCache-Layerwise` 插件的按层读取复用同一个 `multi_layer_block_kv_transfer` kernel，只替换了 `object` 一侧的偏移公式（从 2LTD 换成 L2TD），每个字节仍只搬运一次，但会持续占用 GPU SM 算力【原文：LMCache-Layerwise 中文设计文档、技术问答文档】。
  - 本机已经写好单独测 `multi_layer_block_kv_transfer` 分散写耗时的脚本 `bench_scatter_kernel.py`，但从未运行过；在镜像里的 LMCache 10-30 版本上运行前，需要把脚本里的一行 import 从 `lmcache.v1.common.utils` 改成 `lmcache.v1.gpu_connector.utils`【原文：交接文档、技术问答文档】。
- **尚未调研清楚的点**：
  - 在本机 RTX 6000D 上，针对 Qwen3-32B（TP=2 的 32 KB/block 和 TP=8 的 8 KB/block）、Qwen3.8-27B、GLM-5.3-Flash 等真实几何形状，`multi_layer_block_kv_transfer` 的纯 GPU 执行耗时是多少（微秒级还是毫秒级）。
  - 在高并发连续批处理（GPU SM 被 prefill/decode 打满）的真实推理下，`multi_layer_block_kv_transfer` 抢占 SM 对端到端 TTFT 和 TPOT 造成的实际损失有多大。

---

### 2. [TODO] 每次和 vLLM 做 ZMQ 通信的开销有多大

- **问题背景**：KVShrink 的缓存引擎运行在 vLLM worker 进程内部，层就绪通知在同进程内存内完成、零跨进程通信；而 LMCache MP 模式把缓存引擎拆成独立进程 `lmcache server`，vLLM 与 `lmcache server` 之间必须通过 ZMQ 跨进程通信【原文：技术问答文档】。尤其在按层取模式下，每批层拷完都要发一条 ZMQ `Frame` 通知，需要明确 ZMQ 通信本身是不是无法靠改拷贝后端消除的硬瓶颈，以及为什么插件默认设 `batch_layers=4` 而不是 `batch_layers=1`。
- **已有浅层结果**：
  - 单次缓存命中请求在 LMCache MP 模式下包含两类 ZMQ 通信：一是控制面 RPC（vLLM 调度器发 `lookup` 和 `query_prefetch_status`、每个 TP worker 发 `retrieve` 或 `layerwise.retrieve`、结束时发 `end_session`）；二是仅按层取模式有的逐批通知（`lmcache server` 通过 ZMQ PUB 端口发 `Frame`，worker 后台线程通过 ZMQ SUB 接收解码，并配合预导入的 CUDA IPC event 排序）【源代码：LMCache 10-30 版本 `vllm_multi_process_adapter.py` 与插件 11-01 版本 `layerwise_transfer.py`、`worker_transfer.py`】。
  - 以 64 层模型 Qwen3-32B 为例，`batch_layers=4` 时每个 TP rank 每次取 KV 收发 16 条 ZMQ `Frame`，`batch_layers=1` 时涨到 64 条【源代码：插件 11-01 版本】。
  - 在本机 TP=8、32k 文档的 `lmcache-layerwise-b4` 实测中，服务端入队总耗时中位数为 25.27–49.39 ms（其中纯 C++ 提交 16.12–16.98 ms），vLLM 等层阻塞耗时中位数为 48.34–59.94 ms【实测：TP=8 32k 汇总报告】。但现有日志把“Python 组装 `StagingCopy` + Python GIL 争抢 + 发完 16 条 ZMQ `Frame`”混记在同一个入队耗时里，还没有单独拆出纯 ZMQ 收发延迟【源代码：插件 11-01 版本 `object_group_transfer.py`】。
  - 本机已保存的 `lmcache_server.log` 显示服务端查 L1 锁 key 完成用时约 0.2–0.5 ms，但未记录调度器侧 `lookup`、`query_prefetch_status` 轮询次数与跨进程往返延迟【实测日志】。
- **尚未调研清楚的点**：
  - 按层取模式下，单条 ZMQ `Frame` 从 `lmcache server` 发出到 vLLM worker 解码完成的单程耗时是多少；`batch_layers=1`（64 条 `Frame`）比 `batch_layers=4`（16 条 `Frame`）多出的纯 ZMQ 通信与线程唤醒开销是多少。
  - 在高并发（如并发 32 / 48）和 TP=8 下，控制面 ZMQ RPC（`lookup`、`query_prefetch_status`、`layerwise.retrieve`）是否会产生明显排队，占整条 TTFT 的比例是多少。

---

### 3. [部分 DONE] LMCache 的 `direct` 路径和 `kernel` 路径性能差别，以及按层取应该选哪种方式

- **问题背景**：LMCache MP 的 `lmcache_driven` 模式同时保留了 `direct` 路径（`cudaMemcpyBatchAsync`，只用 GPU 拷贝引擎 CE、不占 SM）和 `kernel` 路径（`cudaMemcpyAsync` 拷进 GPU 临时缓冲区 + `multi_layer_block_kv_transfer` 分散写，同时用 CE 和 SM）【原文：LMCache 拷贝路径中文设计文档】。需要明确两条路径的切换机制、在本机不同 block 大小和并发下的真实差距，以及按层取应该选哪条路径。
- **已完成部分 `[DONE]`**：
  - **`[DONE]` 最新 LMCache 路径切换规则核实**：LMCache 最新主仓库（2026-11-23，`dispatch.py`、`direct_copy.py`）没有给用户手动切换的配置开关，按 6 个硬条件自动切换——CPU 内存介质、CUDA/驱动 $\ge 12.8$（ROCm 需手动设环境变量）、调用方传了 `block_ids_host`、显存布局支持直拷、**每层每 block 字节数 $\ge 32\text{ KB}$**（`_DIRECT_COPY_MIN_BLOCK_BYTES = 32 << 10`）、对象组内全部 kernel group 同时满足——全满足走 `direct` 路径，缺任意一条回退 `kernel` 路径【源代码：LMCache 主仓库 `dispatch.py` 与 `direct_copy.py`】。
  - **`[DONE]` 本机 TP=8（8 KB/block）、32k 文档下 `direct` vs `kernel` 单变量实测**（同为 `lmcache-perchunk`，chunk size 256，只换拷贝路径）：
    - `lmcache-perchunk`（`direct` 路径，镜像 10-30 版无 32 KB 下限保护）：并发 `1 / 8 / 16 / 32 / 48` 平均 TTFT 分别为 **1,041.03 / 4,372.46 / 10,675.58 / 25,584.06 / 36,426.37 ms**，服务端 `retrieve` 中位数 762–838 ms（8 个 rank 同进程并发提交 100 万条 8 KB 拷贝发生严重串行化）【实测：11-26 TP=8 32k 日志与汇总】。
    - `lmcache-perchunk-kernel`（强制 `kernel` 路径，对齐新版 LMCache 8 KB 回退行为）：并发 `1 / 8 / 16 / 32 / 48` 平均 TTFT 分别为 **217.15 / 578.92 / 921.92 / 1,421.96 / 1,994.80 ms**，服务端 `retrieve` 中位数仅 12–20 ms（并发 48 快 18.3 倍）【实测：11-27 `20261127-024024` 汇总】。
  - **历史参考与插件现状**：LMCache 团队在 H200 上实测 `direct` 路径盈亏平衡点约 34 KB/block（32–128 KB 时 `direct` 快 6%–13%，4–16 KB 时 `kernel` 快 1.5–4 倍）【原文：LMCache 拷贝路径中文设计文档】；本机 TP=2、10k（32 KB/block）下 `lmcache-perchunk`（`direct`）并发 1 平均 TTFT 119.87 ms，`lmcache-layerwise`（`kernel`）83.56 ms【实测：技术问答文档 11.0 节】；当前 `LMCache-Layerwise` 插件第一行 `del block_ids_host`，强制 100% 走 `kernel` 路径【源代码：插件 11-01 版本 `cache_context.py`】。
- **尚未调研清楚的点 `[TODO]`**：
  - TP=2（32 KB/block，正好踩在 32 KB 边界上）严格控制单一变量（同为 `lmcache-perchunk`，只换 `direct` 与 `kernel`）的本机实测对比（按需决定是否补测）。
  - 在不具备 Intel DSA 的机器上，按层取是否应该根据 block 大小在 `direct` 路径与 `kernel` 路径之间动态选择，或者为 `direct` 路径补上按层范围与 CUDA event 支持。

---

### 4. [部分 DONE] `lmcache-layerwise` 不改外层结构、只靠字节 offset 按层切：架构权衡与性能实测（合并原第 4 与第 7 项）

- **问题背景**：LMCache 默认版本把 1 个 chunk 的全部 L 层打包成同一个 `object`（L1 里是一块 `MemoryObj`，落盘 `fs` L2 是一个 `.data` 文件）。`LMCache-Layerwise` 插件作为初始版本没有改变这一外层结构，只是把单个 `object` 内部的字节顺序从 `[2, L, T, D]` 改成 `[L, 2, T, D]`，读取时按字节偏移 `[run_offset, run_offset + run_bytes)` 切片，通过 `cudaMemcpyAsync` 拷进 GPU 临时缓冲区再用 kernel 分散写【原文：LMCache-Layerwise 中文设计文档；源代码：插件 11-01 版本 `object_group_transfer.py`】。需要同时评估这套设计的**当前性能边界**与**外层结构本身的架构优缺点**。
- **已完成部分 `[DONE]`**：
  - **`[DONE]` TP=8、32k 长文档、路径对齐到同一 `kernel` 路径后，`lmcache-layerwise` 被 `lmcache-perchunk-kernel` 全面反超（证明 `batch_layers=4` 同样解决不了 `cudaMemcpyAsync` 切碎问题）**：
    - 拷贝次数对比（每条 32k 请求命中 124 个 chunk、64 层，每 chunk 8 MB）：`lmcache-perchunk-kernel` 每 rank 发 124 次 8 MB 拷贝；`lmcache-layerwise-b4` 发 1,984 次 512 KB 拷贝（16 倍，8 卡合计 15,872 次）；`lmcache-layerwise-b1` 发 7,936 次 128 KB 拷贝（64 倍，8 卡合计 63,488 次）【源代码推断；实测日志】。
    - 实测平均 TTFT / P50 TTFT（ms，Qwen3-32B TP=8，32k 文档，chunk 256，vLLM 默认 thinking 打开）【实测：11-26 与 11-27 三组汇总】：

    | concurrency（个） | 命中请求数（个） | `lmcache-perchunk-kernel` 平均 / P50（ms） | `lmcache-layerwise-b4` 平均 / P50（ms） | `lmcache-layerwise-b1` 平均 / P50（ms） |
    | --- | --- | --- | --- | --- |
    | 1 | 24 | **217.15 / 215.66** | 230.72 / 229.90（+6.2%） | 336.05 / 334.12（+54.8%） |
    | 8 | 48 | **578.92 / 550.41** | 642.65 / 707.47（+11.0%） | 1,199.81 / 1,507.19（+107.2%） |
    | 16 | 48 | **921.92 / 897.80** | 1,129.16 / 1,112.08（+22.5%） | 2,188.30 / 2,234.00（+137.4%） |
    | 32 | 72 | **1,421.96 / 1,078.71** | 2,034.00 / 2,736.17（+43.0%） | 4,168.50 / 5,920.00（+193.2%） |
    | 48 | 96 | **1,994.80 / 1,436.67** | 2,784.26 / 2,785.06（+39.6%） | 6,816.56 / 7,103.44（+241.7%） |

    - 对比短输入低并发（TP=2、10k 文档、chunk 256、并发 1）：`lmcache-layerwise` 平均 TTFT 83.56 ms 快于 `lmcache-perchunk` 119.87 ms；但 TP=2 chunk 16（176.93 ms vs 136.68 ms）及 TP=8 32k 对齐 `kernel` 路径全并发档位均已被反超【实测】。
  - **`[DONE]` 三个典型模型当前是否按层拆分的核实**：vLLM 显存侧 Qwen3-32B、Qwen3.8-27B、GLM-5.3-Flash 都是每层一张独立张量；在 LMCache 与 `LMCache-Layerwise` 缓存里，三者都没有按“每层一个 `object`”拆开（关闭 `--separate-object-groups` 都是 1 chunk = 1 object；打开后 Qwen3-32B 仍为 1 个，Qwen3.8-27B 与 GLM-5.3-Flash 按层类型分成 2–3 个桶）【原文：本机日志、GLM-5.3-Flash 笔记；源代码推断：LMCache `kv_layer_groups.py`】。
  - **已识别的架构权衡**：保留“1 chunk = 1 object”避免 `ObjectKey`、哈希查找、加解锁、LRU 淘汰和 ZMQ 传 key 随层数膨胀 64 倍【源代码推断】；短板在于：(a) L1 读锁和内存释放粒度绑死在全部 64 层上，接上 QAT 压缩把 L1 当中转区时无法像 KVShrink `ScratchPool` 那样按层分配与回收；(b) 混合模型开 `--separate-object-groups` 时不同对象组串行加载，只有最后一组有逐层重叠；(c) L2 落盘到 SSD（`fs` L2）或远端存储时无法只读前几层，必须整块读取【原文：LMCache-Layerwise 中文设计文档第 13 节、技术问答文档 5.4 节；源代码推断】。
- **尚未调研清楚的点 `[TODO]`**：
  - 如果把外层改成“每层（或每层批）一个独立 `object`”，LMCache 的索引查找、锁管理、LRU 淘汰和 ZMQ 通信开销实际会增加多少（纯内存下按层拆并不能消除同一层跨 chunk 的零散内存问题）。
  - 在“全按层拆 `object`”与“维持单 `object` 外层但改造 L1 局部释放 / L2 区间读接口”之间，哪条路线更适合接入 QAT 压缩、SSD L2 和混合模型。
  - 如果把底层拷贝换成 Intel DSA 批量提交并把 Python 组装下沉到 C++，仅保留“按字节 offset 切片”能消除多少开销，还剩下多少框架级硬开销。

---

### 5. [部分 DONE] Intel DSA 能否在 LMCache MP 模式下实现

- **问题背景**：KVShrink（IAXL）使用 GDRCopy 把 GPU 显存映射为 CPU 可见的 BAR 地址，再由 Intel DSA 批量搬运零散 KV 块，不占 GPU SM 也不占 GPU 拷贝引擎（CE），能从根源上解决小块 `cudaMemcpyAsync` / `cudaMemcpyBatchAsync` 的开销问题【原文：IAXL 设计文档】。需要确认 Intel DSA 能否落地到 LMCache MP 架构中，以及应该接在 `lmcache_driven` 还是 `engine_driven` 路径。
- **已完成部分 `[DONE]`**：
  - **`[DONE]` 实测验证传统 CUDA IPC 与 CUDA VMM（含 `gpuDirectRDMACapable=1`）均无法通过 `gdrdrv` 跨进程映射**（2026-11-27 `20261127-052659-gdrcopy-cuda-ipc-probe` 与 2026-11-30 `20261130-023617-gdrcopy-vmm-dmabuf-probe`，本机环境：RTX 6000D BAR1 128 GiB、NVIDIA 驱动 `595.91.07`、`cuDriverGetVersion=13020` 即 CUDA 13.2、`gdrdrv 2.6` 且 `Use persistent mapping: yes`、GPU 2 + `wq4.0`）【实测】：
    - **同进程基线（64 MB）**：PyTorch tensor（`T1-same-proc`，map=0.26 ms）与 CUDA VMM 设 `gpuDirectRDMACapable=1`（`V1-same-vmm-rdma1`，map=0.24 ms）均 `gdr_pin_buffer` 成功、`gdr_map` 成功、Intel DSA H2D 与 D2H 逐字节校验全部通过；而 VMM 不设 `gpuDirectRDMACapable=1`（`V1-same-vmm-rdma0`）即使同进程也报 `pin_rc=22 (EINVAL)`。
    - **跨进程全部 3 种 LMCache CUDA IPC 方式（各 64 MB）**：PyTorch `_share_cuda_()`（`T1-cross-pytorch`）、原生 `cudaIpcGetMemHandle`（`T2-cross-raw`）、CUDA VMM POSIX FD 且已设 `gpuDirectRDMACapable=1`（`V2-cross-vmm-rdma1`）在另一进程导入后调 `gdr_pin_buffer` **全部失败，均返回 `errno 22 (EINVAL)`**。
  - **`[DONE]` 实测验证本机驱动（CUDA 13.2）上 Linux `dma-buf` FD + `mmap()` 暂不可用**（2026-11-30 `20261130-023617-gdrcopy-vmm-dmabuf-probe`）【实测】：
    - 驱动能力查询：`DMA_BUF_SUPPORTED (124) = 1`，但 `DMA_BUF_MMAP_SUPPORTED (152) = 0`（`cuDeviceGetAttribute` 返回 `rc=1` 即 `CUDA_ERROR_INVALID_VALUE`，与 `NVIDIA/gdrcopy` `src/cuda_wrapper.c` 硬编码 `GDR_CUDA_DMABUF_MMAP_MIN_VERSION = 13030` 即 CUDA 13.3 一致）。
    - `cudaMalloc` 与 `VMM-rdma1`（`flags=0`）均成功通过 `cuMemGetHandleForAddressRange` 导出 `dma-buf` fd 并可经 `SCM_RIGHTS` 传给另一进程，但同进程（`D1`/`D3`）和跨进程（`D2`/`D4`）调 `mmap()` **全部返回 `errno 524`（内核 `ENOTSUPP`）**，精准对应本机 `/usr/src/nvidia-595.91.07/nvidia/nv-dmabuf.c` 第 1252–1257 行与第 1557–1560 行（CUDA 13.2 用户态驱动未置位 `bAllowMmap`，内核将 `can_mmap` 置为 `NV_FALSE`）。
    - 带 `CU_MEM_RANGE_FLAG_DMA_BUF_MAPPING_TYPE_PCIE (0x1)` 导出均返回 `rc=801 (CUDA_ERROR_NOT_SUPPORTED)`（仅 Coherent 平台用）。
  - **`[DONE]` 官方文档与 NVIDIA 内核源码核查 `EINVAL (22)` 根因**：
    - NVIDIA 官方 GPUDirect RDMA 文档（3.6 节与 5.1 节）明文写明：不使用已废弃 P2P token 时，驱动将 `nvidia_p2p_get_pages` 限制在“拥有该显存分配的进程”内部（"When no tokens are used, the NVIDIA driver limits the Kernel API to the process which owns the memory allocation."），且 GPUDirect RDMA 针对本进程 `cudaMalloc()` 分配的显存【原文：NVIDIA GPUDirect RDMA 官方文档】。
    - 本机 `/usr/src/gdrdrv-2.6/gdrdrv.c`、`/usr/src/nvidia-595.91.07/nvidia/nv-p2p.c` 与官方开源驱动 `NVIDIA/open-gpu-kernel-modules`（`src/nvidia/src/kernel/gpu/bus/p2p.c`）逐行核实：`gdrdrv` 在 persistent 模式下调 `nvidia_p2p_get_pages_persistent` → `RmP2PGetInfoWithoutToken`，后者用 `osGetCurrentProcess()` 取当前进程 PID，只搜索当前进程在 `ThirdPartyP2P->pAddressRangeTree` 中注册的显存；找不到返回 `NV_ERR_OBJECT_NOT_FOUND`，被 `nv-p2p.c` 的 `nvidia_p2p_map_status` 映射为 `-EINVAL`（22）【源代码】。
  - **路线决定（2026-11-30 用户已明确拍板）**：**不走 `engine_driven` 路线，坚持走 `lmcache_driven` 路线**（与 LMCache CUDA 默认路线和 `LMCache-Layerwise` 插件路线一致）。在当前原版 CUDA <= 13.2 驱动与原版 `gdrdrv 2.6` 上，`lmcache server` 独立进程无法直接跨进程映射 vLLM worker 的显存，因此下一步在 `lmcache_driven` 路线上重点攻关“修改 GPUDirect RDMA / `gdrdrv` 源码绕过跨进程限制”（以及跟踪未来 CUDA 13.3+ 原生 `dma-buf mmap()`）【实测；用户决策】。
  - **`[DONE]` 调研 LMCache 现有 `engine_driven` SHM 路径并起草架构设计**（2026-11-30，完整文档见 `/home/pese/qiuyu/lmcache-upstream/engine-driven-shm-dsa-layerwise-design.zh-CN.md`）【源代码】：
    - 源码确认原生 `engine_driven` SHM 在 CUDA + vLLM 上已有完整实现（需服务端同时设 `--supported-transfer-mode engine_driven --no-l1-use-lazy --shm-name <name>`，vLLM 侧设 `LMCACHE_MP_TRANSFER_MODE=engine_driven` 或 `lmcache.mp.mp_transfer_mode`），底层靠 GPU SM 经 CUDA UVA 直接读写锁页 SHM（1 次拷贝），但存在 8 项限制（单 L1 无多 NUMA 分池、`1+TP` 次冗余 `cudaHostRegister`、同步 chunk-wise 读取、2LTD 非按层布局、`LMCache-Layerwise` 插件拒绝 `engine_driven`、未接通 PR #4264 `FillTracker` 跨进程水位等）。
    - 已起草 worker 侧“同进程 GDRCopy + 本地 C++ 异步逐层 Intel DSA + 共享内存原子水位表（`ShmFillProgressTable`）对接 PR #4264 QAT 压缩三级流水”的 4 阶段架构设计。
  - **`[DONE]` Phase 0 端到端实测验证原生 `engine_driven` SHM 在 CUDA + vLLM 上跑通**（2026-11-30，`20261130-030542-qwen3-32b-engine-driven-shm-phase0-tp2`，`-chunkfix` 镜像，Qwen3-32B TP=2，GPU 0、1，`L1=32 GB`、`chunk=256`）【实测】：
    - 服务端打印 `Using shm engine-driven transfer strategy` 并生成 32 GB `/dev/shm/lmcache_l1_pool_phase0_qwen3_32b_tp2`；两个 TP worker 均打印 `AsyncEngineDrivenTransferContext`、`EngineDrivenContextShm`、`SHM pinned=True`（锁页各耗时约 3.2 秒）、`mode=SHM`，两端零警告、零 inline 退化。
    - 3 篇长文档（合计 28,373 token）冷轮写入后 `POST /reset_prefix_cache` 清空 vLLM GPU 缓存，热轮 `vllm:prefix_cache_hits_total = 0`、`lmcache_mp_lookup_hit_tokens_total = 28,160`（100% 命中）、`lmcache_mp_l1_read_chunks_total = 220`；热轮 3 篇读取耗时 `0.104s / 0.072s / 0.069s`，生成 400 token 均通顺无乱码（冷热公共前缀 94 / 448 / 351 字符）。
    - 实测发现运维坑：管道壳 `lmcache server ... | tee ...` 被 `docker stop` 时不触发 `shm_unlink`，会残留 root 权限的 `/dev/shm/lmcache_l1_pool_*` 文件（已清理干净）。
  - **`[DONE]` Phase 0 性能摸底：TP=8 32k 原生 `engine_driven` SHM 压测**（2026-11-30，`20261130-032106-qwen3-32b-tp8-32k-engine-driven-shm`，`-chunkfix` 镜像，Qwen3-32B TP=8，`L1=280 GB`、`chunk=256`，与前期 `lmcache-perchunk-kernel` / `lmcache-layerwise-b4` / `kvshrink-nozip-dsa` 完全同条件）【实测】：
    - 8 个 TP worker 均走 `mode=SHM` 且 `SHM pinned=True`（零 inline 退化），外部缓存累计命中 12,281,856 token；并发 `1 / 8 / 16 / 32 / 48` 平均 TTFT 为 **320.22 / 1,141.65 / 2,233.34 / 3,890.27 / 6,600.56 ms**（P50 为 **311.54 / 1,223.53 / 2,558.99 / 4,756.36 / 7,514.23 ms**），显著慢于 `lmcache-perchunk-kernel`（217.15 / 578.92 / 921.92 / 1,421.96 / 1,994.80 ms）和 `lmcache-layerwise-b4`（230.72 / 642.65 / 1,129.16 / 2,034.00 / 2,784.26 ms）。
    - 根因定位：(1) 原生 `AsyncEngineDrivenTransferContext`（Intel XPU 团队 Tony Lin 的 PR #3808）仅异步化 store、刻意将 retrieve 保留为在 vLLM worker 主线程同步阻塞（源码注释 `# TODO: async retrieve path TBD, but benefit might be very limited`），高并发下 48 个请求在主线程串行排队；(2) 单次 32k 读取在 `Prefetch` 到进入拷贝之间多花 87–99 ms（双倍阻塞 RPC + 服务端为 992 个 chunk 构造 Python dict + worker 每次重复格式探测刷屏日志），且 GPU SM 直读 SHM（30–42 ms）慢于 `lmcache-perchunk-kernel`（12–16 ms）；(3) 未做层间 prefill 与 load 的 overlap；(4) `1+8` 次 280 GB `cudaHostRegister` 额外耗时约 3 分钟【实测；源代码】。
  - **此前已有结论**：TP=8 32k 实测证明 `kvshrink-nozip-dsa` 在全并发档位平均与 P50 TTFT 全面领先 `lmcache-layerwise-b4`【实测】；当前 LMCache MP 在 CUDA 上默认走 `lmcache_driven`，`LMCache-Layerwise` 插件强制要求 `lmcache_driven`【源代码】；LMCache 主仓库 11-17 新增 `DMAEngine` 抽象，上游暂无任何 Intel DSA 相关 issue/PR【原文：PR 进度文档】。
- **尚未调研清楚的点 `[TODO]`**：
  - **`[TODO]`（2026-11-30 新增，单开交接文档 `HANDOFF-20261130-gdrcopy-cross-proc-bypass.zh-CN.md`）调研能否通过修改 GPUDirect RDMA / `gdrdrv` 源码来绕过 `gdr_pin_buffer` 和 `gdr_map` 不支持跨进程的限制**：
    - 重点评估路线 1：仅修改开源的 `gdrdrv` 内核模块（`/usr/src/gdrdrv-2.6/gdrdrv.c`），采用“vLLM worker 本进程调 `gdr_pin_buffer` 拿到内核 BAR1 物理页表 → 经 Unix socket `SCM_RIGHTS` 把 fd 传给 `lmcache server` → 放宽 `gdrdrv_mmap`（第 1604 行）和相关 `ioctl`（第 1377 行）里的 `gdrdrv_check_same_process` 校验，由 `lmcache server` 调 `mmap()` 将同一组 BAR1 物理页映射进 `lmcache server` 虚拟地址空间供 Intel DSA 使用”，同时核查 persistent mapping 释放时的 PID 限制、进程崩溃时的 VMA/页表安全回收、Intel DSA SVA 跨进程访问正确性、安全边界与客户机部署定制内核模块的代价。
    - 顺带评估路线 2（修改本机 `/usr/src/nvidia-595.91.07/nvidia/nv-dmabuf.c` 的 `allow_mmap`/`can_mmap`）与路线 3（修改 `NVIDIA/open-gpu-kernel-modules` 的 `p2p.c` / `NV503C_CTRL_CMD_REGISTER_PID`）。
  - **核查 PR #4264 IAXL QAT 并发锁（`pipeline mutex`）**：确认单进程 `lmcache server` 服务 8 个 rank 解压时的吞吐瓶颈，决定采用单 server 多 IAXL 上下文还是按 NUMA 部署多 `lmcache server`。
  - **远期可选观察**：若未来升级至支持 `CU_DEVICE_ATTRIBUTE_DMA_BUF_MMAP_SUPPORTED` 的 CUDA 13.3+ 驱动，复测 `probe_vmm_dmabuf.py` 中的 `D2`/`D4` 用例确认跨进程 `dma-buf mmap()` 是否放行。

---

### 6. [TODO] 同事压缩 PR #4264 的“单个大 `object` 里套分组压缩容器 + `FillTracker` 边解压边读”性能怎么样、会不会好

- **问题背景**：同事在硬件压缩 PR（LMCache #4264）里放弃了在 L1 内直接压缩，沿用 LMCache“L1 只存未压缩 KV、serde 只挂在 L2 外面”的设计，新增 `dram` L2 存压缩后的 `bytes`，在单个大 `object` 内切分 `num_groups` 个压缩分组，并结合 `FillTracker` 与插件 main 分支的 `pipelined_load` 做边解压边拷【原文：PR 进度文档、技术问答文档】。需要评估这套方案在真实长上下文和高并发下的性能上限与瓶颈。
- **已有浅层结果（纯源码阅读与架构分析，尚未实测）**：
  - 低并发、大 chunk（256）、纯内存 `dram` L2 下，分组流水解压理论上能把大部分解压时间藏进 GPU 计算时间，优于整块解压完再拷【源代码推断】。
  - 但已识别出 5 个高风险性能瓶颈：
    1. **全 chunk 强对齐木桶效应**：插件 main 分支的 `transfer_kv_layerwise` 在提交每一批层之前，执行 `for fill in fills: fill.wait(batch.run_offset + batch.run_bytes)`，要求整条请求全部 chunk 的该层组全部解压完才能开拷，任意 1 个 chunk 慢尾都会卡住整批层【源代码：插件 main 分支 `object_group_transfer.py`；源代码推断】。此外，PR #4264 后台解压线程是“跨 chunk 优先解第 0 组”还是“解完 1 个 chunk 全部 16 组再解下一个 chunk”尚未核查源码【不确定】。
    **`[TODO]`（2026-11-30 新增）调研同事 QAT 压缩 PR（LMCache #4264）里的全部修改能否放进 `LMCache-Layerwise` 插件仓库，而不往 LMCache 主分支提 PR**：
    - 逐个文件拆解 PR #4264 改动的 34 个文件，区分哪些属于可外部注册的模块（如 `DramL2Adapter`、`accel_kv_compress` serde、`IaxlBackend`、`blocked.py`），哪些侵入了 LMCache 主仓库核心类（`StorageManager`、`PrefetchController`、`EvictionController`、`SerdeL2AdapterWrapper`、`fs_l2_adapter.py`、`config.py`、`dram_partition.py`、`pending_fill.py`）。
    - 评估哪些核心改动可以用 LMCache 现有插件/注册/子类覆盖机制绕开，哪些必须保留最小通用扩展点（或完全无法外移），给出“零改动 LMCache 主分支”与“极小通用钩子 + 主体放 `LMCache-Layerwise`”的可行性结论。
  - 2. **强制开启 `enqueue_per_batch=True` 放大 GIL 争抢**：插件检测到 `FillTracker` 后会强制设 `enqueue_per_batch=True`，每批层单独做一次 C++ 调用并进出 Python 发 ZMQ `Frame`，每批多一次单进程 Python GIL 释放与争抢点【源代码：插件 main 分支 `object_group_transfer.py`；原文：插件中文设计文档 4.4 节与 10 节】。
    3. **未压缩 L1 内存占用远高于 KVShrink `ScratchPool`**：预取开始前必须在 L1 一次性分配整条请求全部 chunk 的全部 64 层未压缩 `MemoryObj` 且直到全部 64 层拷完才释放（PR #4264 默认从总内存预算里切走 30% 给 L1），高并发长上下文下容易把未压缩中转区打满，吃掉 QAT 压缩省出来的内存红利【原文：PR 进度文档 3.1 节、技术问答文档 5.4 节；源代码推断】。
    4. **存储路径额外 CPU 内存拷贝**：写 `dram` L2 时先压缩进线程临时缓冲，再拷成刚好大小的 Python `bytes` 放进 `OrderedDict`【原文：PR 进度文档 5.13 节】。
    5. **当前接口未对齐、还跑不起来**：PR #4264 调用 IAXL 的 `zip_max_block_size`、`zip_compress_into`、`zip_decompress_into`，而 IAXL 主分支只有 `compress_tensors` 和 `decompress_tensors`【原文：PR 进度文档 3.4 节】。
- **尚未调研清楚的点**：
  - 核查 PR #4264 后台解压队列的分组调度顺序（按层组优先还是按 chunk 优先）。
  - 对齐 IAXL 接口后，在长上下文和高并发下实测 PR #4264 + 插件流水解压的 TTFT、QAT 吞吐和 L1 内存水位，直接与 KVShrink 的 QAT + DSA 逐层流水线对比。

---

## 二、已讨论的其他待跟进与遗留事项

### 7. [部分 DONE] TP=8 32k benchmark 的遗留实验与数据核查
- **`[DONE]` 补跑 `lmcache-layerwise-b1`**：2026-11-27 已跑通（`20261127-025726-qwen3-32b-tp8-32k-b1`），并发 1 / 8 / 16 / 32 / 48 平均 TTFT 为 336.05 / 1,199.81 / 2,188.30 / 4,168.50 / 6,816.56 ms【实测】。
- **`[DONE]` 补跑 `lmcache-perchunk` 强制 `kernel` 路径对照**：2026-11-27 已跑通（`20261127-024024-qwen3-32b-tp8-32k-kernel-b1`），并发 1 / 8 / 16 / 32 / 48 平均 TTFT 为 217.15 / 578.92 / 921.92 / 1,421.96 / 1,994.80 ms【实测】。
- **`[DONE]` 脚本与环境修复**：`bench_layerwise_memcpy_tp8.sh` 的 `stop_lmcache` 已改为循环重试 `docker rm -f` 直到容器删净（超时 300 秒告警不中断后续配置），并在 `b1` 实测中验证 25 秒正常清理完成；残留的旧容器 `qwen3-32b-tp8-lmcache-server` 已删除【实测】。
- **`[TODO]` 排查 `kvshrink-nozip-dsa` 高并发下 P95 高于 `lmcache-layerwise-b4` 的原因**：TP=8 32k 并发 16 / 32 / 48 下，`kvshrink-nozip-dsa` 的平均 TTFT 和 P50 TTFT 均明显优于 `lmcache-layerwise-b4`，但 P95 TTFT 更高（并发 48 为 6,261 ms 对 4,812 ms）【实测：TP=8 32k 汇总报告】。初步猜测与 KVShrink 动态异步加载策略（并发 7 以上先等前 16 层）有关，尚未查日志确认【推断（未验证）】。
- **`[TODO]` 输出正确性与重复性**：TP=8 32k 实测尚未做命中前后输出正确性校验，且每组合仅跑 1 次【原文：11-27 交接文档】。

### 8. [TODO] chunk 16 下 `lmcache-layerwise` 变慢的细粒度拆解
- 本机 TP=2 10k 下 `lmcache-layerwise` 从 chunk 256 的 83.56 ms 恶化到 chunk 16 的 176.93 ms，服务端 `retrieve` 耗时 82–95 ms，尚未开 `LMCACHE_LAYERWISE_DEBUG=1` 拆出 Python 组装、C++ `cudaMemcpyAsync` 提交、kernel 启动和 vLLM 阻塞各自占多少【原文：交接文档；实测日志】。

### 9. [TODO] 高端 GPU（H200 / B200 / B300）上的影响验证
- 当前架构分析认为更高端的 GPU 会**加剧**而不是掩盖 `lmcache-layerwise` 的 `cudaMemcpyAsync` 和 `kernel` 路径问题（forward 变快使重叠窗口变窄、高并发高 TP 放大单进程 Python GIL 争抢、SM 更贵、FlashInfer HND / FP8 KV 进一步缩小单块大小并阻断 `direct` 路径）【推断（未验证）】。目前尚未在 B300 上实测验证。

### 10. [部分 DONE] 混合架构模型（Qwen3.8-27B、GLM-5.3-Flash、DeepSeek-V4）的逐层加载评估
- **`[DONE]` 本机 Qwen3.8-27B TP=2 GPU 实测验证**（2026-11-27，`20261127-051031-qwen38-27b-hybrid-tp2`，`-chunkfix` 镜像 vLLM 0.33.0，`--chunk-size 832 --separate-object-groups`，vLLM `--enable-prefix-caching --mamba-cache-mode align --max-num-batched-tokens 1663`）【实测】：
  - **`lmcache-perchunk` 支持**：正常启动，命中轮 vLLM 自身缓存命中 0、LMCache 外部命中 28,288 token，3 篇文档输出通顺无乱码（与冷轮相同开头 281 / 922 / 1477 字符，doc2 全文一致）。
  - **`lmcache-layerwise`（`batch_layers=4`）不支持**：能启动并命中 28,288 token，但**命中轮输出完全损坏**（doc0 乱码 22 token、doc1 和 doc2 仅生成 1 token 输出空串，与冷轮相同开头 0 / 0 / 0）。
  - **根因查明**：扫描镜像内 vLLM 0.33 源码与本次 `vllm.log` 确认，Qwen3.8-27B 的 48 层 GDN 线性注意力层（`qwen_gdn_linear_attn.py`）完全没有调用 `wait_for_layer_load`，仅 16 层全注意力层调用了 `wait_for_layer_load`（日志 `layerwise-wait: 16 call(s)`）；暖机阶段第 3 层全注意力层触发了插件的 `_gate_verified = True`，导致后续命中请求进入 forward 后第 0–2 层 GDN 不等状态拷入显存就直接读取脏显存【实测日志；源代码】。
- **`[TODO]` 后续事项**：若要在混合架构模型上用逐层加载，需先给 vLLM 的 GDN / Mamba 线性注意力层补齐 `wait_for_layer_load`（类似 DeepSeek-V4 的 vLLM PR #56762）；同时需解决开 `--separate-object-groups` 后仅最后一个对象组能按层重叠的限制【原文：PR 进度文档、LMCache-Layerwise 中文设计文档】。GLM-5.3-Flash 和 DeepSeek-V4 尚未实测。

### 11. [部分 DONE] 上游合入进度与本地工程清理项
- **`[DONE]` 删除未打补丁旧镜像**：`qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101`（ID `59051044dc7a`）已于 2026-11-27 删除，保留 `-chunkfix` 镜像（ID `5ad4a77cebb2`）【实测】。
- **`[TODO]` LMCache 上游合入卡点**：PR #6197（kernel 模板参数）和 PR #5806（随 wheel 发布头文件与 C 函数表）仍在审核，合并前插件无法安装到官方 LMCache【原文：PR 进度文档】。
- **`[TODO]` IAXL 与 LMCache 压缩接口对齐**：需与 zxue2、Yang Bin 确认由 LMCache #4264 改用 IAXL main 的 `compress_tensors` / `decompress_tensors`，还是由 IAXL 补齐 `zip_max_block_size` / `zip_compress_into` / `zip_decompress_into`【原文：PR 进度文档】。
- **`[TODO]` 高并发动态异步加载策略**：KVShrink 按在途请求数动态切换“先异步加载前 N 层再进 forward”的能力，在 LMCache 上游和插件中均尚无对应设计【原文：PR 进度文档】。
- **`[TODO]` 沟通与本地杂项（均待确认）**：是否告知同事 zxue2 多卡运行必须设 `--max-gpu-workers >= TP`；是否删除 11-26 被叫停的 `chunk256-kernel-path` 结果目录与控制台日志、`bench_issue5729.sh` 里未经批准的 `LMCACHE_COPY_PATH=kernel` 分支；修复 `run_layerwise_pilot.sh` 把连续空格误报为 `REPEATED-CHAR` 的检查逻辑【原文：交接文档】。

---

## 二（续）、`lmcache-layerwise-dsa` 全并发超过 `lmcache-perchunk-kernel` 攻关顺序（2026-12-02 新增）

目标：在 `LMCache` 主干 0 修改、`vLLM` 0 修改、仅改造 `LMCache-Layerwise` 插件（配合 `gdrdrv_xproc.ko` 跨进程 BAR1 + Intel DSA）的前提下，让 `lmcache-layerwise-dsa` 在 `Qwen3-32B` TP=8 32k 场景的 `1 / 8 / 16 / 32 / 48` 全部并发档位上均超过 `lmcache-perchunk-kernel`。暂不考虑服务器机房硬件改线。

### 12. [DONE]（顺序 1）查清并彻底解决 `lmcache-layerwise-dsa-*-numa` 性能反而低于 `*-unpinned` 的根因
- **专题排查文档**：`/home/pese/qiuyu/lmcache-upstream/numa-regression-investigation.zh-CN.md`。
- **实测根因与最终定案（2026-12-03 收口）**【实测；源代码】：
  1. **双 NUMA L1 内存池（`numa0 140 GB` + `numa1 140 GB` + `NumaByRankWritePolicy`）本身是 100% 正收益**：现场 `/proc/<pid>/numa_maps` 证实物理页 100% 本地绑定；2×2 单变量消融（`20261202-081925-qwen3-32b-tp8-32k-numa-2x2`）证明 `groupB-dual-unpinned` 在 `inflight=1 / 16 / 48` 全部优于单池 `groupA-single-unpinned`。
  2. **此前 `*-numa` 反向变慢的真正主因是 `dsa_pin_affinity_threads=true`**：`Probe B` 证实 Intel DSA 硬件对提交线程所在 CPU Socket 敏感度为 `0%`；但在单进程 Python `lmcache server` 里强行把 8 条共享唯一一把 Python GIL 的服务线程 4+4 跨 Socket 硬拆绑核，触发跨 Socket 走 Intel UPI 争抢 Python GIL 的高额开销（`groupD-dual-pinned` 在 `inflight=1` 慢 `+6.1 ms`、`inflight=48` 慢 `+249 ms`）。
  3. **PCIe Switch 队列配对消融（`20261202-094850-qwen3-32b-tp8-32k-dual-l1-switch-ablation`）证明“同 Switch 2 快 / 2 慢成对顺序分配”优于“每 Switch 1 快 1 慢”**：TP=8 同步受木桶效应制约，1 快 1 慢会让快 DSA 挤占同 Switch 的短板慢 DSA（短板 H2D 拖慢至 `75–77 ms`、P95 `91–95 ms`）；2 慢同 Switch 互不挤压，短板 H2D 缩短至 `68–71 ms`（P95 `73–77 ms`）。
  4. **当前单进程最优定案已落代码并过全套单测**：`GPU ↔ Intel DSA` 同 NUMA 且按 PCIe Switch 成对顺序确定性分配（`build_numa_ordered_wq_plan`，与 `KVShrink` 一致且不随到达顺序漂移）+ 双 NUMA L1 内存池（`numa0`/`numa1`）+ `dsa_pin_affinity_threads=false`（`b4` 并发 1 达 `179.46 ms`，并发 48 较 `b4-numa` 快 `653 ms`、较 `b4-unpinned` 快 `298 ms`）。

### 13. [DONE]（顺序 2）设计并实现 `LMCache-Layerwise` 高并发动态同步/异步加载与服务端四级优先级队列（消除同步加载护航阻塞）
- **专题设计文档**：`/home/pese/qiuyu/lmcache-upstream/layerwise-dynamic-async-load-design.zh-CN.md`。
- **实施与实测收口（2026-12-03 至 2026-12-04）**【源代码；实测】：
  1. **三阶段全部完成且零修改 `LMCache` 主干与 `vLLM 0.33.0`**：第 1 步（并发阈值切同步/异步等全 64 层）、第 2 步（客户端二维规则 `lmcache.layerwise.async_load_layers_dynamic_map="0-3:0,4-6:8,7-:16"` 按层早启 + 中途取消延迟放块保护）、第 3 步（服务端纯 C++ 四级优先级 `DsaPriorityQueue` `P0` 层间交错 > `P1` 逐请求 FIFO > `P2` 待提权 > `P3` 写缓存 + 非阻塞 RPC 解耦与 200 ms 丢帧兜底轮询），容器内 `156/156` 非 GPU 单测 + `4/4` C++ CPU 单测全过，同一套代码通过运行时配置开关可独立消融全部 4 档。
  2. **TP=8 32k 实测已全面超越 `lmcache-perchunk-kernel` 与 `kvshrink-nozip-dsa`**（`20261203-095330` `b4` 与 `20261204-015833` `b1`，全程 0 报错、0 乱码、`gdrdrv_xproc` refcount=0）：
     - `lmcache-layerwise-dsa-b4-step2-early-promote` 并发 `1/8/16/32/48` 平均 TTFT 为 **`182.24 / 440.88 / 651.07 / 1306.00 / 1952.74 ms`**（相对 `lmcache-perchunk-kernel` 分别快 `-16.1% / -23.8% / -29.4% / -8.2% / -2.1%`）；
     - `lmcache-layerwise-dsa-b4-step3-priority-queue` 并发 `1/8/16/32/48` 平均 TTFT 为 **`183.10 / 440.44 / 739.06 / 1322.77 / 1721.56 ms`**（快 **`-15.7% / -23.9% / -19.8% / -7.0% / -13.7%`**），且在全部 5 档并发的 P95 尾延迟（快 `-17.1%` 至 `-42.7%`）、输出吞吐（并发 48 达 `578.7 tok/s`，`+12.1%`）与端到端延迟上均排第一；
     - 同条件 `batch_layers=1` 在并发 1 略快 `3–7 ms`（`178.56–182.04 ms`），但中高并发（16/32/48）因 4 倍 ZMQ 帧与控制面开销慢于 `batch_layers=4` 约 `52–260 ms`，故 `batch_layers=4` 为 TP=8 32k 更优默认配置。

### 14. [TODO]（顺序 3）调研并实现 C++ Intel DSA 相邻连续 `8 KiB` KV block 合并为 `16 KiB / 32 KiB / 64 KiB` 描述符
- **问题背景**：在双路 `Xeon 6767P`（`h8263-6000d` 与 `L20x8`）上，4 颗位于 I/O Die 1 的 Intel DSA（`dsa4/6/12/14`）向 I/O Die 0 的 GPU BAR1 发起 `8 KiB` 小块 H2D 时受跨 I/O Die 写通路限制，TP=8 并发下仅 `15.6–15.9 GB/s`（对比 I/O Die 0 的 `21.0–21.3 GB/s`），拖慢高并发第 1 波突发 `wave1` TTFT（详见专题报告 `xeon6767p-dsa-gpu-iodie-mismatch.zh-CN.md`）【实测】。
- **软件绕过思路**：原版 `IAXL tensor_xfer` TP=8 实测显示，只要单条 Intel DSA 描述符块大小从 `8 KiB` 增大到 `16 KiB`，I/O Die 1 的 4 颗慢 DSA 并发 H2D 带宽立即从 `15.6–15.9 GB/s` 跃升至 `20.6–21.3 GB/s`（几乎追平 I/O Die 0 与 Broadcom PCIe Switch 2:1 上限 `21.6–21.9 GB/s`）【实测】。
- **待查证与实现内容**：在 `LMCache` L1 缓冲区里同一 chunk 内的 16 个 block 本身地址连续；需先核查真实 `vLLM` 为 32k 请求分配的显存物理 `block_id` 序列存在多少相邻连续段（如连续 2/4/8 个 block），若连续比例高，则在 `LMCache-Layerwise` 的 C++ Intel DSA 描述符提交循环里，将同一 chunk 内源地址连续且目标显存 `block_id` 连续的相邻 `8 KiB` block 合并成单条 `16 KiB / 32 KiB / 64 KiB` 描述符，在不改服务器硬件的前提下把 I/O Die 1 慢 DSA 从约 `15 GB/s` 拉升至约 `21 GB/s`【实测推断；不确定】。

---

## 三、相关文件绝对路径索引HANDOFF-20261127-bench-b1-fix.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/HANDOFF-20261130-gdrcopy-cross-proc-bypass.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/engine-driven-shm-dsa-layerwise-design.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/kvshrink-upstream-pr-status.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image-build.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/lmcache-tech-qa.zh-CN.md

实测汇总与脚本:
/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261127-051031-qwen38-27b-hybrid-tp2/console.log
/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261127-052659-gdrcopy-cuda-ipc-probe/summary.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261130-023617-gdrcopy-vmm-dmabuf-probe/summary.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261130-030542-qwen3-32b-engine-driven-shm-phase0-tp2/engine-driven-shm/requests/summary.json
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261130-032106-qwen3-32b-tp8-32k-engine-driven-shm/summary.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image-build.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/lmcache-tech-qa.zh-CN.md

实测汇总与脚本:
/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261127-051031-qwen38-27b-hybrid-tp2/console.log
/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261127-052659-gdrcopy-cuda-ipc-probe/summary.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261130-023617-gdrcopy-vmm-dmabuf-probe/summary.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261130-030542-qwen3-32b-engine-driven-shm-phase0-tp2/engine-driven-shm/requests/summary.json
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261126-093835-qwen3-32b-tp8-32k-layerwise-memcpy/report.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261126-093835-qwen3-32b-tp8-32k-layerwise-memcpy/summary.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261127-024024-qwen3-32b-tp8-32k-kernel-b1/summary.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261127-025726-qwen3-32b-tp8-32k-b1/summary.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench_layerwise_memcpy_tp8.sh
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench_scatter_kernel.py
/home/pese/qiuyu/lmcache-upstream/layerwise-image/run_layerwise_pilot.sh

参考设计文档:
/home/pese/qiuyu/LMCache_v0.5.6/docs/design/v1/multiprocess/lmcache_driven_transfer_copy_paths-CN.md
/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise/docs/design-CN.md
/home/pese/qiuyu/intel-accel-for-llm-1119/doc/design/kvshrink.md
/home/pese/qiuyu/intel-accel-for-llm-1119/doc/design/iaxl.md

2026-12-02 新增专题文档与实测目录:
/home/pese/qiuyu/lmcache-upstream/gdrcopy-cross-proc-bypass-design.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/xeon6767p-dsa-gpu-iodie-mismatch.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/numa-regression-investigation.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/layerwise-dynamic-async-load-design.zh-CN.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261202-034151-qwen3-32b-tp8-32k-dsa-numa/summary.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261202-094850-qwen3-32b-tp8-32k-dual-l1-switch-ablation/summary.md
```
