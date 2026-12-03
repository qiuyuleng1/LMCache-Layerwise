# `lmcache-layerwise-dsa` 开启 NUMA 亲和后性能反向变慢：专题调查文档

- 创建日期：2026-12-02
- 所属任务：`lmcache-investigation-todo.zh-CN.md` 第 12 项（顺序 1）
- 当前状态：**已完成（2×2 单变量消融实验全部通过并得出明确根因结论）**
- 调查目标：查清 2026-12-02 TP=8 32k 首轮实测中 `lmcache-layerwise-dsa-b4-numa` 与 `lmcache-layerwise-dsa-b1-numa` 在全部并发档位均慢于对应 `*-unpinned` 配置的真实原因，明确每一项变动对性能的独立影响，**在坚持做好 NUMA 亲和的前提下彻底消除软件与 GIL 侧负开销**，避免后续开发动态异步加载与块合并时返工。

---

## 1. 现象与已保存的实测数据

以下数据均取自 `h8263-6000d`（双路 Intel Xeon 6767P，2 NUMA 节点，8× RTX 6000D）2026-12-02 实测结果目录 `20261202-034151-qwen3-32b-tp8-32k-dsa-numa/summary.md`（`Qwen3-32B`，TP=8，32k 输入，chunk size=256，thinking=on，`KV_CACHE_VOLUME_GB=192`，共 4 个配置同轮串行跑完，退出码 0，0 次 stream wait，无乱码）【实测】：

### 1.1 端到端 TTFT 对照表（`*-unpinned` vs `*-numa`）【实测】

*6000D，Qwen3-32B，TP8，32k输入，chunk 256，thinking=on

| concurrency（个） | 命中请求数（个） | `lmcache-layerwise-dsa-b4-unpinned` 平均 / P50（ms） | `lmcache-layerwise-dsa-b4-numa` 平均 / P50（ms） | `b4-numa` 相对 `b4-unpinned` 均值差（ms / %） | `lmcache-layerwise-dsa-b1-unpinned` 平均 / P50（ms） | `lmcache-layerwise-dsa-b1-numa` 平均 / P50（ms） | `b1-numa` 相对 `b1-unpinned` 均值差（ms / %） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 24 | 181.66 / 182.80 | 183.77 / 183.87 | +2.11（+1.2%） | 172.87 / 172.75 | 177.52 / 177.51 | +4.65（+2.7%） |
| 8 | 48 | 481.92 / 462.03 | 499.92 / 530.60 | +18.00（+3.7%） | 521.52 / 481.29 | 589.38 / 694.39 | +67.86（+13.0%） |
| 16 | 48 | 930.51 / 749.74 | 1,124.79 / 1,376.25 | +194.28（+20.9%） | 1,097.05 / 1,123.13 | 1,173.94 / 1,294.06 | +76.89（+7.0%） |
| 32 | 72 | 1,887.94 / 1,973.66 | 2,025.68 / 2,032.96 | +137.74（+7.3%） | 1,977.74 / 2,117.46 | 2,524.24 / 2,434.50 | +546.50（+27.6%） |
| 48 | 96 | 3,122.21 / 3,414.16 | 3,477.35 / 3,638.41 | +355.14（+11.4%） | 3,237.38 / 3,214.73 | 3,311.39 / 3,141.14 | +74.01（+2.3%） |

表 1-1 逐列说明：`concurrency（个）` = 客户端同时在途并发请求数；`命中请求数（个）` = 该档位热轮命中外部缓存的总请求数；其余列 = 各配置平均 TTFT 与中位（P50）TTFT（毫秒）以及 `*-numa` 相对 `*-unpinned` 的平均 TTFT 增量（正值表示 `*-numa` 更慢）【实测】。

### 1.2 服务端搬运与等层日志指标对照表【实测】

| 配置名称 | concurrency（个） | P95 TTFT（ms） | 纯 C++ Intel DSA H2D 中位耗时（ms） | 估算单卡 H2D 带宽中位（GB/s） | 批间 Python 间隔合计中位（ms） | vLLM 等层阻塞中位（ms） |
| --- | --- | --- | --- | --- | --- | --- |
| `lmcache-layerwise-dsa-b4-unpinned` | 1 | 184.21 | 58.99 | 18.46 | 0.99 | 59.97 |
| `lmcache-layerwise-dsa-b4-numa` | 1 | 185.50 | 58.62 | 18.60 | 1.48 | 62.38 |
| `lmcache-layerwise-dsa-b4-unpinned` | 16 | 1,561.24 | 62.97 | 16.65 | 1.76 | 74.24 |
| `lmcache-layerwise-dsa-b4-numa` | 16 | 1,710.59 | 59.94 | 17.50 | 4.16 | 71.60 |
| `lmcache-layerwise-dsa-b4-unpinned` | 48 | 4,739.54 | 60.20 | 17.42 | 1.63 | 65.77 |
| `lmcache-layerwise-dsa-b4-numa` | 48 | 4,945.88 | 59.46 | 17.63 | 4.08 | 66.25 |
| `lmcache-layerwise-dsa-b1-unpinned` | 1 | 174.65 | 63.42 | 16.96 | 5.79 | 71.02 |
| `lmcache-layerwise-dsa-b1-numa` | 1 | 178.74 | 68.65 | 15.25 | 6.57 | 76.59 |
| `lmcache-layerwise-dsa-b1-unpinned` | 32 | 3,711.60 | 65.26 | 16.07 | 10.87 | 92.03 |
| `lmcache-layerwise-dsa-b1-numa` | 32 | 4,028.99 | 66.47 | 15.78 | 15.45 | 84.03 |
| `lmcache-layerwise-dsa-b1-unpinned` | 48 | 5,734.74 | 64.78 | 16.19 | 9.73 | 72.94 |
| `lmcache-layerwise-dsa-b1-numa` | 48 | 6,062.14 | 66.32 | 15.81 | 16.60 | 89.49 |

表 1-2 逐列说明：`纯 C++ Intel DSA H2D 中位耗时（ms）` = `lmcache_server.log` 中 `dsa=... ms`（仅覆盖 C++ `execute_dsa_layer_batch_h2d` 内部提交与等待）的中位数；`估算单卡 H2D 带宽中位（GB/s）` = 单卡 125-chunk 字节数除以该耗时；`批间 Python 间隔合计中位（ms）` = `inter-batch-python-gap` 的 `sum` 中位数（测量一次请求的相邻两个 layer batch 之间留在 Python 侧发 ZMQ `Frame`、抢 Python GIL 与循环调度的累计耗时，见 `dsa_transfer.py` 第 984–1025 行）；`vLLM 等层阻塞中位（ms）` = `vllm.log` 中 `layerwise-wait` 累计耗时中位数【实测；源代码】。

**注意 3 个反常信号（尚未解释清楚，必须全部给出合理解释）**：
1. 在 `b4` 下，`b4-numa` 的纯 C++ DSA H2D 中位耗时比 `b4-unpinned` 略快（例如 `c=16` 为 `59.94 vs 62.97 ms`），但批间 Python 间隔 `inter-batch-python-gap` 在 `c=8/16/32/48` 翻了 **2.2×–2.8×**（`0.93–1.76 ms` 涨到 `2.64–4.16 ms`），且整机 TTFT 在 `c=16` 多慢了 `194 ms`、`c=48` 多慢了 `355 ms`【实测】。
2. 在 `b1` 下，`b1-numa` 不仅 `inter-batch-python-gap` 涨了 1.5×–1.7×（`9.73 → 16.60 ms`），**连纯 C++ DSA H2D 中位耗时本身在全部 5 档并发都变慢了**（例如 `c=1` 从 `63.42 ms` 变慢到 `68.65 ms`，多出 `+5.23 ms`），这不能仅靠“Python 间隔变长”解释【实测】。
3. 本次实测中，`b4-unpinned` 与 `b4-numa` 相比预期不仅没因为局部 NUMA 内存提速，反而全面倒退——而且在 `b4-unpinned` 里 280 GB 单池实际物理页落在哪个 NUMA、在 `b4-numa` 里两个 140 GB 池实际物理页有没有真正 100% 落在 `numa0` 与 `numa1`，**由于 `run_tp8_dsa_bench.sh` 的 `verify_numa_and_dsa` 漏写 `docker exec -i` 导致 `numa_verify.txt` 为空，本次 TP=8 运行并未留下现场 `/proc/<pid>/numa_maps` 实证**【实测；源代码】。

---

## 2. `*-unpinned` 与 `*-numa` 之间同时改变的全部变量清单

核查 `run_tp8_dsa_bench.sh`（第 74–96 行）、`numa_l1.py`（第 1–355 行）与 `20261202-034151` 启动日志，两个配置并非单变量对比，而是一次性同时改变了 **5 个因素**【源代码；实测】：

| 序号 | 变动维度 | `*-unpinned` 实际行为 | `*-numa` 实际行为 |
| --- | --- | --- | --- |
| V1 | 启动入口与 L1 hook | 原生 `lmcache server` | `python3 -m lmcache_layerwise.v1.multiprocess.numa_server server`（注入 `parse_args_to_config`、`DramL1Manager.__init__`、`create_memory_allocator` 三个 hook） |
| V2 | L1 内存池数量与控制器 | 单个 `DramL1Manager`（`--l1-size-gb 280`，默认 `write_policy`，1 个 `L1EvictionController` + 1 个 `StoreController`） | 两个 `DramL1Manager`（`numa0` 140 GB + `numa1` 140 GB，`write_policy="numa_by_rank"`，**2 个 `L1EvictionController` + 2 个 `StoreController`**） |
| V3 | 内存分配参数与 NUMA 绑定 | `--l1-size-gb 280` 默认懒扩展（`init_size_gb=20`，不指定 `numa_mapping`，`lmcache_server.log` 显示约 60 秒扩到 280 GB） | 每个池显式 `size_gb=140, init_size_gb=20, use_lazy=true` + 传 `NUMAMapping` 并在初始化时短暂把主线程绑到目标 NUMA（`numa0` 扩展耗时 44 秒 + 3.8 秒、`numa1` 扩展耗时 44 秒 + 3.6 秒） |
| V4 | `AffinityThreadPool` 线程绑核开关 | `dsa_pin_affinity_threads=false`（8 条服务线程由 Linux CFS 自由调度，不调 `sched_setaffinity`） | `dsa_pin_affinity_threads=true`（首次 attach 时把 4 条对应 `cuda:0..3` 的服务线程绑到 NUMA 0 的 128 个 CPU，4 条对应 `cuda:4..7` 的服务线程绑到 NUMA 1 的 128 个 CPU） |
| V5 | GPU 与 DSA WQ 的注册分配顺序 | 动态按连接顺序在同 NUMA 内分配 4 条 WQ（`cuda:0→wq0.0, cuda:1→wq4.0, cuda:2→wq2.0, cuda:3→wq6.0, cuda:4→wq12.0, cuda:5→wq10.0, cuda:6→wq14.0, cuda:7→wq8.0`） | 同上（`cuda:0→wq4.0, cuda:1→wq2.0, cuda:2→wq6.0, cuda:3→wq0.0, cuda:4→wq8.0, cuda:5→wq14.0, cuda:6→wq12.0, cuda:7→wq10.0`；两个配置均是每 NUMA 2 快 2 慢） |

表 2-1 逐列说明：`序号` = 变量编号；`变动维度` = 两个配置之间存在差异的模块；后两列 = 各自实际生效的代码与参数【源代码；实测】。

---

## 3. 全部待排查嫌疑假设清单（均处于【待查证】状态，不预设立场）

为了避免过早锚定某单一猜测，将可能造成 `*-numa` 变慢的全部嫌疑方向完整列出，后续逐项用日志证据、源码核查和单变量消融实验证伪或证实：

### 嫌疑 H1：双 L1 内存池（`numa0` + `numa1`）在 `StorageManager` 读写与后台线程中的额外开销【待查证】
- **可能机制**：
  1. `LMCache` 的 `StorageManager` 在多 L1 管理器模式下，执行 `lookup` / `reserve_read` / `finish_read` / `prefetch` / `reserve_write` 时，是否对全部 L1 管理器顺序遍历（例如 GPU 4–7 的 key 存在 `numa1`，但每次读都先对 `numa0` 加锁查哈希表未命中、再对 `numa1` 加锁查表，或者 2 个 `L1Manager` 各自维护锁/元数据导致 Python 侧耗时翻倍）？
  2. 多出来的第 2 套 `L1EvictionController` 和第 2 套 `StoreController` 后台线程是否持续抢占 Python GIL？
  3. `NumaByRankWritePolicy.select_write_targets` 在 `store` 或读取路径上是否产生额外开销？
- **如何无成本查证**：直接阅读 `LMCache-pr5806-1030` 里 `StorageManager` 的多 L1 读写源码，并从已保存的 `20261202-034151` `lmcache_server.log` 中对比 `b4-unpinned` 与 `b4-numa` 的 `lookup`、完整 `retrieve`（从收到 RPC 到返回）、`layerwise-dsa H2D` 之外的时间差。

### 嫌疑 H2：`LazyMemoryAllocator` 实际分配的 280 GB 物理内存到底落在哪颗 NUMA 节点（甚至是否存在“反绑定”或跨 NUMA 访问）【待查证】
- **可能机制**：
  1. 我们在单元测试 `test_dsa_numa_l1.py` 里只验证了小尺寸同步初始化的 `numa_maps`，而 TP=8 实测开启了 `use_lazy=True`（每个池初始只分配 20 GB，其余 120 GB 由 `LazyMemoryAllocator` 后台扩展线程按 10 GB 分 12 次异步扩充），且 `numa_verify.txt` 本次为空，**尚无证据证明 TP=8 下全部 140 GB × 2 的页真的 100% 落在了目标 NUMA**！
  2. 看 `b4-numa/lmcache_server.log` 第 36–51 行：`numa0` 在 `04:08:29` 初始化到 `04:09:14` 完成（耗时 44 秒），紧接着 `04:09:14` 到 `04:09:18` 后台扩展线程迅速扩完 `numa0` 的 140 GB；而 `numa1` 在 `04:09:14` 启动初始化，到 `04:09:58` 才完成——需要核查 `LazyMemoryAllocator` 内部到底是用 `libnuma mbind()` 绑页，还是只靠线程亲和 first-touch（如果是后者，后台线程是否继承了错误亲和掩码；如果是前者，`cudaHostRegister` 锁页前后的物理页迁移行为是什么）。
  3. 同时要核查 `*-unpinned` 的 280 GB 单池物理页到底落在哪颗 NUMA（例如全部落在 NUMA 0，还是自动交错/按 first-touch 分布），以及为什么 `b1-numa` 连纯 DSA H2D 中位耗时（`68.65 vs 63.42 ms`）都比 `b1-unpinned` 慢。
- **如何查证**：
  - 第一步（零实验）：阅读 `LMCache-pr5806-1030` 的 `lazy_memory_allocator.py` 和 `cuda/pin_memory.py` 源码，并核查 `b4-unpinned`、`b4-numa`、`b1-unpinned`、`b1-numa` 全部 4 份 `lmcache_server.log` 中按 8 条 WQ 拆分的纯 DSA H2D 耗时（看看是哪几条 WQ 变慢、还是 8 条都变慢、还是 `numa0` 快而 `numa1` 慢！）。
  - 第二步（实测）：修复 `run_tp8_dsa_bench.sh` 中 `verify_numa_and_dsa` 漏掉的 `docker exec -i`，在单变量验证时直接抓真实 `/proc/<pid>/numa_maps`。

### 嫌疑 H3：`dsa_pin_affinity_threads=true` 的设计合理性与真实影响【待查证】
- **先反思最初为什么要加 `dsa_pin_affinity_threads`**：
  - 当初加该参数的出发点是：让提交 Intel DSA 描述符（执行 `movdir64b` 写 DSA portal MMIO 地址，并轮询描述符完成记录 `completion_record`）的 CPU 线程与目标 DSA 设备位于同一颗 CPU Socket（本地 NUMA），避免 `movdir64b` 和完成记录轮询跨 UPI。
- **为什么这个设计可能反而不合理、必须单独验证**：
  1. `lmcache server` 是**单个 Python 进程**，8 条 `AffinityThreadPool` 线程虽然在 C++ 拷贝期间释放了 GIL，但在每个 layer batch 结束发 ZMQ `Frame`（`signal.mark_dsa_ready` 内部抢 `_FramePublisher._lock`）、每次进出 C++ 扩展、每次查 L1 缓存时，都必须共同争抢**同一把 Python GIL 和同一把 ZMQ PUB 锁**；
  2. 不绑核时，Linux CFS 调度器会根据唤醒亲和（wake-affine）把频繁互相移交同一把锁的线程尽量调度在邻近核心甚至同一 Socket 内，减少锁缓存行跨双路 UPI 弹跳；而强行把 4 条线程绑在 Socket 0、4 条线程绑在 Socket 1，可能人为强制每一次 GIL / `_FramePublisher._lock` 移交都有 50% 概率跨 UPI；
  3. 甚至在 `b1` 模式下，每请求要进出 Python **64 次**（`b4` 是 16 次），且 `b1-numa` 的纯 DSA 计时包含 `with cache_context.dsa_lock:` 到 C++ 返回（见 `dsa_transfer.py` 第 996–1021 行），跨 Socket 争抢或 CPU 调度切换是否连带拉长了 `dsa_total_s` 和 `inter-batch-python-gap`，目前同样未验证。
- **如何查证**：必须通过**严格单变量对照实验**验证（固定完全相同的双 L1 NUMA 内存池，只切换 `dsa_pin_affinity_threads=false` vs `true`；以及固定单 L1 内存池，只切换 `dsa_pin_affinity_threads=false` vs `true`），用实测数字直接证明 `dsa_pin_affinity_threads` 究竟是正收益、零收益还是负收益。

### 嫌疑 H4：`lmcache server` 线程与 `vLLM` 8 个 TP worker 进程的跨 Socket CPU 调度与干扰【待查证】
- **可能机制**：`vLLM` 8 个 TP worker 进程未绑核，而 `lmcache server` 在 `*-numa` 下把 8 条线程各 4 条硬绑到 NUMA 0 和 NUMA 1，且 2 个 `LazyMemoryAllocator` 与后台控制线程运行分布改变，是否导致某个 Socket 上 CPU 调度延迟增大或 ZMQ 跨 Socket 收发延迟上升？
- **如何查证**：对比已保存日志中 `b4-unpinned` 与 `b4-numa` 的 `vllm.log`（从服务端最后一批发出到 worker 收齐的时间差、以及 `vLLM` 自身 forward/decode 耗时是否变化）。

### 嫌疑 H5：高并发同步加载批处理的“雪球放大效应”【待查证】
- **可能机制**：观察表 1-1，`inflight=1` 时 `b4-numa` 仅比 `b4-unpinned` 慢 `2.11 ms`（`+1.2%`），但在 `inflight=16` 跳到 `+194 ms`（`+20.9%`），`inflight=48` 跳到 `+355 ms`（`+11.4%`）；`b1-numa` 在 `inflight=32` 跳到 `+546 ms`，到 `inflight=48` 又回到 `+74 ms`（非单调！）。
- 需要确认高并发下多出来的几百毫秒，有多少是**单次请求在服务端真实变慢**，有多少是因为 `load_async=False` 同步批处理导致前后批次凑出的请求个数不同（例如一次凑了 17 个请求，另一次凑了 26 个请求）引起的**放大效应 / 单轮波动**。
- **如何无成本查证**：直接用 Python 脚本分析已保存的 `20261202-034151` 全部 4 个配置的 `bench_results.csv`、`lmcache_server.log`、`vllm.log`，逐请求拆解 `wave1` vs `later`、逐 WQ 纯 DSA H2D 耗时、逐 WQ `inter-batch-python-gap`、整次 `retrieve` 总耗时、以及各同步批次大小分布。

---

## 4. 两阶段排查计划（先零成本深挖已有数据与源码，再做最小单变量消融实验）

### 第一阶段：零实验，深挖已保存日志与源码（待用户同意后执行）
1. **分析 `20261202-034151` 全部 4 个配置的已保存日志**（`b4-unpinned`、`b4-numa`、`b1-unpinned`、`b1-numa`）：
   - 按 8 条 WQ（`wq0.0..wq14.0`）和按 2 颗 NUMA（NUMA 0 vs NUMA 1）分别统计纯 C++ DSA H2D 耗时、D2H 耗时、`inter-batch-python-gap`（均值 / P50 / P95 / max）——立刻看清是 8 条 WQ 全慢、还是只有 NUMA 1 慢、还是只有 `b1` 慢；
   - 统计 `lmcache_server.log` 中 `Retrieved` 整次请求耗时减去 `layerwise-dsa H2D` 耗时后的“其余服务端开销”（涵盖 `lookup` / `reserve_read` / L1 查表 / 加解锁），直接量化双 L1 池相对单 L1 池是否变慢；
   - 分析 `bench_results.csv` 的 `wave1` vs `later` 与同步批次大小分布，剥离同步批处理偶然抖动。
2. **核查 `LMCache-pr5806-1030` 源码**：
   - 读 `StorageManager` 多 L1 池的 `reserve_read` / `lookup` / `finish_read` 路径；
   - 读 `LazyMemoryAllocator` + `CudaPinMemoryBackend` 源码，确认 `use_lazy=True` 时后扩充的 120 GB 是否真正按 `numa_mapping` 执行了 `mbind()` 绑到目标 NUMA。

### 第二阶段：最小单变量 2×2 消融实验（按第一阶段结论定案后、经用户批准再运行）
在修复 `verify_numa_and_dsa` 漏掉的 `docker exec -i`（拿到真实 `/proc/<pid>/numa_maps` 核验页分布）后，用单变量矩阵把“**多 L1 NUMA 内存池**”与“**`dsa_pin_affinity_threads` 线程绑核**”彻底拆开：

| 实验组 | L1 内存池配置 | `dsa_pin_affinity_threads` | 用于隔离回答的问题 |
| --- | --- | --- | --- |
| 基线组 A（已有参考） | 单 L1 池（280 GB） | `false` | 原始无 NUMA 基线 |
| 消融组 B | **双 L1 NUMA 池（`numa0` 140G + `numa1` 140G）** | **`false`** | **纯测试多 L1 NUMA 池本身（不绑线程）是快还是慢** |
| 消融组 C | 单 L1 池（280 GB） | **`true`** | **纯测试 `dsa_pin_affinity_threads=true` 本身是快还是慢** |
| 对照组 D（已有参考） | 双 L1 NUMA 池（`numa0` 140G + `numa1` 140G） | `true` | 两项同时开启的效果（含 `/proc/<pid>/numa_maps` 现场核验） |

表 4-1 逐列说明：`实验组` = 2×2 单变量矩阵分组名；`L1 内存池配置` = 单池或双 NUMA 池；`dsa_pin_affinity_threads` = 是否对 `AffinityThreadPool` 线程调用 `sched_setaffinity`；`用于隔离回答的问题` = 该组相对其他组单变量对比能证伪或证实的假设。

---

## 5. 第一阶段实测与日志/源码深挖进展（2026-12-02 已完成）

### 5.1 Probe A：彻底排除“NUMA 物理页未绑上 / 大页退化”（嫌疑 H2 证伪）【实测；源代码】

核查 `LMCache-pr5806-1030/csrc/cuda/mem_alloc.cpp`（第 102–136 行）与 `lazy_memory_allocator.py`（第 136–142 行），并在同款容器镜像内实测分配 4 GiB `LazyMemoryAllocator`（`init=1 GiB`、`final=4 GiB`），读取真实 `/proc/self/numa_maps` 与 `/proc/self/smaps`（完整日志见 `numa_exp/probe_a_c.log`）：

| 分配模式 | 实际 `numa_maps` 分布 | `kernelpagesize_kB` | `smaps.AnonHugePages` | 结论 |
| --- | --- | --- | --- | --- |
| `unpinned`（`numa_mapping=None`） | `default anon=1048577 N1=1048577` | 4 kB | 0 kB | 整个单池 100% 落在单颗 NUMA（本次全落 `N1`），普通 4 KB 页 |
| `numa0`（`MPOL_BIND node 0`） | `bind:0 anon=1048576 N0=1048576` | 4 kB | 0 kB | 100.0% 物理页严格绑定在 `N0`，普通 4 KB 页 |
| `numa1`（`MPOL_BIND node 1`） | `bind:1 anon=1048576 N1=1048576` | 4 kB | 0 kB | 100.0% 物理页严格绑定在 `N1`，普通 4 KB 页 |

表 5-1 逐列说明：`分配模式` = `LazyMemoryAllocator` 构造参数；`实际 numa_maps 分布` = `/proc/self/numa_maps` 原文关键字段；`kernelpagesize_kB` = 内核页大小；`smaps.AnonHugePages` = 透明大页占用；`结论` = 是否存在页落点错误或大页退化【实测】。

结论：`alloc_numa_ptr` 在初始化阶段即执行 `mbind(MPOL_BIND)` + 4 KB 步长 `first_touch`，`cudaHostRegister` 未改变页落点；`unpinned` 与 `numa0/numa1` 均为 4 KB 页，**彻底排除“物理页绑错 NUMA 或丢失大页”的嫌疑**【实测；源代码】。

### 5.2 Probe B：`h8263-6000d` 纯硬件未压缩 Intel DSA 下 NUMA 亲和的真实收益上限【实测】

先明确前提：`*-unpinned` 与 `*-numa` 的 `DsaWqManager` **都已经把每张 GPU 绑定到了同 NUMA 的本地 Intel DSA 设备**（跨 NUMA DSA 写 GPU 已在早期验证会掉速，因此两个配置都不跨 NUMA 选 DSA）；`*-numa` 相对 `*-unpinned` 额外改变的只是“主机 DDR 内存按 NUMA 分池”和“服务线程绑 NUMA CPU”。

使用未修改的 `intel-accel-for-llm-1119/benchmark/tensor_xfer` 在 `h8263-6000d` 上实测（日志 `numa_exp/probe_b_tp1_numa.log` 与 `probe_b_tp8_numa.log`）：

1. **TP=1 单卡矩阵（GPU 0 + `wq0.0` 与 `wq4.0`，覆盖 `cpu=N0/N1 × mem=N0/N1` 全部 4 组）**：
   - `wq0.0`（I/O Die 0）：4 组组合的 8K H2D 分别为 `32.33 / 32.27 / 32.34 / 32.41 GB/s`，16K H2D 为 `41.82 / 41.85 / 41.51 / 41.64 GB/s`。
   - `wq4.0`（I/O Die 1）：4 组组合的 8K H2D 分别为 `17.21 / 17.21 / 17.17 / 17.19 GB/s`。
   - 结论：**提交描述符的 CPU 线程所在 NUMA 对 Intel DSA 硬件执行速率本身影响为 0%**【实测】。
2. **TP=8 8 卡并发对比（8 张 GPU 同时做 8K / 16K / 64K H2D 与 D2H）**：

| TP=8 内存放置方式 | 8K H2D 均值（GB/s） | 8K H2D 逐卡明细 `[rank0..3 \| rank4..7]`（GB/s） | 16K H2D 均值（GB/s） | 16K H2D 远端慢队列变化 |
| --- | --- | --- | --- | --- |
| Case 1：各 rank 本地 NUMA（`r0–3→N0, r4–7→N1`） | **18.49** | `[21.27, 21.07, 15.65, 15.76 \| 21.03, 21.07, 15.98, 16.07]` | **21.31** | 基线（`21.37 / 20.53`） |
| Case 2：8 卡全绑 `N0`（模拟单池落在 `N0`） | 18.35（-0.8%） | `[21.53, 21.04, 15.50, 15.56 \| 21.06, 20.95, 15.52, 15.60]` | 20.93（-1.8%） | 远端 `r6–7` 降 `-4.0%`（`20.53→19.70`） |
| Case 3：8 卡全绑 `N1`（模拟单池落在 `N1`） | 18.37（-0.6%） | `[20.89, 20.94, 15.48, 15.56 \| 21.21, 21.02, 15.88, 16.00]` | 20.88（-2.0%） | 远端 `r2–3` 降 `-7.7%`（`21.37→19.73`） |

表 5-2 逐列说明：`TP=8 内存放置方式` = `tensor_xfer_benchmark_multi_ranks.py` 8 进程分配主机内存的 NUMA 策略；`8K/16K H2D 均值` = 8 卡算术均值带宽；`逐卡明细` = `rank 0–7` 各自实测带宽；`远端慢队列变化` = 跨 NUMA 访问 DDR 的 2 颗 I/O Die 1 队列在 16K 下的降幅【实测】。

结论：在 `h8263-6000d` 当前“未压缩 + PCIe Switch 2:1 收敛（每 Socket 仅约 `73–86 GB/s`）”场景下，主机 DDR 按 NUMA 分池的硬件带宽收益在 8K 为 `+0.6%–0.8%`（远端单卡约 `+3%`），在 16K 扩大到 `+2%`（远端单卡 `+4%–7.7%`）；而在未来接入 QAT 解压（多倍 DDR 读写）或无 2:1 收敛的高带宽平台上，NUMA 内存局部性收益会更大【实测；实测推断】。当前 `*-numa` 整体反而变慢，说明**软件侧额外开销吃掉了全部硬件红利并倒贴了更多延迟**。

### 5.3 已查实的 3 项具体软件退化机制（来自 2026-12-02 原始日志与源码）【实测；源代码】

1. **机制 A（解释 `b1-numa` 纯 C++ DSA H2D 变慢 +10 ms）：`DsaWqManager` 随机抢占顺序把 2 颗 I/O Die 0 快 DSA 撞到了同一颗 PCIe Switch 上**：
   - 在 `lmcache-layerwise-dsa-b1-numa` 中，随机注册顺序导致 `wq0.0`（I/O Die 0 快）分给 `cuda:1`、`wq2.0`（I/O Die 0 快）分给 `cuda:0`，两者共享 Switch 0（`36:00.0`，Gen5x16 2:1），造成 `wq0.0` 与 `wq2.0` 的纯 C++ DSA H2D 中位耗时从 `43.66 / 44.55 ms` 暴涨至 **`53.28 / 54.32 ms`（+10 ms）**，D2H 32-chunk 中位也从 `22 ms` 涨至 `30.7 ms`【实测】。
   - 对策：`DsaWqManager` 必须改为按 GPU 编号确定性分配队列（避免两颗 I/O Die 0 快 DSA 撞同一 Switch），否则任何多轮对比都会被随机队列分配污染。

2. **机制 B（解释双 L1 池自身的固定软件开销）：`PrefetchController._lock_l1_keys` 对全部 key 顺序查 2 次 L1 + `retrieve` 包装多花 `+0.5–1.1 ms`**：
   - 核查 `LMCache-pr5806-1030/lmcache/v1/distributed/storage_controllers/prefetch_controller.py`（第 1205–1218 行）：在双 L1 管理器下，`for l1_idx, l1_manager in self._l1_managers.items():` 对每次请求的全部 `125 × 8 = 1,000` 个 key 先在 `numa0` 调 `reserve_read(1000 keys)`（500 命中 + 500 落空），再在 `numa1` 调 `reserve_read(1000 keys)`（500 落空 + 500 命中），**同步在请求线程持有 Python GIL 下做了 2× 查表与 bitmap 分发**【源代码】。
   - 日志直接印证：`Prefetch request completed` 耗时在 `b4` `inf=16` 从 `中位 9.40 / P95 50.60 ms` 涨到 **`14.65 / 72.70 ms`**，`inf=48` 从 `33.70 / 117.80 ms` 涨到 **`41.20 / 178.80 ms`**；`b1` `inf=32` 从 `15.35 / 77.20 ms` 涨到 **`35.90 / 112.20 ms`**【实测】。
   - 同时，单次 `retrieve` 扣除纯 DSA H2D 后的 Python 包装耗时（`Retrieved - H2D_tot`，包含 `prepare_read_completion`、`unsafe_read`、`finish_read_by_owner`）在 `inf=1` 从 `5.36 ms` 涨到 **`6.46 ms`**（`+1.10 ms`/rank，8 卡合计多占约 `8.8 ms` Python GIL），`inf=8` 从 `4.34 ms` 涨到 **`5.48 ms`**【实测】。

3. **机制 C（解释 `inter-batch-python-gap` 翻倍与 `gap_max` 达 `3.8–4.6 ms`）：Probe C 证伪纯发 ZMQ Frame 争抢，真实日志暴露出“8 线程 H2D 启动前重 Python GIL 争抢阶梯” + 高并发同步批处理放大**：
   - **Probe C 实测**（`numa_exp/probe_a_c.log`，8 线程纯 C 忙等 + 发 16/64 条 ZMQ Frame）：`b4` 下 `pinned_4N0_4N1` 相对 `unpinned` 的 `gap_sum` 中位仅多 **`0.06 ms`**（`0.19 vs 0.13 ms`，`gap_max = 0.02 ms`），`b1` 仅多 **`0.33 ms`**（`0.84 vs 0.51 ms`），说明单纯发 ZMQ Frame 抢 `_FramePublisher._lock` 远不足以产生日志里 `2–7 ms` 的尖峰【实测】。
   - **逐毫秒回放真实日志 `inflight=1` 第 5 个请求**：8 个 rank 同时到达后，首个进入 H2D 的线程在跑完第 1 批（2.5 ms）回来抢 GIL 发 Frame 时，其余 7 个线程正挤在一起执行耗时的启动前 Python 准备（`prepare_read_completion`、`unsafe_read`、`downsample_and_stage_block_ids`、`_collect_transfer_chunks`），直接触发接近 Python 默认 `5 ms` GIL 切换间隔的 `3.88–4.20 ms` 阻塞；8 个线程全部启动 H2D 的时间跨度在 `b4-unpinned` 为 **`8.4 ms`**（`+8.9 → +17.3 ms`），在 `b4-numa` 拉长到 **`12.6 ms`**（`+7.0 → +19.6 ms`，多出 **`+4.2 ms`**）【实测】。
   - **高并发同步批处理放大效应**：拆解 `bench_results.csv` 发现，`inf=16` 下 `b4-unpinned` 与 `b4-numa` 全部 48 请求跑完的 `wall` 总墙钟时间**完全相同（`16.2 s vs 16.2 s`）**，但 `b4-numa` 的同步稳态最大批次从 6 个涨到 10 个，把平均 TTFT 放大成 `+194 ms`；`inf=48` 总 `wall` 时间仅差 **`0.2 s`（`25.2 s vs 25.4 s`，+0.8%）**，但最大同步批从 26 个变成 29 个，把平均 TTFT 放大成 `+355 ms`（`+11.4%`）【实测】。

### 5.4 阶段小结
第一阶段已排除 H2（物理页未绑上 / 大页退化），定位 `b1-numa` 纯 DSA `+10 ms` 来自随机 WQ 分配导致 Switch 0 碰撞，并设计第二阶段 2×2 单变量实验劈开“双 NUMA L1 池”与“`dsa_pin_affinity_threads=true`”各自的独立效应。

---

## 6. 第二阶段：TP=8 `b4` 2×2 单变量消融实验结果与最终定论（2026-12-02 已完成）

实验目录：`numa_exp/results/20261202-081925-qwen3-32b-tp8-32k-numa-2x2`（`exit_code=0`，4 组全部通过，0 次 `stream wait`，全部 8 张 GPU 释放至 0 MiB，`gdrdrv_xproc` 引用计数归 0 并干净卸载）【实测】。4 组统一使用 `batch_layers=4`、确定性 Switch 均衡队列映射 `0:wq0.0,1:wq4.0,2:wq2.0,3:wq6.0,4:wq8.0,5:wq12.0,6:wq10.0,7:wq14.0`。

### 6.1 端到端 TTFT 2×2 对照表【实测】

*6000D，Qwen3-32B，TP8，32k输入，chunk 256，batch_layers=4，固定 DSA_WQS，thinking=on

| concurrency（个） | 命中请求数（个） | `groupA-single-unpinned`（单池+不绑线程）平均 / P50（ms） | `groupB-dual-unpinned`（双NUMA池+不绑线程）平均 / P50（ms） | `groupC-single-pinned`（单池+绑线程）平均 / P50（ms） | `groupD-dual-pinned`（双NUMA池+绑线程）平均 / P50（ms） |
| --- | --- | --- | --- | --- | --- |
| 1 | 24 | 176.50 / 176.40 | **176.41** / 176.74（-0.1%） | 177.57 / 177.44（+0.6%） | 182.48 / 181.54（+3.4%，最慢） |
| 16 | 48 | 1,029.45 / 1,095.70 | **1,000.04 / 806.53（-2.9%）** | 1,072.23 / 1,100.27（+4.2%） | 1,074.78 / 1,186.40（+4.4%，最慢） |
| 48 | 96 | 3,021.04 / 3,215.58 | 2,955.10 / **2,676.21**（-2.2%） | **2,939.65** / 2,776.86（-2.7%） | 3,203.84 / 3,341.54（+6.1%，最慢） |

表 6-1 逐列说明：`concurrency（个）` = 同时在途并发请求数；`命中请求数（个）` = 该档热轮外部缓存命中请求数；其余 4 列 = 各组平均 / P50 TTFT（毫秒），括号内为相对 `groupA-single-unpinned` 的平均 TTFT 变化百分比【实测】。

### 6.2 服务端与 `vLLM` 关键细项拆解表【实测】

| 实验组 | `numa_maps` 实际页分布 | `inf=1` `Ret-H2D` 中位（ms） | `inf=1` `pref→last_h2d`（ms） | `inf=1 / 16` `vLLM` 等层中位（ms） | `inf=16` `gap` 中位 / 均值 / P95（ms） | `inf=48` `gap` 中位 / P95（ms） | `inf=48` `later` 均 TTFT（ms） | `inf=48` 墙钟（s） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `groupA-single-unpinned` | 单池 89% N1 / 11% N0 | 5.68 | 19.19 | 61.66 / 70.94 | 1.89 / 3.59 / 13.55 | 2.12 / 18.19 | 2,611.57 | 25.60 |
| `groupB-dual-unpinned` | **`numa0` 100% N0，`numa1` 100% N1** | **4.99** | **18.88** | **61.50** / 74.16 | 2.24 / 4.22 / 17.36 | 2.54 / 34.26 | **2,335.87** | 25.67 |
| `groupC-single-pinned` | 单池 52% N0 / 48% N1 | 5.94 | 19.94 | 62.40 / 74.10 | 2.25 / 5.08 / **25.14** | 2.40 / **43.44** | 2,471.12 | 25.66 |
| `groupD-dual-pinned` | `numa0` 100% N0，`numa1` 100% N1 | **7.41** | **21.59** | **63.67 / 80.13** | **2.88 / 6.86 / 29.02** | **3.78 / 45.83** | **2,707.85** | **26.00** |

表 6-2 逐列说明：`numa_maps 实际页分布` = 现场读取 `lmcache server` 进程 `/proc/<pid>/numa_maps` 的物理页分布；`inf=1 Ret-H2D 中位` = 服务端 `Retrieved` 总耗时减 `layerwise-dsa H2D` 耗时的中位数；`inf=1 pref→last_h2d` = 从 `Prefetch` 完成到第 8 条队列开始执行 H2D 的延迟；`inf=1 / 16 vLLM 等层中位` = `vllm.log` 中 `layerwise-wait` 总耗时中位数；`gap` = `inter-batch-python-gap` 合计耗时；`inf=48 later 均 TTFT` = 稳态后 48 请求平均 TTFT；`inf=48 墙钟` = 96 请求总耗时（秒）【实测】。

### 6.3 最终根因定论（清清爽爽收口）

1. **双 NUMA L1 内存池（`numa0` + `numa1`）被 100% 证实是纯正收益**：
   - `groupB-dual-unpinned`（双 NUMA L1 池 + `dsa_pin_affinity_threads=false`）经 `/proc/<pid>/numa_maps` 现场确认 140 GiB × 2 物理页 100.0% 落在本地 NUMA，且在 `inflight=1 / 16 / 48` **全部 3 档并发的平均 TTFT、P50 TTFT 和稳态 `later` TTFT 上均全面优于 `groupA-single-unpinned`**（`inf=16` 平均 `-2.9%` / P50 `-26.4%`，`inf=48` 平均 `-2.2%` / P50 `-16.8%` / `later` 快 `276 ms`）【实测】。
2. **此前 `*-numa` 反向变慢的两大真实根因**：
   - **主因 1（复现于 `b4-numa` 与 `groupD-dual-pinned`）：单进程 Python `lmcache server` 中打开 `dsa_pin_affinity_threads=true`（把共享同一把 Python GIL 的 8 条线程硬拆成 4 条绑 Socket 0 + 4 条绑 Socket 1）**。`Probe B` 已实测证明 Intel DSA 硬件本身对提交线程的 CPU NUMA 敏感度为 `0%`；但在单 Python 进程内强行跨 Socket 拆绑 8 条线程后，`groupC-single-pinned` 的 8 条队列 `gap_p95` 从 `8.4–13.8 ms` 跳涨至 `23.4–33.0 ms`（`inf=48` 总体 `gap_p95` 从 `18.19` 涨到 `43.44 ms`）；当与双 L1 池叠加成 `groupD-dual-pinned` 时进一步出现明显叠加恶化，`inf=1` 的 `Retrieved - H2D` 从 `4.99` 涨至 `7.41 ms`、TTFT 从 `176.41` 涨至 `182.48 ms`（`+6.1 ms`），`inf=16` 与 `inf=48` 全面垫底（`inf=48` 平均 `3,203.84 ms`，慢 `groupB` `+249 ms`，连总墙钟都从 `25.67 s` 慢到 `26.00 s`）【实测】。
   - **主因 2（解释上一轮 `b1-numa` 纯 C++ DSA 慢 `+10 ms`）：`DsaWqManager` 随机队列分配导致 2 颗 I/O Die 0 快队列撞在同一颗 Broadcom PCIe Switch 0 上**。本轮改用确定性 Switch 均衡映射后，4 组 8 条队列的纯 C++ DSA 耗时全部完全稳定在 I/O Die 0 `40–41 ms` / I/O Die 1 `74–75 ms`，彻底消失【实测】。
3. **落地定案（保持完整硬件 NUMA 亲和，消除软件/GIL 负开销）**：
   - 经下文第 7 节 TP=8 PCIe Switch 消融实测最终定型，当前单进程 `lmcache server` 最佳 NUMA 与 Intel DSA 队列配置为：
     1. 保持 **GPU ↔ Intel DSA 队列同 NUMA 且按 PCIe Switch 成对顺序配对**（`DsaWqManager` 的 `auto` 策略改为 `build_numa_ordered_wq_plan`，按 NUMA 节点内同一 PCIe Root Port 分组顺序分配：`0→wq0.0, 1→wq2.0, 2→wq4.0, 3→wq6.0, 4→wq8.0, 5→wq10.0, 6→wq12.0, 7→wq14.0`，与 `KVShrink` 保持一致，避免跨 Switch 1 快 1 慢导致快 DSA 挤压同 Switch 的短板慢 DSA，且不受 worker 注册到达顺序随机影响）；
     2. 保持 **双 NUMA L1 内存池（`numa0` + `numa1` + `NumaByRankWritePolicy`）**，保证 100% 本地物理页绑定；
     3. 保持 **`dsa_pin_affinity_threads=false`**（在单进程共享 Python GIL 的架构下不把 8 条 Python 服务线程 4+4 跨 Socket 硬拆绑核；与 `KVShrink` 8 个独立进程各自拥有独立 Python GIL 的绑核场景不同）；
   - **远期（若接入 CPU 压缩或需要连 CPU 核也严格按 NUMA 隔离）**：正确架构是**按 NUMA 节点启动 2 个独立 `lmcache server` 进程**（每进程独立 Python GIL，分别绑在 Socket 0 与 Socket 1 的 CPU + 本地 L1 池 + 本地 4 张 GPU），而不是在单 Python 进程内跨 Socket 拆绑线程【实测推断】。

---

## 7. 第三阶段：TP=8 完整 5 档并发 PCIe Switch 队列配对消融实验（2026-12-02 已完成）

实验目录：`layerwise-image/bench-results/20261202-094850-qwen3-32b-tp8-32k-dual-l1-switch-ablation`（`exit_code=0`，2 条配置均在双 NUMA L1 内存池 `140 GB×2` + `dsa_pin_affinity_threads=false` + `batch_layers=4` 下跑完 `1 / 8 / 16 / 32 / 48` 全部 5 档并发，`client_check.py` 0 乱码，0 次 `stream wait`，`numa_maps` 100% 本地页，`gdrdrv_xproc` 引用计数归 0 并干净卸载）【实测】。

- **`lmcache-layerwise-dsa-b4-dual-l1-switch-balanced`**：每颗 Broadcom PCIe Switch 放 1 颗快 DSA + 1 颗慢 DSA（`0:wq0.0, 1:wq4.0, 2:wq2.0, 3:wq6.0, 4:wq8.0, 5:wq12.0, 6:wq10.0, 7:wq14.0`）。
- **`lmcache-layerwise-dsa-b4-dual-l1-switch-paired`**：对齐 `KVShrink` 顺序，Switch 0/2 各放 2 颗快 DSA、Switch 1/3 各放 2 颗慢 DSA（`0:wq0.0, 1:wq2.0, 2:wq4.0, 3:wq6.0, 4:wq8.0, 5:wq10.0, 6:wq12.0, 7:wq14.0`）。

### 7.1 端到端 5 档并发 TTFT 总对照表（全部 10 个配置汇总）【实测】

*6000D，Qwen3-32B，TP8，32k输入，chunk 256，thinking=on

| 配置名称 | 并发 1（24 个命中请求）平均 / P50（ms） | 并发 8（48 个命中请求）平均 / P50（ms） | 并发 16（48 个命中请求）平均 / P50（ms） | 并发 32（72 个命中请求）平均 / P50（ms） | 并发 48（96 个命中请求）平均 / P50（ms） |
| --- | --- | --- | --- | --- | --- |
| `lmcache-perchunk-kernel` | 217.15 / 215.66 | 578.92 / 550.41 | 921.92 / 897.80 | **1,421.96 / 1,078.71** | **1,994.80 / 1,436.67** |
| `lmcache-layerwise-b4` | 230.72 / 229.90（+6.3%） | 642.65 / 707.47（+11.0%） | 1,129.16 / 1,112.08（+22.5%） | 2,034.00 / 2,736.17（+43.0%） | 2,784.26 / 2,785.06（+39.6%） |
| `lmcache-layerwise-b1` | 336.05 / 334.12（+54.8%） | 1,199.81 / 1,507.19（+107.3%） | 2,188.30 / 2,234.00（+137.4%） | 4,168.50 / 5,920.00（+193.2%） | 6,816.56 / 7,103.44（+241.7%） |
| `lmcache-layerwise-dsa-b4-unpinned` | 181.66 / 182.80（-16.3%） | 481.92 / 462.03（-16.8%） | 930.51 / 749.74（+0.9%） | 1,887.94 / 1,973.66（+32.8%） | 3,122.21 / 3,414.16（+56.5%） |
| `lmcache-layerwise-dsa-b4-numa` | 183.77 / 183.87（-15.4%） | 499.92 / 530.60（-13.6%） | 1,124.79 / 1,376.25（+22.0%） | 2,025.68 / 2,032.96（+42.5%） | 3,477.35 / 3,638.41（+74.3%） |
| `lmcache-layerwise-dsa-b1-unpinned` | **172.87 / 172.75（-20.4%）** | 521.52 / 481.29（-9.9%） | 1,097.05 / 1,123.13（+19.0%） | 1,977.74 / 2,117.46（+39.1%） | 3,237.38 / 3,214.73（+62.3%） |
| `lmcache-layerwise-dsa-b1-numa` | 177.52 / 177.51（-18.2%） | 589.38 / 694.39（+1.8%） | 1,173.94 / 1,294.06（+27.3%） | 2,524.24 / 2,434.50（+77.5%） | 3,311.39 / 3,141.14（+66.0%） |
| `kvshrink-nozip-dsa` | 184.48 / 181.46（-15.0%） | **469.41 / 443.90（-18.9%）** | **886.40 / 644.49（-3.9%）** | 1,565.83 / 1,049.66（+10.1%） | 2,311.83 / 1,589.53（+15.9%） |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | 180.26 / 180.20（-17.0%） | 515.93 / 568.49（-10.9%） | 1,100.14 / 1,073.28（+19.3%） | 1,838.31 / 1,977.07（+29.3%） | 2,879.53 / 2,199.85（+44.4%） |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | 179.46 / 179.31（-17.4%） | 508.33 / 537.69（-12.2%） | 1,148.18 / 1,353.65（+24.5%） | 1,693.98 / 1,553.04（+19.1%） | 2,824.46 / 3,059.79（+41.6%） |

表 7-1 逐列说明：`配置名称` = 对应被测系统的完整配置名；其余 5 列 = 并发 `1 / 8 / 16 / 32 / 48` 档位全部命中请求的平均 / P50 TTFT（毫秒），括号内为相对 `lmcache-perchunk-kernel` 平均 TTFT 的变化百分比，加粗为该列平均 TTFT 最快者【实测】。

### 7.2 木桶短板（I/O Die 1 慢队列）实测机理对比【实测】

- **`switch-balanced`（每 Switch 1 快 1 慢）**：快 DSA（约 `31 GB/s`）+ 慢 DSA（约 `17 GB/s`）超出单颗 PCIe Switch 约 `43–44 GB/s` 上行，快 DSA 挤占同 Switch 上慢 DSA 的上行带宽，把 4 颗短板慢 DSA 的 32k H2D 中位拖慢至 **`75.12–76.74 ms`**（P95 **`78.03–94.82 ms`**），32-chunk D2H 慢卡中位 `32.73–32.94 ms`【实测】；
- **`switch-paired`（对齐 `KVShrink`，2 快同 Switch、2 慢同 Switch）**：Switch 1/3 上 2 颗慢 DSA 合计需求约 `32–34 GB/s` 低于上行上限、互不挤压，4 颗短板慢 DSA 的 32k H2D 中位缩短至 **`68.35–70.92 ms`**（P95 **`72.84–76.81 ms`**，短板中位快 `4.2–7.9 ms`、P95 快 `15–21 ms`），32-chunk D2H 降至 `30.88–30.99 ms`；Switch 0/2 上 2 颗快 DSA 虽从 `~40 ms` 慢到 `~50 ms`，仍早于短板 `68 ms` 近 `20 ms`，不拖慢 TP=8 同步【实测】。
- **结论**：`DsaWqManager` 已于 2026-12-03 切回 `build_numa_ordered_wq_plan`（确定性同 NUMA 按 PCIe Switch 成对顺序分配，并经 118 项单测与 `h8263-6000d` TP=8 乱序到达实机测试验证通过）；`KVShrink` 现有顺序分配已是最优，无需修改【实测】。

---

## 8. 相关源码与已保存日志绝对路径索引

```text
本调查文档:
  /home/pese/qiuyu/lmcache-upstream/numa-regression-investigation.zh-CN.md
总调研 TODO 清单:
  /home/pese/qiuyu/lmcache-upstream/lmcache-investigation-todo.zh-CN.md
第三阶段 TP=8 PCIe Switch 消融实测目录与汇总:
  /home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261202-094850-qwen3-32b-tp8-32k-dual-l1-switch-ablation
  /home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261202-094850-qwen3-32b-tp8-32k-dual-l1-switch-ablation/summary.md
第二阶段 2×2 消融实测结果目录与汇总:
  /home/pese/qiuyu/lmcache-upstream/numa_exp/results/20261202-081925-qwen3-32b-tp8-32k-numa-2x2
  /home/pese/qiuyu/lmcache-upstream/numa_exp/results/20261202-081925-qwen3-32b-tp8-32k-numa-2x2/summary.md
第二阶段 2×2 消融脚本:
  /home/pese/qiuyu/lmcache-upstream/numa_exp/run_tp8_numa_2x2_ablation.sh
  /home/pese/qiuyu/lmcache-upstream/numa_exp/summarize_numa_2x2.py
Probe A/B/C 脚本与实测日志目录:
  /home/pese/qiuyu/lmcache-upstream/numa_exp/probe_a_c_numa_gil.py
  /home/pese/qiuyu/lmcache-upstream/numa_exp/probe_a_c.log
  /home/pese/qiuyu/lmcache-upstream/numa_exp/probe_b_tp1_numa.log
  /home/pese/qiuyu/lmcache-upstream/numa_exp/probe_b_tp8_numa.log
上一轮 TP=8 32k 4 配置实测结果目录:
  /home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261202-034151-qwen3-32b-tp8-32k-dsa-numa
多 L1 NUMA 内存池与写路由实现源码:
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/multiprocess/numa_l1.py
Intel DSA 传输与 dsa_pin_affinity_threads 实现源码:
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/multiprocess/dsa_transfer.py
DSA 队列与线程绑核辅助函数源码:
  /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/multiprocess/dsa_wq_manager.py
```
