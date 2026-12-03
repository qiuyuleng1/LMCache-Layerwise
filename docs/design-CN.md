# LMCache-Layerwise：设计

> 本文是 `docs/design.md` 的中文翻译（原文：LMCache-Layerwise main 0f9f1fd）。代码名、文件名、参数名保留英文；ASCII 图保留英文，图下用【译注】给出图中文字的翻译。【译注】为译者添加，原文没有。
>
> 【译注】术语对照：layer-major = 按层排列；layer-wise = 逐层；store = 存储；retrieve = 读取；depth = 模型层号（模型里的第几层）；registration index = 注册序号（KV cache 在注册列表 `kv_caches` 里的位置）；staging buffer = staging 缓冲区（`lmcache server` 里的 GPU 临时缓冲区）；frame = 帧（server 发给 worker 的“这一批层已入队”消息）；leader = 一批里第一个 KV cache 的注册序号；enqueue = 入队；pass = 轮次。

## 1. 概述

LMCache-Layerwise 以插件形式，为 LMCache 的多进程（MP）模式增加按层排列的 KV 存储和逐层 KV 读取。每次存储都把 LMCache object **按层排列**写入：按模型层号排序，使连续 N 个层号的字节构成 object 内的一段连续范围。读取时，对所有 object 每次拷贝 N 个层号，每批记录一个 IPC event，并发布一个指明该 event 的 frame，这样 vLLM 可以在后面的层还在加载时，就开始算前面几层的 attention。

`batch_layers`（N，默认 4）设置一批覆盖多少个模型层号。对于有 D 个层号的模型，一次读取里每个 object group 需要 `ceil(D / N)` 批，每批覆盖这些层号拥有的所有 KV cache（跨所有 kernel group）。没有“关闭”值：不应逐层加载的 server 直接运行 LMCache 自带的传输，而不是本插件。

### 1.1 支持范围

- **只支持 LMCache-driven 传输。** `LayerwiseTransferModule.create()` 在启动时拒绝 `--supported-transfer-mode engine_driven`；接受 `lmcache_driven` 和 `auto`。
- **只支持 CUDA。** 扩展 `lmcache_layerwise._C` 用 `nvcc` 针对已安装的 torch 和 LMCache 编译，cache context 继承 LMCache 的 CUDA `GPUCacheContext`。
- **vLLM 层名。** 每个 KV cache 的名字都必须带有模型层号（`model.layers.<n>`），否则注册时报错。
- **在注册时或第一次使用时拒绝：** blending（`full_sw_kv`）、跨层融合的 KV 格式、staging 字节不能在其各层之间均分的 kernel group、由 GDS 承载的 object，以及读取不是由 lazy allocator 分配的 object。

---

## 2. 架构

```
+------------------------------ lmcache server ------------------------------+
|                                                                            |
|  LayerwiseTransferModule  (replaces LMCacheDrivenTransferModule)           |
|    store()               inherited; copies go through the cache context    |
|    retrieve()            refused: objects are layer-major                  |
|    retrieve_layerwise()  LMCache's retrieve + a per-batch signal           |
|    _create_cache_context -> GPULayerwiseCacheContext                       |
|                               transfer_object_group (D2H: layer-major      |
|                               store; H2D: batched retrieve)                |
|                               _make_temp_buffer -> layer-major staging     |
|    EventPool per instance, _FramePublisher (ZMQ PUB, frames_port)          |
|                                                                            |
|  LayerwiseServerModule  (depends on LayerwiseTransferModule)               |
|    layerwise.set_model_depths / register_events / probe_frames             |
|    layerwise.retrieve  (client-affinity thread)                            |
+-------------+--------------------------------------------+-----------------+
              | request transport                          | ZMQ PUB/SUB
              | (server_module_call,                       | one Frame per
              |  server_module_affinity_call)              | layer batch
+-------------+--------------------------------------------+-----------------+
|  LMCacheLayerwiseMPConnector (vLLM)                      |                 |
|    LMCacheLayerwiseMPWorkerAdapter                       |                 |
|      wait_for_layer_load(name) -> depth -> KV cache idx  |                 |
|      LayerwiseTransferContext                            |                 |
|        submit_retrieve -> LayerwiseRetrieveFuture        |                 |
|        frame reader thread  <----------------------------+                 |
|      LayerwiseRetrieveFuture.wait_for_layer(idx)                           |
|        -> EventPool.wait(leader, current stream)                           |
+------------------------------------ vLLM worker ---------------------------+
```

【译注】图中文字的翻译：

- 上框：`lmcache server` 进程。
  - `LayerwiseTransferModule (replaces LMCacheDrivenTransferModule)`：替代 LMCache 自带的 `LMCacheDrivenTransferModule`。
  - `store()  inherited; copies go through the cache context`：`store()` 继承自 LMCache；拷贝经由 cache context。
  - `retrieve()  refused: objects are layer-major`：`retrieve()` 被拒绝，因为 object 是按层排列的。
  - `retrieve_layerwise()  LMCache's retrieve + a per-batch signal`：LMCache 的 retrieve 加上每批一个信号。
  - `transfer_object_group (D2H: layer-major store; H2D: batched retrieve)`：D2H 方向是按层排列的存储；H2D 方向是分批读取。
  - `_make_temp_buffer -> layer-major staging`：构建按层排列的 staging 缓冲区。
  - `EventPool per instance, _FramePublisher (ZMQ PUB, frames_port)`：每个 worker 实例一个 EventPool；_FramePublisher 是绑定在 frames_port 上的 ZMQ PUB socket。
  - `LayerwiseServerModule (depends on LayerwiseTransferModule)`：依赖 LayerwiseTransferModule。
  - `layerwise.retrieve (client-affinity thread)`：在客户端的 affinity 线程上运行。
- 中间两条连线：左边是请求传输通道（`server_module_call`、`server_module_affinity_call`）；右边是 ZMQ PUB/SUB，每个层批次一个 Frame。
- 下框：vLLM worker 进程。
  - `wait_for_layer_load(name) -> depth -> KV cache idx`：层名 → 模型层号 → KV cache 序号。
  - `submit_retrieve -> LayerwiseRetrieveFuture`：提交读取，得到一个 LayerwiseRetrieveFuture。
  - `frame reader thread`：frame 读取线程。
  - `EventPool.wait(leader, current stream)`：在当前 stream 上等待 leader 对应的池 event。

### 2.1 LMCache 提供的部分

插件不改变 LMCache 的任何行为；插件接入以下扩展点：

| 扩展点 | LMCache 中的位置 | 插件的用法 |
| --- | --- | --- |
| 按 `module_name` 覆盖内置模块 | `lmcache/v1/multiprocess/server.py`、`engine_module.py` | `LayerwiseTransferModule` 继承 `LMCacheDrivenTransferModule` 并保留其 `module_name`，因此代替该内置模块被构建，依赖该内置模块的 LMCache 模块拿到的是插件实例。core 的加锁、预取、存储和读取流程原样复用 |
| `LMCacheDrivenTransferModule._create_cache_context` | `lmcache/v1/multiprocess/modules/lmcache_driven_transfer.py` | 返回一个 `GPULayerwiseCacheContext` |
| `BaseCacheContext.transfer_object_group` | `lmcache/v1/platform/base/cache_context.py` | 每次存储和读取的拷贝都经过这个方法；插件覆盖两个方向 |
| `GPUCacheContext._make_temp_buffer` | `lmcache/v1/platform/devices/cuda/cache_context.py` | 构建按层排列的 staging 缓冲区 |
| `server_module_affinity_call`、`@server_module_handler(..., requires_client_affinity=True)` | `lmcache/v1/multiprocess/transport/base.py`、`ext_server_module.py` | `layerwise.retrieve` 在客户端的 affinity 线程上运行，和 LMCache 自己的 retrieve 一样 |
| `LMCacheMPConnector.create_lmcache_mp_worker_adapter`、`LMCacheMPWorkerAdapter._create_transfer_context` | `lmcache/integration/vllm/` | connector 和 adapter 的子类 |
| Native 扩展 API：`lmcache.get_include()`、`lmcache.cuda_ops._ext_api` | `csrc/cuda/lmcache_ext_api.h`、`csrc/cuda/mp_mem_kernels_detail.cuh` | `_C` 用插件自己的策略实例化 LMCache 的传输 kernel，并通过 LMCache 的 executor 运行 plan |

`server_module_affinity_call` 是一个普通的 `RequestClient` RPC，所以逐层读取能在任何请求传输上工作。frame 走独立的 ZMQ 通道（第 8 节）。

---

## 3. 读取流程

```
worker (vLLM)                               server (affinity thread of the worker)
  submit_retrieve
    call_id = next id, _Call registered
    server_module_affinity_call(
      layerwise.retrieve, RetrieveRequest) ---> LayerwiseTransferModule.retrieve_layerwise
                                                  tls.signal = signal
                                                  LMCacheDrivenTransferModule.retrieve
                                                    (locks, prefetch, wait on the
                                                     worker's event, then per object group:)
                                                    cache_context.transfer_object_group(H2D)
                                                      transfer_kv_layerwise:
                                                        one native call, per batch:
                                                          H2D copy + scatter (enqueue)
                                                          record the leader's pool event
                                                        per batch, signal(layers):
  frame reader: _Call.add(frame)  <------------------      publish Frame(call_id, leader, layers)
                                                        ...
  wait_for_layer_load("model.layers.d...")        signal any layer no batch covered
    depth d -> KV cache idx                       answer RetrieveResponse(
    future.wait_for_layer(idx)                      event_handle, succeeded, leaders)
      leader from frame (or answer)
      pool.wait(leader, current stream)
  attention(d)
```

【译注】图中文字的翻译：

- 左列是 worker（vLLM），右列是 server（运行在该 worker 的 affinity 线程上）。
- `call_id = next id, _Call registered`：分配下一个 call_id，并登记一个 _Call。
- `(locks, prefetch, wait on the worker's event, then per object group:)`：加锁、预取、等待 worker 的 event，然后对每个 object group 执行下面的步骤。
- `one native call, per batch:`：一次 native 调用，其中对每一批：
  - `H2D copy + scatter (enqueue)`：H2D 拷贝加分散写（只入队，不等完成）；
  - `record the leader's pool event`：记录该批 leader 对应的池 event。
- `per batch, signal(layers):`：之后对每一批调用 signal(layers)，即 `publish Frame(call_id, leader, layers)`（发布 Frame）。
- `frame reader: _Call.add(frame)`：worker 的 frame 读取线程把收到的 frame 交给对应的 _Call。
- `signal any layer no batch covered`：对没有被任何批次覆盖的层统一发信号。
- `answer RetrieveResponse(event_handle, succeeded, leaders)`：返回应答，包含完成 event、是否成功、每个 KV cache 的 leader。
- `depth d -> KV cache idx`：模型层号 d → KV cache 序号。
- `leader from frame (or answer)`：leader 从 frame 里取（或从应答里取）。
- `pool.wait(leader, current stream)`：在当前 stream 上等待 leader 对应的池 event，然后执行 `attention(d)`。

一批的 leader 是该批第一个 KV cache 的注册序号；池 event `leader` 在该批之后记录。当 leader 与上一次等待的 leader 相同时，`wait_for_layer` 跳过 stream 等待，所以 N > 1 时，一批里其余的 cache 不产生额外开销。

没有被任何批次覆盖的层（aux group，或中途失败）会在 LMCache 的 retrieve 返回后统一发信号，这样 worker 永远不会去等一个这次调用没有更新过的旧 event。应答里会重复给出每个 KV cache 的 leader，所以漏收了 frame 的 worker 仍然能逐层等待。

### 3.1 Frame 表示“已入队”，不表示“已完成”

每一批先入队，然后在 cache context 的 stream 上记录该批 leader 的池 event，这些都在每个 object group 的一次 native 调用里完成；该 object group 各批次的 frame 在这次调用返回后才发布。因此一个 frame 的含义是“这一批已经在 stream 上排好序”，worker 的 `pool.wait` 是一个按 stream 排序的等待，不会阻塞主机。整个读取的完成由 `RetrieveResponse.event_handle`（LMCache 通常使用的完成 event）表示：`LayerwiseRetrieveFuture.wait()` 在主机上同步这个 event，`wait_on_stream()` 在 stream 上等待这个 event。

### 3.2 同步加载

vLLM 对异步加载的请求，要等整个加载完成后才运行这个请求，这样逐层等待就没有可以重叠的东西了。因此 `LMCacheLayerwiseMPConnector.get_num_new_matched_tokens` 把命中报告为同步加载，由 `wait_for_layer_load` 逐层把关；adapter 的 `get_finished` 只报告已完成的存储。

这样一来，与 attention 之间的先后顺序只来自 `wait_for_layer_load`。在第一次看到 vLLM 对某个已知层调用 `wait_for_layer_load` 之前，adapter 会等每次读取全部完成才交还给 vLLM（并警告一次），这样 attention 从不调用 `wait_for_layer_load` 的模型，不会读到还在传输中的 KV。

---

## 4. 按层排列的 object 布局

### 4.1 布局

LMCache 默认的 object 把每个 kernel group 存成 `[2, L, T, D]`：先是所有层的 K，再是所有层的 V。按层排列的 object 按模型层号排序，层号相同时按 kernel group 排，每一层存成 `[2, T, D]`：

```
默认（以 kernel group 为主序，每个 group 为 [2, L, T, D]）：
  [ kg0: K0 K1 ... K(L-1) V0 V1 ... V(L-1) | kg1: K... V... | ... ]

按层排列（按层号顺序，每个 group 为 [L, 2, T, D]）：
  [ depth 0: kg0 K0 V0 | kg1 K0 V0 | depth 1: kg0 K1 V1 | kg1 K1 V1 | ... ]
```

于是连续 N 个层号在每个 object 里都是一段连续字节，这正是读取可以在 object 其余部分还没到达之前，就拷贝并通知一批的原因。代价是一个 kernel group 被分散在整个 object 里：该 kernel group 的相邻两层之间隔着一整个层号的跨度（该层号上所有 group 的切片），而不是紧挨着。

`layer_major_plan.py` 是这个布局的唯一来源；存储、读取和 staging 缓冲区都基于 `layer_major_plan.py` 构建 plan，因为三者必须逐字节一致。

### 4.2 Native 侧

`csrc/layerwise_ops.cu` 只包含逐层特有的部分：

- `LayerMajorObjectOffset`：object 偏移策略。`kv_interleaved == false` 时沿用 LMCache 的 `TwoLTDObjectOffset`；为 `true` 时按 `[L, 2, T, D]` 寻址，相邻层相隔 `layer_stride_elems` 个元素，该值为 0 时紧密排列。
- `upload_object_ptrs`：把 object 指针放进设备端数组，这样一次 launch 最多覆盖 `MAX_OBJECTS_PER_LAUNCH`（1024）个 object。LMCache 的 `MemoryObj4` 在寄存器里放 4 个；较小的 launch 仍然用 `MemoryObj4`。
- `execute_object_group_transfer`：通过 `lmcache_ext` 函数表，用 LMCache 的 executor 运行 plan（staging 拷贝、越界检查、launch 顺序、阶段计时），其中 LMCache 的 kernel 用上面两个策略实例化。

`PageBufferShapeDesc` 没有布局字段，所以 `LayerMajorSpecs` 以并行列表的形式传递每个 spec 的 `kv_interleaved` 和 `layer_stride_elems`。一个 kernel group 里，每一段最长的等跨度层序列（`uniform_stride_runs`）各占一个 spec：一次 launch 只能用单一的层跨度遍历 object。

`lmcache_layerwise.native.load()` 在 import `_C` 之前，先 import `lmcache.cuda_ops` 和 `lmcache.lmcache_native`，因为后两者注册了 `_C` 要接收的 plan 类型。针对不同版本的 native 扩展 API 加载 `_C`，会抛出 `ImportError`。

### 4.3 存储

`transfer_kv_layer_major` 拷贝整个 object。它的批次遍历方式与 LMCache 的 `_run_object_group_transfer_plan` 相同，并复用其辅助函数（`batched_iteration_with_skip`、`recalculate_blocks_to_skip`、`build_staging_copies`）；只有 spec 不同（第 4.2 节）。存储的 handler 本身是 LMCache 的，通过 `transfer_object_group` 进入插件代码。

### 4.4 读取批次

`transfer_kv_layerwise` 读取一个 object group：

1. `build_layerwise_retrieve_plan`（在 context 上按 object group 缓存）按 object 内的顺序列出每个 `(kernel group, 组内层)`，以及它的字节偏移、大小、注册序号和层号。
2. 一批依次取相邻的条目，直到再取一个就会引入第 `N + 1` 个层号为止。这一批的字节 `[run_offset, run_offset + run_bytes)` 必须是一段连续范围，并且能放进一个 object-group staging 槽位；否则读取直接报错，而不是拷贝错误数据。
3. object-group 槽位被当作以 `run_bytes` 为单位的平坦区域使用：每个槽位 `slot_bytes // run_bytes` 个单位，每一轮 `max_batch_size` 个槽位。放不下的 object 在同一次 native 调用的后续轮次里处理。
4. 每个 object 为这一批的字节范围贡献一个 `StagingCopy`（`build_staging_copy_range` 同时推进主机指针和 lazy allocator 偏移，所以一次拷贝可以在 pinned chunk 的边界处拆开）。spec 按 kernel group、按连续的组内层段、按等跨度段来覆盖这一批的 cache。
5. 每个 object group 调用一次 `execute_layerwise_batches`，把每一批的各个轮次入队，每批之后跟着该批的 leader event（`signal.event`，一个原始的 `cudaEvent_t`）。然后 `signal` 按顺序发布每一批的 frame。这次调用全程持有 GIL：server 每个 rank 一个线程，每多一次 Python 侧的 event 记录、或每批多一次 native 调用，就多一个线程释放 GIL 再等待重新获取的点。

### 4.5 流水解压

使用 LMCache 的 `accel_kv_compress` serde 并设置 `"pipelined_load": true` 时，一次预取在其 object 解压完之前就报告完成，每个 object 带一个来自 `lmcache.v1.distributed.pending_fill` 的 `FillTracker`。`GPULayerwiseCacheContext` 设置了 `reads_filling_objects`，所以读取不用等待就能拿到这些 object。然后 `transfer_kv_layerwise`：

1. 收集这些 object 的 tracker。只要有 tracker，无论配置如何，都按批入队（和 `enqueue_per_batch` 一样）。
2. 每批入队之前，等待每个 tracker 都写完 `[0, run_offset + run_bytes)`。拷贝第 g 批并发布其 frame 的同时，serde 在解压第 g + 1 组。
3. 如果某个填充在覆盖某一批之前失败，抛出 `FillFailedError`。已经入队的批次仍然有效。

把 serde 的 `num_groups` 设为层数除以 `batch_layers`，使一个解压组正好是一批。

【译注】`accel_kv_compress` serde、`pipelined_load`、`lmcache.v1.distributed.pending_fill`、`FillTracker` 都来自同事 zxue2 还未合并的 LMCache #4264，LMCache 主仓库 dev（2a5d026c）里没有。

---

## 5. Staging 缓冲区

`_TempLayerMajorGPUBuffer` 继承 LMCache 的 `_TempGPUBuffer`，在 `super().__init__` 之后重新切分同一个 tensor；大小与顺序无关。槽位仍在最外层，每个 object group 内部的切片按 layer-major 方式放置：

```
for batch_idx in range(max_batch_size):          # 一个槽位 = 一个 object
    for object_group_idx in ...:                 # 一个 memory object
        for (kernel_group_idx, local_layer_idx) in depth order:   # 按层号顺序
            _offset_map_layer[(batch_idx, kg, local)] = (offset, size)
```

- `get_temp_layer_buffer(batch, kg, local)` 返回一层的切片，形状是该 kernel group 的形状，层轴固定为 1。
- `get_layer_offset_in_object(og, kg, local)` 给出某一层在其 object 内的字节偏移；读取 plan 会用到这个值。
- `get_temp_kernel_group_buffer` 抛出 `NotImplementedError`：即使某个 group 的各层仍然连续，这里存的也是 `[L, 2, T, D]`，而不是该 group 形状所描述的 `[2, L, T, D]`。
- `kernel_groups_contiguous` 报告是否每个 kernel group 在层号顺序下仍是一整段（例如只有一个 kernel group 时）。

一个槽位跨越所有 object group，所以一个单位的地址是 `slot_base(slot) + sub * unit_bytes`，其中 `slot_base` 取自 `get_temp_object_group_buffer(slot, og)`（`_unit_ptr`）。如果从槽位 0 起按单位大小步进，只要一个 object 有多于一个 object group，就会越界进入下一个 object group。

---

## 6. 两种序号空间：模型层号与注册序号

“层”是两个不同的数，而且恰恰在逐层加载所针对的那些模型上，这两个数不一致。

| 名字 | 序号空间 |
| --- | --- |
| `wait_for_layer_load(layer_name)`（vLLM） | 模型层号，由 `_LAYER_RE` 解析 |
| `SetModelDepthsRequest.depths` | 模型层号，按注册序号索引 |
| `kernel_groups[kg].layer_indices` | 注册序号 |
| `Frame.layers`、`RetrieveResponse.leaders`、`wait_for_layer(layer)` | 注册序号 |
| `Frame.leader`、event 池序号 | 该批第一个 cache 的注册序号 |
| kernel group 或 context 的 `num_layers` | cache 的个数，不是层号的个数 |

注册序号是在扁平的 `kv_caches` 序列中的位置。只有当每个模型层恰好注册一个 KV cache 时，注册序号才与层号一致；每层注册多个 cache 的模型按 cache 类型注册，所以注册顺序不是层号顺序。DeepSeek-V4-Flash 在 43 个层号上注册了 167 个 cache；Qwen3-32B 在 64 个层号上注册了 64 个 cache，所以在 Qwen3-32B 上看不出两者的区别。

因此 worker 在 `register_kv_cache` 之前发送 `layerwise.set_model_depths`（层号从 cache 名字里解析），server 按这些层号排列 object。没有层号时，用注册顺序当层号，这只在每层一个 cache 时才正确。在 worker 上，adapter 把每个层号映射到该层号的所有注册序号，并逐个等待。一批只覆盖一个 object group 内的完整层号：`separate_object_groups=True` 时，同一层号的 cache 分散在多个 object group 里，每个 object group 单独读取、单独通知，所以一个 cache 到达，并不说明同一层号的其他 cache 也到了。

---

## 7. IPC event 池

worker 每个层批次等待一个 event。如果每次读取都创建、导出、导入这些 event（`cudaEventCreate`、`cudaIpcGetEventHandle`、`cudaIpcOpenEventHandle`），就会把驱动调用放到 forward 路径上。插件在注册时一次性付出这个代价，之后每次读取都复用这些 event。

注册时，在 LMCache 的 `register_kv_cache` 之后：

1. worker 调用 `layerwise.register_events`。
2. server 为每个已注册的 KV cache 创建一个跨进程 event，并导出所有 handle（`EventPool`）。池的大小按注册情况确定，所以没有固定上限需要检查。每个实例只创建一次；重复调用返回同一个池。
3. server 返回这些 handle、`batch_layers` 和 frame 端口。
4. worker 一次性导入所有 handle（`EventPool.import_pool`），并订阅 frame。

每次读取时，server 只在传输 stream 上记录批次 leader 对应的池 event（`cudaEventRecord`），并在 frame 里发布这个 event 的序号；worker 只在预先导入的、该序号对应的 event 上等待。不创建、不导出、不导入任何池 event，frame 里携带的是一个整数，而不是 IPC handle。

跨读取复用是保守的：同一个 event 的后一次记录，在同一 stream 上排在前一次记录之后，所以看到后一次记录的等待只会等得更久，不会更短。

池只覆盖逐层信号。插件调用的 LMCache 自己的 `retrieve`，仍然和 per-chunk 一样，每次读取交换两个 event：worker 导出它的生产者 event，server 导入；server 创建并导出一个完成 event，worker 导入。把这两个 event 也池化，会改变 LMCache `retrieve` 的约定。

在 `unregister_kv_cache` 和模块关闭时，池和层号会被丢弃。对一个没有池的实例发来的 `layerwise.retrieve`，server 在释放这次读取的锁之后，应答为失败。

---

## 8. Frame 通道

frame 不走请求传输通道。这样每个 RPC 都保持一个请求、一个应答，LMCache 的传输不需要支持多帧，插件在任何传输上都能工作。

- **Server：** `_FramePublisher`，一个绑定在 server 的 `--host` 和 `frames_port` 上的 ZMQ PUB socket（`frames_port` 为 0 时选一个空闲端口）。每个实例一个 topic（`frames_topic`：实例 id 的 8 字节大端表示）。frame 从读取自己的线程以非阻塞方式发送；慢的或不存在的订阅者接收不了的 frame 会被 PUB 丢弃（排队超过 1000 个时）。
- **Worker：** 一个连接到请求 server URL 所在主机的 SUB socket（`ipc://` 时连本机回环），以及一个守护读取线程，按 `call_id` 把每个 frame 交给对应的 `_Call`。`_Call` 以弱引用持有，所以已经不再被等待的读取的 frame 会被丢掉。
- **握手：** SUB 订阅是异步生效的。注册时 worker 每 20 ms 调用一次 `layerwise.probe_frames`，直到收到探测 frame（`call_id == PROBE_CALL_ID`），最长等到请求超时。如果一直没收到，worker 打印警告，逐层等待退回到依赖应答，不再与传输重叠。
- **兜底：** `wait_for_layer` 等待该层的 frame，每 50 ms 检查一次应答是否已到；应答到了之后，就从 `RetrieveResponse.leaders` 取 leader。60 s 内 frame 和应答都没有报告的层，会抛出 `LMCacheTimeoutError`；adapter 让这次读取作废，并上报它的 block 以便重算。

请求端口能访问到的地方，frame 端口也必须能访问到；只发布已知端口时（例如容器），要显式设置 `frames_port`。

---

## 9. 协议

载荷是 `lmcache_layerwise/v1/multiprocess/protocol.py` 里的 msgpack 结构体。

| 方法 | RPC | 请求 | 应答 |
| --- | --- | --- | --- |
| `layerwise.set_model_depths` | `server_module_call` | `SetModelDepthsRequest(instance_id, depths)` | 空 |
| `layerwise.register_events` | `server_module_call` | `InstanceRequest(instance_id)` | `RegisterEventsResponse(layer_batch, handles, frames_port)` |
| `layerwise.probe_frames` | `server_module_call` | `InstanceRequest(instance_id)` | 空；发布一个探测 frame |
| `layerwise.retrieve` | `server_module_affinity_call` | `RetrieveRequest(call_id, key, instance_id, gpu_block_ids, event_ipc_handle, skip_first_n_tokens)` | `RetrieveResponse(event_handle, succeeded, leaders)` |

Frame：`Frame(call_id, leader, layers)`，类数组形式的 msgpack，以 `[topic, payload]` 发布。

LMCache 普通的 `retrieve` 被覆盖为：释放锁之后应答 `(b"", False)`。普通 `retrieve` 读不了 layer-major object；用应答而不是抛异常，可以让 worker 快速失败并重算。

---

## 10. 配置与配对

Server：

```bash
lmcache server ... --supported-transfer-mode lmcache_driven \
  --server-module '{
    "module_path": "lmcache_layerwise.v1.multiprocess.modules.layerwise_transfer",
    "config": {"batch_layers": 4, "frames_port": 0}
  }'
```

`batch_layers` 必须是 >= 1 的整数，`enqueue_per_batch` 是布尔值（默认 `false`），`frames_port` 是 `[0, 65535]` 内的整数；三者都在启动时校验。设置 `enqueue_per_batch` 后，一次读取对每个层批次做一次 native 调用，每次调用后紧跟该批的 frame，而不是每个 object group 一次调用；前几层会更早被通知，代价是每次调用释放一次 GIL。server 的状态里会报告 `layer_batch`。

vLLM：

```bash
--kv-transfer-config '{
  "kv_connector": "LMCacheLayerwiseMPConnector",
  "kv_connector_module_path":
    "lmcache_layerwise.integration.vllm.lmcache_mp_connector",
  "kv_role": "kv_both",
  "kv_load_failure_policy": "recompute"
}'
```

把 `kv_load_failure_policy` 设为 `"recompute"`。失败或超时的逐层加载会通过 `get_block_ids_with_load_errors` 上报它的 block；在 vLLM 默认的 `"fail"` 下，请求会被中止，而不是重算。

两端必须配对；worker 的模式由 vLLM import 的 connector 决定：

| Server | Worker | 结果 |
| --- | --- | --- |
| 加载了插件 | `LMCacheLayerwiseMPConnector` | 逐层加载 |
| 未加载插件 | `LMCacheMPConnector` | LMCache per-chunk 加载 |
| 加载了插件 | `LMCacheMPConnector` | 每个普通 retrieve 都应答失败 |
| 未加载插件 | `LMCacheLayerwiseMPConnector` | 注册失败：server 没有 `layerwise.*` 方法 |

---

## 11. 布局一致性与共享 L2

object 不带布局标记。`MemoryLayoutDesc` 按 kernel group 描述 object 的内容，读起来就是以 kernel group 为主序的布局；只有当每个使用方都只用 `MemoryLayoutDesc` 来确定或分配缓冲区大小时，这才是安全的。因此一个 server 要么运行本插件，要么运行 LMCache 自带的传输，不会两者都用；运行本插件的 server 存储的每个 object 都是按层排列的。

共享持久化 L2 存储的多个 server 必须一致。把一个部署在插件和自带传输之间切换，可能留下另一种布局的 object，读到这样的 object 会得到损坏的 KV；切换时要清空 L2。以后的另一种做法是：存储时把布局记录在每个 object 的元数据里，读到布局不匹配时当作未命中，这样过期条目永远不会被读到，并会被下一次存储覆盖。

---

## 12. 调试日志：`LMCACHE_LAYERWISE_DEBUG`

逐层路径默认不打日志。在 `lmcache server` 和 vLLM 进程上**都**设置 `LMCACHE_LAYERWISE_DEBUG=1`；两边各打印一半信息。除 `0`、`false`、`no` 或空以外的任何值都会开启。这个开关在 import 时读取一次；关闭时不做任何计数或计时。

| 由谁打印 | 何时 | 内容 |
| --- | --- | --- |
| vLLM worker | 注册时 | 按注册顺序列出 KV cache（格式 `name@depth`），以及哪些 cache 共享同一块分配 |
| server | 每个 object group 第一次读取时 | 每个 object 的 cache、kernel group 和字节数；按 object 内顺序排列的 kernel group 分段；每个 kernel group 的注册序号和层号 |
| server | 每次读取，按 object group | object、批次、launch、轮次、入队时间和 native executor 时间 |
| vLLM worker | 每次读取结束时 | 逐层等待和 frame 到达情况 |

示例：

```
layerwise[group 0]: 12 object(s) in 16 batch(es) of up to 4 depth(s),
16 launch(es) over 16 pass(es), enqueued in 3.10 ms (2.85 ms in the native executor)

layerwise-wait: 64 call(s), 16 stream wait(s), 3 blocked for 6.92 ms,
total 7.36 ms; 16 frame(s) for 64 KV cache(s), per frame (caches@+ms): 4@1.2, 4@4.1, ...
```

【译注】第一行（server 侧）：object group 0 有 12 个 object，分成 16 批、每批最多 4 个层号，16 次 launch、16 个轮次，入队用时 3.10 ms（其中 2.85 ms 在 native executor 里）。第二行（worker 侧）：64 次调用，16 次 stream 等待，其中 3 次阻塞、共 6.92 ms，总计 7.36 ms；64 个 KV cache 共收到 16 个 frame，每个 frame 的格式为“cache 数@相对读取开始的毫秒数”。

如何读等待那一行：

- **`stream wait(s)` 等于 `call(s)` 除以批大小**，这是机械决定的：同一批的 cache 共享一个 leader，重复的等待会被跳过。如果比例不是这样，说明分批方式和配置的不一样。
- **`blocked` 才是有信息量的数字**：frame 还没到达时发生的等待次数，以及花在这些等待上的时间。blocked 很少，说明 frame 先于需求到达；blocked 和 frame 数一样多，说明 worker 从来没有跑到传输前面。
- **frame 按 object group 到达。** 一个 object group 的各批次在一次 native 调用里入队，并一起通知；group 内部的重叠发生在设备上，靠每批自己的 event。如果 frame 相对读取来得晚，说明 worker 在等 server 入队，而不是在等拷贝。
- **各 frame 的 cache 数加起来应该等于全部 KV cache 数。** 少了说明有 frame 被丢弃，相应的等待退回到了依赖应答。

---

## 13. 限制与后续工作

- `separate_object_groups=True`：放置、槽位寻址和 plan 都按 object group 进行，不是一段连续范围的批次会报错。object group 一个接一个地读取，所以某个层号如果有 cache 在后面的 group 里，就要等前面所有 group 全部完成；重叠只限于最后一个 group 的批次。
- 只支持 CUDA；其他平台需要自己的 staging 和 native 扩展。
- object 元数据里没有布局标记（第 11 节）。
- frame 按设计是尽力而为的；丢失 frame 损失的是重叠，不是正确性。
