# LMCache `engine_driven` SHM 路径调研与 Worker 侧逐层加载 + Intel DSA + QAT 架构设计

- 记录时间：2026-11-30
- 源码核查基准：
  - LMCache 上游主仓库本地克隆：`/home/pese/qiuyu/lmcache-upstream/LMCache`（`dev` 分支 commit `2a5d026c`，2026-11-23；同事硬件压缩分支 `pr-4264` commit `1817645a`，2026-11-12）
  - 本机实测镜像内置 LMCache 源码：`/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030`（2026-10-30）
  - LMCache-Layerwise 插件本地克隆：`/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise`（`main` 分支 `0f9f1fd`，2026-11-11）
  - IAXL / KVShrink 本地仓库：`/home/pese/qiuyu/intel-accel-for-llm-1119`
- 来源标签约定：
  - `【源代码】`：直接核查到的代码实现与具体文件位置。
  - `【原文】`：直接核查到的设计文档或官方说明原文。
  - `【实测】`：本机实际运行获得的数据或环境信息。
  - `【源代码推断】`：基于源码推演出的运行行为或约束（注明尚未在完整 vLLM 集群上端到端实跑）。
  - `【设计提案】`：本文提出的改造设计，尚未编写代码实现。

---

## 第一部分：LMCache 现有 `engine_driven` SHM 路径现状与 CUDA + vLLM 可行性核查

### 1.1 总结结论

1. **代码层面已经完整实现 CUDA + vLLM 的 `engine_driven` SHM 路径**【源代码：`LMCache/lmcache/v1/client/worker_transfer.py`、`async_engine_driven.py`、`shm.py`、`native_block_transfer.py`、`csrc/cuda/mem_alloc.cpp`、`engine_driven_transfer.py`、`server_transfer.py`、`tests/v1/multiprocess/test_engine_driven_device_dispatch.py`】：
   - 不论是最新上游 `LMCache`（11-23），还是本机已构建的 `-chunkfix` 镜像内置的 `LMCache-pr5806-1030`（10-30），均已包含 `EngineDrivenTransferModule`、`ShmTransferStrategy`、`EngineDrivenContextShm`、`AsyncEngineDrivenTransferContext`、多 KV 组（hybrid 模型）支持以及 CUDA 版本的 `alloc_shm_pinned_ptr` 与 `transfer_with_address_kernel`【源代码】。
   - 上游单元测试 `test_cuda_kv_roundtrips_through_registered_host_memory` 专门验证了在 CUDA 显卡上对 `mmap` + `cudaHostRegister` 锁页内存做 `gather_paged_kv_to_cpu` 与 `scatter_cpu_to_paged_kv` 往返读写【源代码：`tests/v1/multiprocess/test_engine_driven_device_dispatch.py`】。
   - **Phase 0 端到端实测通过（2026-11-30，`20261130-030542-qwen3-32b-engine-driven-shm-phase0-tp2`）**：使用本机 `-chunkfix` 镜像（vLLM 0.33.0 + LMCache 10-30）在 GPU 0、1 上实跑 Qwen3-32B TP=2（`L1=32 GB`、`chunk_size=256`、`--no-l1-use-lazy --shm-name phase0_qwen3_32b_tp2 --supported-transfer-mode engine_driven`、vLLM 侧 `lmcache.mp.mp_transfer_mode=engine_driven`）：
     - 日志确认服务端启用 `Using shm engine-driven transfer strategy`，宿主机 `/dev/shm` 生成 32 GB 文件 `/dev/shm/lmcache_l1_pool_phase0_qwen3_32b_tp2`，两个 vLLM worker 均走 `AsyncEngineDrivenTransferContext` + `EngineDrivenContextShm` + `SHM pinned=True`（32 GB 锁页各耗时约 3.2 秒），两端零警告、零 inline 退化【实测】；
     - 3 篇长文档（9,073 / 9,828 / 9,472 token，合计 28,373 token）冷轮写入后经 `POST /reset_prefix_cache` 清空 vLLM GPU 缓存，热轮 `vllm:prefix_cache_hits_total = 0`、`vllm:external_prefix_cache_hits_total = 28,159`、`lmcache_mp_lookup_hit_tokens_total = 28,160`（100% 命中）、`lmcache_mp_l1_read_chunks_total = 220`；3 篇热轮读取服务端耗时 `0.104s / 0.072s / 0.069s`（约 21.5–34.3 GB/s 双卡聚合），输出全部通顺无乱码（冷热公共前缀 94 / 448 / 351 字符）【实测】；
     - 同步暴露出一处容器运维细节：`bash -c "lmcache server ... | tee ..."` 停止时不会触发 `shm_unlink`，导致 32 GB root 权限文件残留在 `/dev/shm`，需要优雅传信号或通过容器清理【实测】。

2. **原生 `engine_driven` SHM 在 CUDA 上的真实搬运机制（关键发现）**：
   - 在 `lmcache_driven` 路径里，`lmcache server` 要么调 `cudaMemcpyBatchAsync`（`direct` 路径，占 GPU 拷贝引擎 CE），要么调 `cudaMemcpyAsync` 先拷进 GPU 临时缓冲区再用 CUDA kernel 分散写（`kernel` 路径，2 次拷贝，同时占 CE 和 SM）【源代码：`object_group_transfer/dispatch.py`、`csrc/cuda/mp_mem_kernels.cu`】。
   - 在原生 `engine_driven` SHM 路径里，`lmcache server` 直接把 L1 内存池建在 Linux POSIX 共享内存文件 `/dev/shm/lmcache_l1_pool_<name>` 中；每个 vLLM worker 进程打开并 `mmap` 同一个共享内存文件，再调 `cudaHostRegister` 将整块共享内存注册为本进程的 CUDA 锁页内存【源代码：`csrc/cuda/mem_alloc.cpp`、`client/transfer_context/shm.py`】。
   - 执行拷贝时，vLLM worker 调用 `gather_paged_kv_to_cpu` / `scatter_cpu_to_paged_kv` → `transfer_with_address_kernel` → 编译好的 CUDA kernel `multi_layer_block_kv_transfer`，**把 CPU 共享内存里的锁页虚拟地址直接传给 GPU kernel**（每次 kernel 启动最多处理 4 个 chunk）【源代码：`platform/native_block_transfer.py`、`csrc/cuda/mp_mem_kernels.cu`】。
   - 这意味着原生 `engine_driven` SHM 在 CUDA 上靠 **GPU SM 线程通过统一虚拟寻址（CUDA UVA）跨 PCIe 直接读写主机共享内存**（总计仅 1 次拷贝，不需要 GPU 临时缓冲区，也不调 `cudaMemcpyAsync`，但读写全程占用 GPU SM 计算核心）【源代码】。

---

### 1.2 在 CUDA + vLLM 上启用原生 `engine_driven` SHM 必须同时满足的启动参数

因为 CUDA 设备的默认传输模式是 `lmcache_driven`，且 `lmcache server` 默认开启懒分配并关闭共享内存，**必须在服务端和 vLLM 侧同时显式打开以下 4 项参数，缺一项都会报错或静默退化成慢速 `inline`（4 次拷贝 + MessagePack 序列化）**【源代码：`multiprocess/config.py`、`multiprocess/server.py`、`integration/vllm/vllm_multi_process_adapter.py`】：

| 配置所在侧 | 必填参数或环境变量 | 默认值 | 不设置时的后果 | 代码依据 |
| --- | --- | --- | --- | --- |
| `lmcache server` 命令行 | `--supported-transfer-mode engine_driven`（或 `auto`） | `lmcache_driven` | `EngineDrivenTransferModule` 不加载，vLLM worker 注册失败 | `modules/engine_driven_transfer.py` 第 92–97 行 |
| `lmcache server` 命令行 | `--no-l1-use-lazy` | 开启懒分配（`--l1-use-lazy`） | `server.py` 打印警告并禁用 SHM，退化为 `inline` 传输 | `multiprocess/server.py` 第 398–409 行；`distributed/config.py` 第 545 行 |
| `lmcache server` 命令行 | `--shm-name <自定义名称>` | `""`（空串） | 禁用 SHM，退化为 `inline` 传输；传名后自动补前缀 `lmcache_l1_pool_` | `multiprocess/config.py` 第 576–586 行；`multiprocess/engine_context.py` 第 671–676 行 |
| vLLM 侧（任选其一） | `kv_connector_extra_config` 里设 `"lmcache.mp.mp_transfer_mode": "engine_driven"`，或环境变量 `LMCACHE_MP_TRANSFER_MODE=engine_driven` | `auto`（CUDA 上解析为 `lmcache_driven`） | vLLM worker 仍走 `lmcache_driven` 路径，无法对接 `engine_driven` 服务端 | `integration/vllm/vllm_multi_process_adapter.py` 第 139、1353–1369 行；`client/worker_transfer.py` 第 65、133–145 行 |

**表列说明**：
- `配置所在侧`：参数生效的进程（独立缓存服务端 `lmcache server` 或推理引擎 `vLLM`）。
- `必填参数或环境变量`：启用 `engine_driven` SHM 必须传入的命令行参数或环境变量。
- `默认值`：不显式传入时 LMCache 的默认行为。
- `不设置时的后果`：省略该项时实际会触发的错误或性能退化行为。
- `代码依据`：LMCache 上游仓库（11-23）中对应的源码文件与行号。

---

### 1.3 原生 `engine_driven` SHM 现有的 8 项前置限制与瓶颈（逐条源码核实）

| 编号 | 限制或瓶颈项 | 源码中的具体限制表现 | 对目标场景（多卡长上下文 + 逐层加载 + Intel DSA + QAT 压缩）的影响 |
| --- | --- | --- | --- |
| 1 | 必须关闭懒分配且依赖 `/dev/shm` 容量与容器共享 IPC | `distributed/config.py` 禁止 `shm_name` 与 `use_lazy=True` 共存；`server.py` 启动时检查 `/dev/shm` 剩余空间必须大于 `--l1-size-gb`，不足则静默退化为 `inline`【源代码】。本机宿主机 `/dev/shm` 为 756 GiB【实测】；Docker 容器默认 `/dev/shm` 仅 64 MB，且服务端与 vLLM 容器必须共用同一 `/dev/shm`（例如 `--ipc=host` 或共同挂载 `/dev/shm`） | 纯 L1 不压缩场景下，启动时必须一次性占满并预触页整块 `/dev/shm`；**但接入 QAT 压缩与 `DramL2Adapter` 并开启 `skip_l1` 后，L1 SHM 只需做 32–64 GB 中转池，此限制大幅缓解** |
| 2 | 禁止同时开启大页（`use_hugepages`）和 `devdax_path` | `distributed/config.py` 第 313–320 行直接抛出 `ValueError`【源代码】 | 如需 2 MiB 大页优化 TLB，后续需扩展 `alloc_shm_pinned_ptr` 使用 `hugetlbfs` 或透明大页 `MADV_HUGEPAGE` |
| 3 | 只支持单个 L1 管理器，不支持多 NUMA 分池与 `mbind` 绑定 | `MPCacheServerContext._compute_shm_pool_info()` 第 669 行写死：当 `len(l1_manager_configs) != 1` 时直接禁用 SHM；且 `csrc/cuda/mem_alloc.cpp` 的 `alloc_shm_pinned_ptr` 未调用 `mbind` 绑定 NUMA 节点【源代码】 | 在 2 NUMA（本机 8x RTX 6000D）或 4 NUMA（B300）服务器上，若整块 SHM 落在单颗 CPU 内存上，另一半 GPU 的 Intel DSA 拷贝会跨 NUMA 互联总线（UPI），降低带宽 |
| 4 | `1 + TP` 个进程重复对整块共享内存调用 `cudaHostRegister` | `lmcache server` 在 `alloc_shm_pinned_ptr` 里调用 1 次 `cudaHostRegister(ptr, L1_size, 0)`，之后每个 vLLM worker 在 `EngineDrivenContextShm._pin_shm_buffer()` 里各调用 1 次 `cudaHostRegister(ptr, L1_size, 0)`【源代码】 | TP=8、L1=280 GB 时共执行 9 次 280 GB 锁页注册，启动慢且占用驱动页表内存；**实际上 Intel DSA 通过 IOMMU SVA 寻址，不需要对共享内存做 `cudaHostRegister`** |
| 5 | Retrieve（读取加载）完全同步阻塞，不支持逐层加载 | `AsyncEngineDrivenTransferContext` 仅把 `submit_store` 改成后台线程池异步；`submit_retrieve` 在 worker 主线程上同步执行 `prepare_retrieve` → `scatter_cpu_to_paged_kv` → `synchronize_device` → `commit_retrieve`，`LMCacheMPConnector.wait_for_layer_load` 为空函数【源代码】 | 无法实现“GPU 算第 $i$ 层、后台搬第 $i+1$ 层”的重叠，长上下文 TTFT 暴露全部拷贝时间 |
| 6 | 存储对象为 2LTD 布局 `[2, L, T, D]`，非按层连续布局 | `engine_driven_transfer.py` 第 403–408 行与 `worker_transfer.py` 第 978 行固定将对象形状设为 `[2, L, T, D]`（单平面格式为 `[L, T, D]`）【源代码】 | 第 $l$ 层的 K 与 V 被其他 63 层的 K 隔开，无法按层批次独立解压和独立搬运 |
| 7 | 现有 `LMCache-Layerwise` 插件拒绝 `engine_driven` 模式 | `LMCache-Layerwise` 设计文档第 1.1 节明确写明 `LayerwiseTransferModule.create()` 启动时拒绝 `--supported-transfer-mode engine_driven`，且 `GPULayerwiseCacheContext` 拒绝非懒分配 L1 对象【原文】 | 不能直接叠加现有 `LMCache-Layerwise` 插件，需要为 `engine_driven` SHM 写对应的逐层扩展模块 |
| 8 | `ShmTransferStrategy.prepare_retrieve` 尚未对接 PR #4264 的后台分段解压（`FillTracker`） | 同事 PR #4264 在 `StorageManager.unsafe_read()` 中默认 `wait_for_fills=True`；`ShmTransferStrategy.prepare_retrieve` 直接调 `unsafe_read(g_keys)`，未传 `wait_for_fills=False`，也没有跨进程传递解压进度水位的机制【源代码：`server_transfer.py` 与 `pr-4264` 分支 `storage_manager.py`、`pending_fill.py`】 | 若直接接上 PR #4264 的 `DramL2Adapter` + QAT 压缩，`prepare_retrieve` 会阻塞到所有 chunk 的全部层都解压完才返回，失去“QAT 解压 ∥ DSA 搬运 ∥ GPU 计算”三级流水重叠 |

**表列说明**：
- `编号`：限制条目序号。
- `限制或瓶颈项`：问题名称。
- `源码中的具体限制表现`：核查源码确认的具体行为与位置。
- `对目标场景的影响`：该限制对逐层加载、Intel DSA 和 QAT 压缩架构落地的影响。

---

## 第二部分：架构设计——基于 `engine_driven` SHM 在 vLLM Worker 侧接入逐层加载 + Intel DSA + 对接 QAT 压缩

### 2.1 设计目标与核心取舍

本次架构设计要同时解决前期调研和实测暴露出来的全部 4 个核心问题：
1. **绕开 NVIDIA 驱动限制**：前序探针实测与 NVIDIA 驱动内核源码已证明，在 CUDA ≤ 13.2 上，`lmcache server` 独立进程无法通过 `gdrdrv` 或 `dma-buf mmap()` 把 vLLM worker 的跨进程显存映射到 BAR1 给 Intel DSA 用【实测；源代码】。因此**必须把 GDRCopy 显存映射和 Intel DSA 数据搬运放到各 vLLM worker 进程本地执行**【设计提案】。
2. **消除单进程多卡瓶颈**：TP=8 32k 实测证明，`lmcache server` 单进程串行管理 8 个 rank 的逐层 `cudaMemcpyAsync` 时，高并发下 `lmcache-layerwise-b4` 与 `b1` 全面慢于 `kvshrink-nozip-dsa`【实测】。把数据搬运下沉到 8 个独立的 vLLM worker 进程后，每个 TP rank 拥有独立进程、独立 CPU 亲和核、独立 Intel DSA 专用队列（如 GPU 0→`wq0.0` … GPU 7→`wq14.0`），彻底消除 8 卡抢同一 Python 进程 GIL 和单进程排队的瓶颈【设计提案】。
3. **不压缩时零跨进程逐层通知，压缩时以共享内存原子水位替代 ZMQ 逐层 Frame**：不压缩的 L1 命中全部在 vLLM worker 本进程内完成逐层等待（零 ZMQ `Frame`、零 CUDA IPC Event）；接入 QAT 压缩后，通过一块极小的共享内存原子进度表传递“第 $g$ 批层已解压进 SHM L1”的水位信号，实现完整的 **QAT 解压 ∥ Intel DSA 搬运 ∥ GPU 前向计算** 三级流水线【设计提案】。
4. **最大程度复用 LMCache 上游架构与插件扩展点**：沿用 LMCache MP 模式的 `engine_driven` SHM 协议（`REGISTER_KV_CACHE_ENGINE_DRIVEN_CONTEXT` / `PREPARE_*` / `COMMIT_*`）、多组 hybrid 支持、L1 读写锁与超时回收机制，以及 PR #4264 的 `DramL2Adapter` / `accel_kv_compress` / 分块容器格式（`LKCB`）和 `LMCache-Layerwise` 的 L2TD 按层布局【设计提案】。

---

### 2.2 总体架构图与进程职责划分

```mermaid
flowchart TB
    subgraph Server["lmcache server 进程（控制面 + L1 共享内存池 + L2/QAT 压缩引擎）"]
        SM["StorageManager + L1Manager（读/写锁、淘汰、lookup/prefetch）"]
        EDM["DsaLayerwiseEngineDrivenModule\n（继承并替换 EngineDrivenTransferModule）"]
        L2["DramL2Adapter / fs L2 + SerdeL2AdapterWrapper\n（PR #4264 accel_kv_compress + QAT/IAA 分组解压）"]
        EDM --> SM
        SM <--> L2
    end

    subgraph SHM["宿主机 POSIX 共享内存（/dev/shm）"]
        L1SHM["L1 共享内存池（按层 L2TD 布局 [L, 2, T, D]）\nPhase 1: 单池 / Phase 2: 每 NUMA 一池"]
        PROG["共享内存原子进度表（1-4 MB）\nShmFillProgressTable[slot]: generation / filled_bytes / status"]
    end

    SM --- L1SHM
    L2 -- "逐组 QAT 解压写入未压缩 KV\n并原子更新 filled_bytes" --> L1SHM
    L2 -- "atomic release store" --> PROG

    subgraph Worker["vLLM Worker 进程（每 TP Rank 独立进程，如 TP=8 共 8 个进程）"]
        CONN["LMCacheDsaLayerwiseConnector\nstart_load_kv / wait_for_layer_load"]
        CTX["DsaLayerwiseEngineDrivenContext\n（继承 AsyncEngineDrivenTransferContext）"]
        CPP["本进程 C++ 异步逐层 DSA 引擎\n（复用 IAXL dsa_gd + dsa_memcpy，绑本地 NUMA 核与专用 WQ）"]
        GDR["同进程 GDRCopy 映射表\n（register 时一次完成 gdr_pin_buffer + gdr_map）"]
        GPU["本进程 vLLM Paged KV 显存（GPU BAR1 物理窗口）"]

        CONN --> CTX
        CTX -- "提交异步逐层加载/保存任务\n（O(1) 立即返回）" --> CPP
        CONN -- "wait_for_layer_load(layer)\n等待本进程 atomic ready_batch" --> CPP
        CPP --> GDR
        GDR --- GPU
    end

    CTX <-- "控制面 ZMQ/gRPC RPC（每请求仅 prepare + commit，无逐层 Frame）" --> EDM
    CPP <-- "Intel DSA 硬件批量 DMA 搬运（SVA，不占 GPU SM 和 CE）" --> L1SHM
    CPP -. "QAT 流水模式：轮询 atomic acquire filled_bytes" .-> PROG
```

**两端职责边界清晰划分**：
- **`lmcache server` 进程（不再接触任何 GPU 显存）**：
  - 负责 token 哈希、前缀匹配（`lookup`）、L1 槽位分配与读写锁管理、LRU 淘汰、L2 存储与 QAT/IAA 压缩解压、死掉 worker 的超时锁回收（`reap_stale_instances`）【源代码 + 设计提案】。
  - 启动时在 `/dev/shm` 创建 L1 共享内存池，以 **按层连续 L2TD 布局 `[L, 2, T, D]`** 存放未压缩 KV；当只对接 Intel DSA worker 时，服务端无需建立 CUDA 上下文，也无需对 L1 共享内存调用 `cudaHostRegister`（改用 `MAP_POPULATE` / 预触页 + `mlock` 防止换出即可）【设计提案】。
- **每个 vLLM worker 进程（数据面完全并行、按 rank 隔离）**：
  - 在 `register()` 阶段完成两件一次性初始化工作：
    1. 打开并 `mmap` 服务端通告的 L1 共享内存池和共享内存原子进度表（跳过 `EngineDrivenContextShm._pin_shm_buffer()` 里的 `cudaHostRegister`）；
    2. 对本进程拥有的 vLLM Paged KV 显存调用 IAXL 同进程 GDRCopy（`gdr_pin_buffer` + `gdr_map` + `CU_POINTER_ATTRIBUTE_SYNC_MEMOPS`），将显存地址映射为本进程 CPU 可见的 BAR1 虚拟地址，并打开本 rank 对应 NUMA 节点的 Intel DSA 专用工作队列（例如 rank 0 用 `wq0.0`、rank 4 用 `wq8.0`）【实测基础 + 设计提案】。
  - 推理期间只通过本地 C++ 线程提交 Intel DSA 批量拷贝，不占用 GPU SM，也不占用 GPU 拷贝引擎（CE）【设计提案】。

---

### 2.3 对象内存布局与 Intel DSA 拷贝映射

#### 2.3.1 为什么沿用 L2TD 按层布局
- 把 L1 共享内存池里每个 chunk 槽位的内部布局，从 LMCache 默认的 2LTD `[2, L, T, D]` 改成按层排列的 **L2TD `[L, 2, T, D]`**（单平面 MLA 格式仍为 `[L, T, D]`，与 `LMCache-Layerwise` 插件及 PR #4264 的分块压缩容器 `LKCB` 保持完全一致）【原文：`LMCache-Layerwise/docs/design-CN.md`、`pr-4264` `accel_kv_compress.md`】。
- 设总层数为 $L$、每批层数为 `batch_layers` $= N$、总批次数 $G = \lceil L / N \rceil$。在 L2TD 布局下，第 $g$ 批层（覆盖层号 $[gN, \min((g+1)N, L))$）在每个 chunk 槽位内占用的字节区间 `[batch_start_byte(g), batch_end_byte(g))` 完全连续：
  - 一方面，PR #4264 的 `LKCB` 容器把 `num_groups` 设为 $G$ 后，第 $g$ 个压缩块解压输出直接落入该连续字节区间，每解压完一批即可向前推进一次字节水位 `filled_bytes = batch_end_byte(g)`【原文：`pr-4264` `accel_kv_compress.md`】。
  - 另一方面，vLLM worker 的 Intel DSA 引擎读该连续字节区间即可搬完第 $g$ 批层的全部 K 和 V，无需等待后续层解压完成【设计提案】。

#### 2.3.2 显存 Paged KV 布局（NHD 与 HND）的适配策略
- **NHD 布局（例如本机 RTX 6000D + FLASH_ATTN，单层张量形状 `[2, num_blocks, block_size, num_kv_heads, head_size]`）**：
  - 单个 KV block 内的一层 K（或 V）是一段连续字节，大小为 `block_bytes = block_size * num_kv_heads * head_size * elem_size`（例如 Qwen3-32B TP=8 时 `16 * 1 * 128 * 2 = 4 KB`；TP=2 时 `16 KB`）。
  - 搬运 1 个 chunk（含 `blocks_in_chunk` 个 block）的 1 层需要 `2 * blocks_in_chunk` 条 Intel DSA 内存拷贝描述符（K 和 V 各 `blocks_in_chunk` 条），通过 DSA 硬件批量描述符（`DSA_OPCODE_BATCH`，单批最多 1024 条）一次 `movdir64b` 提交给硬件完成，**零格式重排、零 GPU SM 参与**【设计提案】。
- **HND 布局（例如 B300 + FlashInfer，单层张量形状 `[2, num_blocks, num_kv_heads, block_size, head_size]`）**：
  - 在单个 block 内，head 维度在 token 维度之前。如果 SHM L1 强制按 NHD 存放，Intel DSA 无法直接按整 block 搬运，必须拆成更小的 `(head, block)` 子切片，或者退回 CUDA 转置 kernel。
  - **推荐做法（借鉴 KVShrink）**：当 `num_kv_heads > 1` 且引擎使用 HND 布局时，L1 共享内存槽位内每个 block 直接按引擎原生块布局存储（`[L, 2, blocks_in_chunk, num_kv_heads, block_size, head_size]`），使单个 block 的 K/V 在 SHM 与 GPU 显存中字节排布完全一致，Intel DSA 仍保持整 block 粒度直接搬运、零转置【设计提案】。

---

### 2.4 两条核心读取流程（L1 命中 vs QAT 压缩 L2 命中）

#### 流程 A：L1 命中（未压缩 KV 已在共享内存池，零跨进程逐层通信）

```text
vLLM Scheduler                 vLLM Worker (主线程 + 本地 C++ DSA 线程)         lmcache server
      |                                        |                                      |
      |-- lookup ------------------------------> (经 scheduler adapter) ------------->| 锁住 L1 命中 chunk
      |<-- matched_tokens, load_async=False ---|                                      |
      |                                        |                                      |
      |  进入本轮 forward:                      |                                      |
      |  start_load_kv()                       |                                      |
      |    主线程发 1 次 prepare_retrieve ---->|------------------------------------->| unsafe_read(wait_for_fills=False)
      |                                        |<-- slots[(offset,len)], fill_slot=-1 |（全在 L1，无后台解压）
      |    主线程向本地 C++ DSA 线程入队任务      |                                      |
      |    主线程立即返回，进入第 0 层计算        |  C++ DSA 线程并行启动:                |
      |                                        |    batch 0: DSA H2D (SHM -> BAR1)    |
      |  第 0 层 attention 前:                  |    等 DSA batch 0 完成               |
      |  wait_for_layer_load("layers.0")       |    atomic ready_batch = 1 (release)  |
      |    主线程读 atomic ready_batch >= 1     |                                      |
      |    立即通过，GPU 执行第 0..N-1 层计算    |    batch 1: DSA H2D (SHM -> BAR1)    |
      |  ...                                   |    ...                               |
      |  第 (G-1)N 层 wait_for_layer_load      |    batch G-1 完成, ready_batch = G   |
      |    通过，GPU 执行最后一批层计算          |    后台线程发 1 次 commit_retrieve -->| 释放 L1 读锁
```

- **显存可见性与同步保证（为什么不需要 CUDA Event）**：
  - 在 `register()` 阶段，worker 对本进程显存设置了 `cuPointerSetAttribute(..., CU_POINTER_ATTRIBUTE_SYNC_MEMOPS, 1)`（11-27 实测 PyTorch 显存返回 `sync_rc = 0`）【实测】。
  - Intel DSA 硬件在将本批所有 PCIe BAR1 写事务落盘到 GPU 内存控制器后，才会向主机内存写出 `DSA_COMP_SUCCESS` 完成记录；C++ DSA 线程看到 `DSA_COMP_SUCCESS` 后执行 `ready_batch.store(g + 1, memory_order_release)`；vLLM 主线程在 `wait_for_layer_load` 看到 `ready_batch.load(memory_order_acquire) >= g + 1` 后，才向 GPU 流发射第 $g$ 批层的 attention CUDA kernel。
  - 这套“DSA 完成记录 → 进程内原子变量 → 发射后续 CUDA kernel”的先后关系，与 KVShrink 生产代码中的同步机制完全一致，**无需跨进程 ZMQ `Frame`，也无需跨进程 CUDA IPC Event**【源代码：`intel-accel-for-llm-1119` `iaxl/csrc/dsa_gd/`；设计提案】。

#### 流程 B：L2 命中 + QAT/IAA 压缩（`DramL2Adapter` + `accel_kv_compress` + `pipelined_load=True`，三级流水）

要让“QAT 解压 ∥ Intel DSA 搬运 ∥ GPU 计算”跨进程真正流水起来，关键是把 PR #4264 里原本只在 `lmcache server` 进程内的 `FillTracker` 字节水位，通过一块极小的共享内存原子进度表暴露给 vLLM worker【设计提案】：

1. **共享内存原子进度表（`ShmFillProgressTable`）设计**：
   - 服务端额外创建一个小块 POSIX 共享内存 `/dev/shm/lmcache_fill_progress_<name>`（例如 16,384 个槽位 × 64 字节独立缓存行 = 1 MB），每个槽位结构如下：
     - `atomic<uint64_t> generation`：每次分配槽位递增，防止 ABA 误读旧请求状态；
     - `atomic<uint64_t> filled_bytes`：当前这批 L1 对象从字节 0 起已完成解压并可见的字节水位；
     - `atomic<int32_t> status`：`0 = FILLING`，`1 = DONE`，`-1 = FAILED`。
2. **三级流水执行步骤**：
   - **`lookup` / `prefetch` 阶段**：`lmcache server` 在 `DramL2Adapter` 命中压缩块后，因 `pipelined_load=True`，先在 L1 SHM 池分配未压缩槽位、在 `ShmFillProgressTable` 申请一个 `fill_slot_id`（初始 `filled_bytes = 0, status = FILLING`），向后台 QAT 线程提交 `GroupwiseDecode`（按层批次 `g = 0, 1, ..., G-1` 依次把所有 chunk 的第 `g` 批层解压写入对应的 SHM L1 槽位），**同时立即向 scheduler 报告预取命中**（与 PR #4264 行为一致）【源代码：`pr-4264` `accel_kv_compress.md`；设计提案】。
   - **`prepare_retrieve` 阶段**：`DsaLayerwiseEngineDrivenModule` 覆写 `ShmTransferStrategy.prepare_retrieve`，调用 `storage_manager.unsafe_read(g_keys, wait_for_fills=False)`，不阻塞等待全部层解压完，而是把 `(slots, fill_slot_id, generation)` 立即返回给 vLLM worker【设计提案】。
   - **三级硬件并行流水**：
     - **阶段 1（`lmcache server` + Intel QAT/IAA）**：每解压完第 $g$ 批层到 SHM L1，先做内存写屏障，再执行 `table[fill_slot_id].filled_bytes.store(batch_end_byte(g), memory_order_release)`（纯内存写，约 10 纳秒，无系统调用、无网络包）。
     - **阶段 2（vLLM worker C++ 线程 + Intel DSA）**：搬运第 $g$ 批层之前，先在本地读取 `table[fill_slot_id].filled_bytes.load(memory_order_acquire)`（校验 `generation` 匹配且 `status != FAILED`），一旦达到 `batch_end_byte(g)`，立即用 Intel DSA 把第 $g$ 批层从 SHM L1 拷进 GPU BAR1，完成后更新本进程 `ready_batch = g + 1`。
     - **阶段 3（vLLM worker 主线程 + GPU SM）**：`wait_for_layer_load` 看到 `ready_batch >= g + 1`，立刻启动 GPU 计算第 $g$ 批层。
   - **压缩与 `/dev/shm` 空间的天然互补**：配合 PR #4264 的 `DramL2Adapter` 与 `--l2-store-policy skip_l1`、`--l2-prefetch-policy skip_l1`，未压缩的 L1 SHM 池只需要配置成类似 KVShrink `ScratchPool` 的大小（例如总计 32–64 GB），而几百 GB 的压缩缓存本体保存在 `lmcache server` 普通堆内存的 `DramL2Adapter` 里，彻底解决“静态 `/dev/shm` 占用过大”的问题【原文：`pr-4264`；设计提案】。

#### 流程 C：Store 写回路径（异步 D2H + 后台 QAT 压缩）

- 复用 LMCache 现有的 `AsyncEngineDrivenTransferContext` 三阶段异步存盘框架（不阻塞 vLLM forward 主线程）【源代码：`client/async_engine_driven.py`】：
  1. forward 完成后，主线程在当前 CUDA stream 上 `record` 一个本地 CUDA event，把存盘任务扔给后台线程，立即返回（O(1) 开销）。
  2. 后台线程先发 `prepare_store` RPC 从 `lmcache server` 申请 L1 SHM 槽位（已缓存的 chunk 自动跳过）；等待本地 CUDA event 完成后，用 **Intel DSA 批量执行 D2H 拷贝**（GPU BAR1 → SHM L1 槽位，按 L2TD 布局写入）；
  3. DSA 完成后发 `commit_store` RPC 给 `lmcache server`；`lmcache server` 释放写锁后，由现有 L2 StoreController 在后台触发 `SerdeL2AdapterWrapper` + QAT 压缩写入 `DramL2Adapter`（开启 `skip_l1` 后立即释放 SHM L1 槽位）【源代码 + 设计提案】。

---

### 2.5 必须提前规避的 5 个关键工程风险与应对方案

1. **风险一：多 NUMA 服务器上的跨节点带宽损失**
   - **原因**：原生 `engine_driven` SHM 只支持单 L1 管理器，且 `alloc_shm_pinned_ptr` 不绑定 NUMA【源代码：`engine_context.py`、`csrc/cuda/mem_alloc.cpp`】。在 2 路 Xeon（8x RTX 6000D）或 4 NUMA（B300）机器上，跨 NUMA 读内存会让 Intel DSA 带宽明显下降。
   - **分期应对**：
     - **Phase 1（快速验证）**：先用单 SHM 池跑通全链路，`lmcache server` 用 `numactl --interleave=all` 启动，避免全池压在单颗 CPU 上；
     - **Phase 2（性能优化）**：给 `MPCacheServerContext._compute_shm_pool_info` 扩展多池支持（每个 NUMA 节点一个 `MixedMemoryAllocator` + `mbind(MPOL_BIND, node)` 绑定到本地内存的独立 SHM 文件），`ShmSlotDescriptor` 增加 `pool_id` 字段，worker 注册时上报本 rank 的 NUMA 节点，`StorageManager` 将该 rank 的 `reserve_write` 优先路由到本地 NUMA 对应的 L1 管理器（复用 LMCache 已有的 `l1_managers` 与 `l1_owners` 多 L1 机制）【设计提案】。

2. **风险二：PR #4264 在单进程 `lmcache server` 内调用 IAXL QAT 时的全局锁瓶颈**
   - **重要源码证据**：PR #4264 设计文档 `accel_kv_compress.md` 第 77 行明确提到，IAXL 内部并发调用会串行争抢同一把 pipeline 互斥锁（原文："concurrent calls take turns on one pipeline mutex"）【原文：`pr-4264` `accel_kv_compress.md`】。
   - **影响**：在 TP=8 场景下，8 个 rank 的解压缩请求全部汇入同一个 `lmcache server` 进程，如果共用同一把 IAXL 全局锁，会造成 8 rank 排队解压，且单进程还存在多 NUMA 绑核与 QAT 设备亲和问题。
   - **应对方案**：
     - 核查并推动 IAXL 侧支持按 NUMA / QAT 实例分组的多独立上下文（避免 8 个 rank 争同一把 pipeline 锁），或按 NUMA 部署多个 `lmcache server` 实例（例如 2 NUMA 起 2 个 `lmcache server`，每 NUMA 服务本地 4 张 GPU，兼顾 QAT 亲和、SHM 本地内存亲和与消除跨 NUMA 流量）【设计提案】。

3. **风险三：释放共享内存和异常失败时的防崩溃与防死锁**
   - **L1 读锁防泄漏**：若某 vLLM worker 在 `prepare_retrieve` 与 `commit_retrieve` 之间意外崩溃，`lmcache server` 现有的 `EngineDrivenTransferModule.reap_stale_instances` 会自动超时清理 `_pending_shm_reads` 并调 `finish_read_prefetched` 释放 L1 读锁，防止卡死整个 L1 池【源代码：`modules/engine_driven_transfer.py`】。
   - **QAT 解压失败中断**：若后台 `GroupwiseDecode` 在第 $g$ 批层解压出错，`FillTracker` 将 `ShmFillProgressTable[slot].status` 设为 `FAILED`；worker 的 C++ DSA 线程立即中止后续批次、唤醒 `wait_for_layer_load` 抛错/标记失败，并发 `commit_retrieve(failed=True)` 触发 vLLM 丢弃坏块并本地重算（沿用 LMCache 已有的 `BYPASS_LMCACHE` 机制）【源代码 + 设计提案】。
   - **共享内存释放安全**：沿用 `EngineDrivenContextShm.transfer_guard()` + `_drain_transfers()` 机制，确保本地 C++ DSA 线程全部排空后才 `munmap` SHM 和调用 `gdr_unmap`，绝不出现 DMA 进行中释放页表导致的内核/IOMMU 故障【源代码：`client/transfer_context/base.py`、`shm.py`】。

4. **风险四：混合架构模型（如 Qwen3.8-27B、GLM-5.3-Flash、DeepSeek-V4）**
   - LMCache 现有的 `engine_driven` SHM 已经支持多 KV 组（`prepare_store_grouped` / `prepare_retrieve_grouped`、滑动窗口和线性注意力尾块裁剪、全 null chunk 跳过）【源代码：`client/worker_transfer.py`、`modules/server_transfer.py`】。
   - 但本机 11-27 实测已证实，vLLM 0.33 中 Qwen3.8-27B 的 48 层 GDN 线性注意力层没有调用 `wait_for_layer_load`【实测：`20261127-051031-qwen38-27b-hybrid-tp2`】。因此混合架构模型启用逐层加载前，**仍需先给 vLLM 的 GDN / Mamba 线性注意力层补齐 `wait_for_layer_load`**；在此之前，worker 侧检测若存在未覆写 `wait_for_layer_load` 的层类型，必须在 `start_load_kv` 结束前同步等待对应组加载完毕再放行 forward，避免静默输出乱码【设计提案】。

5. **风险五：LMCache 上游社区合入与维护成本**
   - 参考 `LMCache-Layerwise` 的插件模式（依靠 LMCache #5805、#5807 的“同名 + 子类替换内置模块”与 `_create_transfer_context` 钩子），本方案的绝大部分代码（worker 侧 C++ DSA 引擎 + GDRCopy 封装 + 逐层 `DsaLayerwiseEngineDrivenContext`、服务端 `DsaLayerwiseEngineDrivenModule`）都可以作为**独立插件仓库**开发，对 LMCache 主仓库仅需极小改动：
     1. `ShmTransferStrategy.prepare_retrieve` 允许传入 `wait_for_fills=False` 钩子（或允许子类覆写）；
     2. 可选：多 NUMA L1 时放宽 `_compute_shm_pool_info` 的“仅限 1 个 L1 管理器”限制，并在 `ShmSlotDescriptor` 增加可选 `pool_id`；
     3. 可选：增加 `--shm-no-cuda-pin` 选项跳过服务端与 DSA worker 的冗余 `cudaHostRegister`【设计提案】。

---

### 2.6 建议的分阶段实施路线（每阶段可独立验收）

| 阶段 | 交付内容 | 验收标准 | 对 LMCache 主仓库的改动 |
| --- | --- | --- | --- |
| **Phase 0：原生基线摸底** | 用现有镜像在 Qwen3-32B（TP=2，进而 TP=8）上跑通 LMCache 原生 `engine_driven` SHM，实测与 `lmcache-perchunk-kernel`、`lmcache-layerwise-b4`、`kvshrink-nozip-dsa` 的 TTFT 与稳定性对比 | 确认原生 `engine_driven` SHM 在 CUDA + vLLM 上可正常运行、无崩溃、拿到实测 TTFT 基线 | 0 行（直接用现有镜像参数启动） |
| **Phase 1：不压缩逐层 + Intel DSA（单 SHM 池）** | 实现 worker 侧 GDRCopy + 本地 C++ 异步逐层 Intel DSA 引擎 + L2TD 布局 + 进程内原子 `wait_for_layer_load`；服务端插件替换 `EngineDrivenTransferModule`（支持 L2TD 与跳过 `cudaHostRegister`） | Qwen3-32B TP=8 32k 并发 1–48 下，TTFT 追平或接近 `kvshrink-nozip-dsa`，且逐字输出无乱码、无 SM/CE 争抢 | 极小（仅配置开关或完全走插件子类） |
| **Phase 2：对接 PR #4264 QAT 压缩三级流水** | 新增 1 MB `ShmFillProgressTable`；在 `DsaLayerwiseEngineDrivenModule` 中接通 `unsafe_read(wait_for_fills=False)` 与 `FillTracker.advance()`；worker C++ DSA 线程按层轮询水位 | Qwen3-32B TP=8 开启 `DramL2Adapter` + QAT 压缩 + `--l2-store-policy skip_l1` 后，L1 SHM 仅占 32–64 GB，TTFT 与 `kvshrink`（开 QAT）可比，并排查 IAXL `pipeline mutex` 并发扩展性 | 需与 PR #4264 对齐 `FillTracker` 回调钩子与 IAXL `*_into` 接口 |
| **Phase 3：多 NUMA SHM 分池 + 混合架构适配** | 支持每 NUMA 独立 SHM L1 池（`pool_id` + `mbind`）与按 NUMA 绑定的多 QAT 上下文；配合 vLLM GDN 层 `wait_for_layer_load` 补丁支持 Qwen3.8-27B | 跨 NUMA 带宽损耗消除；Qwen3.8-27B TP=2/TP=4 逐层加载精度与性能双通过 | 扩展 `_compute_shm_pool_info` 和 `ShmSlotDescriptor` |

**表列说明**：
- `阶段`：实施阶段名称。
- `交付内容`：该阶段需要开发或验证的核心功能。
- `验收标准`：判断该阶段完成的客观指标。
- `对 LMCache 主仓库的改动`：对上游 `LMCache/LMCache` 核心代码的侵入程度。
