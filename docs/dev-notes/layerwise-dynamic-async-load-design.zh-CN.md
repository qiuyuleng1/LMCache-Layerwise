# `LMCache-Layerwise` 高并发动态同步 / 异步加载方案设计（双版本对比、三阶段演进与实施进度）

- 创建日期：2026-12-03
- 最后更新：2026-12-04（**第 1 步 `[DONE]`**、**第 2 步 `[DONE]`**、**第 3 步 `[DONE]`** 均已完成代码开发、156 项容器单元测试、TP=2 真实冒烟，以及 **TP=8 32k `batch_layers=4` 与 `batch_layers=1` 两套完整五档并发逐步消融实测**；全部代码、脚本与结构化结果已提交至本地 `feat/dsa-kvtransfer-dev` 分支）
- 所属任务：`lmcache-investigation-todo.zh-CN.md` 第 13 项（顺序 2，**`[DONE]`**）
- 约束前提：**0 修改 `LMCache` 主干、0 修改 `vLLM 0.33.0`、0 修改 `nvidia.ko` / 原版 `gdrdrv.ko`**；全部代码改动严格限定在 `LMCache-Layerwise` 插件仓库内【用户要求】。
- 本文目的：完整对比两种设计方案——**版本一（仅按并发数切换同步 / 异步）** 与 **版本二（并发数 + Layer 层维度动态异步早启，对标 `KVShrink` 的 `KVSHRINK_VLLM_KV_ASYNC_LOAD_LAYERS_DYNAMIC_MAP`）**，记录三阶段渐进实施进度、实测验证数据、逐步消融开关与更新后的 Confidence Level。

---

## 1. 背景与必须满足的 `vLLM 0.33.0` / `LMCache` 硬约束

### 1.1 为什么必须做动态同步 / 异步加载【实测；源代码】

- **低并发需要同步逐层加载（`load_async=False`）**：`inflight=1` 时，`LMCache-Layerwise + Intel DSA` 通过同步逐层加载让 GPU 前向计算盖住 KV 搬运，`batch_layers=4` 实测 `179.46 ms`（`batch_layers=1` 为 `172.87 ms`），比原版异步按 chunk 加载的 `lmcache-perchunk-kernel`（`217.15 ms`）快 `17.4%–20.4%`【实测】。
- **高并发下写死 `load_async=False` 会引发严重“护航阻塞（convoy effect）”**：
  - `LMCacheLayerwiseMPConnector.get_num_new_matched_tokens` 当前写死 `return num_tokens, False`【源代码：`lmcache_mp_connector.py` 第 47–51 行】；
  - 高并发（如 `inflight=48`）下，`vLLM` 把最多 **24–29 个**全命中请求打包进同一次前向 step，`LMCacheLayerwiseMPWorkerAdapter.wait_for_layer_load` 在第 0 层前循环等待批内全部请求的第 0 层到齐，而 `lmcache server` 对单卡串行排队搬运（慢队列约 `68–70 ms`/请求），导致第 1 个请求陪等至第 24 个请求（约 `1.6–1.8 秒`），稳态后 48 请求平均 TTFT 恶化到 `2,271–2,720 ms`（对比 `lmcache-perchunk-kernel` 的 `1,315 ms`、`kvshrink-nozip-dsa` 的 `1,062 ms`）【实测；源代码】。

### 1.2 实查 `vLLM 0.33.0` 与 `LMCache 10-30` 源码确认的 5 条硬约束【源代码】

以下 5 条约束均已直接核查容器镜像内 `vLLM 0.33.0` 与 `LMCache-pr5806-1030` 源码，任何版本都必须严格遵守：

1. **同步请求绝不能出现在 `get_finished()` 的 `finished_recving` 中；异步请求必须出现且仅出现一次**：
   - `vLLM` `Scheduler` 第 3484–3493 行对 `finished_recving` 中的每个 `req_id` 判断：若 `req.status == WAITING_FOR_REMOTE_KVS`，移入 `finished_recving_kv_req_ids` 放行；否则执行 `assert RequestStatus.is_finished(req.status)`【源代码：`vllm/v1/core/sched/scheduler.py`】。因此把同步请求报进 `finished_recving` 会直接触发断言崩溃，漏报或重报异步请求会导致请求永久挂死在 `WAITING_FOR_REMOTE_KVS` 或崩溃。
2. **`vLLM 0.33.0` 在 `has_sync_kv_loads=False` 时把 `start_load_kv()` 推迟到 `forward()` 之后执行**：
   - `KVConnectorModelRunnerMixin._get_kv_connector_output` 读取 `start_after_forward = not scheduler_output.has_sync_kv_loads`；为 `True` 时先执行 `yield`（跑完整个模型 `forward()`），退出上下文时才调用 `start_load_kv()`【源代码：`vllm/v1/worker/kv_connector_model_runner_mixin.py`】。
   - **关键影响**：`bind_connector_metadata(metadata)` 始终在 `forward()` **之前**调用；如果某个逻辑需要在 `forward()` 之前生效（例如：版本二把“已早启且本 step 被调度进入 prefill 的请求”激活进 `wait_for_layer_load()` 的等待集合，或者希望新提交的异步 Intel DSA 搬运在本 step `forward()` 期间立即并发启动），就必须在 `bind_connector_metadata()` 中处理或在 `build_connector_meta()` 中将 `scheduler_output.has_sync_kv_loads = True`（`KVShrink` 第 487 行即采用设 `scheduler_output.has_sync_kv_loads = True`）【源代码】。
3. **`vLLM` 在异步请求放行瞬间立即调用 `cache_blocks()`（影响 APC 前缀缓存）**：
   - `Scheduler._update_waiting_for_remote_kv` 第 3416 行在 `finished_recving` 放行请求时，若启用 `--enable-prefix-caching`，会立刻把该请求的 KV 显存块注册进 `vLLM` 本地前缀缓存【源代码】。版本一在全部 64 层到齐后才放行，天然安全；版本二在第 `N` 层早启放行时，第 `N..63` 层尚未写完，若开启 `--enable-prefix-caching` 必须做额外防护（见下文第 3.3 节护栏 2）。
4. **`vLLM` 序列化 `KVConnectorMetadata` 支持自定义子类**：
   - `vLLM` `serial_utils.py` 对非内置类型回退至 `pickle` / `cloudpickle`【源代码】，因此在插件中定义 `LMCacheLayerwiseMPConnectorMetadata(LMCacheMPConnectorMetadata)` 子类携带额外字段（同步/异步标志、早启层数 `async_load_layers`、`scheduled_req_ids`）无需改动 `LMCache` 主干。
5. **并发数统计可直接复用 `LMCacheMPConnector.request_trackers`**：
   - 调度器侧 `self.request_trackers` 在 `get_num_new_matched_tokens`（或 `on_new_request`）登记在途请求、在 `request_finished` 清理，语义与 `KVShrink` 的 `len(self._req_states)` 完全对应【源代码：`lmcache_mp_connector.py` 第 1705、1960–1996 行】。

---

## 2. 版本一：仅按并发数切换同步 / 异步（Concurrency-Only）

### 2.1 核心设计思路

只引入 **1 个并发阈值开关**（例如 `kv_connector_extra_config` 中的 `lmcache.layerwise.async_load_threshold` 或环境变量 `LMCACHE_LAYERWISE_ASYNC_LOAD_THRESHOLD`，默认例如 `3`；设为 `0` 表示始终异步，设为 `-1` 表示关闭动态异步、退回原版全同步）：

- **低并发路径（`in_flight <= threshold` 且当前无在途异步 retrieve）**：
  - `get_num_new_matched_tokens` 返回 `(num_tokens, False)`（同步逐层加载）；
  - Worker 将请求放入 `self._sync_retrieve_futures`，走原有 `wait_for_layer_load()` 逐层算搬重叠，`get_finished()` 仅回收已完成/超时的同步 future，绝不将同步请求报进 `finished_recving`【源代码推断】。
- **高并发路径（`in_flight > threshold` 或仍有在途异步 retrieve 排队）**：
  - `get_num_new_matched_tokens` 返回 `(num_tokens, True)`（整请求全异步加载）；
  - `vLLM` 将请求停在 `WAITING_FOR_REMOTE_KVS`，不阻塞正在运行的其他请求 decode / prefill；
  - Worker 将异步请求的 `LayerwiseRetrieveFuture` 放入父类原有的 `self.retrieve_futures`（**绝不参与 `wait_for_layer_load()`**，彻底消除护航阻塞）；
  - `get_finished()` 直接复用父类 `LMCacheMPWorkerAdapter.get_finished()` 的全套轮询、错误块上报与不健康排空逻辑：当 `LayerwiseRetrieveFuture.query()` 返回 `True`（即全部 64 层均已完成搬运）时，将 `request_id` 报入 `finished_recving`；
  - 下一 step `vLLM` 单独安排该请求做 prefill，此时 64 层 KV 已 100% 在显存中，直接高速计算完吐首 token。

```mermaid
stateDiagram-v2
    [*] --> LookupHit: get_num_new_matched_tokens 命中外部缓存
    LookupHit --> SyncLayerwise: in_flight <= threshold 且无在途异步
    LookupHit --> AsyncWaitAll: in_flight > threshold 或有在途异步

    state SyncLayerwise {
        [*] --> SyncSubmit: 存入 _sync_retrieve_futures
        SyncSubmit --> SyncWaitLayer: 同 step forward 逐层 wait_for_layer_load
        SyncWaitLayer --> SyncReap: get_finished 静默清理 (不报 finished_recving)
    }

    state AsyncWaitAll {
        [*] --> AsyncSubmit: 存入父类 retrieve_futures (vLLM 停在 WAITING_FOR_REMOTE_KVS)
        AsyncSubmit --> AsyncPoll: 跨 step 轮询 future.query() 等全部 64 层完成
        AsyncPoll --> AsyncDone: get_finished 报 finished_recving (vLLM 放行 prefill)
    }
```

### 2.2 版本一的关键细节设计

1. **避免“并发回落时同步请求排在异步请求后面”**：调度器侧维护 `_inflight_async_req_ids: set[str]`，只要仍有尚未放行的异步 retrieve，新到达的命中请求继续走异步，防止同步请求在 `lmcache server` 的 `AffinityThreadPool` 里卡在尚未跑完的异步请求后面。
2. **避免 `_gate_verified` 误伤异步请求**：现有 `LMCacheLayerwiseMPWorkerAdapter.submit_retrieve_request` 在 `self._gate_verified == False` 时会阻塞调用 `entry[0].wait()`；版本一对异步请求跳过该阻塞（异步请求本来就要在 `get_finished()` 里等满全部 64 层，不依赖 `wait_for_layer_load` 门控）。
3. **可选提交时机**：在 `build_connector_meta()` 中若本 step 有异步 retrieve 待提交，设置 `scheduler_output.has_sync_kv_loads = True` 让 `start_load_kv()` 在 `forward()` 之前提交 RPC，使 Intel DSA 与当前 step 的 GPU decode/prefill 立即并行（省掉约半个至一个 step 的发包延迟）。

### 2.3 版本一涉及的文件与开发量估算

| 文件路径（均在 `LMCache-Layerwise-dsa-work/` 下） | 改动性质 | 具体改动内容 | 预估新增/修改代码量 |
| --- | --- | --- | --- |
| `lmcache_layerwise/integration/vllm/lmcache_mp_connector.py` | 修改 | 新增 `LMCacheLayerwiseMPConnectorMetadata` 子类（携带 `async_retrieve_req_ids`）；读取阈值配置；`get_num_new_matched_tokens` 按并发与在途异步集合返回 `True/False`；`build_connector_meta` 写入异步集合并处理提交时机；`start_load_kv` 透传异步标记；`request_finished` 清理状态 | 约 **65–85 行** |
| `lmcache_layerwise/integration/vllm/vllm_multi_process_adapter.py` | 修改 | 拆分 `_sync_retrieve_futures` 与父类 `retrieve_futures`（异步）；`submit_retrieve_request` 接收 `is_async` 分桶存放；`wait_for_layer_load` 仅遍历 `_sync_retrieve_futures`；`get_finished` / `get_finished_with_lazy_offload` 返回父类异步 `finished_retrieves` 并静默清理同步 future | 约 **55–75 行** |
| `worker_transfer.py` / `event_pool.py` / `layerwise_transfer.py`（服务端） | **0 改动** | 无需任何修改 | **0 行** |
| 单元测试（`tests/integration/vllm/test_lmcache_mp_connector.py` 与 `test_vllm_multi_process_adapter.py`） | 修改 | 覆盖阈值切换、同步/异步混跑、同步绝不报 `finished_recving`、异步报错恢复、不健康排空 | 约 **120–150 行** |

**版本一小计**：生产代码 **约 120–160 行（2 个文件）** + 单元测试 **约 120–150 行**，总计 **约 240–310 行**。

### 2.4 版本一的优缺点与预期效果

- **优点**：代码最简洁；直接复用 `LMCacheMPWorkerAdapter` 原生异步回收、错误恢复与不健康排空；**不存在**“未拷完提前放行”引起的客户端取消/块释放竞争、APC `cache_blocks` 脏读竞争、或 HMA 多组中途失败恢复问题。
- **缺点（核心性能遗憾）**：一旦并发超过阈值（例如 `inflight=8`、`16`、`32`、`48`），每个异步请求都要等**全部 64 层**拷完（约 `68–70 ms`）才进 prefill，**丢失了后 48 层（约 `45–50 ms`）的“计算与搬运重叠”收益**。在 `inflight=8` 和 `inflight=16` 上，单请求平白多等约 `45–50 ms`，可能会比 `kvshrink-nozip-dsa`（`469 ms` / `886 ms`）略慢一截【实测推断】。

---

## 3. 版本二：加上 Layer 层维度的动态同步 / 异步早启（Concurrency + Layer）

### 3.1 核心设计思路（完整对标 `KVShrink` 的动态层映射）

配置不再只是一个并发阈值，而是引入和 `KVShrink` 相同语义的**二维规则表**（并发区间 → 早启层数 `async_load_layers`，例如 `0-3:0,4-6:8,7-:16`）：
- **`selected_layers == 0`**：同步逐层加载（`load_async=False`，与版本一低并发路径完全相同）；
- **`1 <= selected_layers < num_layers`**（例如 `8` 或 `16`）：**异步早启（`load_async=True`）**——请求先停在 `WAITING_FOR_REMOTE_KVS`，Worker 后台搬运并持续接收服务端发来的逐批 ZMQ `Frame`；只要**前 `N` 层（模型深度 `0 .. N-1`）全部就绪**（例如 `N=16` 时约 `18 ms`），`get_finished()` 立刻将该请求报入 `finished_recving` 提前放行，但**不销毁其 `LayerwiseRetrieveFuture`**，而是转入“已早启待调度”桶；下一 step 当 `vLLM` 调度该请求开始 prefill 时，Worker 在 `forward()` 之前把该请求的 future 激活进 `wait_for_layer_load()` 等待集合——第 `0..N-1` 层已在显存中（瞬时无阻塞通过），第 `N..63` 层在 GPU 计算前 `N` 层与中间层的同时由 Intel DSA 后台继续流式拷完（**同时兼得“异步不护航阻塞”+“后 `64-N` 层算搬重叠”**）；
- **`selected_layers == -1`**：异步等全层（退化为版本一高并发行为，便于一键消融对比 `N=16` vs `N=-1`）。

```mermaid
stateDiagram-v2
    [*] --> RuleSelect: get_num_new_matched_tokens 按并发查规则表 (如 0-3:0,4-6:8,7-:16)
    RuleSelect --> BucketSync: layers == 0 (load_async=False)
    RuleSelect --> BucketPendingAsync: layers == -1 或 1 <= layers < num_layers (load_async=True)

    BucketSync --> DoneSync: 当 step wait_for_layer_load 逐层等待 -> get_finished 静默清理

    BucketPendingAsync --> DoneAsyncAll: layers == -1 且 future.query()==True -> get_finished 报 finished_recving
    BucketPendingAsync --> BucketEarlyPromoted: 1 <= layers < L 且 is_layers_ready(0..N-1)==True -> get_finished 报 finished_recving

    BucketEarlyPromoted --> BucketActivePromoted: 下一步 bind_connector_metadata 看到 req_id 在 scheduled_req_ids 中
    BucketActivePromoted --> BucketDraining: 本 step wait_for_layer_load 逐层等完 N..L-1
    BucketDraining --> Reaped: future.query()==True 回收 event、检查晚到错误、放行 finished_sending

    BucketPendingAsync --> DeferredFinish: 客户端中途取消/结束
    BucketEarlyPromoted --> DeferredFinish: 客户端中途取消/结束
    BucketActivePromoted --> DeferredFinish: 客户端中途取消/结束
    BucketDraining --> DeferredFinish: 客户端中途取消/结束
    DeferredFinish --> Reaped: 必须等 future.query()==True 后才报 finished_sending (防止显存块被提前复用覆盖)
```

### 3.2 为什么单条逐请求 FIFO 不够、必须规划服务端 C++ 四级优先级队列（对照 `KVShrink` C++ 源码修正）【源代码；源代码推断】

逐行核查 `intel-accel-for-llm-1119` 后端 C++ 源码（`iaxl/csrc/include/task_queue.h`、`iaxl/csrc/torch_ext/context.h`、`zip.cpp`、`xfer.cpp`、`iaxl/kvflow/flow.py`、`iaxl/kvstore/kvstore.py`）与 `LMCache-pr5806-1030` 服务端源码（`affinity_pool.py`、`lmcache_driven_transfer.py`、`config.py`）后，确认**单条逐请求 FIFO 仅适合作为过渡验证，无法彻底达到 `KVShrink` 的高并发调度水平**，存在 3 项硬伤：

1. **硬伤 1（无法多请求 `P1` 预热合批 + `P0` 层间交错）**：在单条逐请求 FIFO 下，`req1` 搬完前 16 层后服务端继续搬完 `req1` 全部 64 层才开始搬 `req2` 的第 0 层，`req2` 必须等 `req1` 全部 64 层结束；无法像 `KVShrink` 那样通过 `P1` 连续预热多个请求的前 `N` 层供 `vLLM` 合批 prefill，再通过 `P0 + sort_priority_level(P0)` 做 `reqA_L16, reqB_L16, reqA_L17, reqB_L17` 精确层间交错【源代码；源代码推断】。
2. **硬伤 2（高并发回落切回同步请求时会被队列中未跑完的异步请求堵死）**：没有 `P0` 抢占队列时，若队列前面排着 5 个异步请求，新来的同步请求会卡住整个 `vLLM` `forward()` 死等前面 5 个异步请求跑完（仅靠客户端“只要有在途异步请求就不切回同步”只是保守绕过）【源代码推断】。
3. **硬伤 3（`STORE` D2H 与 `RETRIEVE` H2D 共用单条 `AffinityThreadPool` FIFO）**：`lmcache_driven_transfer.py` 的 `store`（第 576 行）和 `retrieve`（第 892 行）共用同一条 `AffinityThreadPool` 队列；冷热混合流量下，写缓存 `STORE` 会直接堵在正在 `forward()` 等层的同步/早启 `RETRIEVE` 前面，而 `KVShrink` 把 D2H 放在独立线程且压缩放在最低优先级 `P3`【源代码；源代码推断】。

因此，将版本二的工程实现拆为 **第 2 步（版本二-A：客户端按层早启）** 与 **第 3 步（版本二-B：服务端 C++ 四级优先级 `DsaTaskQueue`）**，最终完整对齐 `KVShrink` 的四级调度顺序（见第 4 节）。

### 3.3 第 2 步（客户端按 Layer 维度早启）的 5 项核心模块

加上 Layer 维度后，客户端新增的开发量主要来自以下 5 块必须写严实的机制：

1. **二维动态映射规则解析与校验模块（新增 `async_load_config.py`）**：
   - 解析并校验形如 `0-3:0,4-6:8,7-:16` 的连续区间映射（必须从 0 起始、无空洞、末尾开放区间、层数合法范围 `0` / `[1, num_layers)` / `-1`），以及支持固定层数模式与纯开关模式（参考 `KVShrink` 的 `async_load_config.py`）。
2. **`LayerwiseRetrieveFuture` 非阻塞前 `N` 层就绪探测 + `EventPool.query()`**：
   - **Intel DSA 路径**：服务端搬完每批层并完成 BAR1 刷写后发 ZMQ `Frame`（`leader == protocol.DSA_READY_LEADER == -2`），Worker 后台帧线程写入 `self._call.leaders[layer] = -2`；非阻塞探测只需检查目标前 `N` 个深度对应的全部注册 `wait_idx` 是否均已出现在 `self._call.leaders` 中。
   - **CUDA 路径兼容（关闭 `dsa_enable=false` 或主动设置 `dsa_h2d_crossover_kb > 0` 回退 CUDA 时）**：`leader >= 0` 仅表示服务端已入队 CUDA 拷贝，需给 `EventPool` 新增 `query(index)` 调用 `cudaEventQuery` 确认该层批次已在 GPU 上执行完，否则早启会提前唤醒 `vLLM` 导致仍需 GPU stream wait。
   - **ZMQ PUB 丢帧兜底**：ZMQ PUB 帧通道是 best-effort 可能丢帧；当 `self._raw.query()` 已变为 `True`（完整 RPC 已返回）时，`is_layers_ready()` 必须直接通过 `_resolve()` 判定就绪（或失败），保证哪怕丢了前 16 层的 ZMQ 帧也绝不会永久挂死在 `WAITING_FOR_REMOTE_KVS`。
   - **调试日志补全**：当前 `LayerwiseRetrieveFuture._log_stats()` 只在 `wait()` 中触发；早启请求不会在 `get_finished()` 调 `wait()`，需要在全层收尾时补打 `layerwise-wait` 统计，保证可观测性不丢。
3. **Worker 侧 5 桶生命周期状态机（替代版本一的 2 桶）**：
   - 必须严格维护 5 个互不重叠的桶：
     1. `_sync_retrieve_futures`（`layers == 0`，同 step 同步等层）；
     2. `_pending_async_futures`（`layers != 0`，在 `get_finished()` 轮询前 `N` 层或全层）；
     3. `_early_promoted_futures`（前 `N` 层已报 `finished_recving`，等 `vLLM` 在后续某 step 调度其进入 `forward()`）；
     4. `_active_promoted_futures`（已被本 step `scheduled_req_ids` 选中，在 `forward()` 之前经 `bind_connector_metadata()` 激活，由 `wait_for_layer_load()` 逐层等剩余 `N..63` 层）；
     5. `_draining_promoted_futures`（已完成 `forward()` 或超时退出，等待底层整次 `layerwise.retrieve` RPC 彻底返回以回收 `retrieve_events` 并解除显存块保护）。
4. **客户端提前中止 / 结束时的“显存块延迟释放保护”（防写脏复用块——版本二最关键的正确性红线）**：
   - 场景：请求 A 在第 16 层早启后，客户端断开连接或请求被中止，但 `lmcache server` 还在用 Intel DSA 往请求 A 的显存块里写第 16–63 层；若 `vLLM` 此时立刻回收请求 A 的显存块分给新请求 B，会发生跨请求显存写踩踏。
   - 必须像 `KVShrink`（`kvshrink_connector.py` 第 450–454、872–889 行）一样做双重保护：
     - 调度器侧 `request_finished()` 对仍有未完成后台搬运的请求强制返回 `(True, ...)`（即使 `kv_role="kv_consumer"` 也延迟释放显存块）；
     - Worker 侧 `get_finished(finished_req_ids_from_engine)` 必须检查所有待释放的 `req_id`：只要该 `req_id` 还存在于上述 4 个异步桶中的任意一个且 `future.query()` 尚未为 `True`，就**暂缓将该 `req_id` 放进 `finished_sending`**，直到全部 64 层写完才允许 `vLLM` 回收显存块。
5. **3 项安全降级护栏（保证不引入隐蔽 Bug）**：
   - **护栏 1（`_gate_verified` 门控未确认前禁用早启）**：首次观测到 `vLLM` 调用 `wait_for_layer_load()` 之前，强制把 `1 <= layers < num_layers` 降级为 `-1`（等全层）。
   - **护栏 2（`--enable-prefix-caching` APC 安全处理）**：因 `vLLM 0.33.0` `Scheduler._update_waiting_for_remote_kv` 在早启放行时会立即调用 `cache_blocks()` 把未写完后 48 层的块暴露给其他同前缀请求，开启 APC 时默认降级为 `-1`（等全层）。
   - **护栏 3（多 KV 组 HMA 模型失败恢复约束）**：`vLLM 0.33.0` 的 `_handle_failed_recving` 仅处理 `WAITING_FOR_REMOTE_KVS` 状态的请求，当 `self._report_request_errors == True`（多 KV cache group 模型）时自动降级为 `-1`（等全层）。

---

## 4. 第 3 步（版本二-B）：服务端 C++ 四级优先级 `DsaTaskQueue` 与非阻塞 RPC 解耦设计（0 修改 `LMCache` 主干）

完整保留并复刻 `KVShrink` 经过验证的四级优先级调度顺序：**`P0` 层间交错 > `P1` 逐请求 FIFO > `P2` 待提权 > `P3` 写缓存**【源代码；用户决策】。

### 4.1 服务端四级优先级队列结构（C++ `csrc/dsa_xproc_ops.cpp`）

为每张 GPU（每条已绑定的专属 Intel DSA WQ）配 **1 条 C++ `DsaTaskQueue` 执行线程**（复用 `KVShrink` `iaxl/csrc/include/task_queue.h` 相同的数据结构设计：`std::array<std::deque<Item>, 4>` + `bundle_id` + `sort_key`），基本调度单元为 **1 个“请求 × 层批次（`batch_idx`）”任务**（64 层模型、`batch_layers=4` 时 1 个请求拆成 `batch_idx = 0..15` 共 16 个 C++ 任务）【源代码推断】：

| 优先级队列 | 放入的任务类型 | 队列内排序规则 | 对应 `KVShrink` 行为 |
| --- | --- | --- | --- |
| **`P0`（最高优）** | ① 同步请求（`priority_mode="sync"`）的全部层批次 `B0..B15`；② 已早启且本轮被调度进 `forward()` 的异步请求经 `layerwise.promote_bundles` 从 `P2` 提权上来的剩余层批次（如 `B4..B15`） | **按 `sort_key = batch_idx` 稳定排序（精确层间交错！）**：同一轮 `forward()` 的多个请求自动排成 `(reqA_B4, reqB_B4), (reqA_B5, reqB_B5), ..., (reqA_B15, reqB_B15)` | 完整复刻 `KVShrink` 的 `P0 + set_bundles_priority + sort_priority_level(P0)` |
| **`P1`（次高优）** | 新到异步请求（`priority_mode="async"`）的**前 `N` 层**对应批次（例如 `N=16, batch_layers=4` 时为 `B0..B3`；`N=-1` 时为 `B0..B15`） | **严格逐请求 FIFO（不做层间交错）**：`[req1_B0..B3, req2_B0..B3, req3_B0..B3, ...]`，确保 `req1` 在最短时间（约 `18 ms`）率先放行，再依次预热 `req2`、`req3` | 完整复刻 `KVShrink` 的 `P1` 逐请求预热队列 |
| **`P2`（中低优）** | 新到异步请求的**剩余后 `64-N` 层**对应批次（如 `B4..B15`，携带与 `P1` 相同的 `bundle_id` 与 `sort_key = batch_idx`） | 仅在 `P0` 与 `P1` 全空时后台推进；一旦客户端发来 `layerwise.promote_bundles(bundle_ids)` 立即整体迁入 `P0` 并按 `batch_idx` 交错排序 | 完整复刻 `KVShrink` 的 `P2` 待提权队列 |
| **`P3`（最低优）** | `STORE`（D2H 写缓存）任务 | 仅在 `P0 / P1 / P2` 全空时执行，与 H2D 共享同一条专属 Intel DSA WQ 线程（零 WQ 锁冲突），绝不阻塞任何读路径 | 完整复刻 `KVShrink` 写缓存不挡读缓存的目标 |

表 4-1 逐列说明：`优先级队列` = C++ `DsaTaskQueue` 的 4 个优先级别；`放入的任务类型` = 投递到对应级别的拷贝任务；`队列内排序规则` = 对应级别内部的任务出队顺序；`对应 KVShrink 行为` = 与 `intel-accel-for-llm-1119` 源码的对应关系【源代码；源代码推断】。

### 4.2 核查 `LMCache-pr5806-1030` 源码后确认的 3 条服务端工程红线（避坑指南）【源代码】

逐行核查 `lmcache_driven_transfer.py`（第 768–850、1059–1119 行）、`mq.py`（第 520–680 行）与 `config.py`（第 45–49 行）发现 3 个若不避开就会引发严重 Bug 的服务端约束：

1. **红线 1（绝不能继续走 `super().retrieve()` 并提前返回）**：
   - `LMCacheDrivenTransferModule.retrieve()` 在 `transfer_object_group()` 返回后，其 `finally` 块会立刻在 `cache_context.cupy_stream` 上排入 `finish_read_by_owner(read_completion)`（释放 L1 读锁）并立刻 `record_event` 返回 `RetrieveResponse`【源代码：`lmcache_driven_transfer.py` 第 1094–1118 行】。
   - 因此第 3 步开启服务端 `DsaTaskQueue` 后，**`LayerwiseTransferModule.retrieve_layerwise()` 必须接管 DSA 路径的 L1 读取与锁生命周期（不调用 `super().retrieve()`）**：在 `AffinityThreadPool` 线程内用 `< 1 ms` 完成 `prepare_read_completion` 与 `unsafe_read` 拿到 L1 主机指针，将 `read_completion` 与元数据绑定到该 `call_id` 的完成回调，把 16 批任务投进 C++ `DsaTaskQueue` 后立即释放 `AffinityThreadPool` 线程返回 `RetrieveResponse(accepted=True)`；**只有当 C++ `DsaTaskQueue` 执行完该 `call_id` 最后 1 批（第 15 批）并刷完 BAR1 后，才调用 `storage_manager.finish_read_by_owner(read_completion)` 释放 L1 读锁并发送 `DSA_DONE_LEADER` 完成帧**【源代码；源代码推断】。
2. **红线 2（`STORE` D2H 绝不能阻塞 `normal_thread_pool`，因为 `max_cpu_workers` 默认为 `1`！）**：
   - `config.py` 第 49 行确认 `MPServerConfig.max_cpu_workers` 默认等于 `1`（处理全部 `LOOKUP` 与 `END_SESSION` RPC）【源代码】。
   - 若把 `STORE` 放到 `normal_thread_pool` 阻塞等待 `P3` D2H，会立刻饿死整个集群的 `LOOKUP`！
   - 正确做法：`LayerwiseTransferModule` 覆写 `store()`（或在 `LayerwiseTransferContext.submit_store()` 走 `layerwise.store`），在 `AffinityThreadPool` 上用 `< 1 ms` 完成 `reserve_write` 并把 D2H 任务（连同 `producer_event`、`l1_owners` 与 `store_call_id`）投进 C++ `DsaTaskQueue` 的 `P3` 后**立刻返回**（占用 `0` 条 `AffinityThreadPool` 线程、`0` 条 `normal_thread_pool` 线程）；待 C++ `DsaTaskQueue` 真正跑完 `producer_event` 同步与 D2H 拷贝后，先调用 `storage_manager.finish_write(l1_owners)` 提交 L1，再向 Worker 发送 `store_call_id` 完成帧，Worker 的 `LayerwiseStoreFuture.query()` 收到该完成帧后才允许 `vLLM` 释放对应 GPU 显存块【源代码；源代码推断】。
3. **红线 3（ZMQ PUB 完成帧丢包兜底 + 非 affinity 提权通道）**：
   - 新增两个极轻量的非 affinity `@server_module_handler` 方法（均不阻塞、微秒级返回，不争抢 `AffinityThreadPool`）：
     - `layerwise.promote_bundles(instance_id, bundle_ids)`：直接调 C++ `DsaTaskQueue::set_bundles_priority(bundle_ids, P0)` + `sort_priority_level(P0)`；
     - `layerwise.query_call_status(instance_id, call_ids)`：从服务端有界完成环形表（例如保留最近 4,096 个已完成 `call_id` 的成功/失败状态）查询结果，作为 ZMQ PUB 完成帧丢包时的兜底轮询（例如距最后收到帧超 50 ms 时才触发），做到 100% 免疫 ZMQ PUB 丢帧【源代码推断】。

---

## 5. 三阶段演进全景对比、最新实施进度与更新后的 Confidence Level

### 5.1 三阶段全景对比（含实测代码量与更新后 Confidence Level）

| 对比维度 | 第 1 步（版本一：仅按并发切同步/异步，等全 64 层） | 第 2 步（版本二-A：客户端按 Layer 早启，暂不改服务端） | 第 3 步（版本二-B：服务端 C++ 四级优先级 `DsaPriorityQueue` `P0/P1/P2/P3`） |
| --- | --- | --- | --- |
| 当前状态（2026-12-03） | **`[DONE]`**（已单测 + TP=2 冒烟通过，已提交本地分支） | **`[DONE]`**（已 147 项单测 + TP=2 冒烟含中途取消压测通过，已提交本地分支） | **`[DONE]`**（已 156 项单测 + 4/4 C++ CPU 单测 + TP=2 冒烟含中途取消压测通过，已提交本地分支） |
| 实际净增量代码量 | 实测：生产 `+346 / -27` 行（2 文件）+ 单测 `+180` 行 + TP=2 冒烟脚本 `351` 行【实测】 | 实测：生产净增 `+924 / -118` 行（5 文件）+ 单测 `+648 / -20` 行 + TP=2 冒烟脚本 `469` 行【实测】 | 实测：C++ `+478 / -0` 行（1 文件）+ Python `+1,968 / -36` 行（6 文件）+ 单测 `+947 / -1` 行 + TP=2 冒烟脚本 `437` 行【实测】 |
| 涉及文件 | `lmcache_mp_connector.py`、`vllm_multi_process_adapter.py` | 新增 `async_load_config.py`，修改 `event_pool.py`、`worker_transfer.py`、`vllm_multi_process_adapter.py`、`lmcache_mp_connector.py` | 修改 `csrc/dsa_xproc_ops.cpp`、`protocol.py`、`dsa_transfer.py`、`cache_context.py`、`layerwise_transfer.py`、`worker_transfer.py`、`vllm_multi_process_adapter.py` |
| 服务端与 `LMCache` 主干改动 | 服务端 0 行，`LMCache` 主干 0 行 | 服务端 0 行，`LMCache` 主干 0 行 | 仅改插件服务端与 C++，`LMCache` 主干 0 行 |
| 工程正确性 Confidence（原值 → 最新值） | `92%` → **`95%`**（TP=2 真实链路已过，待 TP=8 32k 满压） | `82%` → **`90%`**（147 项单测 + TP=2 真实链路含中途 abort 已过，待 TP=8 32k 满压与 CUDA 路径实测） | `78%` → `80%` → **`90%`**（156 项单测 + TP=2 真实链路实测验证 `P1` 预热 / `P0` 交错 / `P3` 写缓存 / 15 ms 强断 0 报错与 0 泄漏，待 TP=8 32k 满压） |
| TP=2 实测性能效果 | `inflight=1` 维持 `88.33 ms`，`inflight=8` 首波簇 `[1,1,1,1,1,1,1,1]` 0 护航阻塞（平均 `515.89 ms` / P50 `443.12 ms`）【实测】 | `inflight=1` 维持 `88.44 ms`；`inflight=8` 平均 TTFT 降至 `458.70 ms`（`-11.1%` vs 第 1 步），P50 降至 `377.87 ms`（`-14.7%`）【实测】 | `inflight=1` 维持 `87.72 ms`；`inflight=8` 平均 TTFT 降至 **`410.94 ms`（`-20.3%` vs 第 1 步 / `-10.4%` vs 第 2 步）**，第 1 波平均 **`449.08 ms`（`-28.8%` vs 第 1 步 / `-19.9%` vs 第 2 步）**，首波最大尾延迟从 `880.0 ms` 压至 **`582.4 ms`（`-33.8%`）**，首波簇 **`[1, 2, 2, 3]`**【实测】 |

表 5-1 逐列说明：`对比维度` = 当前状态、代码规模、文件范围、正确性信心与 TP=2 实测性能；其余 3 列 = 第 1 步、第 2 步与第 3 步三阶段逐项对照【实测；源代码】。

### 5.2 第 1 步、第 2 步与第 3 步实测验证记录与单变量消融开关（2026-12-03）

#### （1）同一套代码 4 档逐步消融开关（无需切分支）【源代码】

全部三阶段完成后，同一套代码通过运行时配置开关即可独立复现各阶段行为：
- **档位 0（原版全同步基线）**：客户端 `lmcache.layerwise.async_load_threshold=-1`（或 `lmcache.layerwise.async_load_layers_dynamic_map="0-:0"`）+ 服务端 `dsa_priority_queue=false`；
- **档位 1（独立跑第 1 步：仅并发切同步/异步、等全 64 层）**：客户端 `lmcache.layerwise.async_load_threshold=3`（等价 `0-3:0,4-:-1`）+ 服务端 `dsa_priority_queue=false`；
- **档位 2（跑第 1 步 + 第 2 步：客户端按层早启 + 服务端单条 FIFO）**：客户端 `lmcache.layerwise.async_load_layers_dynamic_map="0-3:0,4-6:8,7-:16"` + 服务端 `dsa_priority_queue=false`；
- **档位 3（跑完整第 1+2+3 步：客户端按层早启 + 服务端 C++ 四级优先级队列）**：客户端 `lmcache.layerwise.async_load_layers_dynamic_map="0-3:0,4-6:8,7-:16"` + 服务端 `dsa_priority_queue=true`。

#### （2）第 1 步 vs 第 2 步 vs 第 3 步 TP=2 真实 Intel DSA 冒烟对比【实测】

- **测试条件**：`Qwen3-32B`、TP=2（GPU 0 + GPU 1）、`vLLM 0.33.0`（`--no-enable-prefix-caching`，`max-model-len=18000`）+ `lmcache server`（Intel DSA + `gdrdrv_xproc`，`batch_layers=4`，`dsa_pin_affinity_threads=false`）；`lmcache bench engine` `long-doc-qa`、`doc_length=10000`、`kv_cache_volume=20 GB`、`seed=42`。
- **单元测试**：第 1 步 `123/123` 通过；第 2 步 `147/147` 通过；第 3 步新增 `test_dsa_priority_queue.py` 后，容器内非 GPU 单测 **`156/156` 通过** + `test_dsa_xproc_unit.py --mode cpu-only` **`4/4` 通过**【实测】。

| 阶段 | 客户端配置 | 服务端 `dsa_priority_queue` | 并发数（在途请求数） | 请求数（成功/总数） | 全部平均 TTFT（ms） | 全部 P50 TTFT（ms） | 第 1 波（前 8 条）平均 TTFT（ms） | 第 1 波最大 TTFT（ms） | 第 2 波（后 8 条）平均 TTFT（ms） | 第 1 波首 token 簇 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 第 1 步 | `async_load_threshold=3`（`0-3:0,4-:-1`） | `false` | 1 | 8/8 | 88.33 | 88.28 | 88.33 | 89.4 | — | — |
| 第 2 步 | `0-3:0,4-6:8,7-:16` | `false` | 1 | 8/8 | 88.44 | 88.44 | 88.44 | 89.0 | — | — |
| 第 3 步 | `0-3:0,4-6:8,7-:16` | `true` | 1 | 8/8 | **87.72** | **87.61** | **87.72** | 88.5 | — | — |
| 第 1 步 | `async_load_threshold=3`（`0-3:0,4-:-1`） | `false` | 8 | 16/16 | 515.89 | 443.12 | 630.76 | 957.0 | 401.02 | `[1,1,1,1,1,1,1,1]` |
| 第 2 步 | `0-3:0,4-6:8,7-:16` | `false` | 8 | 16/16 | 458.70（`-11.1%`） | **377.87**（`-14.7%`） | 560.73（`-11.1%`） | 880.0 | **356.67**（`-11.1%`） | `[1,1,1,1,1,1,1,1]` |
| 第 3 步 | `0-3:0,4-6:8,7-:16` | `true` | 8 | 16/16 | **410.94**（`-20.3%`） | 411.78（`-7.1%`） | **449.08**（`-28.8%`） | **582.4**（`-39.1%`） | 372.81（`-7.0%`） | **`[1, 2, 2, 3]`** |

表 5-2 逐列说明：`阶段` = 第 1 / 2 / 3 步；`客户端配置` = `vLLM` `kv_connector_extra_config` 配置；`服务端 dsa_priority_queue` = 服务端四级优先级队列开关；`并发数（在途请求数）` = `--ldqa-num-inflight-requests`；`请求数（成功/总数）` = `bench_results.csv` 样本数；`全部平均 TTFT（ms）` / `全部 P50 TTFT（ms）` = 全组成功请求均值与中位数（括号内为相对第 1 步降幅）；`第 1 波（前 8 条）平均 TTFT（ms）` / `第 1 波最大 TTFT（ms）` = 首批 8 条请求均值与最大值；`第 2 波（后 8 条）平均 TTFT（ms）` = `inflight=8` 后 8 条请求均值；`第 1 波首 token 簇` = 按首 token 到达间隔 `<= 15 ms` 聚类的每簇请求数。三组运行均通过 `client_check.py`（0 乱码、100% 命中）、`0` CUDA stream wait、`gdrdrv_xproc` refcount=0 清理，第 2 步与第 3 步另通过 8 并发（4 条 15 ms 强断）中途取消压测【实测】。

```text
第 1 步 TP=2 冒烟结果目录（本地与仓库镜像）:
  /home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261203-075958-step1-async-tp2-smoke
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise/experiments/results/tp2/20261203-075958-step1-async-tp2-smoke
第 2 步 TP=2 冒烟结果目录（本地与仓库镜像）:
  /home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261203-083600-step2-early-promote-tp2-smoke
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise/experiments/results/tp2/20261203-083600-step2-early-promote-tp2-smoke
第 3 步 TP=2 冒烟结果目录（本地与仓库镜像）:
  /home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261203-092645-step3-pq-tp2-smoke
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise/experiments/results/tp2/20261203-092645-step3-pq-tp2-smoke
```

#### （3）TP=8 32k 五档并发三阶段逐步消融实测（2026-12-03 / 2026-12-04，`batch_layers=4` 与 `batch_layers=1`）【实测】

- **测试条件**：`h8263-6000d`（8× RTX 6000D），`Qwen3-32B`，TP=8，`vLLM 0.33.0`（`--no-enable-prefix-caching`，`max-model-len=36000`，`gpu-memory-utilization=0.9`），`lmcache server` 双 NUMA L1 池各 `140 GB`、`chunk_size=256`、`dsa_pin_affinity_threads=false`、`switch-paired` WQ 映射（`0:wq0.0,1:wq2.0,2:wq4.0,3:wq6.0,4:wq8.0,5:wq10.0,6:wq12.0,7:wq14.0`）；压测 `lmcache bench engine` `long-doc-qa`、`doc_length=32000`、`kv_cache_volume=192 GB`、`seed=42`。
- **正确性与健康检查**：`batch_layers=4` 与 `batch_layers=1` 全部 6 组运行（共 `1,728/1,728` 条压测请求）100% 成功，`vllm.log` 与 `lmcache_server.log` 均为 `0` 条 `ERROR` / `Traceback` / `AssertionError` / `FATAL`，CUDA stream wait 全程为 `0`，双 NUMA L1 池 100% 本地页，`client_check.py` 0 乱码 100% 命中，退出后 `gdrdrv_xproc` `nv_get_pages_refcount=0`、`active_export_count=0`。

*8× RTX 6000D（h8263-6000d），Qwen3-32B，TP=8，输入长度 32,000 token（long-doc-qa，seed=42）*

| 配置名称 | 并发 1（24 个命中请求）平均 / P50（ms） | 并发 8（48 个命中请求）平均 / P50（ms） | 并发 16（48 个命中请求）平均 / P50（ms） | 并发 32（72 个命中请求）平均 / P50（ms） | 并发 48（96 个命中请求）平均 / P50（ms） |
| --- | --- | --- | --- | --- | --- |
| lmcache-perchunk-kernel | 217.15 / 215.66 | 578.92 / 550.41 | 921.92 / 897.80 | 1421.96 / 1078.71 | 1994.80 / 1436.67 |
| kvshrink-nozip-dsa | 184.48 / 181.46 (-15.0%) | 469.41 / 443.90 (-18.9%) | 886.40 / 644.49 (-3.9%) | 1565.83 / 1049.66 (+10.1%) | 2311.83 / 1589.53 (+15.9%) |
| lmcache-layerwise-dsa-b4-dual-l1-switch-paired | 179.46 / 179.31 (-17.4%) | 508.33 / 537.69 (-12.2%) | 1148.18 / 1353.65 (+24.5%) | 1693.98 / 1553.04 (+19.1%) | 2824.46 / 3059.79 (+41.6%) |
| lmcache-layerwise-dsa-b4-step1-wait-all | 185.32 / 182.50 (-14.7%) | 509.53 / 464.55 (-12.0%) | 725.68 / 592.30 (-21.3%) | 1375.82 / 978.55 (-3.2%) | 2050.59 / 1392.15 (+2.8%) |
| lmcache-layerwise-dsa-b4-step2-early-promote | 182.24 / 182.27 (-16.1%) | 440.88 / 438.04 (-23.8%) | **651.07** / 452.85 (-29.4%) | **1306.00** / 911.14 (-8.2%) | 1952.74 / 1282.36 (-2.1%) |
| lmcache-layerwise-dsa-b4-step3-priority-queue | 183.10 / 175.78 (-15.7%) | 440.44 / 460.94 (-23.9%) | 739.06 / 724.59 (-19.8%) | 1322.77 / 1343.28 (-7.0%) | **1721.56** / 1616.33 (-13.7%) |
| lmcache-layerwise-dsa-b1-step1-wait-all | **178.56** / 175.52 (-17.8%) | 540.51 / 528.53 (-6.6%) | 877.87 / 769.65 (-4.8%) | 1486.09 / 977.09 (+4.5%) | 2312.68 / 1441.71 (+15.9%) |
| lmcache-layerwise-dsa-b1-step2-early-promote | 178.97 / 177.10 (-17.6%) | **422.58** / 354.79 (-27.0%) | 703.56 / 468.11 (-23.7%) | 1392.27 / 780.89 (-2.1%) | 2213.01 / 1364.93 (+10.9%) |
| lmcache-layerwise-dsa-b1-step3-priority-queue | 182.04 / 173.82 (-16.2%) | 449.23 / 446.28 (-22.4%) | 801.03 / 721.89 (-13.1%) | 1547.36 / 1807.01 (+8.8%) | 1916.19 / 1605.05 (-3.9%) |

表 5-3 逐列说明：`配置名称` = 完整系统配置名；`并发 1（24 个命中请求）平均 / P50（ms）` 至 `并发 48（96 个命中请求）平均 / P50（ms）` = 各并发档位全部成功请求首 token 延迟算术均值 / 中位数（单位毫秒，括号内为平均 TTFT 相对 `lmcache-perchunk-kernel` 的变化幅度，每列平均 TTFT 最快值加粗）。`lmcache-layerwise-dsa-b4-step3-priority-queue` 另在全部 5 档并发的 P95 尾延迟（`179.89 / 622.84 / 1300.55 / 2400.48 / 3389.52 ms`，比 `lmcache-perchunk-kernel` 快 `-17.1%` 至 `-42.7%`）、输出吞吐（并发 48 达 `578.7 tok/s`，比 `lmcache-perchunk-kernel` 高 `+12.1%`）与平均端到端延迟上全面居首【实测】。

```text
TP=8 32k 三阶段消融结果目录（本地与仓库镜像）:
  /home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261203-095330-qwen3-32b-tp8-32k-async-ablation
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise/experiments/results/tp8/20261203-095330-qwen3-32b-tp8-32k-async-ablation
  /home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261204-015833-qwen3-32b-tp8-32k-b1-async-ablation
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise/experiments/results/tp8/20261204-015833-qwen3-32b-tp8-32k-b1-async-ablation
```

#### （4）最终 Confidence Level 拆解（2026-12-04，TP=8 32k `b4` + `b1` 实测收口后）

| 评估对象 | TP=2 后预估 | 当前更新 | 上调依据（已实证消除的风险） | 剩余未验证风险敞口 |
| --- | --- | --- | --- | --- |
| 第 1 步工程正确性 | 95% | **98%** | 单测 + TP=2 冒烟 + TP=8 32k `b4`/`b1` 全 5 并发压测 0 报错/0 泄漏 | 仅余多轮抢占 preemption 极端边界压测未覆盖 |
| 第 2 步工程正确性 | 90% | **96%** | 147 项单测 + TP=2 含 15 ms 中途强断 + TP=8 32k `b4`/`b1` 全 5 并发压测 0 报错/0 泄漏 | 关闭 Intel DSA 回退 CUDA `EventPool.query()` 路径仅过单测未跑真 GPU |
| 第 3 步工程正确性 | 90% | **96%** | 156 项单测 + 4/4 C++ CPU 自测 + TP=2 含 15 ms 中途强断 + TP=8 32k `b4`/`b1` 全 5 并发满压（共 6,192 次队列 H2D + 2,016 次 `P3` D2H）0 报错、0 乱码、0 泄漏 | ① `dsa_h2d_crossover_kb > 0` 回退 CUDA 路径仅过单测；② 未来向官方上游 `main` 提 PR 时需适配 `36c4cfd` / `5ca9f1b` 的 2 个新上游提交 |
| 终极性能目标（TP=8 32k 全并发 `1/8/16/32/48` 超过 `lmcache-perchunk-kernel`） | 仅顺序 2 约 78%；叠加顺序 3 约 88% | **已 100% 达成（顺序 2 已独立达标）** | `lmcache-layerwise-dsa-b4-step2-early-promote` 与 `lmcache-layerwise-dsa-b4-step3-priority-queue` 已在全 5 并发平均 TTFT 上全面超过 `lmcache-perchunk-kernel` 与 `kvshrink-nozip-dsa`（`step3` 并发 48 快 `-13.7%`、吞吐 `+12.1%`、P95 快 `-24.8%`） | 顺序 3（`8 KiB → 16 KiB+` 块合并）可作为额外加分项进一步拉大领先幅度【实测；实测推断】 |

表 5-4 逐列说明：`评估对象` = 各阶段工程正确性或终极性能目标；`TP=2 后预估` = 第 3 步 TP=2 冒烟后的置信度；`当前更新` = 完成 TP=8 32k `b4` 与 `b1` 全部 6 组压测后的最新置信度；`上调依据（已实证消除的风险）` = 实测消除的风险项；`剩余未验证风险敞口` = 仍未覆盖的边界项【实测；源代码；实测推断】。

---

## 6. 相关源码参考路径索引

```text
LMCache-Layerwise 插件客户端与服务端源码:
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/integration/vllm/async_load_config.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/integration/vllm/lmcache_mp_connector.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/integration/vllm/vllm_multi_process_adapter.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/multiprocess/transfer_context/worker_transfer.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/platform/base/event_pool.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/multiprocess/modules/layerwise_transfer.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/multiprocess/dsa_transfer.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/csrc/dsa_xproc_ops.cpp
LMCache 10-30 主干只读参考源码（0 修改）:
  /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/integration/vllm/lmcache_mp_connector.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/integration/vllm/lmcache_mp_metadata.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/integration/vllm/vllm_multi_process_adapter.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/multiprocess/affinity_pool.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/multiprocess/config.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/multiprocess/modules/lmcache_driven_transfer.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/multiprocess/transport/zmq_impl/mq.py
KVShrink / IAXL 动态异步与四级优先级队列参考源码:
  /home/pese/qiuyu/intel-accel-for-llm-1119/kvshrink/kvshrink_connector.py
  /home/pese/qiuyu/intel-accel-for-llm-1119/kvshrink/async_load_config.py
  /home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/csrc/include/task_queue.h
  /home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/csrc/torch_ext/context.h
  /home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/csrc/torch_ext/zip.cpp
  /home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/csrc/torch_ext/xfer.cpp
  /home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/kvflow/flow.py
  /home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/kvstore/kvstore.py
```
