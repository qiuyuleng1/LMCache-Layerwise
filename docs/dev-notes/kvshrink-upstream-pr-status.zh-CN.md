# KVShrink 能力进入 LMCache upstream：issue / PR 进度记录

- 记录时间：2026-11-20 07:30 UTC（PR 状态）；2026-11-23 补充 2.1、3.1 ~ 3.4 节，更正 IAXL 接口说明；2026-11-23 第二次修改：给每条设计标出是 LMCache 原有还是同事的，更正"L1 只存未压缩 KV 是同事的设计"这一错误说法。
- 数据来源：GitHub 页面 + GitHub REST API。API 原始 JSON、LMCache-Layerwise 设计文档原文保存在 `/home/pese/qiuyu/lmcache-upstream/_ref/`。读代码用的本地 clone：`/home/pese/qiuyu/lmcache-upstream/LMCache`（LMCache dev 2a5d026c；分支 `pr-4264`、`pr-6197`、`pr-5806` 是对应 PR 的 head）、`/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise`（main 0f9f1fd）。
- 仓库名称："LMCache 主仓库" = github.com/LMCache/LMCache；"LMCache-Layerwise 插件仓库" = github.com/LMCache/LMCache-Layerwise；"vLLM 主仓库" = github.com/vllm-project/vllm；"IAXL" = Intel 的 intel-accel-for-llm 仓库（KVShrink 所在仓库）。
- 作者：所有 issue / PR 都由同事 zxue2 提交。LMCache 侧主要 reviewer：maobaolong（合并人）、ApostaC、andyluo7（AMD，负责 ROCm 把关）。
- 来源标签：本文每条设计都标出是谁的。
  - 【LMCache 原有】：LMCache 主仓库 dev（2a5d026c）里本来就有、不是同事写的代码或设计。括号里写引入它的 LMCache PR、作者、日期（来自 `git log`）。
  - 【同事·已合并】：同事 zxue2 写的、已合并进 LMCache 主仓库的 PR：LMCache #5803、#5805、#5807、#5954、#6180。
  - 【同事·未合并】：同事 zxue2 写的、还在审核的 PR：LMCache #6197、#5806、#4264，vLLM #56762。
  - 【同事·插件】：同事 zxue2 的 LMCache-Layerwise 插件仓库里的代码或设计。
  - 【同事·RFC】：同事 zxue2 在 RFC #4149、issue #5729、已关闭的 LMCache #4816 里提出，但没有按原样实现的设计。
  - 【KVShrink】：IAXL / KVShrink 的代码或设计。

## 1. 一句话总结

KVShrink（`/home/pese/qiuyu/intel-accel-for-llm-1119` 里 IAXL 上的 vLLM KV connector）有两项核心能力要进 LMCache：

1. **逐层加载（layer-wise load）**：KV 从 CPU 内存拷回 GPU 时，每拷完几层就通知 vLLM，vLLM 先算这几层的 attention，不用等所有层拷完。
   - 进度：LMCache 主仓库需要的 7 个通用扩展点 PR 已合并 5 个（#5803、#5805、#5807、#5954、#6180），还剩 2 个在审核（#6197、#5806）。逐层加载代码本身放在独立仓库 LMCache-Layerwise，首版 2026-11-11 已合并。vLLM 侧给 DeepSeek V4 的补丁 #56762 还没有任何 vLLM 维护者 review。
2. **硬件压缩（QAT / IAA 压缩 KV）**：KV 存进 CPU 内存前用 Intel QAT 或 IAA 压缩，同样的内存放更多 KV。
   - 进度：RFC issue #4149 开着；实现 PR #4264 开着、没有任何 review，同事 2026-11-11 前后表示"在重构"。按同事在 #4149 里的说法，压缩线排在逐层加载线完成之后。

## 2. 名词解释（后文直接使用）

列说明：**名词** = 本文用到的术语；**含义** = 术语指什么；**谁的设计** = 来源标签（定义见文档开头）。

| 名词 | 含义 | 谁的设计 |
| --- | --- | --- |
| LMCache MP 模式（multiprocess） | LMCache 作为独立进程 `lmcache server` 运行，vLLM 里的 connector（`LMCacheMPConnector`）通过 ZMQ 或 gRPC 给 `lmcache server` 发 store / retrieve 请求。本文所有 PR 都只针对 MP 模式。 | 【LMCache 原有】 |
| lmcache_driven 传输 | MP 模式下的一种传输方式：vLLM worker 注册 KV 显存（CUDA IPC handle）后，由 `lmcache server` 进程自己执行 GPU 和 CPU 之间的拷贝。另一种方式 engine_driven 由 vLLM worker 自己拷。逐层加载只支持 lmcache_driven。具体拷贝方法见 2.1 节。 | 【LMCache 原有】 |
| server module（`--server-module`） | `lmcache server` 启动时用 `--server-module` 加载的外部 Python 模块，可以给 `lmcache server` 增加新的 RPC 方法。 | 加载机制：【LMCache 原有】（LMCache #5159，maobaolong，2026-10-09）。LMCache-Layerwise 这个 server module：【同事·插件】 |
| affinity 线程 | `lmcache server` 给每个客户端（一个 vLLM worker）固定一个线程，按顺序处理这个客户端的 store 和 retrieve。GPU 临时缓冲区（staging buffer）没有锁，靠"同一客户端只在同一线程上跑"保证不冲突。 | affinity 线程：【LMCache 原有】（LMCache #2842，Yihua Cheng，2026-03）。让 server module 的处理函数也跑在 affinity 线程上的 `server_module_affinity_call`：【同事·已合并】（LMCache #5803） |
| staging buffer（GPU 临时缓冲区） | `lmcache server` 里的一块 GPU 显存。retrieve 时数据先从 CPU 内存整块拷进 staging buffer，再由 CUDA kernel（`multi_layer_block_kv_transfer`）分散写进 vLLM 的各个 KV block；store 方向相反。 | 【LMCache 原有】 |
| object | LMCache 存 KV 的单位：一个 chunk（例如 256 个 token）所有层的 KV 放在一个 object 里。 | 【LMCache 原有】 |
| 2LTD 布局 | LMCache 默认的 object 内布局 `[2, L, T, D]`：先放所有层的 K，再放所有层的 V。第 0 层的 K 和 V 不相邻，所以没法"先拷前几层"。 | 【LMCache 原有】 |
| layer-major / L2TD 布局 | LMCache-Layerwise 插件用的 object 内布局 `[L, 2, T, D]`：按层放，第 0 层 K、V，第 1 层 K、V……连续 N 层是一段连续字节，可以单独拷。 | 【同事·插件】（最早出现在同事已关闭的 LMCache #4816 里） |
| kernel group / object group | 一个模型的 KV cache 按形状分组。形状相同、可以用同一次 kernel launch 拷贝的一组层叫 kernel group；存在同一组 object 里的 KV cache 叫 object group。Qwen3-32B 只有一个 object group；DeepSeek-V4-Flash 有多个（`lmcache server --separate-object-groups` 决定是否分开存）。 | 【LMCache 原有】（包括 `--separate-object-groups`） |
| per-chunk 加载 | LMCache 默认加载方式：一个请求命中的所有 chunk 的所有层全部拷到 GPU 后，vLLM 才开始 forward。 | 【LMCache 原有】 |
| `batch_layers` | LMCache-Layerwise 插件的配置：每拷完多少层发一次"这几层已就绪"的信号。同事测试用 Qwen3-32B = 4，DeepSeek-V4-Flash = 8。 | 【同事·插件】 |
| L1 / L2 | LMCache 自己的软件分层名字，不代表硬件位置。L1 = `lmcache server` 进程内的 CPU pinned 内存池（在 DDR 里），永远存未压缩的 KV，大小由 `lmcache server --l1-size-gb` 设置（我们的压测脚本里对应环境变量 `LMCACHE_L1_SIZE_GB`）；GPU 和 CPU 之间的拷贝只在 L1 和 GPU 之间进行。L2 = L1 之后的存储层，用 `--l2-adapter` 配置，可以配多个。 | L1、L2、L1 只存未压缩 KV、`--l1-size-gb`、`--l2-adapter`、`fs` / `nixl_store` 等 L2 adapter：【LMCache 原有】。`dram` 这种 L2 adapter（压缩数据放在 DDR 里）：【同事·未合并】（LMCache #4264）。注意：LMCache dev 里另有一个也叫 "dram" 的 L1 介质类型（`L1BackendType.DRAM`，表示 L1 用普通内存），和 #4264 的 `dram` L2 adapter 不是一回事 |
| L2 store policy / L2 prefetch policy | `--l2-store-policy`：存进 L1 的 chunk 写到哪些 L2、写完后 L1 副本删不删。`default` = 写到所有 L2 adapter，L1 副本保留（之后只会被 L1 自己的淘汰删掉）；`skip_l1` = 写到所有 L2 adapter，写成功后立即删掉 L1 副本。`--l2-prefetch-policy`：L2 命中时从哪个 L2 读、读回 L1 的副本删不删。`default` = 读配置顺序里第一个有这个 chunk 的 adapter，读回的副本留在 L1；`skip_l1` = 读完就删 | 【LMCache 原有】（L2 store controller：LMCache #2646，Yihua Cheng，2026-02-28） |
| serde | 数据从 L1 写到 L2 时做的变换（serialize），从 L2 读回 L1 时做的反变换（deserialize）。只套在 L2 adapter 外面（`SerdeL2AdapterWrapper`），L1 里的数据永远不做 serde。LMCache dev 已有 3 种：fp8（量化）、aesgcm（加密）、turboquant（量化）。 | serde 框架和"只在 L2 路径生效"：【LMCache 原有】（LMCache #3140，Kuntai Du，2026-05-03）。`accel_kv_compress`：【同事·未合并】（LMCache #4264） |
| ROCm / AMD CI | AMD GPU 的软件栈。LMCache 的 CUDA kernel 也会转换成 HIP 给 AMD GPU 编译，所以改 kernel 的 PR 要在 AMD 机器上编译并跑通 MP 模式的 D2H / H2D 拷贝，andyluo7 负责把关。 | 【LMCache 原有】 |

### 2.1 lmcache_driven 传输用什么方法拷贝

来源：LMCache 主仓库设计文档 `docs/design/v1/multiprocess/lmcache_driven_transfer_copy_paths.md`、`docs/design/v1/multiprocess/device_ipc_wrapper_design.md`（LMCache dev 2a5d026c）。

- 【LMCache 原有】共享显存：vLLM worker 注册 KV cache（`REGISTER_KV_CACHE`）时，把 KV 显存的 CUDA IPC handle 发给 `lmcache server`；`lmcache server` 用 `cudaIpcOpenMemHandle` 打开后，可以直接访问 vLLM 的 KV 显存。之后每次 store / retrieve 只传 block id，不传数据。
- 【LMCache 原有】拷贝由 `lmcache server` 进程在自己的 CUDA stream 上执行，有两条路径（下表两条路径都是 LMCache 原有）：

| 路径 | 拷贝方法 | 占用的 GPU 资源 | 什么时候走这条路径 |
| --- | --- | --- | --- |
| `direct`（能用时优先） | 每个 chunk 调一次 `cudaMemcpyBatchAsync`，在 L1 的 pinned 内存和 vLLM 的 KV block 之间直接拷 | 只用 GPU copy engine（GPU 自带的 DMA 引擎），不用 SM | CUDA runtime 和 driver 都 ≥ 12.8；KV 格式是 token-major、block 内连续（LMCache 列出的格式编号 0、1、2、3、4、5、9、11、13、18）；L1 object 在 CPU 内存里 |
| `kernel`（兜底） | H2D 分两步：先用 `cudaMemcpyAsync` 拷进 GPU 临时缓冲区（4 个槽位），再由 CUDA kernel `multi_layer_block_kv_transfer` 把数据分散写进各个 KV block；D2H 顺序相反 | 第一步用 copy engine；分散写 / 收集用 SM（每个 KV block 一个 thread block） | 其余所有情况 |

- 【同事·插件】LMCache-Layerwise 插件只走 `kernel` 路径：先拷进按层排列的 GPU 临时缓冲区，再用 LMCache 主仓库的 kernel 分散写。所以开逐层加载后，分散写一定占 SM。
- 【KVShrink】IAXL 用 GDRCopy 把 GPU 显存映射成 CPU 可见的 BAR 地址，由 Intel DSA 批量写入，不用 GPU copy engine，也不用 SM；DSA 不可用或数据布局不支持时，退回 CUDA 批量拷贝（IAXL 设计文档 `doc/design/iaxl.md`）。
- LMCache dev 里和拷贝方法有关的两个接入点：
  - `BaseCacheContext.transfer_object_group`：【同事·已合并】（LMCache #5805 加的钩子）。
  - `lmcache/v1/multiprocess/object_group_transfer/engines.py` 里的 `DMAEngine` 接口：【LMCache 原有】（LMCache #6549，weishu，2026-11-17）。现有 `GpuDmaEngine`（CPU 内存 ↔ GPU）、`NvmeDmaEngine`（GDS 读写文件），`NicDmaEngine` 只是占位。
- 没有任何 LMCache issue / PR 提到 DSA。

## 3. KVShrink 能力与 upstream 位置对照

列说明：
- **KVShrink 能力**：`/home/pese/qiuyu/intel-accel-for-llm-1119/doc/design/kvshrink.md` 里写的能力。
- **upstream 位置**：同一能力在 LMCache 生态里放在哪个仓库、哪个模块。
- **相关 issue / PR**：编号见第 5 节。
- **状态**：截至记录时间。

"upstream 位置"一列里列出的东西全部是同事 zxue2 的设计（【同事·已合并】【同事·未合并】【同事·插件】），没有一项是 LMCache 原有功能。

| KVShrink 能力 | upstream 位置 | 相关 issue / PR | 状态 |
| --- | --- | --- | --- |
| 逐层加载：vLLM `wait_for_layer_load()` 在每层 attention 前等本层 KV | 独立仓库 LMCache-Layerwise（server module + vLLM connector 子类）；LMCache 主仓库只加通用扩展点 | issue #5729；LMCache-Layerwise PR #1；LMCache #5803 #5805 #5807 #5954 #6180 #6197 #5806 | 插件首版已合并；LMCache 主仓库扩展点 5/7 已合并 |
| DeepSeek V4 的逐层等待 | vLLM 主仓库 `DeepseekV4Attention` | vLLM #56762 | 审核中，无人 review |
| QAT / IAA 压缩 KV | LMCache 主仓库 `lmcache/v1/distributed/compress_adapters/`，新 serde `accel_kv_compress`，新 L2 adapter `dram` | issue #4149；LMCache #4264 | 审核中，无人 review，重构中 |
| 解压和逐层加载流水（KVShrink：QAT/IAA 解压第 i+2 层，同时 DSA 传第 i+1 层，同时 GPU 算第 i 层） | LMCache #4264 的 `pipelined_load` + LMCache-Layerwise 提交 5ca9f1b "wait per layer batch for pipelined decompression"（2026-11-10） | #4264；LMCache-Layerwise main | 插件侧代码已在 main；LMCache 侧依赖 #4264 |
| DSA + GDRCopy 做 H2D / D2H 拷贝 | 未出现在任何 issue / PR 描述里 | 无 | 未开始（或不计划） |
| 按并发动态选择同步 / 异步加载（`KVSHRINK_VLLM_KV_ASYNC_LOAD_LAYERS_DYNAMIC_MAP`） | 未出现在任何 issue / PR 描述里。LMCache-Layerwise 设计文档 3.2 节：插件把命中一律报成同步加载，只靠 `wait_for_layer_load` 逐层等待 | 无 | 未开始（或不计划） |

### 3.1 KVShrink 的 CPU 内存和 LMCache 的 CPU 内存怎么对应

列说明：
- **用途**：这块 CPU 内存做什么。
- **KVShrink（IAXL）**：【KVShrink】里对应的内存池和设置大小的环境变量（`setvars.sh`）。
- **LMCache 原有（dev / 0.5.7）**：只用【LMCache 原有】功能时的情况，也就是 B300 压测脚本 `test-kimi-k3.sh` 里 lmcache 配置的情况（LMCache 0.5.7，只配 L1，不配任何 L2）。
- **打上同事的 LMCache #4264 之后**：本列只写【同事·未合并】LMCache #4264 新增的东西。

| 用途 | KVShrink（IAXL） | LMCache 原有（dev / 0.5.7） | 打上同事的 LMCache #4264 之后 |
| --- | --- | --- | --- |
| GPU ↔ CPU 拷贝的中转区（未压缩，pinned） | ScratchPool，`IAXL_SCRATCH_POOL_SIZE_GB`，每个 rank 一份，默认 8 GB。只做中转，不当缓存：IAXL 查询命中只查 DDR pool，命中后解压进 ScratchPool 再拷到 GPU | L1（`--l1-size-gb`），同时做中转区和缓存 | 仍是 L1，但大小改由 #4264 新增的 `--total-memory-budget-gb` × `--l1-fraction`（默认 0.3）决定 |
| 缓存本体 | DDR pool，`IAXL_DDR_POOL_TOTAL_SIZE_GB`，所有 rank 合计。`IAXL_KV_COMPRESSION=1` 时存压缩后的数据 | 同一个 L1，存未压缩的数据 | #4264 新增的 `dram` L2，大小 = `--total-memory-budget-gb` × (1 − `--l1-fraction`)，默认 70%，存压缩后的数据 |

- 【同事·未合并】LMCache #4264 新增的参数：`--total-memory-budget-gb`（一块 DRAM 总预算）、`--l1-fraction`（默认 0.3）、`--l1-high-watermark`、`--l2-high-watermark`、`--enable-pressure-eviction`。LMCache dev 和 LMCache 0.5.7 都没有这些参数。PR 里没有写为什么默认是 30%。
- "默认切走 30%"的意思：例如 `--total-memory-budget-gb 20` → L1 = 6 GB（未压缩）+ `dram` L2 = 14 GB（压缩后）。设置 `--total-memory-budget-gb` 后，`--l1-size-gb` 和 `dram` L2 的 `max_size_gb` 都被覆盖。
- B300 压测脚本 `/home/pese/qiuyu/B300/intel-accel-for-llm-kimi-k3/test-kimi-k3.sh` 里的对应：`CACHE_SIZE_GB=600` 同时传给 `IAXL_DDR_POOL_TOTAL_SIZE_GB`（KVShrink 的 DDR pool）和 `LMCACHE_L1_SIZE_GB`（`examples/lmcache-vllm-serve.sh` 把 `LMCACHE_L1_SIZE_GB` 传给 `lmcache server --l1-size-gb`，没有配任何 `--l2-adapter`）。所以 `LMCACHE_L1_SIZE_GB` 对应的是 KVShrink 的 DDR pool，不是 ScratchPool。KVShrink 另外还有每个 rank 的 ScratchPool（`IAXL_SCRATCH_POOL_SIZE_GB`）；LMCache 没有单独的中转区设置，L1 兼做中转区。

### 3.2 LMCache 的 L1 和 L2 里的数据会不会重复

本节描述的全部是【LMCache 原有】的 L2 store policy / L2 prefetch policy（LMCache #2646，Yihua Cheng，2026-02-28；代码 `lmcache/v1/distributed/storage_controllers/store_policy.py`、`prefetch_policy.py`），不是同事的设计。

| 阶段 | 默认策略（`default`）时 | `skip_l1` 策略时 |
| --- | --- | --- |
| 存：chunk 先进 L1，再写到 L2（`--l2-store-policy`） | 写到每一个 L2 adapter，L1 副本保留 → 同一个 chunk 同时在 L1 和每个 L2 里，重复。L1 副本之后只会被 L1 自己的淘汰（LRU）删掉，L2 副本不受影响 | 写到每一个 L2 adapter，写成功后立即删掉 L1 副本 → 写完后不重复（写的过程中短暂重复） |
| 读：L2 命中时先读回 L1，再从 L1 拷到 GPU（`--l2-prefetch-policy`） | 读配置顺序里第一个有这个 chunk 的 L2 adapter，读回的副本留在 L1 → 又重复 | 读完就删掉 L1 里的副本 |

- 多个 L2 adapter 之间：默认策略写到所有 adapter，所以 L2 adapter 之间也互相重复。
- B300 压测里的 LMCache 只配了 L1，没有 L2，所以不存在 L1 / L2 重复。
- 打上同事的 LMCache #4264 之后（L1 未压缩 +【同事·未合并】`dram` L2 压缩）：
  - 用【LMCache 原有】默认策略：同一个 chunk 在 L1 占一份未压缩空间，在 `dram` L2 再占一份压缩空间。L1 命中时直接用、不用解压（因为【LMCache 原有】L1 本来就只存未压缩数据）；只有 L1 没命中、`dram` L2 命中时才要解压。
  - 同事在 LMCache #4264 描述里的示例命令用的是【LMCache 原有】的 `--l2-store-policy skip_l1`：存完就把 L1 副本删掉，压缩数据只在 `dram` L2 里存一份，L1 基本只当中转区，作用接近 KVShrink 的 ScratchPool。`skip_l1` 是 LMCache 原有选项，不是同事加的。
  - 同事在 LMCache #4264 描述里的"DRAM L2 + 本地 SSD"部署：`dram` 和 `fs` 两个 L2 都写一份，靠的是【LMCache 原有】默认策略"写到所有 L2 adapter"。

### 3.3 "L1 只存未压缩 KV"：哪部分是 LMCache 原有，哪部分是同事的选择

- 【LMCache 原有】L1 只存未压缩 KV，serde（包括压缩）只套在 L2 adapter 外面：
  - LMCache serde 设计文档 `docs/design/v1/distributed/serde/README.md`：serde 接到 L2 路径上的方式只有 `SerdeL2AdapterWrapper`，原文 "the wrapper is the sole consumer of `SerdeProcessor`'s event fds"。serde 框架由 LMCache #3140（Kuntai Du，2026-05-03）引入。
  - lmcache_driven 拷贝直接在 L1 object 和 GPU 之间进行（2.1 节），L1 里的数据必须是未压缩的，GPU 才能直接拷。
- 【同事·RFC】RFC #4149 原本打算在 L1 内压缩（`l1_compress`），也就是改掉 LMCache 原有的这条设计。
- 【同事·未合并】LMCache #4264 放弃了 `l1_compress`，沿用 LMCache 原有设计，在 L2 这一侧新增 `dram` L2 存压缩数据。#4264 描述原文："`l1_compress` which is replaced by current DramL2 for clean hierarchy and no change to L1Manager"。
- LMCache 维护者没有就这一点发表过意见：LMCache #4264 至今没有任何 review，RFC #4149 下面没有 LMCache 维护者回复过设计问题。所以"压缩放在 L2"不是 LMCache 社区提出的要求，是同事为了不改 LMCache 原有的 L1 设计而做的选择。
- 更正：2026-11-23 第一次修改时写的"L1 只存未压缩 KV 这条规则是同事 zxue2 自己的设计选择"是错的。规则本身是 LMCache 原有设计，同事的选择只是不去改这条规则。

### 3.4 这些 PR 调用了哪些 IAXL 函数

- 逐层加载这条线（LMCache #5803、#5805、#5807、#5954、#6180、#6197、#5806，LMCache-Layerwise 插件，vLLM #56762）不调用任何 IAXL 函数：PR 描述、插件 README 和插件设计文档里都没有 IAXL。逐层加载是在 LMCache 主仓库自己的传输代码上重新实现的，没有复用 KVShrink 的逐层流水加载代码。
- LMCache #4264（head 1817645，11-11）在文件 `lmcache/v1/distributed/compress_adapters/iaxl_backend.py` 的类 `IaxlBackend` 里调用 IAXL 的 3 个函数：

| `IaxlBackend` 的方法 | 调用的 IAXL 函数 | 用途 |
| --- | --- | --- |
| `max_compressed_length` | `iaxl.torch_ext.zip_max_block_size(src_size)` | 算压缩后最坏情况的大小，LMCache 按这个大小预先分配输出缓冲区 |
| `compress_blocks` | `iaxl.torch_ext.zip_compress_into(srcs, dsts, dtype)` | 压缩结果写进 LMCache 分配好的缓冲区 |
| `decompress_blocks` | `iaxl.torch_ext.zip_decompress_into(srcs, dsts)` | 解压结果写进 LMCache 分配好的缓冲区 |

  字节重排、有损截断、选 QAT / IAA / CPU，都由 IAXL 内部按 `IAXL_*` 环境变量处理，所以 LMCache #4264 复用的是 KVShrink 的压缩代码。
- IAXL main 现状：commit 7838999 "feat(kv_zip): pool-free compress/decompress API for tensor lists (#66)"（作者 Yang Bin，2026-11-13 合并）导出了 `torch_ext.compress_tensors(tensors)` 和 `torch_ext.decompress_tensors(blocks, tensors)`，底层是 IAXL 已有的 `kv_zip_compress_batch` / `kv_zip_decompress_batch`。IAXL main 里没有 `zip_compress_into` / `zip_decompress_into` / `zip_max_block_size`（本地 `/home/pese/qiuyu/intel-accel-for-llm-1119` 所有分支都搜不到）。
- 两边还差两点：
  1. `compress_tensors` 由 IAXL 自己分配输出内存并返回新 tensor；LMCache #4264 要把结果写进 LMCache 已分配好的缓冲区。
  2. IAXL main 没有导出"压缩后最大长度"的函数。
  要么 LMCache #4264 改用 `compress_tensors`（多一次从 IAXL 缓冲区到 LMCache 缓冲区的拷贝），要么 IAXL 补 `*_into` 版本和最大长度函数。走哪条待问 zxue2 和 Yang Bin。
- 更正：2026-11-20 版本写的"IAXL main 目前导出的是 `Context.zip_to_mem` / `zip_wait`"不完整，漏了 `compress_tensors` / `decompress_tensors`。

## 4. 路线变化时间线（UTC 日期）

| 日期 | 事件 |
| --- | --- |
| 2026-07-18 | issue #4149（硬件压缩 RFC）提出 |
| 2026-07-27 | PR #4264（硬件压缩实现）提出 |
| 2026-08-30 | PR #4816 提出：把逐层加载整体放进 LMCache 主仓库（57 个文件，+8375 / −549；前身 #4460） |
| 2026-09-14 | vLLM PR #56762 提出 |
| 2026-09-18 | 同事在 #4149 回复：压缩 RFC 等 #4816 之后再推进 |
| 2026-09-26 | ApostaC 对 #4816 request changes，提出把逐层加载做成插件 |
| 2026-10-12 ~ 10-14 | maobaolong 与同事达成共识（见第 5.1 节），ApostaC 同意；2026-10-14 #4816 关闭（未合并）；issue #5729 提出；maobaolong 建立仓库 LMCache/LMCache-Layerwise 并给同事 maintainer 权限 |
| 2026-10-16 | LMCache 主仓库 PR #5803 #5805 #5806 #5807 与插件 PR LMCache-Layerwise#1 同时提出 |
| 2026-10-20 | 同事在 #5729 贴出性能与精度数据（第 7 节） |
| 2026-10-21 | #5803、#5807、#5805 合并 |
| 2026-10-21 | 按 maobaolong 要求把 #5806 拆小：先拆出 #5954 |
| 2026-10-29 | #5954 合并 |
| 2026-10-30 | 从 #5806 再拆出 #6180、#6197 |
| 2026-11-11 | LMCache-Layerwise#1 合并（39 个文件，+6202 / −1）；#4264 force-push（重构） |
| 2026-11-13 | #6180 合并 |
| 2026-11-20 00:12 | #6197 的 AMD CI（buildkite amd-mp-test build 1603）通过，同事请 maobaolong 触发完整 CI |

## 5. 每个 issue / PR 详情

规模列 = GitHub 统计的改动文件数、增加行数 / 删除行数。

本节所有 issue / PR 都是同事 zxue2 的（标签见文档开头）。各 PR 内容里提到的 affinity 线程、staging buffer、拷贝 kernel、`LMCacheDrivenTransferModule`、`GPUCacheContext`、server module 加载机制等，都是【LMCache 原有】部件，同事的 PR 只是给这些部件加扩展点。LMCache 维护者提出并被采纳的设计单独写明（例如 5.5 节 maobaolong 的"同名 + 子类"方案）。

| 编号 | 标题 | 状态 | 关键日期 | 规模 |
| --- | --- | --- | --- | --- |
| LMCache issue #4149 | [RFC]: Hardware-Accelerated KV Compress Adapter | Open | 提出 07-18 | — |
| LMCache issue #5729 | [new feature]: Add lmcache-layerwise plugin | Open | 提出 10-14 | — |
| LMCache #4816 | feat(mp): enable per-layer KV cache load for LMCache-driven MP mode | Closed，未合并 | 08-30 ~ 10-14 | 57 文件 +8375 / −549 |
| LMCache #5803 | feat(mp): add server_module_affinity_call for client-affinity plug-in | Merged | 10-21 | 7 文件 +366 / −12 |
| LMCache #5805 | feat(mp): add extension hooks for plugin transfer modules | Merged | 10-21 | 10 文件 +505 / −34 |
| LMCache #5807 | feat(mp): let a server module replace a built-in module | Merged | 10-21 | 5 文件 +200 / −13 |
| LMCache #5954 | refactor(csrc): split mp kernel internals into a header | Merged | 10-29 | 3 文件 +332 / −308 |
| LMCache #6180 | refactor(csrc): extract the mp kernel launcher into the kernel header | Merged | 11-13 | 2 文件 +179 / −139 |
| LMCache #6197 | feat(csrc): template the mp transfer kernel on object policies | Open | 提出 10-30 | 1 文件 +77 / −22 |
| LMCache #5806 | feat(csrc): ship native extension API headers and export the plan executor | Open | 提出 10-16 | 11 文件 +653 / −40（含 #6197 的提交） |
| LMCache #4264 | Add hardware-accelerated kv compress/decompress | Open | 提出 07-27，最近更新 11-11 | 34 文件 +4819 / −50 |
| LMCache-Layerwise #1 | Add layer-major KV store and layer-wise retrieve for LMCache MP mode | Merged | 11-11 | 39 文件 +6202 / −1 |
| vLLM #56762 | feat(DSv4): wait for per-layer KV loads before attention | Open | 提出 09-14，最近 rebase 约 11-06 | 2 文件 +56 / −0 |

### 5.1 LMCache #4816（已关闭）：逐层加载整体放进 LMCache 主仓库

- 内容：在 LMCache 主仓库里新增一整套逐层加载代码：`lmcache server --layerwise-batch N` 打开；vLLM 用 `LMCacheLayerwiseMPConnector`；新 CUDA kernel `csrc/cuda/mp_mem_kernels_layerwise.cu`；object 布局新增 `kv_interleaved`（L2TD）；新 IPC 事件池；新请求类型 `RETRIEVE_LAYERWISE`。
- 当时数据：Qwen3-32B TP2（RTX 6000）平均 TTFT 降到基线的 77.6% ~ 80.5%；DeepSeek-V4-Flash TP4 fp8，thinking off 时降到 68%，thinking on 时 102%（略慢）。
- review：andyluo7 抓到一个阻塞 bug（逐层 retrieve 读 L2TD，但继承下来的 store 仍写 2LTD，K/V 会错层），同事修复后 andyluo7 批准。ApostaC 不同意把逐层加载放进 LMCache 主仓库，建议做成插件。
- 2026-10-12 maobaolong 与同事的共识（ApostaC 10-14 同意）：
  1. 逐层加载尽量和 LMCache 主仓库解耦，同时尽量复用 LMCache 主仓库的代码。
  2. 最终目标：LMCache 主仓库里不出现任何"layerwise"概念和代码。
  3. 同事开总 issue（即 #5729）拆子任务。
  4. 子任务：LMCache 主仓库只收通用扩展点 PR；把 LMCache 主仓库的 C 代码抽象成可扩展；新建 LMCache 组织下的独立仓库放逐层加载代码并可发布 wheel；LMCache 主仓库再加一篇文档介绍逐层加载功能和安装方式。
- 同事在讨论中说明：逐层加载是硬件压缩 RFC #4149 的前置依赖；"逐层加载 + Intel QAT"已被一些 CSP 客户验证过。

### 5.2 LMCache issue #5729：改成插件的总计划

- 插件工作方式：`lmcache server --server-module '{"module_path": ..., "config": {"batch_layers": 8}}'` 加载 server 端；vLLM 通过 `kv_connector_module_path` 加载插件里的 connector。
- LMCache 主仓库只接收 4 类通用扩展点：扩展钩子、扩展 RPC、native 扩展 API、替换内置传输模块。这些扩展点都不提 layerwise，都不改 LMCache 的默认行为。
- 插件只保留逐层加载特有的 native 代码：对象指针数组上传、layer-major 偏移公式；kernel、launcher、plan executor、staging 拷贝、阶段计时都复用 LMCache 主仓库的代码。
- 计划里的三个开放问题与最终结果：
  1. native 代码由 LMCache 主仓库提供版本化 API，还是插件自己复制一份？→ 选了 LMCache 主仓库提供（#5954 → #6180 → #6197 → #5806 这条链）。
  2. 模型层号（model depth）怎么传给 server？→ 插件自己发 RPC `layerwise.set_model_depths`，LMCache 主仓库不加字段（LMCache-Layerwise README 的 Protocol 表已确认）。
  3. 替换内置传输模块用 `transfer_module_factory` 字段还是专用命令行参数？→ 两者都没用，改用 maobaolong 在 #5926 提的更简单方案，落在 #5807（同名 + 子类即替换）。
- 计划里还有 `server_module_stream`（流式 RPC，用来逐批推送"这几层已就绪"）。最终插件改为自己开一个 ZMQ PUB 端口（`frames_port`）推送，本列表里没有 `server_module_stream` 的 PR。
- 计划要求的"LMCache 主仓库加一篇介绍文档"在本列表里还没看到对应 PR。

### 5.3 LMCache #5803（已合并）：server_module_affinity_call

- 内容：新增 RPC `server_module_affinity_call`。server module 的处理函数加上 `requires_client_affinity=True` 后，经由 `server_module_affinity_call` 调用时在调用方客户端的 affinity 线程上执行，和该客户端的 store / retrieve 排在同一个线程里。
- 为什么需要：staging buffer 没有锁。插件的逐层 retrieve 要用同一块 staging buffer，必须和 store 在同一线程，否则要么在 LMCache 主仓库加锁，要么插件自己再占一块显存。
- 插件用法：`layerwise.retrieve` 通过 `server_module_affinity_call` 调用。
- 不改 `request_handler.py` 和 ZMQ / gRPC 的分发代码，两种传输都支持。

### 5.4 LMCache #5805（已合并）：传输模块的扩展钩子

- 内容：把原来写死的几处代码改成可覆盖的方法，默认实现就是原代码，行为不变：
  - `BaseCacheContext.transfer_object_group`：store() 和 retrieve() 里每次按 object group 拷贝都经过 cache context 的这个方法。
  - `LMCacheDrivenTransferModule._create_cache_context`：注册 KV cache 时创建 cache context，并传入注册方的 `instance_id`。
  - `GPUCacheContext._make_temp_buffer`：创建 staging buffer。
  - `LMCacheMPWorkerAdapter._create_transfer_context`：vLLM worker 侧创建传输上下文。
  - vLLM connector 选择 worker adapter 的方法（PR 第二个提交改成可覆盖方法；插件设计文档里写的是 `LMCacheMPConnector.create_lmcache_mp_worker_adapter`）。
- 新增契约测试 `tests/v1/multiprocess/test_mp_extension_hooks.py`：钩子签名一变，LMCache 主仓库的 CI 先挂，而不是插件挂。
- 插件用法：layer-major 的 store 和逐批 retrieve 拷贝、layer-major staging buffer、worker 侧逐层 future、vLLM connector 子类，全部通过这几个钩子接入。

### 5.5 LMCache #5807（已合并）：外部 server module 替换内置模块

- 内容：外部 server module 如果和内置模块的 `module_name` 相同，并且是内置类的子类，就替换内置模块；依赖内置模块的其他模块拿到的是外部实例。同名但不是子类时启动报错。
- 过程：同事最初实现的是 `transfer_module_factory`；maobaolong 在 #5926 给出更简单的"同名 + 子类"方案，同事并入本 PR。
- 插件用法：`LayerwiseTransferModule` 继承 `LMCacheDrivenTransferModule`，保留同一个 `module_name`，替换 LMCache 自带的 lmcache_driven 传输模块；锁、预取、store、retrieve 流程直接复用。

### 5.6 LMCache #5954（已合并）：kernel 内部代码挪进头文件

- 内容：纯搬移。把 `csrc/cuda/mp_mem_kernels.cu` 里的拷贝 kernel、device 辅助函数和 `MemoryObj4` 挪到新头文件 `mp_mem_kernels_detail.cuh`（命名空间 `lmcache_mp`），代码不改。
- 目的：插件的 CUDA 扩展可以 include 这个头文件直接复用 kernel，不用复制。
- review：maobaolong 要求保持纯搬移，把 `TwoLTDObjectOffset`、`ObjectPtrs` 挪到后续 PR（即 #6197）；ApostaC 要求不用 `using namespace`。

### 5.7 LMCache #6180（已合并）：launcher 挪进头文件

- 内容：把 kernel 启动前的参数检查、grid / block 大小计算、按 KV 格式分发（`launch_multi_layer_block_transfer`、`dispatch_by_transfer_unit`）挪进同一个头文件，接口改成裸指针 + CUDA stream；`.cu` 文件只保留 tensor 解包、device guard 和 ROCm 指针映射。行为不变。
- 目的：插件自己编译的 launcher 和 LMCache 主仓库自己的 launcher 做完全相同的检查和分发。
- review：andyluo7 没找到代码缺陷，但因为改到了 AMD 也要编译的 kernel，要求 ROCm 编译 + MP 模式 D2H / H2D 实测后才批准；maobaolong 等完整 CI 通过后批准合并。

### 5.8 LMCache #6197（审核中）：kernel 加两个模板参数

- 内容：kernel 和 launcher 增加两个模板参数，默认值就是现在的行为，LMCache 主仓库自己的调用不变：
  - `ObjectPtrs`：每个 object 的基地址从哪里取。默认 `MemoryObj4`（按值传，一次最多 4 个 object）；插件传设备端指针数组（一次最多 1024 个 object）。
  - `ObjectOffset`：object 内 (K 或 V, 层, token) 的起始位置怎么算。默认 `TwoLTDObjectOffset`（2LTD 布局）；插件传 `LayerMajorObjectOffset`（L2TD 布局）。
- 现状：
  - andyluo7 review（exact head fc79cd7）：没有 P0 / P1 缺陷，要等 #6180 合并并做 ROCm 编译和 D2H / H2D 测试。#6180 已于 11-13 合并。
  - AMD CI amd-mp-test build 1537 失败，报错是 AMD 机器的 "PCIe P2P access ... is not supported by the chipset"，同事判断是机器 BIOS 设置问题；build 1603 已通过。
  - 2026-11-20 00:12 UTC 同事请 maobaolong 触发完整 CI。仍缺 1 个 approve 才能合并。

### 5.9 LMCache #5806（审核中）：随 wheel 发布头文件 + 导出 plan executor

- 内容（建立在 #6197 之上）：
  - 把 kernel 头文件和 plan 类型头文件装进 wheel 的 `lmcache/include`，`lmcache.get_include()` 返回该目录。
  - `lmcache.cuda_ops` 导出一个带版本号的 C 函数表（PyCapsule `_ext_api`）。函数表里的 `execute_object_group_transfer` 和 LMCache 主仓库自己用的是同一个 plan executor（staging 拷贝、越界检查、launch 顺序、阶段计时），每次 kernel launch 回调插件的 C++ 函数。
  - `lmcache_ext::import_api()` 检查函数表版本和 plan 类型的结构体大小，不匹配就抛 `ImportError`。
  - 测试：头文件自包含检查、`get_include()` 检查、版本检查，以及一个只靠 `get_include()` JIT 编译的探针扩展，验证探针扩展的 D2H / H2D 结果和 LMCache 主仓库自己的结果一致。AMD 插件需要自己 hipify 头文件。
- 现状：andyluo7 review（exact head f7a4efb）没有 P0 / P1 缺陷，但要求 LMCache 主仓库在 ROCm 上编译、并给出 MP 模式 D2H / H2D 结果后才批准。还没有 approve。
- 影响：LMCache-Layerwise README 的 Requirements 写明需要"ships the native extension API (`lmcache.get_include()` and `lmcache.cuda_ops._ext_api`)"的 LMCache。所以 #6197 和 #5806 合并之前，插件只能装在打了这两个 PR 的 LMCache 上，不能装在官方发布的 LMCache 上。

### 5.10 LMCache-Layerwise 仓库（PR #1 已合并）

本节全部是【同事·插件】的设计；文中"LMCache 主仓库自带的传输模块""LMCache 主仓库的 kernel / plan executor"是【LMCache 原有】。

- 仓库：https://github.com/LMCache/LMCache-Layerwise ，包名 `lmcache-layerwise`，import 名 `lmcache_layerwise`。安装：`pip install --no-build-isolation -e .`，要对已装的 torch 和 LMCache 编译。
- 插件自己的内容：
  - `csrc/layerwise_ops.cu`：`upload_object_ptrs`（对象指针数组）、`LayerMajorObjectOffset`（L2TD 偏移）、调用 LMCache 主仓库 kernel 的 launch 回调。
  - `lmcache_layerwise/v1/multiprocess/`：`layer_major_plan.py`（每层在 object 里的位置）、`object_group_transfer.py`（layer-major store 和逐批 retrieve）、`modules/layerwise_transfer.py`（传输模块和 `layerwise.*` RPC）、`transfer_context/worker_transfer.py`（worker 侧和逐层 future）。
  - `lmcache_layerwise/v1/platform/`：layer-major CUDA cache context、IPC 事件池。
  - `lmcache_layerwise/integration/vllm/`：vLLM connector 和 worker adapter。
- 使用：
  - server：`lmcache server ... --supported-transfer-mode lmcache_driven --server-module '{"module_path": "lmcache_layerwise.v1.multiprocess.modules.layerwise_transfer", "config": {"batch_layers": 4}}'`
  - vLLM：`--kv-transfer-config '{"kv_connector": "LMCacheLayerwiseMPConnector", "kv_connector_module_path": "lmcache_layerwise.integration.vllm.lmcache_mp_connector", "kv_role": "kv_both", "kv_load_failure_policy": "recompute"}'`
  - `kv_load_failure_policy` 必须设 `"recompute"`：逐层加载失败时块会报给 vLLM 重算；vLLM 默认 `"fail"` 会直接中止请求。
- server 和 vLLM 必须配对：server 加载插件 + vLLM 用插件 connector 才是逐层加载；server 加载插件 + vLLM 用普通 `LMCacheMPConnector` 时所有 retrieve 都失败；server 不加载插件 + vLLM 用插件 connector 时注册失败。
- main 分支提交：10-14 first commit；10-21 首版；10-30、10-31 两个修复；11-10 "fix: follow LMCache's transfer-context move and API changes"、"feat: wait per layer batch for pipelined decompression"；11-11 PR #1 合并。
- 设计文档第 13 节列出的限制：
  - 开 `--separate-object-groups` 时多个 object group 依次加载，重叠只发生在最后一个 object group 内。
  - 只支持 CUDA。
  - object 里没有布局标记：同一台 `lmcache server` 只能二选一（LMCache-Layerwise 插件，或 LMCache 主仓库自带的传输模块）；共享 L2 的多台 server 必须一致，切换前要清空 L2，否则读到另一种布局的数据会得到错误 KV。
  - "这几层已就绪"的消息（frame）可能丢；丢了只损失重叠，不影响正确性。

### 5.11 vLLM #56762（审核中）：DeepSeek V4 在 attention 前等待本层 KV

- 问题：vLLM 里普通 attention 层经过装饰器 `@maybe_transfer_kv_layer`，装饰器会调用 KV connector 的 `wait_for_layer_load`。DeepSeek V4 的 `DeepseekV4Attention` 自己调 attention、直接注册进 `static_forward_context`，不经过该装饰器，所以逐层加载时 DeepSeek V4 可能读到还没拷到的 KV。
- 内容：新增 `maybe_wait_for_kv_layer()`（和 `maybe_transfer_kv_layer` 用同样的判断条件），在 `DeepseekV4Attention._prepare_and_attn` 里写 KV、调 indexer、调 compressor 之前调用。2 个文件，+56 行。
- 现状：2026-09-14 提出，指定 reviewer LucasWilkinson、MatthewBonanni、zyongye；同事 09-20、10-20、约 11-06 三次催 review，至今只有机器人评论；约 11-06 rebase 解决了冲突。vLLM PR 默认不跑完整 CI，需要维护者触发。
- 不合并的影响（来自 LMCache-Layerwise 设计文档 3.2 节）：插件在第一次看到 vLLM 调用 `wait_for_layer_load` 之前，每个 retrieve 都等全部拷完再交给 vLLM（并打印一次警告）。所以 DeepSeek V4 不打 #56762 时结果正确，但没有逐层重叠。Qwen3-32B 走普通 attention 层，不需要 #56762。

### 5.12 LMCache issue #4149（RFC，Open）：硬件加速 KV 压缩

本节是【同事·RFC】：RFC 里的设计没有按原样实现，已实现部分见 5.13 节 LMCache #4264。

- 内容：新模块 `lmcache/v1/distributed/compress_adapters/`，与 `serde/`、`l2_adapters/` 平级；统一硬件接口 `AccelCompressBackend`（compress / decompress / max_compressed_length / close）。三条压缩路径：
  1. 只用 Intel 加速器（serde 名 `accel_kv_compress`）：bf16 → 可选有损截断低位尾数 → 字节重排 → QAT 或 IAA 压缩。
  2. GPU 先 TurboQuant 量化，再用 QAT 或 IAA 压缩。
  3. 主机侧 QAT / IAA 压缩，加载时把压缩数据直接 H2D，由 NVIDIA Decompression Engine（DE，nvCOMP）在 GPU 上解压，节省 PCIe 带宽。
- 讨论：09-18 同事说等 #4816 之后推进；约 11-06 同事回复社区贡献者 mynotwo：#4149 将基于逐层加载（#5729），#4264 在 #5729 完成后重构；预处理（字节重排、截断）由 CPU 做，压缩由硬件做，暂无用 GPU 算力做无损压缩的计划。
- 社区相关工作：mynotwo 与 rob-9 在 issue #4498 讨论 BF16 字节拆分 + Zstd，表示以 #4264 为参考、不另起格式；rob-9 的 #5479（GPU 解压用的可移植压缩记录格式，draft）和 ECMGit 的 #6740（[RFC][MP] serde 扩展：有界文件读取和设备端 codec，draft）都引用了 #4264。

### 5.13 LMCache #4264（审核中，重构中）：硬件加速 KV 压缩 / 解压实现

- 内容（以下每一条都是【同事·未合并】，除非另外标注）：
  - 新 serde `accel_kv_compress`，压缩用【KVShrink】IAXL 的 kv_zip codec，由 IAXL 选择 QAT、IAA 或 CPU；字节重排和有损截断由 `IAXL_*` 环境变量控制。挂接方式沿用【LMCache 原有】serde 框架和 `SerdeL2AdapterWrapper`。
  - 新 L2 adapter `dram`：内存里的 LRU 字典，存压缩后的字节。
  - 修改【LMCache 原有】的 `fs` L2 adapter：允许"读到的字节比缓冲区短"（压缩文件更短）。
  - 修改【LMCache 原有】的 `SerdeL2AdapterWrapper`：对 `dram` L2，压缩结果先写进每个线程自己的临时缓冲区，再一次性拷成刚好大小的 `bytes` 交给 `dram` L2 保存。
  - 自描述容器格式（28 字节头 + 每块压缩长度），数据切成 `num_groups` 组，每组可单独解压。
  - `pipelined_load`：压缩字节到达即报告加载完成，后台逐组解压；`FillTracker` 记录每个 object 已写到哪里，读者只等自己需要的字节。【同事·插件】LMCache-Layerwise 的流水解压（插件设计文档 4.5 节）就是等 `FillTracker` 写到当前这批层的末尾再拷这批层，建议 `num_groups` = 层数 / `batch_layers`。
  - `DramPartitionCoordinator`：用 `--total-memory-budget-gb` 把一块 DRAM 切给 L1 和 `dram` L2（`--l1-fraction` 默认 0.3），以及水位线和 `--enable-pressure-eviction`。
  - 部署：DRAM L2 + 本地 SSD、只用 SSD 已验证；远端存储（`nixl_store`）未验证。部署组合是同事写的；"存的时候写到所有 L2 adapter""读的时候读第一个有数据的 adapter""`--l2-store-policy skip_l1`"都是【LMCache 原有】的 L2 store / prefetch policy。
- 与 RFC #4149 的差别：【同事·RFC】里的 `l1_compress`（在 L1 内压缩）被 `dram` L2 替代，L1Manager 不改，即沿用【LMCache 原有】"L1 只存未压缩 KV"的设计。
- 现状：没有任何 review；09-28 被机器人标 stale，同事回复"等 LMCache MP 逐层加载启用后继续"；上周（GitHub 只显示 "last week"）yao-matrix 问是否还需要，同事回复"保留，重构中"；API 记录的最近更新是 11-11 15:11 UTC（force-push）。
- IAXL 接口：LMCache #4264 调用 IAXL 的 `zip_max_block_size` / `zip_compress_into` / `zip_decompress_into`；IAXL main 只有 `compress_tensors` / `decompress_tensors`（IAXL #66），两边接口还没对上，细节见 3.4 节。

## 6. 依赖关系图

箭头 A → B 表示 B 依赖 A（A 合并后 B 才能在官方版本上使用）；虚线表示"被替换为"。

```mermaid
flowchart TD
    PR4816["LMCache #4816 逐层加载整体进 LMCache 主仓库（已关闭）"]
    I5729["LMCache issue #5729 插件总计划"]
    PR4816 -.被替换为.-> I5729
    I5729 --> PR5803["LMCache #5803 affinity 线程上的 RPC（已合并 10-21）"]
    I5729 --> PR5805["LMCache #5805 传输模块扩展钩子（已合并 10-21）"]
    I5729 --> PR5807["LMCache #5807 外部模块替换内置模块（已合并 10-21）"]
    I5729 --> PR5954["LMCache #5954 kernel 挪进头文件（已合并 10-29）"]
    PR5954 --> PR6180["LMCache #6180 launcher 挪进头文件（已合并 11-13）"]
    PR6180 --> PR6197["LMCache #6197 kernel 模板参数（审核中）"]
    PR6197 --> PR5806["LMCache #5806 头文件进 wheel + 导出函数表（审核中）"]
    PR5803 --> PLUGIN["LMCache-Layerwise 插件（PR #1 已合并 11-11）"]
    PR5805 --> PLUGIN
    PR5807 --> PLUGIN
    PR5806 --> PLUGIN
    VLLM["vLLM #56762 DeepSeek V4 逐层等待（审核中）"] --> PLUGIN_DSV4["DeepSeek V4 上的逐层重叠"]
    PLUGIN --> PLUGIN_DSV4
    I4149["LMCache issue #4149 硬件压缩 RFC"] --> PR4264["LMCache #4264 accel_kv_compress（审核中，重构中）"]
    PR4264 --> PIPE["插件流水解压：解压一批层的同时拷前一批层"]
    PLUGIN --> PIPE
```

## 7. 已有的性能与精度数据（同事测，不是我们测）

- 来源：同事 2026-10-20 发在 issue #5729 的评论 https://github.com/LMCache/LMCache/issues/5729#issuecomment-6284838871
- 回答的问题：LMCache-Layerwise 插件（逐层加载）比 LMCache 默认的 per-chunk 加载，TTFT 降多少；精度是否不变。
- 运行的程序：vLLM（打了 vLLM #56762）+ `lmcache server`（MP 模式）。压测工具 `lmcache bench engine --workload long-doc-qa`，每篇文档 10,000 token。vLLM 加 `--no-enable-prefix-caching`，vLLM 自己的前缀缓存不命中，命中全部来自 LMCache。GPU：RTX 6000D。
- 对比的两种配置：
  - 基线（per-chunk）：LMCache 主仓库 `origin/dev` d75ab6f34。
  - 插件：LMCache-Layerwise 3b2f448 + LMCache 主仓库 #5803 #5805 #5806 #5807，基于 d75ab6f34。
- 模型：DeepSeek-V4-Flash TP4（fp8 KV cache，`batch_layers` 8）；Qwen3-32B TP2（`batch_layers` 4）。
- 原文没有给出每格的请求数和重复次数。

TTFT 表的列说明：
- **模型，server 选项**：`--separate-object-groups` 是 `lmcache server` 选项，DeepSeek-V4-Flash 开和关各测一次；Qwen3-32B 只有一个 object group，不区分。
- **1 in flight / 4 in flight**：压测时同时在途的请求数为 1 / 4。#4816 的命令用 `--ldqa-num-inflight-requests 4`，所以推测这两列就是该参数取 1 和 4（推测，原文未写参数名）。
- **单元格**：平均 TTFT（毫秒），基线 → 插件，括号里是变化百分比，负数 = 插件更快。
- **thinking on / off**：对话模板的 `enable_thinking`（#4816 的 thinking off 命令用 `--rag-template-kwargs enable_thinking=false`）。

TTFT，thinking on：

| 模型，server 选项 | 1 in flight | 4 in flight |
| --- | --- | --- |
| DeepSeek-V4-Flash，开 `--separate-object-groups` | 84.60 → 81.72（−3.4%） | 196.75 → 173.63（−11.8%） |
| DeepSeek-V4-Flash，关 `--separate-object-groups` | 102.42 → 98.52（−3.8%） | 217.89 → 221.32（+1.6%） |
| Qwen3-32B | 127.14 → 88.80（−30.2%） | 361.75 → 281.34（−22.2%） |

TTFT，thinking off：

| 模型，server 选项 | 1 in flight | 4 in flight |
| --- | --- | --- |
| DeepSeek-V4-Flash，开 `--separate-object-groups` | 78.87 → 74.73（−5.2%） | 174.06 → 107.31（−38.3%） |
| DeepSeek-V4-Flash，关 `--separate-object-groups` | 95.20 → 91.21（−4.2%） | 188.23 → 134.48（−28.6%） |
| Qwen3-32B | 142.65 → 102.68（−28.0%） | 366.37 → 263.33（−28.1%） |

同事备注：DeepSeek-V4-Flash 关 `--separate-object-groups`、thinking on、4 in flight 一格（+1.6%）待进一步分析。

GSM8K 精度表：200 题，每种配置跑 2 次，单元格里两个数字是两次的准确率。列说明：**vLLM only** = 不接 LMCache；**LMCache per-chunk** = 基线；**插件** = LMCache-Layerwise。

| 模型 | vLLM only | LMCache per-chunk | 插件 |
| --- | --- | --- | --- |
| DeepSeek-V4-Flash（16-shot，最多 512 token） | 0.970 / 0.960 | 0.955 / 0.965（开和关 `--separate-object-groups` 相同） | 开 `--separate-object-groups`：0.965 / 0.955；关：0.980 / 0.960 |
| Qwen3-32B（5-shot，最多 256 token） | 0.635 / 0.640 | 0.645 / 0.630 | 0.620 / 0.625 |

同事结论：三种配置差异在 200 题的随机波动范围内（约 ±3 个百分点）。

这些数据没有覆盖：压缩（#4264）、流水解压、DSA、以及我们 B300 / 6000D 上 KVShrink 的配置。

## 8. 待办与卡点

| 事项 | 卡在哪 | 谁能推动 |
| --- | --- | --- |
| LMCache #6197 合并 | AMD CI 已过，等完整 CI 和 1 个 approve | maobaolong 触发 CI；andyluo7 / maobaolong approve |
| LMCache #5806 合并 | 依赖 #6197；andyluo7 要 ROCm 编译 + MP 模式 D2H / H2D 结果 | 同事补 AMD 结果 |
| 插件能装在官方 LMCache 上 | 等 #6197、#5806 都合并并发版 | — |
| DeepSeek V4 上的逐层重叠 | vLLM #56762 无人 review | 需要找 vLLM 维护者（DSv4 / attention 方向） |
| 硬件压缩进 LMCache 主仓库 | LMCache #4264 重构中、无 review；LMCache #4264 调用的 3 个 IAXL 函数和 IAXL main 现有的 `compress_tensors` / `decompress_tensors` 对不上 | zxue2；Yang Bin（IAXL #66 作者） |
| LMCache 主仓库里的介绍文档 | #4816 共识第 4 条要求，本列表里没有对应 PR | 同事 |
| DSA + GDRCopy、按并发动态选同步 / 异步加载 | 没有出现在任何 issue / PR 里 | 待定 |
