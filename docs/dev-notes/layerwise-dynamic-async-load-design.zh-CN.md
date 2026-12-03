# `LMCache-Layerwise` 高并发动态同步 / 异步加载方案设计（双版本对比与开发量评估）

- 创建日期：2026-12-03
- 所属任务：`lmcache-investigation-todo.zh-CN.md` 第 13 项（顺序 2）
- 约束前提：**0 修改 `LMCache` 主干、0 修改 `vLLM 0.33.0`、0 修改 `nvidia.ko` / 原版 `gdrdrv.ko`**；全部代码改动严格限定在 `LMCache-Layerwise` 插件仓库内【用户要求】。
- 本文目的：完整对比两种设计方案——**版本一（仅按并发数切换同步 / 异步）** 与 **版本二（并发数 + Layer 层维度动态异步早启，对标 `KVShrink` 的 `KVSHRINK_VLLM_KV_ASYNC_LOAD_LAYERS_DYNAMIC_MAP`）**，逐文件逐模块量化加上“按层早启”维度引入的额外代码开发量、状态机复杂度、边界风险与预期性能收益，供决策选型。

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
   - `Scheduler._update_waiting_for_remote_kv` 第 3416 行在 `finished_recving` 放行请求时，若启用 `--enable-prefix-caching`，会立刻把该请求的 KV 显存块注册进 `vLLM` 本地前缀缓存【源代码】。版本一在全部 64 层到齐后才放行，天然安全；版本二在第 `N` 层早启放行时，第 `N..63` 层尚未写完，若开启 `--enable-prefix-caching` 必须做额外防护（见第 3.4 节）。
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

### 3.2 关键架构分析：版本二在 `LMCache-Layerwise` 里**不需要**像 `KVShrink` 那样在服务端写 P0/P1/P2 优先级队列【源代码；源代码推断】

这是决定开发量不会失控的最核心判断，先把道理讲透：
- **`KVShrink` 为什么必须写 P0 / P1 / P2 三级优先级队列**【源代码：`kvshrink_connector.py` 第 52–54、677–706 行】：`KVShrink` 服务端把每个请求拆成 64 个零散的按层任务塞进共享 `TaskQueue`；如果不做优先级，后面新请求的 P1（前 16 层）可能插队抢在已早启请求的剩余 48 层之前执行，导致已进入 `forward()` 的请求被后来的请求反卡死，所以必须把已进入 `forward()` 的请求剩余层从 P2 提权到 P0。
- **为什么 `LMCache-Layerwise` 不改服务端也能安全跑通版本二**【源代码：`layerwise_transfer.py`、`affinity_pool.py`】：
  - `LMCache server` 的 `AffinityThreadPool` 按每张 GPU 单线程严格先进先出（FIFO）执行完整的 `retrieve_layerwise` RPC——当请求 1 的第 0–15 层搬完并经 ZMQ `Frame` 通知 Worker 早启时，**`AffinityThreadPool` 线程已经在无缝继续搬请求 1 的第 16–63 层，排在队列后面的请求 2–48 在请求 1 的第 63 层搬完之前绝对不可能插队**！
  - 因此在 `LMCache-Layerwise` 服务端上：**不写 P0/P1/P2 优先级队列也不会发生插队、不会发生死锁，且第 16–63 层天然享受最高执行权**【源代码推断】。
- **不写服务端优先级队列的唯一行为差异（如实告知）**：
  - 在 `KVShrink` 里，P1（前 16 层）可以跨多个排队请求先预热多个请求的前 16 层，让 `vLLM` 把 2–4 个请求合批进同一次 prefill 再通过 P0 按层交错搬剩余层；而在 `LMCache server` 单 RPC FIFO 下，同一张 GPU 同一时刻最多只有 1 个请求处于“已早启、正在搬 16–63 层”状态，请求 2 在请求 1 搬完 63 层后才开始搬第 0 层。对 `inflight=48` 而言，这反而天然避免凑出大护航批次，且每个早启请求依然吃满 `48/64` 层的算搬重叠【源代码推断】。
  - 若未来真想在服务端再补齐 P0/P1/P2，属于独立二期大改造（需把 `retrieve_layerwise` 拆分成跨请求可抢占的层任务调度器 + 新增 Worker→Server 提权 RPC + 改造 `finish_read_by_owner` 读锁生命周期，额外至少 **+450–600 行**，不建议一期引入）。

### 3.3 版本二相比版本一多出来的 5 项核心技术难点与开发模块

加上 Layer 维度后，新增的开发量主要来自以下 5 块必须写严实的机制：

1. **二维动态映射规则解析与校验模块（新增 `async_load_config.py`）**：
   - 解析并校验形如 `0-3:0,4-6:8,7-:16` 的连续区间映射（必须从 0 起始、无空洞、末尾开放区间、层数合法范围 `0` / `[1, num_layers)` / `-1`），以及支持固定层数模式与纯开关模式（参考 `KVShrink` 的 `async_load_config.py`）。
2. **`LayerwiseRetrieveFuture` 非阻塞前 `N` 层就绪探测 + `EventPool.query()`**：
   - **Intel DSA 路径**：服务端搬完每批层并完成 BAR1 刷写后发 ZMQ `Frame`（`leader == protocol.DSA_READY_LEADER == -2`），Worker 后台帧线程写入 `self._call.leaders[layer] = -2`；非阻塞探测只需检查目标前 `N` 个深度对应的全部注册 `wait_idx` 是否均已出现在 `self._call.leaders` 中。
   - **CUDA fallback 路径（非 DSA 机器或未来大块回退）**：`leader >= 0` 仅表示服务端已入队 CUDA 拷贝，必须给 `EventPool` 新增 `query(index)` 调用 `cudaEventQuery` 确认该层批次已在 GPU 上执行完，否则早启会提前唤醒 `vLLM` 导致仍需 GPU stream wait。
   - **ZMQ PUB 丢帧兜底**：ZMQ PUB 帧通道是 best-effort 可能丢帧；当 `self._raw.query()` 已变为 `True`（完整 RPC 已返回）时，`is_layers_ready()` 必须直接通过 `_resolve()` 判定就绪（或失败），保证哪怕丢了前 16 层的 ZMQ 帧也绝不会永久挂死在 `WAITING_FOR_REMOTE_KVS`。
   - **调试日志补全**：当前 `LayerwiseRetrieveFuture._log_stats()` 只在 `wait()` 中触发；版本二早启请求不会在 `get_finished()` 调 `wait()`，需要在全层收尾时补打 `layerwise-wait` 统计，保证可观测性不丢。
3. **Worker 侧 5 桶生命周期状态机（替代版本一的 2 桶）**：
   - 必须严格维护 5 个互不重叠的桶：
     1. `_sync_retrieve_futures`（`layers == 0`，同 step 同步等层）；
     2. `_pending_async_futures`（`layers != 0`，在 `get_finished()` 轮询前 `N` 层或全层）；
     3. `_early_promoted_futures`（前 `N` 层已报 `finished_recving`，等 `vLLM` 在后续某 step 调度其进入 `forward()`）；
     4. `_active_promoted_futures`（已被本 step `scheduled_req_ids` 选中，在 `forward()` 之前经 `bind_connector_metadata()` 激活，由 `wait_for_layer_load()` 逐层等剩余 `N..63` 层）；
     5. `_draining_promoted_futures`（已完成 `forward()` 或超时退出，等待底层整次 `layerwise.retrieve` RPC 彻底返回以回收 `retrieve_events` 并解除显存块保护）。
4. **客户端提前中止 / 结束时的“显存块延迟释放保护”（防写脏复用块——版本二最关键的正确性红线）**：
   - 场景：请求 A 在第 16 层早启后，客户端断开连接或请求被中止，但 `lmcache server` 还在用 Intel DSA 往请求 A 的显存块里写第 16–63 层！
   - 若 `vLLM` 此时立刻回收请求 A 的 GPU 显存块并分给新请求 B，就会发生 **跨请求显存写踩踏（silent corruption）**！
   - 必须像 `KVShrink`（`kvshrink_connector.py` 第 450–454、872–889 行）一样做双重保护：
     - 调度器侧 `request_finished()` 对仍有未完成后台搬运的请求强制返回 `(True, ...)`（即使 `kv_role="kv_consumer"` 也延迟释放显存块）；
     - Worker 侧 `get_finished(finished_req_ids_from_engine)` 必须检查所有待释放的 `req_id`：只要该 `req_id` 还存在于上述 4 个异步桶中的任意一个且 `future.query()` 尚未为 `True`，就**暂缓将该 `req_id` 放进 `finished_sending`**，直到 `future.query()` 返回 `True`（全部 64 层写完、服务端不再碰这块显存）才允许 `vLLM` 回收显存块！
5. **3 项安全降级护栏（保证不引入隐蔽 Bug）**：
   - **护栏 1（`_gate_verified` 门控未确认前禁用早启）**：在首次观测到 `vLLM` 调用 `wait_for_layer_load()` 之前，强制把 `1 <= layers < num_layers` 降级为 `-1`（等全层），防止类似 Qwen3.8-27B GDN 层未调 `wait_for_layer_load()` 的模型读脏显存。
   - **护栏 2（`--enable-prefix-caching` APC 安全处理）**：因 `vLLM 0.33.0` `Scheduler._update_waiting_for_remote_kv` 在早启放行时会立即调用 `cache_blocks()` 把未写完后 48 层的块暴露给其他同前缀请求，开启 `--enable-prefix-caching` 时需默认降级为 `-1`（等全层）或让 `wait_for_layer_load()` 同步守卫所有尚未排空的早启请求，避免同前缀并发脏读。
   - **护栏 3（多 KV 组 HMA 模型失败恢复约束）**：`vLLM 0.33.0` 的 `_handle_failed_recving` 仅处理 `WAITING_FOR_REMOTE_KVS` 状态的请求，不处理已早启进入 `RUNNING` 态后的中途失败；因此当 `self._report_request_errors == True`（多 KV cache group 模型）时，自动降级为 `-1`（等全层）。

### 3.4 版本二涉及的文件与开发量估算（明确标出相对版本一的增量）

| 文件路径（均在 `LMCache-Layerwise-dsa-work/` 下） | 版本一代码量 | 版本二总代码量 | **加上 Layer 维度引入的净增量** | 新增内容说明 |
| --- | --- | --- | --- | --- |
| `lmcache_layerwise/integration/vllm/async_load_config.py`（新文件） | 0 行 | 约 **130–160 行** | **+130–160 行（+1 文件）** | 动态并发→层数映射表解析、合法性校验、配置/环境变量读取 |
| `lmcache_layerwise/v1/platform/base/event_pool.py` | 0 行 | 约 **8–12 行** | **+8–12 行（+1 文件）** | 新增 `EventPool.query(index)` 支持 CUDA 路径非阻塞查层事件 |
| `lmcache_layerwise/v1/multiprocess/transfer_context/worker_transfer.py` | 0 行 | 约 **50–70 行** | **+50–70 行（+1 文件）** | `LayerwiseRetrieveFuture.is_layers_ready(indices)`、丢帧回退 `_raw.query()`、早启统计日志补打 |
| `lmcache_layerwise/integration/vllm/lmcache_mp_connector.py` | 约 65–85 行 | 约 **160–210 行** | **+95–125 行** | 传递 `retrieve_async_load_layers` 与 `scheduled_req_ids`；覆写 `bind_connector_metadata()` 激活本 step 早启请求；`has_sync_kv_loads` 置位；`request_finished` 延迟释放保护；APC / HMA 护栏 |
| `lmcache_layerwise/integration/vllm/vllm_multi_process_adapter.py` | 约 55–75 行 | 约 **200–260 行** | **+145–185 行** | 5 桶异步早启状态机；前 `N` 层非阻塞早启晋升；`wait_for_layer_load` 覆盖同步+已激活早启请求；客户端中止/结束时延迟 `finished_sending` 防显存踩踏；全桶不健康排空与超时回收 |
| `lmcache_layerwise/v1/multiprocess/modules/layerwise_transfer.py`（服务端） | 0 行 | **0 行**（不含可选 P0/P1/P2） | **0 行**（若日后强加服务端 P0/P1/P2 则另增 **+450–600 行**） | 利用 `AffinityThreadPool` 单 GPU 线程 FIFO，已早启请求剩余层不被插队 |
| 单元测试（规则解析 + `is_layers_ready` + 5 桶状态机 + 中止延迟释放 + 护栏） | 约 120–150 行 | 约 **300–400 行** | **+180–250 行** | 重点覆盖早启竞争、丢帧兜底、客户端取消防显存踩踏、APC/HMA 降级 |

---

## 4. 版本一 vs 版本二：全景对比与选型建议

| 对比维度 | 版本一（仅按并发数切换同步 / 异步） | 版本二（并发数 + Layer 层维度动态早启，0 服务端改动） |
| --- | --- | --- |
| 生产代码开发量 | **约 120–160 行（改 2 个文件）** | **约 550–710 行（改 4 个文件 + 新建 1 个文件）** |
| 相对版本一的净增开发量 | 基线 | **净增约 +430–550 行生产代码（+3 个文件）+ 约 +180–250 行单测** |
| 单元测试开发量 | 约 120–150 行 | 约 300–400 行 |
| 服务端与 C++ 改动 | 0 行 | 0 行（仅可选远期 P0/P1/P2 需另加 450–600 行） |
| 工程复杂度与并发边界风险 | **极低**（无提前放行、无显存块释放竞争、无 APC 脏读风险） | **中等**（必须写严 5 桶状态机、中止延迟释放、丢帧兜底、APC/HMA 护栏） |
| `inflight=1` 预期 TTFT | 与现网一致（`b4 ~179 ms` / `b1 ~173 ms`，领先 `perchunk-kernel` `-17% ~ -20%`） | 与版本一相同（规则 `0-3:0` 走同步逐层） |
| `inflight=8 / 16` 预期 TTFT | 超过阈值后每请求丢失约 `45–50 ms` 算搬重叠，可能略慢于 `kvshrink-nozip-dsa`（`469 / 886 ms`） | **保留 `48/64` 层算搬重叠，单请求比版本一快约 `40–50 ms`**，有望在 `inflight=8 / 16` 全面超过 `lmcache-perchunk-kernel` 并逼近或超过 `kvshrink-nozip-dsa`【实测推断】 |
| `inflight=32 / 48` 预期 TTFT | 彻底消除 24–29 请求同步护航阻塞，预计 `inflight=48` 平均 TTFT 从 `2,824 ms` 大幅降至约 `2,200–2,350 ms`（但受限于 I/O Die 1 `8 KiB` 带宽，第 1 波突发 `wave1` 仍约 `3.4 s`，整体能否超过 `perchunk-kernel` `1,995 ms` 还需配合顺序 3 的 `8K→16K+` 块合并）【实测推断】 | 在版本一消除护航的基础上再叠加每请求 `~40–50 ms` 算搬重叠，稳态 `later48` 预计优于版本一并接近 `kvshrink-nozip-dsa`（`1,062 ms`），配合顺序 3 块合并后最有希望在全并发档位全面领先 `lmcache-perchunk-kernel`【实测推断】 |
| 演进兼容性 | **版本一是版本二的严格子集**（等价于规则表只配 `0` 和 `-1`） | 完全向下兼容版本一（规则表填 `0-3:0,4-:-1` 即退化为版本一，天然支持单变量消融对比 `N=16` vs `N=-1`！） |

表 4-1 逐列说明：`对比维度` = 工程量、复杂度与各并发档位预期性能的评估项；后两列 = 版本一与版本二的具体量化对比【源代码；实测；实测推断】。

### 推荐落地路径（两步平滑演进，0 返工）

因为 **版本一就是版本二当规则设为 `0-3:0,4-:-1` 时的特例**，存在两种同样干净的执行策略供你拍板：
- **策略 1（先做版本一快速验证 → 再平滑升级到版本二）**：先花约半天落地版本一（2 个文件约 140 行），立刻跑 TP=8 5 档并发拿到“消除护航阻塞”的干净实测基线；确认 `vLLM 0.33.0` 异步路径 100% 稳定后再叠加版本二（按层早启），并且可以直接拿版本一（`-1` 等全层）和版本二（`N=8/16` 早启）做严格单变量对比，量化“按层早启”到底带来多少毫秒收益。
- **策略 2（一步到位实现版本二，同时支持 `-1` 与 `N>0` 配置）**：直接落地完整版本二（约 550–710 行生产代码），通过配置 `0-3:0,4-:-1` 与 `0-3:0,4-6:8,7-:16` 在同一套代码里一次性跑出版本一与版本二的对照消融。

---

## 5. 相关源码参考路径索引

```text
LMCache-Layerwise 插件 connector 与 worker adapter:
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/integration/vllm/lmcache_mp_connector.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/integration/vllm/vllm_multi_process_adapter.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/multiprocess/transfer_context/worker_transfer.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/platform/base/event_pool.py
LMCache 10-30 主干 connector、metadata 与 adapter（只读参考，0 修改）:
  /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/integration/vllm/lmcache_mp_connector.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/integration/vllm/lmcache_mp_metadata.py
  /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/integration/vllm/vllm_multi_process_adapter.py
KVShrink 动态异步加载参考实现:
  /home/pese/qiuyu/intel-accel-for-llm-1119/kvshrink/kvshrink_connector.py
  /home/pese/qiuyu/intel-accel-for-llm-1119/kvshrink/async_load_config.py
```
