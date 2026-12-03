# LMCache / LMCache-Layerwise 技术问答记录

- 记录时间：2026-11-25；11-26 补充第 3.3 节和第 11 节。内容来自 2026-11-20 ~ 11-26 对话里的技术问答，按主题整理，不按时间顺序。编镜像的过程另见 `layerwise-image-build.zh-CN.md`；各 PR 的进度另见 `kvshrink-upstream-pr-status.zh-CN.md`。
- 说明：11-25 03:16 之前的对话原文已不在对话记录里。本文中那段时间的回答，以状态文档里已写下的内容为准，并对其中几条重新查过 LMCache 代码（文中写"已复核"的条目）。
- 仓库名称：
  - LMCache 主仓库 = github.com/LMCache/LMCache；
  - 插件仓库 = github.com/LMCache/LMCache-Layerwise（同事 zxue2 写的按层取 KV 的插件）；
  - IAXL = Intel 的 intel-accel-for-llm 仓库（KVShrink 所在）。
- "谁的设计"标签：
  - 【LMCache 原有】= LMCache 主仓库本来就有，不是同事写的；
  - 【同事·已合并】/【同事·未合并】= 同事给 LMCache 主仓库提的 PR；
  - 【同事·插件】= 插件仓库里的代码；
  - 【KVShrink】= IAXL / KVShrink 的代码。
- 代码位置里的行号以读代码时的版本为准：LMCache dev 2a5d026c（11-20）或 3bfa771a（11-13），插件 main 0f9f1fd（11-11）。

## 1. LMCache MP 模式

### 1.1 MP 模式是什么，和 KVShrink 的进程结构有什么不同

```text
KVShrink（缓存引擎在 vLLM 进程里）：
  vLLM worker 进程（每个 TP rank 一个）
    ├─ 模型
    ├─ KVShrinkConnector（vLLM KVConnector 接口）
    └─ IAXL KVStore：DDR pool、QAT/IAA 压缩、DSA 拷贝，全部在这个进程里

LMCache MP 模式（缓存引擎在另一个进程里）：
  vLLM worker 进程（每个 rank 一个）              lmcache server 进程（每台机器一个）
    ├─ 模型                                       ├─ L1（CPU pinned 内存）、L2
    └─ LMCacheMPConnector  ── ZMQ/gRPC 请求 ──►   ├─ 哈希、查询、淘汰
       （也是 vLLM KVConnector 接口，             └─ GPU↔CPU 拷贝（lmcache_driven：
         只负责发请求）     ◄── CUDA IPC ───          通过 CUDA IPC 直接读写 vLLM 的 KV 显存）
```

- vLLM 一侧仍是 vLLM KVConnector：`LMCacheMPConnector` 继承 vLLM 的 `KVConnectorBase_V1`【LMCache 原有】，和 `KVShrinkConnector` 用同一套接口。
- 缓存的内存、查询、拷贝都在独立进程 `lmcache server` 里。vLLM 启动时把 KV 显存的 CUDA IPC handle 交给 `lmcache server`，之后由 `lmcache server` 直接往 vLLM 的显存里拷数据。
- LMCache 还有 in-process 模式（缓存引擎在 vLLM 进程里），结构和 KVShrink 一样；MP 模式是后来加的。

### 1.2 为什么要做 MP 模式

LMCache 文档 `docs/source/mp/index.rst` 的 "Key Benefits"【LMCache 原有】：

1. 进程隔离：缓存出问题不会把 vLLM 推理进程搞崩。
2. 不和推理抢 Python GIL、不占推理路径上的 CPU：哈希、内存管理、L2 读写都在另一个进程里做。
3. 同一台机器上多个 vLLM 实例共享一个 L1 缓存，KV 复用率更高。
4. 缓存用的 CPU 内存和推理用的 GPU 资源可以分开扩缩。
5. 内置 L1 + L2 多层存储和监控指标。

### 1.3 MP 模式能不能用 vLLM KVConnector 的 `wait_for_layer_load`

能，插件用的就是 vLLM KVConnector 的 `wait_for_layer_load`，和 KVShrink 一样。

- vLLM 在每一层 attention 之前调用 connector 的 `wait_for_layer_load(layer_name)`。
- LMCache 自带的 `LMCacheMPConnector.wait_for_layer_load` 函数体只有一行 `return`【LMCache 原有，`lmcache/integration/vllm/lmcache_mp_connector.py`】。所以 LMCache 默认是 per-chunk：整段 KV 拷完才开始 forward。
- 插件的 `LMCacheLayerwiseMPConnector` 继承 `LMCacheMPConnector`，重写 `wait_for_layer_load`【同事·插件】：层名 → 模型层号 → 注册序号 → 在当前 CUDA stream 上等待 `lmcache server` 记录的那个 CUDA event。
- 同事给 vLLM 提的 #56762，修的就是 DeepSeek V4 不调用 `wait_for_layer_load` 的问题。

和 KVShrink 的真正差别：

- KVShrink 的拷贝在 vLLM worker 进程自己里发生，"某一层已拷好"在本进程内就知道。
- LMCache MP 模式的拷贝在 `lmcache server` 进程里发生，"某一层已拷好"要跨进程传过来。插件为此做了两样东西【同事·插件】：
  1. IPC event：注册时 `lmcache server` 创建一批 CUDA event，用 `cudaIpcGetEventHandle` 导出给 vLLM 进程；每拷完一批层，在其中一个 event 上做记录。
  2. frame：`lmcache server` 通过一个 ZMQ PUB 端口（配置 `frames_port`）发消息，告诉 vLLM 这批层对应哪一个 event。

## 2. object 和布局

### 2.1 object 是什么

object = LMCache 存 KV 的基本单位 = 一个 chunk 在某一个 TP rank 上、所有层的 K 和 V，放在一块连续内存里【LMCache 原有】。

- chunk：连续的 `chunk_size` 个 token，例如 256。
- 在 L1 里，一个 object 是一个 `MemoryObj`（具体是 `TensorMemoryObj`，一段 CPU pinned 内存）。
- 索引键是 `ObjectKey`，主要字段：`chunk_hash`（这个 chunk 的 token 哈希）、`kv_rank`（TP 等并行位置）、`model_name`、`object_group_id`、`cache_salt`。

### 2.2 两种 object 内布局

设 L = 层数，T = chunk 的 token 数，D = 每个 token 的 KV 宽度（KV head 数 × head_dim）。

| 布局 | 一个 object 里的字节顺序 | 谁的设计 |
|---|---|---|
| 默认 2LTD `[2, L, T, D]` | `[第 0 层 K][第 1 层 K]…[第 L-1 层 K][第 0 层 V]…[第 L-1 层 V]` | 【LMCache 原有】 |
| 按层排列 L2TD `[L, 2, T, D]` | `[第 0 层 K, V][第 1 层 K, V]…[第 L-1 层 K, V]` | 【同事·插件】 |

按层排列后，前 N 层的 K 和 V 是 object 开头的一段连续字节，可以先只拷这一段、先通知 vLLM 算前 N 层。默认布局下第 0 层的 K 和 V 隔得很远，做不到"先拷前几层"。插件"每次存储都把 object 按层排列写入"，说的就是 object 内部用 L2TD 顺序。

### 2.3 `[L, 2, T, D]` 必须和 vLLM 的 KV 布局一致吗

不需要。`[L, 2, T, D]` 只是 LMCache object 自己的内部布局，vLLM 的 KV 布局不动。

- vLLM 的 KV cache 是分页的 block，每层一个 tensor，排列方式由 attention backend 决定（例如 NHD / HND）。LMCache 用 `EngineKVFormat` 和 `PageBufferShapeDesc` 描述这个布局【LMCache 原有】。
- 两种布局之间的转换由 CUDA kernel 完成：读写 vLLM 一侧时按 `EngineKVFormat` 算地址；读写 object 一侧时按 `ObjectOffset` 模板参数算地址。默认的 `TwoLTDObjectOffset` 是【LMCache 原有】；插件的 `LayerMajorObjectOffset` 靠同事给 LMCache 加的模板参数（LMCache #6197，【同事·未合并】）。
- 真正必须一致的地方：所有读写同一批 object 的代码必须用同一种布局，包括存储、读取，以及共享同一个 L2 的所有 `lmcache server`。object 里没有布局标记，读的一方分不出是哪种布局。

### 2.4 `upload_object_ptrs` 里的"object 指针"是什么

不是 L1 里 `MemoryObj` 的 CPU 地址，而是 object 被搬到 GPU 临时缓冲区之后的 GPU 地址。依据：LMCache `csrc/kv_transfer_plan_types.h` 里 `KernelGroupSpec.lmcache_objects_ptrs` 的注释 "temp GPU buffer ptr per slot"。

读取时数据走两步【LMCache 原有】：

1. L1 里的 `MemoryObj`（CPU pinned）用 `cudaMemcpyAsync` 拷进 GPU 临时缓冲区。
2. CUDA kernel 从 GPU 临时缓冲区把数据分散写进 vLLM 的各个 KV block；kernel 需要知道每个 object 在临时缓冲区里的 GPU 地址，即"object 指针"。

为什么插件要上传指针数组：

- LMCache 自带的 launcher 把最多 4 个指针放进 `MemoryObj4`，作为 kernel 参数按值传入【LMCache 原有】。
- 插件每批只拷每个 object 的"前 N 层"一小段，GPU 临时缓冲区里能放很多个 object 的小段，一次 launch 可能覆盖几十上百个 object，所以插件把指针放进设备端数组（最多 1024 个）再传给 kernel【同事·插件】。

## 3. GPU 和 CPU 之间怎么拷（lmcache_driven 传输）

### 3.1 两条拷贝路径

来源：LMCache 设计文档 `docs/design/v1/multiprocess/lmcache_driven_transfer_copy_paths.md`（标题 "Kernel vs Direct Copy Path"，`direct` 和 `kernel` 是 LMCache 自己给两条路径起的名字）。两条路径都是【LMCache 原有】。CE = GPU copy engine（GPU 上专门做拷贝的硬件，不占 SM）。

| 路径 | 拷贝方法 | 占用的 GPU 资源 | 什么时候走 |
|---|---|---|---|
| `direct`（能用时优先） | 每个 chunk 调一次 `cudaMemcpyBatchAsync`，在 L1 的 pinned 内存和 vLLM 的 KV block 之间拷，不经过 GPU 临时缓冲区 | 只用 CE，不用 SM | 下面 4 条全部满足 |
| `kernel`（兜底） | 先 `cudaMemcpyAsync` 拷进 GPU 临时缓冲区（4 个槽位），再由 kernel `multi_layer_block_kv_transfer` 分散写进各个 KV block；存储方向相反 | 第一步用 CE；分散写用 SM | 其余情况 |

走 `direct` 路径的 4 个条件（本机镜像里的 LMCache 10-30 版本，`lmcache/v1/multiprocess/object_group_transfer.py`）：

1. `_HAS_BATCH_MEMCPY_ASYNC` 为 True：LMCache 的 C++ 扩展编译时 CUDA ≥ 12.8（所以编进了 `execute_direct_copy_transfer` 函数），并且运行时 `batch_memcpy_supported()` 查到 CUDA runtime 和 driver 版本都 ≥ 12.8。进程启动时查一次。
2. `direct_copy_format_supported(vLLM 的 KV 布局)` 为 True：vLLM KV 布局里，一层的一个 block（block 内全部 token × 全部 head × head_dim）是一段连续内存，可以用一次拷贝搬完。head 在 token 前面的 HND 布局等不满足。
3. 调用方传了 `block_ids_host`（CPU 上的 block 编号列表）。
4. 要拷的 object 里没有 GDS object。

- 没有配置项可以选路径。设计文档原话："There is no configuration knob: the direct path is taken whenever it can be." CUDA 上想强制走 `kernel` 路径只能改代码（让调用方不传 `block_ids_host`）。只有 ROCm 有环境变量 `LMCACHE_ROCM_ENABLE_BATCH_MEMCPY`。
- LMCache dev 在 10-30 之后又加了第 5 条：每层每个 block ≥ 32 KB，否则走 `kernel` 路径。本机用的 10-30 版本没有这条。
- 插件只走 `kernel` 路径【同事·插件】，也没有配置项。代码：插件的 `transfer_object_group`（`lmcache_layerwise/v1/platform/devices/cuda/cache_context.py`）第一行 `del block_ids_host`，第 3 条永远不满足。原因：
  - 插件自己写的理由（同一函数的 docstring）："`block_ids_host` only feeds LMCache's direct copy, which moves objects in the token-major layout, so it is unused." 即 `direct` 路径按 LMCache 自己的 object 布局 `[kv, layer, tokens, nh*hs]` 算地址，插件的 object 是按层排列的 `[layer, kv, tokens, nh*hs]`。
  - 插件取 KV 时每次只拷 `batch_layers` 层，每拷完一批记录一个 CUDA event 通知 vLLM；LMCache 的 `run_direct_transfer` 参数里没有层范围，也没有 event，一次调用拷完一个 chunk 的全部层。
  - 推断（未验证）：vLLM 0.33 把 K 和 V 放在同一个 block 里（kv = 1），这时两种 object 布局的字节顺序一样，第一个原因在本机不起作用；第二个原因仍然成立。
- KVShrink 有两种拷贝方式【KVShrink】：
  - `IAXL_DSA_GD_ENABLE=0`（IAXL main 和 1119 仓库 setvars.sh 的默认值）：用 `cudaMemcpy3DBatchAsync`，只用 CE，不用 SM。
  - `IAXL_DSA_GD_ENABLE=1`：用 GDRCopy 把 GPU 显存映射成 CPU 可见地址，由 Intel DSA 批量写入，不用 CE，也不用 SM。
- 没有任何 LMCache issue / PR 提到 DSA。

### 3.2 布局转换（kernel 分散写）耗时多吗

- 这一步不是插件新加的：LMCache 默认的 per-chunk 加载走的也是同一个 kernel。插件只换了 object 一侧的地址公式，每个字节仍只搬一次。
- LMCache 团队在 H200 上的实测（同一份设计文档）：

| 场景 | 结果 |
|---|---|
| 每层每个 block 4–16 KB（常见 GQA 模型做 TP 切分后都在这个范围） | `kernel` 路径更快，`direct` 路径慢 1.5–4 倍 |
| 每层每个 block 32–128 KB | `direct` 路径用时是 `kernel` 路径的 0.87–0.94 |
| block 很大但很少（Kimi Linear：每个 chunk 7 个 1.1 MB 的 block） | kernel 只起 7 个 thread block，约 24 GB/s，成了瓶颈；换 `direct` 后 128k token 的存储从每 rank 26.6 ms 降到 19.7 ms |

- 本机实际大小：vLLM 0.33 的 FLASH_ATTN 把 K 和 V 放在同一个 block 里，每层 tensor 形状 (blocks, 16, 4, 256)，每层每个 block = 16 × 4 × 256 × 2 字节 = 32 KB，落在第二行。本机 LMCache 不装插件时实际走 `direct` 路径（见 3.3）。（11-25 写的"每层每个 block 的 K = 16 KB，走 `kernel` 路径"是错的：当时没有算上 V，也没有核对本机 LMCache 版本的选择规则。）
- 本机实测：测量脚本 `layerwise-image/bench_scatter_kernel.py` 已写好、还没跑，所以"毫秒级还是微秒级"目前没有本机数据。

### 3.3 本机 benchmark 三种配置实际用的拷贝方式（11-26 核实）

本机 benchmark = 第 11 节的 issue #5729 复现（Qwen3-32B TP2，vLLM 0.33.0 的 KV 布局在 LMCache 里识别为 `NL_X_NB_BS_NH_CS`，token-major，每层每个 block 是一段连续的 32 KB）。

| 配置 | 取 KV（CPU → GPU） | 存 KV（GPU → CPU） | 用 CE 还是 SM | 依据 |
|---|---|---|---|---|
| lmcache-perchunk（LMCache 自带，不装插件） | `direct` 路径：每个 chunk 调一次 `cudaMemcpyBatchAsync`，在 pinned 内存和 vLLM KV block 之间拷 | 同左，方向相反 | 只用 CE | 在镜像里实测：`_HAS_BATCH_MEMCPY_ASYNC = True`，`direct_copy_format_supported(NL_X_NB_BS_NH_CS) = True`；`lmcache_driven_transfer.py` 的存和取两处调用都传了 `block_ids_host`；server log 没有 "not eligible for the direct copy path" 警告 |
| lmcache-layerwise（装插件） | `kernel` 路径：`cudaMemcpyAsync` 把 object 拷进 GPU 临时缓冲区，再由 kernel `multi_layer_block_kv_transfer` 分散写进 vLLM KV block | `kernel` 路径：kernel 先从 vLLM KV block 收集到 GPU 临时缓冲区，再 `cudaMemcpyAsync` 拷回 pinned 内存 | CE 拷贝 + SM 分散写/收集 | 插件的 `transfer_object_group`（`lmcache_layerwise/v1/platform/devices/cuda/cache_context.py`）第一行 `del block_ids_host`，然后调用 LMCache 的 `execute_object_group_transfer`（`csrc/cuda/mp_mem_kernels.cu`：`lmcache_memcpy_async` 中转 + `launch_multi_layer_block_transfer`） |
| kvshrink（DSA 关） | `cudaMemcpy3DBatchAsync` | `cudaMemcpy3DBatchAsync` | 只用 CE | vLLM log：`[kv_xfer] copy_chunks_batch H2D: using CUDA backend (cudaMemcpy3DBatchAsync)`，D2H 同样 |
| kvshrink（DSA 开） | Intel DSA 经 GDRCopy 映射写 GPU 显存 | Intel DSA 经 GDRCopy 映射读 GPU 显存 | CE 和 SM 都不用 | 11-26 kvshrink-nozip-dsa-omp4 的 vLLM log：`[kv_xfer] copy_chunks_batch H2D: using Intel DSA backend`，D2H 同样，没有出现 "using CUDA backend" |

- 所以本次 benchmark 里，LMCache 不装插件时和 KVShrink（DSA 关）都只用 CE；只有装插件的 LMCache 用 SM 做分散写。

## 4. 插件的 `batch_layers`

`batch_layers` 是插件在 `lmcache server` 一侧的配置【同事·插件】：`lmcache server` 每拷完 N 层，通知一次 vLLM。

以 Qwen3-32B（64 层）、`batch_layers` 4 为例：

1. 一次读取分成 64 ÷ 4 = 16 批：第 1 批是所有命中 chunk 的第 0–3 层，第 2 批是第 4–7 层，依此类推。
2. 每拷完一批，`lmcache server` 在对应的 CUDA event 上做记录，并发一条 frame。
3. vLLM 算第 0 层 attention 前，`wait_for_layer_load` 等第 1 批的 event；等到后开始算第 0–3 层，此时第 4–7 层还在拷。

N 的取舍：N 越小，vLLM 越早开始算，但 event、frame、kernel launch 次数越多；N 越大则相反。同事的测试里 Qwen3-32B 用 4，DeepSeek-V4-Flash 用 8（43 层 → 6 批）。

和 KVShrink 的对应：

- `batch_layers` 是"就绪信号的粒度"；KVShrink 的逐层流水是每一层各自就绪。
- KVShrink 的 `KVSHRINK_VLLM_KV_ASYNC_LOAD_LAYERS`（异步加载时前多少层到齐就让请求开始跑）是另一回事，插件没有对应参数。插件设计文档 3.2 节写明插件一律按同步加载处理，只靠 `wait_for_layer_load` 逐层等待。

## 5. L1、L2 和 serde

### 5.1 L1 和 L2 是什么

全部【LMCache 原有】，只有 `dram` L2 adapter 例外。

- L1：`lmcache server` 进程内的 CPU pinned 内存池，永远存未压缩的 KV，大小由 `--l1-size-gb` 设置。GPU 和 CPU 之间的拷贝只在 L1 和 GPU 之间进行。
- L2：L1 之后的存储层，用 `--l2-adapter` 配置，可以配多个（例如 `fs` 本地文件、`nixl_store`、`s3`、`valkey`）。
- `dram` L2 adapter（压缩数据放在内存里）是【同事·未合并】（LMCache #4264）。LMCache dev 里另有一个也叫 "dram" 的 L1 介质类型（`L1BackendType.DRAM`），两者不是一回事。

### 5.2 数据什么时候从 L1 写到 L2（已复核）

- 写穿（write-through）、异步：object 写进 L1 完成后，L1 manager 通知 store controller；store controller 的 `on_l1_keys_write_finished` 只把 key 放进待写队列并发信号，由后台线程写到 L2【LMCache 原有，`lmcache/v1/distributed/storage_controllers/store_controller.py`】。
- L1 淘汰不会把数据写到 L2：LRU、ARC、isolated LRU 三种淘汰策略的默认去向都是 `EvictionDestination.DISCARD`（直接丢弃）；`EvictionDestination.L2_CACHE` 只有定义，没有任何地方用到【LMCache 原有】。

### 5.3 L1 和 L2 里的数据会不会重复

本节全部是【LMCache 原有】的 L2 store / prefetch policy（`--l2-store-policy`、`--l2-prefetch-policy`）。

| 阶段 | `default` 策略 | `skip_l1` 策略 |
|---|---|---|
| 存：chunk 先进 L1，再写到 L2 | 写到每一个 L2 adapter，L1 副本保留，重复。L1 副本之后只会被 L1 自己的淘汰删掉 | 写到每一个 L2 adapter，写成功后立即删掉 L1 副本 |
| 读：L2 命中时先读回 L1，再从 L1 拷到 GPU | 读配置顺序里第一个有这个 chunk 的 L2 adapter，读回的副本留在 L1 | 读完就删掉 L1 里的副本 |

- `skip_l1` 是 LMCache 原有选项（maobaolong），不是同事加的。同事在 LMCache #4264 描述里的示例命令用了 `--l2-store-policy skip_l1`：压缩数据只在 `dram` L2 存一份，L1 基本只当中转区，作用接近 KVShrink 的 ScratchPool。
- B300 压测里的 LMCache 只配了 L1、没配 L2，不存在 L1 / L2 重复。

### 5.4 L2 里存的是什么数据结构，还是 `MemoryObj` 吗

L1 和 L2 交接数据时用 `MemoryObj`；存进 L2 之后的样子由每个 L2 adapter 自己决定，一般不再是 `MemoryObj`。

- L2 adapter 接口【LMCache 原有，`lmcache/v1/distributed/l2_adapters/base.py`】：
  - `submit_store_task(keys, objects)`：store controller 把 L1 里的 `MemoryObj` 交给 L2 adapter；
  - `submit_load_task(keys, objects)`：调用方先在 L1 分配好空的 `MemoryObj`，L2 adapter 把数据读进去。

| L2 adapter | 存成什么 | 谁的设计 |
|---|---|---|
| `fs`（本地文件） | 每个 `ObjectKey` 一个 `.data` 文件，内容就是 `MemoryObj` 的原始字节，没有元数据头（不存形状、dtype）；没有容量字段，可选 `"eviction"` 子配置 | 【LMCache 原有】 |
| `mock`（测试用） | 内存里的 `dict[ObjectKey, MemoryObj]` | 【LMCache 原有】 |
| `dram` | 内存里的 `OrderedDict[ObjectKey, bytes]`，值是压缩后的字节 | 【同事·未合并】LMCache #4264 |
| `nixl_store`、`s3`、`valkey` 等 | 各自后端的格式 | 【LMCache 原有】，未逐个看 |

后果：L2 里只有"`ObjectKey` + 字节"，没有布局信息。共享同一个 L2 的多台 `lmcache server` 必须统一用插件或统一不用插件，切换前要清空 L2（插件设计文档第 11 节）。

### 5.5 serde 是什么，输出大小怎么定（输出大小已复核）

- serde = 数据从 L1 写到 L2 时做的变换（serialize），从 L2 读回 L1 时做的反变换（deserialize），例如 fp8 量化、aesgcm 加密、turboquant 量化【LMCache 原有，serde 框架 LMCache #3140，Kuntai Du】。
- serde 只套在 L2 adapter 外面（`SerdeL2AdapterWrapper`），L1 里的数据永远不做 serde【LMCache 原有】。
- 存：serde wrapper 把 L1 里的 `MemoryObj` serialize，结果写进从 L1 临时分配的另一个 `MemoryObj`，再交给 L2 adapter。读：L2 adapter 先读进 L1 临时 `MemoryObj`，再 deserialize 进调用方给的目标 `MemoryObj`。
- 输出大小：临时 `MemoryObj` 按 serializer 的 `estimate_serialized_size` 分配，该值是上限；serialize 完成后用 `MemoryObj.set_used_size(n)` 记下实际字节数 n【LMCache 原有，`lmcache/v1/distributed/serde/async_processor.py`】。
- 同事的 `accel_kv_compress`（QAT / IAA 压缩）是一种新 serde【同事·未合并】LMCache #4264。

### 5.6 "L1 只存未压缩 KV"是谁的设计

- 【LMCache 原有】L1 只存未压缩 KV、serde 只在 L2 路径上：lmcache_driven 拷贝直接在 L1 object 和 GPU 之间进行，L1 里的数据必须未压缩，GPU 才能直接拷。
- 同事最初在 RFC #4149 里打算在 L1 内压缩（`l1_compress`），后来在 LMCache #4264 里放弃，改为新增 `dram` L2 存压缩数据。LMCache 维护者没有就这点发表过意见。
- 所以"压缩放在 L2"是同事为了不改 LMCache 原有 L1 设计做的选择，不是 LMCache 社区的要求。

## 6. KVShrink 的内存和 LMCache 的内存怎么对应

| 用途 | KVShrink（IAXL） | LMCache 原有 | 打上同事的 LMCache #4264 之后 |
|---|---|---|---|
| GPU ↔ CPU 拷贝的中转区（未压缩，pinned） | ScratchPool，`IAXL_SCRATCH_POOL_SIZE_GB`，每个 rank 一份，默认 8 GB，只做中转 | L1，同时做中转区和缓存 | 仍是 L1，大小 = `--total-memory-budget-gb` × `--l1-fraction`（默认 0.3） |
| 缓存本体 | DDR pool，`IAXL_DDR_POOL_TOTAL_SIZE_GB`，所有 rank 合计，可存压缩数据 | 同一个 L1，存未压缩数据 | `dram` L2，大小 = 总预算 × 0.7，存压缩数据 |

- B300 压测脚本 `test-kimi-k3.sh` 里，`CACHE_SIZE_GB=600` 同时传给 `IAXL_DDR_POOL_TOTAL_SIZE_GB` 和 `LMCACHE_L1_SIZE_GB`（后者变成 `lmcache server --l1-size-gb`）。所以 LMCache L1 对应的是 KVShrink 的 DDR pool，不是 ScratchPool。
- 30% 默认值是同事在 LMCache #4264 里定的，PR 里没写原因。

## 7. 同事的压缩 PR 调用了哪些 IAXL 函数

- 逐层加载这条线（插件和相关 LMCache PR、vLLM #56762）不调用任何 IAXL 函数，是在 LMCache 自己的传输代码上重新实现的。
- 同事的 LMCache #4264 在 `lmcache/v1/distributed/compress_adapters/iaxl_backend.py` 的 `IaxlBackend` 里调用 3 个函数：`iaxl.torch_ext.zip_max_block_size`、`zip_compress_into`、`zip_decompress_into`。
- IAXL main 里没有这 3 个函数。IAXL main 有的是 `torch_ext.compress_tensors` / `decompress_tensors`（IAXL #66，Yang Bin，11-13 合并），由 IAXL 自己分配输出内存。
- 两边要对上：要么 LMCache #4264 改用 `compress_tensors`（多一次拷贝），要么 IAXL 补 `*_into` 版本和"压缩后最大长度"函数。待问 zxue2 和 Yang Bin。

## 8. 设计归属对照

| 机制 | 来源 | 作者，日期 |
|---|---|---|
| server module（`--server-module`） | 【LMCache 原有】LMCache #5159 | maobaolong，10-09 |
| affinity 线程池 | 【LMCache 原有】LMCache #2842 | Yihua Cheng，03 月 |
| serde 框架、`SerdeL2AdapterWrapper` | 【LMCache 原有】LMCache #3140 | Kuntai Du，05-03 |
| L2 store controller / 策略 | 【LMCache 原有】LMCache #2646 | Yihua Cheng，02-28 |
| `--l2-store-policy` 参数 | 【LMCache 原有】LMCache #2773 | Yihua Cheng，03-14 |
| `skip_l1` | 【LMCache 原有】LMCache #2760 | maobaolong，03-15 |
| `DMAEngine` 接口 | 【LMCache 原有】LMCache #6549 | weishu，11-17 |
| `MemoryObj.set_used_size` | 【LMCache 原有】LMCache #3277 | Luis Chamberlain |
| `server_module_affinity_call` | 【同事·已合并】LMCache #5803 | zxue2，10-21 合并 |
| 传输模块扩展钩子 | 【同事·已合并】LMCache #5805 | zxue2，10-21 合并 |
| 外部 server module 按同名替换内置模块 | 【同事·已合并】LMCache #5807（采用 maobaolong 提的方案） | zxue2，10-21 合并 |
| kernel / launcher 挪进头文件 | 【同事·已合并】LMCache #5954、#6180 | zxue2，10-29、11-13 合并 |
| kernel 对象规则模板参数 | 【同事·未合并】LMCache #6197 | zxue2 |
| 随 wheel 发布头文件、导出 C 函数表 | 【同事·未合并】LMCache #5806 | zxue2 |
| 压缩 serde、`dram` L2、流水线加载 | 【同事·未合并】LMCache #4264 | zxue2 |
| 按层排列布局、IPC event、frame、`batch_layers` | 【同事·插件】 | zxue2 |

## 9. 镜像和环境

- 旧镜像 `qiuyu/vllm-openai-lmcache:v0.29.0-lmcache0.5.7` 不能跑插件：里面是 vLLM 0.29.0、LMCache 0.5.7、torch 2.13.0+cu130，`lmcache.get_include` 不存在。LMCache 0.5.7（11-11 发布）没有插件需要的"随 wheel 发布头文件 + C 函数表"。
- vLLM 0.33.0 官方镜像：torch 2.14.0+cu130、nvcc 13.0，`KVTransferConfig` 支持 `kv_load_failure_policy`（插件要求设成 `recompute`，否则 KV 加载失败时 vLLM 默认直接失败）。
- 能跑插件的镜像见 `layerwise-image-build.zh-CN.md`。

## 10. issue #5729（插件总计划）

- 中文全文翻译（正文 + 6 条评论，带译注）：

```text
/home/pese/qiuyu/lmcache-upstream/_ref/issue-5729-zh.md
```

- 计划和后来实际实现的差别：
  - 传输模块替换：计划的 `transfer_module_factory` 没做，LMCache #5807 改用"外部模块与内置模块同名、且是内置类的子类就替换"。
  - frame：计划的 `server_module_stream` 没做，插件自己开 ZMQ PUB 端口（`frames_port`）推送。
  - 模型层号：按计划由插件自己发 RPC `layerwise.set_model_depths`。
  - native 扩展 API：按计划由 LMCache 提供，拆成 4 个 PR（#5954、#6180 已合并；#6197、#5806 审核中）。
  - 包名：最终是 `lmcache-layerwise`（import 名 `lmcache_layerwise`），不是计划里的 `lmcache-layerwise-ext`。
- 同事在 issue #5729 里贴的测试结果（RTX 6000D，TTFT 毫秒，基线 = LMCache per-chunk）：Qwen3-32B TP2 在 1 个在途和 4 个在途时，插件比基线快 22%–30%；DeepSeek-V4-Flash 视配置快 3%–38%，有一种配置慢 1.6%。GSM8K 准确率三种设置的差异都在随机波动范围内。完整表格见翻译文件。

## 11. 本机复现 issue #5729 的 benchmark

结果目录：

```text
lmcache-perchunk-chunk256, lmcache-layerwise-chunk256, kvshrink-zip-nodsa-omp4:
  /home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261126-034814-issue5729-qwen3-32b-tp2
  /home/pese/qiuyu/intel-accel-for-llm-1119/_data/bench-issue5729/20261126-034814
lmcache-perchunk-chunk16, lmcache-layerwise-chunk16:
  /home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261126-050911-issue5729-qwen3-32b-tp2-chunk16
kvshrink-nozip-dsa-omp4:
  /home/pese/qiuyu/intel-accel-for-llm-1119/_data/bench-issue5729/20261126-055620
kvshrink-nozip-nodsa-omp4:
  /home/pese/qiuyu/intel-accel-for-llm-1119/_data/bench-issue5729/20261126-060335
```

### 11.0 本机实测 TTFT 汇总（Qwen3-32B，TP 2，vLLM 默认 thinking 打开）

压测负载：`lmcache bench engine --workload long-doc-qa`，12 篇文档（每篇约 10,000 token），每篇 2 个问题，共 24 个命中请求（全部 24/24 成功），`--no-enable-prefix-caching`，缓存池 60 GB。注意：LMCache 配置跑在 vLLM 0.33.0 上，KVShrink 配置跑在 vLLM 0.29.0 上。

| method | chunk size（token） | layer-wise/chunk-wise | concurrency | 拷贝方式（dsa，或者cudamemcpy，或者lmcache那两种） | 有无压缩 | 平均 TTFT（ms）（vllm默认thinking打开） |
| --- | --- | --- | --- | --- | --- | --- |
| lmcache-perchunk-chunk256 | 256 | chunk-wise | 1 | lmcache `direct` 路径（`cudaMemcpyBatchAsync`） | 无压缩 | 119.87 |
| lmcache-perchunk-chunk16 | 16 | chunk-wise | 1 | lmcache `direct` 路径（`cudaMemcpyBatchAsync`） | 无压缩 | 136.68 |
| lmcache-layerwise-chunk256 | 256 | layer-wise（`batch_layers=4`） | 1 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 83.56 |
| lmcache-layerwise-chunk16 | 16 | layer-wise（`batch_layers=4`） | 1 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 176.93 |
| kvshrink-zip-nodsa-omp4 | 16 | layer-wise | 1 | `cudaMemcpy3DBatchAsync` | 有压缩（QAT，4 instance/设备，级别 1） | 133.84 |
| kvshrink-nozip-dsa-omp4 | 16 | layer-wise | 1 | Intel DSA（经 GDRCopy） | 无压缩 | 91.91 |
| kvshrink-nozip-nodsa-omp4 | 16 | layer-wise | 1 | `cudaMemcpy3DBatchAsync` | 无压缩 | 131.21 |
| lmcache-perchunk-chunk256 | 256 | chunk-wise | 4 | lmcache `direct` 路径（`cudaMemcpyBatchAsync`） | 无压缩 | 319.23 |
| lmcache-perchunk-chunk16 | 16 | chunk-wise | 4 | lmcache `direct` 路径（`cudaMemcpyBatchAsync`） | 无压缩 | 334.97 |
| lmcache-layerwise-chunk256 | 256 | layer-wise（`batch_layers=4`） | 4 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 250.66 |
| lmcache-layerwise-chunk16 | 16 | layer-wise（`batch_layers=4`） | 4 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 369.26 |
| kvshrink-zip-nodsa-omp4 | 16 | layer-wise | 4 | `cudaMemcpy3DBatchAsync` | 有压缩（QAT，4 instance/设备，级别 1） | 359.64 |
| kvshrink-nozip-dsa-omp4 | 16 | layer-wise | 4 | Intel DSA（经 GDRCopy） | 无压缩 | 189.78 |
| kvshrink-nozip-nodsa-omp4 | 16 | layer-wise | 4 | `cudaMemcpy3DBatchAsync` | 无压缩 | 360.28 |

列说明：

- **method**：配置名称。`omp4` 表示 KVShrink 每个 TP rank 用 4 个 OpenMP 线程。
- **chunk size（token）**：缓存存取的基本块长度，单位 token。LMCache 测了 256 和 16；KVShrink 固定跟 vLLM block size 一致，为 16。
- **layer-wise/chunk-wise**：`chunk-wise` 表示全部层的 KV 拷完后 vLLM 才开始 forward；`layer-wise` 表示按层推进，其中 `lmcache-layerwise` 每拷完 4 层通知 vLLM，KVShrink 在 concurrency 1 下全部请求马上进 forward 按层等待，在 concurrency 4 下部分请求先异步加载前 8 层再进 forward（详见 11.1 节）。
- **concurrency**：压测客户端同时在途的请求数，单位个（1 或 4）。
- **拷贝方式（dsa，或者cudamemcpy，或者lmcache那两种）**：CPU 与 GPU 之间实际搬运 KV cache 的方式，均从对应运行的日志和镜像源码核实（详见 3.3 节）。
- **有无压缩**：CPU 缓存池中 KV cache 是否开启压缩。
- **平均 TTFT（ms）（vllm默认thinking打开）**：每组 24 个命中请求从发出请求到收到首 token 的平均耗时，单位毫秒，取自各运行目录 `bench_results.csv` 的 `ttft` 均值。

### 11.1 KVShrink 在这次 benchmark 里怎么跑的（11-26 核实）

- 容器 `iaxl.vllm`（镜像 vllm-iaxl-dev-pr70:1.6.0，vLLM 0.29.0），仓库 `intel-accel-for-llm-1119`，commit 8ea61bb（分支 feat/dsa-auto-fallback-dev），启动脚本 `examples/kvshrink-vllm-serve.sh`。
- 除下面几项外全部用仓库 setvars.sh 的默认值：模型 Qwen3-32B，TP 2，GPU 0,1，`MAX_MODEL_LEN=18000`，`IAXL_DDR_POOL_TOTAL_SIZE_GB=60`。
- 压缩：开。vLLM log 第一行 `[iaxl] config: qat_zip=ON iaa_zip=OFF cpu_zip=OFF qat_instances=4 ... omp_threads=4 ... compression=ON zip_level=1 data_shuffle=ON exponent_only=ON lossy_trunc=0 dsa_gd=OFF`：
  - 只用 QAT 压缩，IAA 和 CPU 压缩关；每个 QAT 设备 4 个 instance；rank 0 用 QAT 设备 0–3，rank 1 用 4–7；
  - 压缩级别 1，先做字节重排，只压缩 BF16 的高字节（符号和指数），低字节原样存；不做有损截断；
  - 第 1 层不压缩（`IAXL_KVSTORE_SKIP_COMPRESSION_LAYERS=1`）。
- DSA：关（`dsa_gd=OFF`，log 里没有任何 DSA work queue 被打开）。GPU ↔ CPU 拷贝用 `cudaMemcpy3DBatchAsync`。
- 每个 rank 4 个 OpenMP 线程（rank 0 绑 CPU 0–31，rank 1 绑 32–63），ScratchPool 8 GB。
- KVShrink 的两种加载都是 layer-wise（每层的 KV 到了就算这一层），区别只在请求什么时候进 forward。`KVSHRINK_VLLM_KV_ASYNC_LOAD_LAYERS_DYNAMIC_MAP=0-3:0,4-6:8,7-:16` 按请求到达时的在途请求数（含自己）选：
  - 在途 1–3 个（vLLM log `async=False, selected_load_layers=0`）：请求马上进 forward；`start_load_kv` 一次提交全部层的拷贝、不等；每层 attention 前 `wait_for_layer_load` 只等这一层。
  - 在途 4–6 个（`async=True, selected_load_layers=8`）：请求先不进 forward，前 8 层拷完才进，这期间其他请求照常跑；第 9 层起在 forward 里按层等。在途 7 个以上时是前 16 层。
  - 实测（kvshrink-nozip-dsa-omp4，thinking 开）：concurrency 1 那轮 24 个命中请求全是 `async=False`；concurrency 4 那轮 36 个命中请求里 17 个 `async=False`、19 个 `async=True`。
  - （11-26 此处曾误写"并发 0–3 个请求时等全部层拷完再开始 forward"，已改正。）

### 11.2 thinking 关为什么 TTFT 比 thinking 开高约 18 ms

数据来源：lmcache-perchunk（chunk 256）thinking 开和 thinking 关两次运行的 inflight 1 那一轮（同一时刻只有 1 个请求在跑），各 24 个请求（12 篇文档 × 每篇 2 个问题）。全部来自已保存的文件，没有新跑。

| 测量项 | thinking 开 | thinking 关 | 数据来源 |
|---|---|---|---|
| 实际 input len（token） | 10013–10015 | 10017–10019 | `bench_results.csv` 的 `num_input_tokens` |
| 每个请求的 LMCache 命中 token 数 | 9984（39 个 chunk × 256） | 9984 | `lmcache_server.log` 的 "Retrieved 9984 tokens" |
| LMCache 取 KV 平均用时 | 49.4 ms | 51.0 ms | `lmcache_server.log` 全部 120 条 "Retrieved" 记录（一条 = 一个 TP rank 为一个请求取一次） |
| vLLM 自己要算的 token 数（input len − 9984） | 29–31 | 33–35 | 前两行相减 |
| 正式请求期间新存进 LMCache 的 KV | 无 | 无 | `lmcache_server.log` 的 "Stored" 只有预热文档时的 8192 和 1792 两种，两边都是 24 条 |
| TTFT | 118.8–120.6 ms | 23 个请求 137.3–138.9 ms；1 个请求 121.9 ms（input 10018） | `bench_results.csv` 的 `ttft` |
| 第一个 token 之后每个 token 的平均间隔 | 29.90 ms | 29.87 ms | (`request_latency` − `ttft`) ÷ (output tokens − 1) 的中位数 |
| output tokens | 每个请求都是 128 | 34–118，中位数 53 | `bench_results.csv` 的 `num_output_tokens` |

结论：

1. thinking 关时 vLLM 唯一多出来的工作是 prompt 末尾多 4 个 token：thinking 关的 chat template 在 assistant 回复开头直接放一段空的 `<think>\n\n</think>\n\n`（4 个 token）；thinking 开时这段不在 prompt 里，由模型自己生成。
2. 多出来的时间不是 LMCache 造成的：命中都是 9984 token，取 KV 用时 49.4 ms 对 51.0 ms，正式请求期间都没有存。
3. 多出来的时间也不是"第一个输出 token 是空内容、内容晚一个 token 才到"：如果是这样，thinking 关的"第一个 token 之后每个 token 的平均间隔"应约为 29.3 ms（比 thinking 开小约 2%），实测 29.87 ms 对 29.90 ms，一样。
4. 所以多出来的时间在 vLLM 算第一个 token 的那一步里（thinking 关算 33–35 个 token，thinking 开算 29–31 个）。

已有数据回答不了：为什么多算 4 个 token 会多约 18 ms（vllm.log 不记录每一步耗时）。同时出现、但没有证明是原因的两个现象：

- vLLM 每块 KV 存 16 个 token：thinking 开的 prompt 最后一个位置 10012–10014 在第 625 块（位置 10000–10015）里，thinking 关的 10016–10018 落到第 626 块，多用一块。
- vLLM 用 CUDA graph 跑一步时，要算的 token 数向上补到预先录好的尺寸；vllm.log 里录好的尺寸是 1, 2, 4, 8, 16, 24, 32, 40, …，thinking 开补到 32，thinking 关补到 40。
- KVShrink 是同样的规律：input 同样多 4 个 token，TTFT 平均从 133.8 ms 变成 149.8 ms；KVShrink 按 16 token 一块命中约 10000 个 token（vLLM metrics 总命中数 ÷ 请求数），要算的 token 数从 13–15 变成 17–19，CUDA graph 补齐尺寸从 16 变成 24。
- thinking 关有 1 个请求（input 10018）TTFT 121.9 ms，和 thinking 开一样快，所以"多 4 个 token 就一定变慢"不是每次都成立。

11-26 用户决定：这个问题不再深入调查。
