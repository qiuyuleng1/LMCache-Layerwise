# 交接文档：把同事的 KV 压缩 PR（LMCache #4264）拆进 LMCache-Layerwise 插件仓库——调研结论与实施计划（2026-12-02）

你接手用户 qiuyu 的一项工作。上一个 AI 只做了调研和计划：**没有写任何代码，没有跑任何测试，没有改任何仓库**。本文是全部发现。先读完第 0 节再动手。

---

## 0. 接手前必读

### 0.1 任务

- 同事 zxue2 给 LMCache 主仓库提了一个很大的 PR（LMCache #4264，"Add hardware-accelerated kv compress/decompress"，34 个文件，+4819 / −50 行）。
- 因为非技术原因，用户不想往 LMCache 主仓库提这么大的 PR。用户的要求（原话）："希望把绝大多数代码都放在 LMCache-Layerwise，lmcache repo 里的代码越少越好（甚至可以在 layerwise 里面加很多动态装饰器）"。
- 目标：PR 的功能搬进插件仓库 LMCache-Layerwise，我们对 LMCache 主仓库的改动尽量为 0 行。
- 用户的重点（原话）："我们主要是想推 qat 这个硬件加速器"。QAT 决定"用什么硬件压缩"；本文所有方案里，压缩都经过 IAXL 走 QAT。在真机上跑 QAT 之前，必须先解决 4.8 节的 IAXL 接口问题。
- 用户 2026-12-02 已经做了 3 个决定，见 8.1 节。

### 0.2 沟通规则和做事规矩（比技术内容重要）

沟通规则写在下面三个文件里，必须先读：

```text
/home/pese/qiuyu/lmcache-upstream/HANDOFF-prompt.zh-CN.md   （第 1 节）
Copilot 用户记忆 communication.md
Copilot 用户记忆 coding-style.md
```

和本任务直接相关的几条：

1. 用中文。不用代词，不回指；每条结论标来源（【源代码】【原文】【源代码推断】【未核实】等）。
2. **动手改代码前，先给用户方案：每一处改动的 before / after 代码，用户批准后才改。**
3. **不主动编译、不主动跑测试**；要跑先问。长任务放 tmux，不占对话框。
4. 不 commit、不 push、不建分支、不改分支名，除非用户明确说。
5. 每做完一步就简短汇报并等用户点头；遇到失败立刻停下来说明。
6. 代码风格：不用推导式（list / dict / set comprehension），用普通 `for` 循环；默认不加注释；名字用领域含义；不用 bool 参数切换行为。
7. **问用户问题时必须带前因后果**（规矩写在 8.2 节）。用户 2026-12-02 对上一个 AI 的提问方式很不满，原话："你问的这四个问题都没有前因后果的，我很不喜欢"。
8. 用户已经做的决定在 8.1 节，不要再问。还没定的事在 8.3 节，每件事的背景、做法、优缺点、建议都已经写好，问用户时照着讲。

### 0.3 本文的来源标签

- 【源代码】：上一个 AI 亲自读过的代码，给出文件和行号。
- 【原文】：GitHub 页面或 PR 描述的原话。
- 【源代码推断】：从读过的代码推出来的结论，没有运行验证；会写出弱点。
- 【设计草案】：上一个 AI 提出的做法，没有写代码、没有运行。
- 【未核实】：没有读代码确认的点。

---

## 1. 名词

| 名词 | 含义 |
| --- | --- |
| LMCache 主仓库 | github.com/LMCache/LMCache |
| 插件仓库 | github.com/LMCache/LMCache-Layerwise，包名 `lmcache-layerwise`，import 名 `lmcache_layerwise`。同事 zxue2 写的逐层加载插件 |
| 同事的 KV 压缩 PR | LMCache #4264，作者 zxue2，状态 Open，没有任何 review |
| `lmcache server` | LMCache MP 模式的独立进程 |
| L1 | `lmcache server` 进程里存**未压缩** KV 的 CPU 内存池，`--l1-size-gb` 设大小 |
| L2 | L1 后面的存储层，用 `--l2-adapter '<JSON>'` 配置，可以配多个 |
| serde | KV 从 L1 写到 L2 时做的变换，和从 L2 读回 L1 时的反变换。在 `--l2-adapter` 的 JSON 里用 `"serde": {...}` 配置 |
| `SerdeL2AdapterWrapper` | LMCache 主仓库的类，把 serde 套在 L2 adapter 外面。文件 `lmcache/v1/distributed/l2_adapters/serde_wrapper.py` |
| prefetch | L2 命中时，LMCache 主仓库的 `PrefetchController` 把数据从 L2 读回 L1 |
| 流水解压 | PR 的配置项 `"pipelined_load": true`：压缩字节一到 L1 就报告"加载完成"，后台按组解压；插件的逐层 retrieve 每拷一批层之前只等这批层的字节解压完 |
| `--server-module` | `lmcache server` 加载外部 Python 模块的参数。插件现在靠 `--server-module` 加载 |
| 启动入口脚本 | 一个很短的 Python 程序，代替命令 `lmcache server`：先做插件的准备工作，再调用 LMCache 主仓库自己的命令行入口函数 `lmcache.cli.main.main()` |
| 动态装饰器 | 插件在 `lmcache server` 进程启动时，用 Python 把 LMCache 主仓库的某个函数换成"先调原函数、再多做一点事"的包装函数，不改 LMCache 主仓库的文件 |
| IAXL | Intel 的 intel-accel-for-llm 仓库，提供 QAT / IAA / CPU 压缩 |
| LMCache-Layerwise-dsa-work | 本机上一个不是 git 仓库的目录，内容是插件 11-01 版 + 跨进程 Intel DSA 拷贝的改动 |

---

## 2. 代码在哪、是哪一版

路径是机器 `h8263-6000d` 上的路径。如果在 8×L20 机器上工作，把 `/home/pese/qiuyu` 换成 `/home/qiuyu`（见 `HANDOFF-L20-MIGRATION-20261202.zh-CN.md`）。

```text
工作根目录:                 /home/pese/qiuyu/lmcache-upstream
LMCache 主仓库本地 clone:    /home/pese/qiuyu/lmcache-upstream/LMCache            （当前检出 dev）
插件仓库本地 clone:          /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise  （当前检出 main）
插件 11-01 版 worktree:      /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-1101
DSA 工作目录（非 git）:      /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work
IAXL 本地仓库:              /home/pese/qiuyu/intel-accel-for-llm-1119
PR 进度总文档（11-23 版）:   /home/pese/qiuyu/lmcache-upstream/kvshrink-upstream-pr-status.zh-CN.md
```

| 代码 | 版本 | 核实方式 |
| --- | --- | --- |
| 同事的 KV 压缩 PR | 本地 clone `LMCache` 的分支 `pr-4264`，提交 1817645a（2026-11-12 05:22 +0800）。和 GitHub 上 PR 当前的头相同 | 【源代码】`git ls-remote origin refs/pull/4264/head` 返回 1817645a |
| PR 的基线 | `git merge-base pr-4264 dev` = ef78c6eb（LMCache 主仓库 dev，2026-11-11） | 【源代码】 |
| LMCache 主仓库 dev（本地） | 2a5d026c（2026-11-23）。**GitHub 上 dev 已经是 0a69f5ed，上一个 AI 没有 fetch**；本文关于 LMCache 主仓库的结论都基于 11-23 版 | 【源代码】`git ls-remote origin refs/heads/dev` |
| 插件主线 | 本地 main = 0f9f1fd（2026-11-11），和 GitHub 上 main 相同。插件仓库只有 2 个 PR，都已关闭/合并，没有别的分支 | 【源代码】`git ls-remote origin` |
| LMCache-Layerwise-dsa-work | 和 `LMCache-Layerwise-1101` 逐文件比较：只多了 DSA / NUMA 新文件，改了 5 个文件。所以 = 插件 11-01 版 + DSA 改动 | 【源代码】`diff -rq`，结果见 4.5 节 |
| IAXL | 分支 feat/dsa-auto-fallback-dev，提交 3ebd07b（2026-11-30，合并过 origin/main） | 【源代码】 |

**PR 的文件没有检出到磁盘**，要这样看：

```bash
cd /home/pese/qiuyu/lmcache-upstream/LMCache
BASE=$(git merge-base pr-4264 dev)
git --no-pager diff --stat=200 $BASE pr-4264                       # 文件清单
git --no-pager show pr-4264:lmcache/v1/distributed/pending_fill.py  # 看 PR 里某个文件的全文
git --no-pager diff $BASE pr-4264 -- lmcache/v1/distributed/storage_controllers/prefetch_controller.py   # 看 PR 对某个已有文件的改动
```

注意：`LMCache` 是 `blob:none` 部分克隆，`git show` 可能要联网取 blob。想把 `pr-4264` 检出成 worktree 之前先问用户。

---

## 3. 同事的 KV 压缩 PR 做了什么

一句话：`lmcache server` 把 KV 从 L1 写到 L2 时用 Intel QAT / IAA / CPU 压缩，从 L2 读回 L1 时解压。L1 里永远是未压缩的 KV。【原文：PR 描述 "L1 always holds raw KV. Compression happens only on the L1 → L2 leg and decompression only on the L2 → L1 leg."】

### 3.1 五块功能

1. **新 serde `accel_kv_compress`**。`lmcache/v1/distributed/compress_adapters/` 下 5 个新文件：
   - `backend.py`：抽象类 `AccelCompressBackend`（`compress`、`decompress`、`max_compressed_length`、`max_block_size`、`compress_blocks`、`decompress_blocks`、`close`）。
   - `iaxl_backend.py`：`IaxlBackend`，调用 `iaxl.torch_ext` 的 `zip_max_block_size`、`zip_compress_into`、`zip_decompress_into`。
   - `blocked.py`：容器格式。头 28 字节 + 每块 4 字节的压缩长度；数据切成 `num_groups` 组，每组能单独解压。
   - `serde.py`：`AccelCompressSerializer`、`AccelCompressDeserializer`、`GroupwiseDecode`（一轮解压所有对象的同一组）、`AccelCompressSerdeProcessor`。
   - `__init__.py`：调用 `register_serde_factory("accel_kv_compress", ...)` 注册。配置项：`backend`（只有 `iaxl`）、`dtype`、`num_groups`、`max_workers`、`pipelined_load`。
2. **新 L2 adapter `dram`**（`l2_adapters/dram_l2_adapter.py`）：内存里的 `OrderedDict`，LRU 顺序，存压缩后的 `bytes`，容量 `max_size_gb`。所有操作同步完成并立即通知 event fd。为了让 `dram` L2 存取时不经过 L1 临时缓冲区（源代码注释叫 Zero-copy），PR 给 `DramL2Adapter` 加了 `submit_store_bytes`、`load_bytes`，并改了 `SerdeL2AdapterWrapper`。
3. **流水解压**（`"pipelined_load": true`）：新文件 `pending_fill.py`（类 `FillTracker`，记录一批 L1 对象已经解压到第几个字节；模块级函数 `find(obj)`、`wait_filled(objs)`），外加对 LMCache 主仓库已有文件的修改（见 3.3 节）。
4. **DRAM 预算**：新文件 `dram_partition.py` + `config.py` 的修改。新参数 `--total-memory-budget-gb`、`--l1-fraction`（默认 0.3）、`--l1-high-watermark`、`--l2-high-watermark`（默认 0.8）、`--enable-pressure-eviction`。
5. **两处小改动**：`fs` L2 adapter 在 serde 是 `accel_kv_compress` 时接受"读到的字节比缓冲区短"；L2 日志订阅者多打一行 debug。

### 3.2 PR 的组成

| 类别 | 文件数（个） | 行数（行） |
| --- | --- | --- |
| 新增的代码文件 | 8 | 1648 |
| 修改 LMCache 主仓库已有的代码文件 | 13 | 653 |
| 测试 | 10 | 2215 |
| 文档 | 3 | 353 |
| 合计 | 34 | 4869 |

"行数"= `git diff --stat` 里增加行加删除行的和；4869 = 4819 + 50。

### 3.3 逐文件清单

新增的代码文件（路径都在 `lmcache/v1/distributed/` 下）：

| 文件 | 行数（行） |
| --- | --- |
| `compress_adapters/__init__.py` | 96 |
| `compress_adapters/backend.py` | 92 |
| `compress_adapters/blocked.py` | 252 |
| `compress_adapters/iaxl_backend.py` | 58 |
| `compress_adapters/serde.py` | 429 |
| `l2_adapters/dram_l2_adapter.py` | 430 |
| `pending_fill.py` | 161 |
| `dram_partition.py` | 130 |

修改 LMCache 主仓库已有的代码文件（"用途"一列是上一个 AI 读 diff 后的归类）：

| 文件 | 改动行数（行） | 改了什么 | 用途 |
| --- | --- | --- | --- |
| `lmcache/v1/distributed/l2_adapters/serde_wrapper.py` | 217 | `_submit_zero_copy_store`、`_submit_zero_copy_load`（`dram` L2 不用 L1 临时缓冲区）；`_start_deserialize`（调 `submit_pipelined_deserialize`，提前报告加载完成）；`take_load_fill` | Zero-copy + 流水解压 |
| `lmcache/v1/distributed/config.py` | 113 | 5 个新命令行参数；`parse_args_to_config` 里按预算覆盖 L1 大小、L1 淘汰水位、第一个 `dram` adapter 的 `max_size_gb`；`StorageManagerConfig` 加 `dram_partition_config`、`enable_pressure_eviction` | DRAM 预算（约 100 行）+ pressure eviction（约 13 行） |
| `lmcache/v1/distributed/storage_controllers/prefetch_controller.py` | 83 | `query_load_result` 之后调 `take_load_fill`；`finish_write_and_reserve_read` 的 `read_locks` 多加 1；新方法 `_watch_fill`、`_delete_failed_fills` | 流水解压 |
| `lmcache/v1/distributed/l2_adapters/fs_l2_adapter.py` | 69 | `self._variable_size = serde_config.type == "accel_kv_compress"`；短读时 `objects[i].set_used_size(num_read)` | `fs` 短读 |
| `lmcache/v1/distributed/serde/base.py` | 50 | `SerdeProcessor` 加默认方法 `submit_pipelined_deserialize`、`supports_bytes_io`、`submit_serialize_to_bytes` | Zero-copy + 流水解压 |
| `lmcache/v1/distributed/storage_controllers/eviction_controller.py` | 38 | `L1EvictionController.trigger_pressure_eviction`、`enable_pressure_eviction`（订阅 `EventType.L1_ALLOCATION_FAILED`） | pressure eviction |
| `lmcache/v1/distributed/storage_manager.py` | 35 | `unsafe_read` 加参数 `wait_for_fills=True`；原 `_read_objects` 改名 `_probe_objects`，新 `_read_objects` 先调 `_probe_objects` 再 `pending_fill.wait_filled`，解压失败的对象标成 `L1Error.KEY_NOT_READABLE`（33 行）；`enable_pressure_eviction` 接线（2 行） | 流水解压 + pressure eviction |
| `lmcache/v1/distributed/l2_adapters/base.py` | 20 | `L2AdapterInterface.take_load_fill(task_id)`，默认返回 None | 流水解压 |
| `lmcache/v1/mp_observability/subscribers/logging/l2.py` | 11 | 订阅 `EventType.L2_LOAD_TASK_SUBMITTED` 打 debug 日志 | 日志 |
| `lmcache/v1/distributed/l2_adapters/fault_inject_l2_adapter.py` | 5 | `take_load_fill` 转发给内层 adapter | 流水解压 |
| `lmcache/v1/platform/base/cache_context.py` | 5 | `BaseCacheContext.reads_filling_objects: ClassVar[bool] = False` | 流水解压 |
| `lmcache/v1/multiprocess/modules/lmcache_driven_transfer.py` | 4 | `retrieve` 里 `unsafe_read(..., wait_for_fills=not cache_context.reads_filling_objects)` | 流水解压 |
| `lmcache/v1/distributed/serde/__init__.py` | 3 | `import lmcache.v1.distributed.compress_adapters` 触发注册 | 注册 |

测试文件（路径在 `tests/v1/` 下）：

| 文件 | 行数（行） | 新文件还是已有文件 |
| --- | --- | --- |
| `distributed/test_compress_blocked.py` | 481 | 新 |
| `distributed/test_dram_l2_adapter.py` | 409 | 新 |
| `distributed/l2_adapters/test_serde_wrapper.py` | 274 | 已有文件里追加 |
| `distributed/test_dram_l2_serde_flow.py` | 249 | 新 |
| `distributed/test_compress_iaxl.py` | 246 | 新 |
| `distributed/test_prefetch_pipelined_fill.py` | 220 | 新 |
| `distributed/test_dram_partition.py` | 179 | 新 |
| `distributed/test_pending_fill.py` | 118 | 新 |
| `distributed/test_multi_l1.py` | 37 | 已有文件里追加 |
| `multiprocess/test_lmcache_driven_transfer_skip.py` | 2 | 已有文件，改 1 行 |

文档：`docs/design/v1/distributed/compress_adapters/accel_kv_compress.md`（304，新）、`docs/design/v1/distributed/l2_adapters/serde_wrapper.md`（45）、`docs/design/v1/distributed/serde/README.md`（4）。

PR 的测试用 zlib 冒充 `iaxl.torch_ext`，不装 IAXL 也能跑。【原文：PR 描述 "The unit tests use a zlib stand-in for `iaxl.torch_ext`; the real-iaxl variants run when iaxl is installed."】

---

## 4. 已核实的事实（拆分依据）

下面的 LMCache 主仓库行号都是本地 dev 2a5d026c（11-23）的行号，文件路径相对 `/home/pese/qiuyu/lmcache-upstream/LMCache/`。

### 4.1 LMCache 主仓库 dev 已经有公开的注册函数

- `register_serde_factory(name, factory)`：`lmcache/v1/distributed/serde/factory.py` 第 32 行。【源代码】
- `register_l2_adapter_type(name, config_cls)`：`lmcache/v1/distributed/l2_adapters/config.py` 第 58 行。【源代码】
- `register_l2_adapter_factory(name, factory)`：`lmcache/v1/distributed/l2_adapters/factory.py` 第 62 行。【源代码】
- PR 自己就是用 `register_serde_factory`、`register_l2_adapter_type`、`register_l2_adapter_factory` 注册 `accel_kv_compress` 和 `dram` 的（PR 的 `compress_adapters/__init__.py` 第 96 行、`dram_l2_adapter.py` 第 419 行和第 430 行）。【源代码】
- `"serde": {"type": ...}` 里的类型名在解析命令行时**不检查**是否已注册（`config.py` 的 `_parse_serde_config`，第 205–228 行），到 `create_serde_processor` 才检查（`serde/factory.py` 第 55–71 行）。【源代码】
- L2 adapter 的类型名在解析 `--l2-adapter` 时就检查（`l2_adapters/config.py` 第 497–505 行）。任何类型的 adapter，JSON 里的 `"eviction"`、`"persist"`、`"serde"` 块都由通用代码解析（第 514–516 行）。【源代码】
- 结论：外部包只要在 `lmcache server` 解析命令行之前被 import，并调用 `register_serde_factory`、`register_l2_adapter_type`、`register_l2_adapter_factory`，`{"type": "dram", ..., "serde": {"type": "accel_kv_compress"}}` 就能被 LMCache 主仓库 dev 识别。【源代码推断：没有运行】

### 4.2 `--server-module` 来不及注册

`lmcache/v1/multiprocess/server.py` 的 `_start_cache_server`：

- 第 439 行 `ctx = MPCacheServerContext(...)`。`MPCacheServerContext` 的构造函数在 `lmcache/v1/multiprocess/engine_context.py` 第 407 行执行 `self._storage_manager = StorageManager(storage_manager_config)`。
- `StorageManager._build_l2_adapter`（`lmcache/v1/distributed/storage_manager.py` 第 1588 行起）先 `create_l2_adapter(config, ...)`，再 `create_serde_processor(config.serde_config)`，再 `SerdeL2AdapterWrapper(inner=adapter, serde=..., l1_manager=manager)`（第 1608–1616 行）。
- 第 449 行 `components = _build_server_components(ctx, mp_config, coordinator_config)`，`_build_server_components` 在第 228 行调 `load_server_module_classes(mp_config.server_modules)`，到这里才 import `--server-module` 指定的模块。

【源代码】所以：L2 adapter 和 serde 的创建早于 `--server-module` 模块的 import。靠 `--server-module` 注册 serde / L2 adapter 来不及；命令行解析更早，也来不及。需要更早的入口（见 5.1 节）。

### 4.3 LMCache-Layerwise-dsa-work 已经有"启动入口脚本 + 动态装饰器"的先例

- `LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/multiprocess/numa_server.py`（28 行）：`main()` 先调 `install_numa_l1_hooks()`，再 `sys.argv = ["lmcache"] + sys.argv[1:]`，再调 `lmcache.cli.main.main()`。【源代码】
- `LMCache-Layerwise-dsa-work/lmcache_layerwise/v1/multiprocess/numa_l1.py` 第 236 行 `install_numa_l1_hooks`：在运行时把 LMCache 主仓库的 3 个函数换成包装函数——`lmcache.v1.distributed.config.parse_args_to_config`、`lmcache.v1.distributed.memory_manager.l1_memory_manager.create_memory_allocator`、`lmcache.v1.distributed.l1_manager.dram.DramL1Manager.__init__`；并调用公开函数 `register_write_policy` 注册写策略 `numa_by_rank`。【源代码】
- 用法：`LMCache-Layerwise-dsa-work/tests/run_tp8_dsa_bench.sh` 第 91 行，用 `python3 -m lmcache_layerwise.v1.multiprocess.numa_server server ...` 代替 `lmcache server ...`。【源代码】
- `lmcache.cli.main.main(argv=None)` 接受 `argv` 参数（`lmcache/cli/main.py` 第 24–31 行），所以启动入口脚本可以直接传改写后的参数列表，不必改 `sys.argv`。【源代码】

### 4.4 插件主线现在就依赖同事的 KV 压缩 PR

- `LMCache-Layerwise/lmcache_layerwise/v1/multiprocess/object_group_transfer.py` 第 23 行：`from lmcache.v1.distributed import pending_fill`。【源代码】
- `pending_fill.py` 只在 PR 里；LMCache 主仓库 dev 的 `lmcache/v1/distributed/` 目录下没有 `pending_fill.py`。【源代码】
- import 链：`modules/layerwise_transfer.py`（文件顶部）→ `platform/devices/cuda/cache_context.py` 第 30 行（文件顶部）→ `object_group_transfer.py` 第 23 行。所以插件主线装在 LMCache 主仓库 dev 上，加载 server module 时 import 失败。【源代码推断：没有运行】
- 插件主线里用到 PR 的地方只有这些：
  - `object_group_transfer.py` 第 23 行的 import；第 631–640 行用 `pending_fill.find(mo)` 找出正在解压的对象，有的话强制 `enqueue_per_batch = True`；`for batch in plan.batches:` 循环开头 `fill.wait(batch.run_offset + batch.run_bytes)`。
  - `platform/devices/cuda/cache_context.py` 第 179 行：`reads_filling_objects = True`。
  - 测试 `tests/v1/platform/devices/cuda/test_layerwise_cache_context_gpu.py` 第 29 行 import、第 194–232 行。
  - 文档 `docs/design.md` 第 4.5 节。
  【源代码】

### 4.5 LMCache-Layerwise-dsa-work 相对插件的差别

`diff -rq LMCache-Layerwise-1101 LMCache-Layerwise-dsa-work`（排除 build、`.so`、`__pycache__`）的结果【源代码】：

- 只在 LMCache-Layerwise-dsa-work 里的文件：`csrc/dsa_xproc_ops.cpp`、`csrc/gdrdrv_xproc.h`、`lmcache_layerwise/v1/multiprocess/` 下的 `dsa_fd_channel.py`、`dsa_transfer.py`、`dsa_wq_manager.py`、`numa_l1.py`、`numa_server.py`，以及 `tests/` 下的 DSA 测试和脚本。
- 两边不同的文件：`lmcache_layerwise/v1/multiprocess/modules/layerwise_transfer.py`、`lmcache_layerwise/v1/multiprocess/protocol.py`、`lmcache_layerwise/v1/multiprocess/transfer_context/worker_transfer.py`、`lmcache_layerwise/v1/platform/devices/cuda/cache_context.py`、`setup.py`、`tests/v1/multiprocess/modules/test_layerwise_transfer.py`。

LMCache-Layerwise-dsa-work 相对插件**主线**还多出这些不同（因为主线在 11-10 又加了两个提交："follow LMCache's transfer-context move and API changes" 和 "wait per layer batch for pipelined decompression"）：`object_group_transfer.py`、`integration/vllm/vllm_multi_process_adapter.py`、`docs/design.md`、3 个测试文件。

具体到流水解压：

- LMCache-Layerwise-dsa-work 的 `object_group_transfer.py` 没有 `pending_fill`；`transfer_kv_layerwise`（第 566 行）的 `for batch in plan.batches:`（第 651 行）开头没有 `fill.wait(...)`。【源代码】
- LMCache-Layerwise-dsa-work 的 DSA 拷贝入口是 `dsa_transfer.py` 第 861 行 `execute_dsa_object_group_transfer`，计划由第 653 行 `build_dsa_object_group_plan` 生成，批的类型是第 151 行 `DsaLayerBatch`。DSA 读 L1 里的 host 内存，所以 DSA 的 H2D 路径也要在每批前等这批层的字节解压完。【源代码推断：上一个 AI 没有读 `execute_dsa_object_group_transfer` 的函数体】
- LMCache-Layerwise-dsa-work 跑在 LMCache 10-30 版（`LMCache-pr5806-1030`，f7a4efb）上；插件主线跟的是 LMCache 11-10 之后的模块位置。【源代码 + `HANDOFF-prompt.zh-CN.md` 第 4 节】

### 4.6 不改 LMCache 主仓库，PR 的配置写法也能跑通（没有 Zero-copy、没有流水解压）

- LMCache 主仓库 dev 的 `AsyncSerdeProcessor`（`lmcache/v1/distributed/serde/async_processor.py` 第 194–196 行）已经处理"压缩后长度不固定"：`n = self._serializer.serialize(src, dst, key)`，然后 `dst.set_used_size(n)`。【源代码】
- PR 的 `DramL2Adapter.submit_store_task` 把 `bytes(objects[i].byte_array)` 存进字典；`submit_load_task` 把存的字节拷进 LMCache 给的 `MemoryObj`，并调 `obj.set_used_size(len(data))`。这两个方法只用 `L2AdapterInterface` 的标准接口。【源代码：PR 的 `dram_l2_adapter.py` 第 143–154 行、第 266–302 行】
- 结论：把 PR 的 `compress_adapters/` 和 `dram_l2_adapter.py` 原样搬出去并提前注册后，LMCache 主仓库 dev 自带的 `SerdeL2AdapterWrapper` 会走"L1 临时缓冲区"路径：存 = L1 对象 → 压缩进 L1 临时缓冲区 → `dram` 拷一份；取 = `dram` 拷进 L1 临时缓冲区 → 解压进 L1 对象。功能正确，代价是多一次内存拷贝，L1 里每个在途 chunk 要占约 2 倍未压缩大小。【源代码推断：没有运行；弱点 = 没读 dev 版 `SerdeL2AdapterWrapper` 的全部流程，只依据 PR 设计文档 "other L2 adapters, such as fs: store: L1 obj (raw) ──serialize──► L1 temp (compressed) ──► L2 adapter"】

### 4.7 `AccelCompressSerdeProcessor` 用了父类的私有成员

PR 的 `compress_adapters/serde.py` 里 `AccelCompressSerdeProcessor(AsyncSerdeProcessor)` 直接用父类 `AsyncSerdeProcessor` 的 `_alloc_task_id()`、`_pool`、`_lock`、`_completed_serialize`、`_serialize_efd`、`_completed_deserialize`、`_deserialize_efd`（第 365–388 行、第 409–428 行）。【源代码】搬进插件后，LMCache 主仓库一改 `AsyncSerdeProcessor` 的内部，插件就坏。只有 `submit_serialize_to_bytes` 和 `submit_pipelined_deserialize` 两个方法用到这些私有成员；普通的 `serialize` / `deserialize` 路径不用。

### 4.8 IAXL 接口对不上（搬到哪个仓库都要解决）

- PR 的 `IaxlBackend` 调 `iaxl.torch_ext.zip_max_block_size(src_size)`、`zip_compress_into(srcs, dsts, dtype)`、`zip_decompress_into(srcs, dsts)`。【源代码：PR 的 `iaxl_backend.py` 第 44–55 行】
- 本地 IAXL 的 `iaxl/csrc/torch_ext/torch_ext.cpp` 只导出 `compress_tensors`（第 151 行）和 `decompress_tensors`（第 167 行）；整个 `iaxl/` 目录搜不到 `zip_compress_into`、`zip_decompress_into`、`zip_max_block_size`。【源代码】
- 差别：`compress_tensors` 由 IAXL 自己分配输出内存；PR 要把结果写进调用方给的缓冲区，还要一个"压缩后最大长度"的函数。走哪条路要问同事 zxue2 和 IAXL 的 Yang Bin（见 `kvshrink-upstream-pr-status.zh-CN.md` 第 3.4 节）。
- 在 IAXL 接口定下来之前，单元测试用 PR 测试里的 zlib 替身。

### 4.9 相关社区 PR 的状态（2026-12-02 看 GitHub 页面）

| PR | 作者 | 状态 | 和本任务的关系 |
| --- | --- | --- | --- |
| LMCache #6197（kernel 加两个模板参数） | zxue2 | 上周已合并 | 插件的 native 代码需要 |
| LMCache #5806（头文件进 wheel + 导出函数表） | zxue2 | Open。3 天前 maobaolong 指出必过的 CI `buildkite/k3-multiprocess-test` 失败，zxue2 之后 force-push 过 | 插件 README 的 Requirements 要求 LMCache 提供 `lmcache.get_include()` 和 `lmcache.cuda_ops._ext_api`，即需要 #5806 |
| LMCache #6740（文件系统 L2 的记录长度校验） | ECMGit（不是我们的人） | Open，已转为 ready for review，2 天前 chunxiaozheng approve，CI 还有失败在重跑 | 描述原话："A serde that validates its own record framing can opt into shorter reads and receives the number of bytes actually read." 合并后，`fs` + 压缩需要的"短读"由 #6740 提供，PR 里 `fs_l2_adapter.py` 的 69 行改动就不需要了 |

【原文：三个 PR 的 GitHub 页面】

### 4.10 动态装饰器可能用到的 LMCache 主仓库函数

| 函数 | 位置 | 签名或说明 |
| --- | --- | --- |
| `L1ManagerInterface.finish_write_and_reserve_read` | `lmcache/v1/distributed/internal_api.py` 第 318 行（接口）；实现在 `lmcache/v1/distributed/l1_manager/base.py` 第 672 行（类 `BaseL1Manager`）和 `l1_manager/shadow.py` 第 164 行（类 `ShadowL1Manager` 重写） | `(self, keys: list[ObjectKey], read_locks: int = 1, tag: str = "") -> dict[ObjectKey, L1OperationResult]` |
| `finish_read` | `internal_api.py` 第 293 行；`l1_manager/base.py` 第 381 行 | `(self, keys, read_locks: int = 1) -> dict[ObjectKey, L1Error]` |
| `reserve_read` | `internal_api.py` 第 283 行 | `(self, keys, read_locks: int = 1) -> dict[ObjectKey, L1OperationResult]` |
| `delete` | `l1_manager/base.py` 第 758 行 | `(self, keys, force: bool = False) -> dict[ObjectKey, L1Error]` |
| `StorageManager.unsafe_read` | `lmcache/v1/distributed/storage_manager.py` 第 710 行 | `(self, keys, l1_owners=None) -> tuple[list[ObjectKey], list[MemoryObj]]`；内部调 `self._read_objects(keys, l1_owners)` |
| `StorageManager.read_prefetched_results` | `storage_manager.py` 第 418 行 | 是 `@contextmanager`，yield `list[MemoryObj] | None` |
| `StorageManager._read_objects` | `storage_manager.py`（PR 的 diff 显示在第 1468 行附近） | `(self, keys, owners) -> dict[ObjectKey, L1OperationResult]`。PR 就是在这个私有方法里加的等待 |
| `PrefetchController._poll_load_results` | `lmcache/v1/distributed/storage_controllers/prefetch_controller.py` 第 1596 行 | 第 1619 行 `query_load_result(task_id)`；第 1637 行 `l1_manager.finish_write_and_reserve_read(...)`；第 1641 行 `l1_manager.finish_write_and_delete(failed_keys, tag=tag)` |

- L1 manager 的类：`BaseL1Manager`（`l1_manager/base.py` 第 142 行），子类 `DramL1Manager`、`DevDaxL1Manager`、`GdsL1Manager`、`ShadowL1Manager`。【源代码】
- `L1OperationResult` 是 `(L1Error, MemoryObj | None)` 二元组。【源代码推断：依据 PR 里 `results[key] = (L1Error.KEY_NOT_READABLE, None)` 的写法】
- LMCache 主仓库 dev 已有、PR 直接使用的东西：`BytesBufferMemoryObj`（`lmcache/v1/memory_management.py` 第 936 行）、`MemoryObj.set_used_size`、`EventType.L1_ALLOCATION_FAILED`、`EventType.L2_LOAD_TASK_SUBMITTED`、`L1Error.KEY_NOT_READABLE`、`L1Error.KEY_IS_LOCKED`。【源代码】
- 插件的 `LayerwiseTransferModule.retrieve_layerwise`（`LMCache-Layerwise/lmcache_layerwise/v1/multiprocess/modules/layerwise_transfer.py`）在调 `super().retrieve(...)` 前执行 `self._tls.signal = signal`，结束后置回 None。`super().retrieve(...)` 在同一个线程里调 `self._ctx.storage_manager.unsafe_read(...)`。所以"当前线程正在跑插件的逐层 retrieve"可以用线程局部变量判断。【源代码】
- LMCache 主仓库 dev 还有一种现成的 L2 adapter 类型 `plugin`（`lmcache/v1/distributed/l2_adapters/plugin_l2_adapter.py`）：`{"type": "plugin", "module_path": "...", "class_name": "...", "adapter_params": {...}}`，在创建 adapter 时 import 外部模块。本文的方案不用 `plugin` 类型（因为还要装动态装饰器，统一走启动入口脚本），只作为备选记录。【源代码】

---

## 5. 设计

### 5.1 总览：PR 的每块改动怎么处理

| PR 里的改动 | 行数（行） | 建议做法 | 要装饰的 LMCache 主仓库函数 | 我们改 LMCache 主仓库（行） |
| --- | --- | --- | --- | --- |
| `compress_adapters/` 5 个新文件 | 927 | 原样搬进插件仓库；启动入口脚本 import 时注册 | 无 | 0 |
| `dram_l2_adapter.py` 新文件 | 430 | 搬进插件仓库；启动入口脚本 import 时注册 | 无 | 0 |
| `serde_wrapper.py`、`serde/base.py`、`serde/__init__.py` | 270 | 不搬。第一步用 LMCache 主仓库自带的 `SerdeL2AdapterWrapper`（4.6 节）；之后三选一（5.4 节） | 无 | 0 |
| `pending_fill.py` 新文件 | 161 | 搬进插件仓库；插件主线 `object_group_transfer.py` 第 23 行改成 import 插件自己的 `pending_fill` | 无 | 0 |
| 流水解压对 LMCache 主仓库的修改：`prefetch_controller.py`（83）、`storage_manager.py`（33）、`l2_adapters/base.py`（20）、`fault_inject_l2_adapter.py`（5）、`lmcache_driven_transfer.py`（4）、`cache_context.py`（5） | 150 | 插件的 `dram` L2 adapter 自己"先报告加载完成、后台按组解压"，再加动态装饰器（5.5 节）。用户 12-02 决定："流水解压暂定动态装饰器" | `finish_write_and_reserve_read`、`StorageManager._read_objects`（或 `StorageManager.unsafe_read` + `StorageManager.read_prefetched_results`） | 0 |
| DRAM 预算：`dram_partition.py`（130）+ `config.py` 约 100 行 | 约 230 | 启动入口脚本自己解析预算参数，改写命令行（5.6 节） | 无 | 0 |
| `--enable-pressure-eviction`：`eviction_controller.py`（38）、`storage_manager.py`（2）、`config.py` 约 13 行 | 约 53 | 要做（用户 12-02 决定："这个估计得做"）。启动入口脚本解析参数，加 1 个动态装饰器（5.8 节） | `L1EvictionController.start` | 0 |
| `fs_l2_adapter.py` 接受短读 | 69 | 第一版不搬也不做，等 ECMGit 的 LMCache #6740（5.9 节）。用户 12-02 决定："QAT 压缩后放 SSD"不是第一版必须的 | 无 | 0 |
| `logging/l2.py` | 11 | 丢弃 | 无 | 0 |
| 测试 10 个文件、文档 3 个文件 | 2568 | 搬进插件仓库（5.7 节） | 无 | 0 |

列说明："行数"= PR 里对应改动的行数，"约"表示同一个文件里混着两种用途、按 diff 内容估的；"要装饰的 LMCache 主仓库函数"= 插件在 `lmcache server` 启动时换成包装函数的函数；"我们改 LMCache 主仓库"= 按建议做法，我们还要往 LMCache 主仓库提交的行数。

### 5.2 统一的启动入口脚本【设计草案】

为什么需要：4.2 节——注册必须早于命令行解析和 `StorageManager` 的创建，`--server-module` 来不及。

做法：把 LMCache-Layerwise-dsa-work 的 `numa_server.py` 推广成插件统一的入口。名字和位置待用户确认，建议 `lmcache_layerwise/cli.py`，并在 `pyproject.toml` 里登记命令 `lmcache-layerwise`。用法：`lmcache-layerwise server <原来 lmcache server 的全部参数>`。

入口按顺序做 4 件事：

1. 改写命令行里的 DRAM 预算参数（5.6 节）。
2. import 插件的注册模块（注册 serde `accel_kv_compress` 和 L2 adapter `dram`）。
3. 安装动态装饰器（5.5 节的流水解压装饰器；合并 LMCache-Layerwise-dsa-work 之后还有 `install_numa_l1_hooks()`）。
4. 调 `lmcache.cli.main.main(argv)`。

示意代码（未运行，函数名是建议）：

```python
def main() -> int:
    argv = list(sys.argv[1:])
    argv = apply_dram_budget_to_argv(argv)
    register_compress_extensions()
    install_pending_fill_hooks()

    from lmcache.cli.main import main as lmcache_cli_main

    lmcache_cli_main(argv)
    return 0
```

每个装饰器安装时检查被装饰函数的参数名（`inspect.signature`），不匹配就报错退出，不要静默跳过。

【未核实】`lmcache server` 是否会再启动子进程去创建 `StorageManager`。如果会，子进程里没有注册和装饰器。上一个 AI 读到的 `_start_cache_server` 是在当前进程里创建 `MPCacheServerContext`，没有看到子进程，但没有读 `run_http_server`。

### 5.3 搬 `compress_adapters/` 和 `dram_l2_adapter.py`【设计草案】

- 目标目录建议：`lmcache_layerwise/v1/distributed/compress_adapters/`、`lmcache_layerwise/v1/distributed/l2_adapters/dram_l2_adapter.py`（和 LMCache 主仓库的目录结构对应，待用户确认）。
- 要改的只有 import 路径：`lmcache.v1.distributed.compress_adapters.*` → `lmcache_layerwise.v1.distributed.compress_adapters.*`；`lmcache.v1.distributed.pending_fill` → `lmcache_layerwise.v1.distributed.pending_fill`。对 LMCache 主仓库的 import（`lmcache.v1.distributed.serde.base`、`lmcache.v1.distributed.serde.async_processor`、`lmcache.v1.distributed.l2_adapters.base`、`lmcache.v1.memory_management` 等）保持不变。
- `iaxl_backend.py` 受 4.8 节影响：IAXL 接口没定之前，`IaxlBackend` 原样搬，测试用 zlib 替身。

### 5.4 `dram` L2 怎么去掉 L1 临时缓冲区：三个选项

| 选项 | 做法 | `--l2-adapter` 的写法 | 插件新增 / 维护的代码 | 能否 Zero-copy | 能否流水解压 |
| --- | --- | --- | --- | --- | --- |
| 自带 wrapper | 用 LMCache 主仓库自带的 `SerdeL2AdapterWrapper`，什么都不改（4.6 节） | 和 PR 相同：`{"type": "dram", "max_size_gb": 14, "serde": {"type": "accel_kv_compress", ...}}` | 无 | 否（多一次拷贝，L1 在途占用约 2 倍） | 否 |
| adapter 自带压缩 | 插件的 `dram` L2 adapter 自己在 `submit_store_task` 里压缩成 `bytes`、在 `submit_load_task` 里直接解压进 L1 对象；不写 `"serde"` 块，所以 LMCache 主仓库不会套 `SerdeL2AdapterWrapper` | 和 PR 不同：压缩参数写在 adapter 里，例如 `{"type": "dram", "max_size_gb": 14, "backend": "iaxl", "dtype": "bfloat16", "num_groups": 16, "max_workers": 4, "pipelined_load": true}` | adapter 里加一个线程池和压缩 / 解压调用（复用 `AccelCompressSerializer.serialize_to_bytes`、`AccelCompressDeserializer`、`GroupwiseDecode`、`BytesBufferMemoryObj`） | 是 | 是（配合 5.5 节） |
| 拷贝 wrapper | 把 PR 版的 `serde_wrapper.py` 整个文件拷进插件，启动入口脚本执行 `lmcache.v1.distributed.storage_manager.SerdeL2AdapterWrapper = <插件的拷贝>` | 和 PR 相同 | 约 900 行的拷贝（估计值），LMCache 主仓库改 `SerdeL2AdapterWrapper` 时要手工同步；还要保留 4.7 节的私有成员依赖 | 是 | 是（配合 5.5 节） |

上一个 AI 的建议：先做"自带 wrapper"（最快验证搬出来的代码在未修改的 LMCache 主仓库上能跑），再做"adapter 自带压缩"。理由：不拷贝 LMCache 主仓库的文件，不依赖 `AsyncSerdeProcessor` 的私有成员。如果用户要求配置写法和 PR 完全一致，有两条路：选"拷贝 wrapper"；或者选"adapter 自带压缩"并让启动入口脚本把 PR 写法的 JSON 改写成 adapter 自带压缩的写法。**用户没有回答选哪个选项（8.3 节第 1 件事）。步骤 4 用"自带 wrapper"，不受影响；做步骤 5 之前必须定。**

"adapter 自带压缩"的要点【设计草案】：

- 存：`submit_store_task(keys, objects)` 立即返回 task id；线程池里对每个还没存过的 key 调 `serialize_to_bytes(obj)`，再按 PR `_store` 的逻辑放进 `OrderedDict`（容量检查用压缩后的长度），写 `_completed_store_tasks`，通知 `_store_efd`。
- 取（不开流水解压）：线程池里对每个存在的 key 把 `BytesBufferMemoryObj(data)` 解压进 `objects[i]`，全部完成后置 bitmap、通知 `_load_efd`。
- 取（开流水解压）：见 5.5 节。
- PR 的 `submit_store_bytes`、`load_bytes` 两个公开方法不再需要对外。

### 5.5 流水解压【设计草案，最复杂，实现前必须先给用户看方案】

PR 让 LMCache 主仓库配合 3 件事：

1. 后台解压还在往 L1 对象里写时，L1 对象不能被淘汰或删除。PR 的做法：`PrefetchController` 在 `finish_write_and_reserve_read` 时多加 1 个 read lock，解压结束（`FillTracker` settle）后 `finish_read` 放掉。
2. 解压中途失败时，已经报告"加载完成"的 L1 对象要在没有别的读者时删掉。PR 的做法：`PrefetchController._delete_failed_fills`。
3. 不知道流水解压的读者必须等整个对象解压完；插件的逐层 retrieve 不等整个对象，自己按批等。PR 的做法：`StorageManager._read_objects` 里 `pending_fill.wait_filled`，`unsafe_read` 加参数 `wait_for_fills`。

插件侧的做法（前提是 5.4 节选了"adapter 自带压缩"或"拷贝 wrapper"）：

- **adapter 提前报告**：`submit_load_task` 里先检查每个命中对象的容器头（PR 的 `GroupwiseDecode` 构造函数会检查，头不合法就整个加载失败、不启动解压）；创建 `FillTracker(命中的 L1 对象)`；在插件自己的表里登记"key → `FillTracker`"；写 `_completed_load_tasks`、通知 `_load_efd`；线程池里一轮一轮调 `GroupwiseDecode.run_round(group_index)`，每轮后 `fill.advance(...)`，最后 `fill.settle(ok)`。后台解压**只写 bitmap 置位的对象**；没命中的 key 的 L1 缓冲区不写，所以 `PrefetchController` 立即 `finish_write_and_delete` 没命中的 key 是安全的。
- **装饰 `finish_write_and_reserve_read`**（对应第 1、2 件事）：包装 `BaseL1Manager.finish_write_and_reserve_read`。调用时把 `keys` 分成"在插件登记表里的"和"不在的"；不在的原样调原函数；在的调原函数时 `read_locks + 1`，然后对返回 `L1Error.SUCCESS` 的 key 登记回调 `fill.on_settled(...)`：解压成功 → `l1_manager.finish_read(keys)`；解压失败 → 放进插件的失败队列。
- **失败清理线程**（对应第 2 件事）：照 PR 的 `_delete_failed_fills` 写：对失败队列里的每一项 `finish_read(keys)` → `delete(keys)` → 返回 `L1Error.KEY_IS_LOCKED` 的 key 用 `reserve_read` 重新加锁、下一轮再试 → 全部删掉后 `fill.release()`。PR 的原代码在 `git diff $BASE pr-4264 -- lmcache/v1/distributed/storage_controllers/prefetch_controller.py`。
- **装饰读者**（对应第 3 件事），二选一：
  - 包装私有方法 `StorageManager._read_objects`：调原函数后，如果当前线程不在插件的逐层 retrieve 里，就对每个读到的对象等 `FillTracker`，失败的改成 `(L1Error.KEY_NOT_READABLE, None)`。和 PR 的逻辑一一对应，只装饰 1 个函数，但装饰的是带下划线的私有方法。
  - 包装公开方法 `StorageManager.unsafe_read` 和 `StorageManager.read_prefetched_results`：不碰私有方法，但 `read_prefetched_results` 是 `@contextmanager`，包装要保持"有对象读不到就 yield None 并释放读锁"的行为，上一个 AI 没有读 `read_prefetched_results` 的函数体。
- **线程局部标志**：插件加一个模块级 `threading.local()`，`LayerwiseTransferModule.retrieve_layerwise` 在调 `super().retrieve(...)` 前置位、`finally` 里复位（和现有的 `self._tls.signal` 写法在同一处）。有了线程局部标志后，`cache_context.py` 第 179 行的 `reads_filling_objects = True` 不再被 LMCache 主仓库读取，可以删。

示意代码（未运行，只为说明 `finish_write_and_reserve_read` 的包装）：

```python
def install_pending_fill_hooks() -> None:
    original = BaseL1Manager.finish_write_and_reserve_read

    def finish_write_and_reserve_read_with_fill_lock(self, keys, read_locks=1, tag=""):
        filling_keys, plain_keys = split_keys_by_pending_fill(keys)
        results = {}
        if plain_keys:
            results.update(original(self, plain_keys, read_locks, tag))
        if filling_keys:
            results.update(original(self, filling_keys, read_locks + 1, tag))
            release_fill_lock_when_settled(self, filling_keys, results)
        return results

    BaseL1Manager.finish_write_and_reserve_read = finish_write_and_reserve_read_with_fill_lock
```

实现前必须先核实的点：

- 【未核实】`ShadowL1Manager.finish_write_and_reserve_read`（`l1_manager/shadow.py` 第 164 行）是否调 `super()`。不调的话 `ShadowL1Manager` 要单独包装。
- 【未核实】"key → `FillTracker`"登记表的清理：解压成功时删；解压失败且 `PrefetchController` 一直没有提交这些 key（请求被取消）时，由失败清理线程发现 key 不在 L1 里后删。
- 【未核实】`PrefetchController._poll_load_results` 对同一个 load task 可能按 row 分多次调 `finish_write_and_reserve_read`，所以登记表要按 key 查，不能按 task 查。
- 【未核实】`row.num_kv_readers` 是否可能为 0。

**用户 2026-12-02 的决定："流水解压暂定动态装饰器"。**

没有被选中的备选（留作记录）：往 LMCache 主仓库提一个不出现 "compress" / "layerwise" 字样的通用 PR，让任何 L2 adapter 都能告诉 `PrefetchController`"这批 L1 对象已经报告加载完成，但后台还在写，写完之前不要淘汰"。照搬同事 PR 的对应部分是：代码约 310 行（3.3 节里用途标了"流水解压"的 6 个已有文件共 150 行 + 新文件 `pending_fill.py` 161 行），测试约 375 行。上一个 AI 在聊天里说过"约 100 行"，是错的；压到 100 多行需要重新设计接口，没有人做过这个设计。

### 5.6 DRAM 预算【设计草案】

PR 的规则（PR 的 `dram_partition.py` 和 `config.py` diff）：

- `--total-memory-budget-gb` > 0 才启用；`--l1-fraction` 默认 0.3，范围 (0, 1)；`--l1-high-watermark`、`--l2-high-watermark` 默认 0.8，范围 (0, 1]。
- `total_bytes = int(total_memory_budget_gb * 2**30)`；`l1_bytes = int(total_bytes * l1_fraction)`；`l2_bytes = total_bytes - l1_bytes`。
- 覆盖：L1 大小 = `l1_bytes`（L1 初始大小取 `min(原初始大小, l1_bytes)`）；L1 淘汰水位 = `l1_high_watermark`；命令行里第一个 `dram` adapter 的 `max_size_gb` = `l2_bytes / 2**30`；第一个 `dram` adapter 有 `"eviction"` 块时，`"eviction"` 的 `trigger_watermark` = `l2_high_watermark`。
- 和 `--l1-manager` 同时出现时报错。

插件的做法：启动入口脚本自己解析 `--total-memory-budget-gb`、`--l1-fraction`、`--l1-high-watermark`、`--l2-high-watermark`，从命令行里拿掉，再改写成 LMCache 主仓库已有的参数：`--l1-size-gb`（`lmcache/v1/distributed/config.py` 第 945 行）、`--eviction-trigger-watermark`（第 1074 行），以及第一个 `"type": "dram"` 的 `--l2-adapter` JSON 里的 `max_size_gb` 和 `eviction.trigger_watermark`。不需要动态装饰器。

【未核实】L1 初始大小对应的命令行参数名。如果命令行改写做不到和 PR 完全一致，改用 LMCache-Layerwise-dsa-work `numa_l1.py` 的做法：包装 `parse_args_to_config`，在返回的 `StorageManagerConfig` 上改字段。

### 5.7 测试和文档怎么搬【设计草案】

| PR 的测试文件 | 搬到插件后的处理 |
| --- | --- |
| `test_compress_blocked.py`（481） | 改 import 后原样搬 |
| `test_pending_fill.py`（118） | 改 import 后原样搬 |
| `test_dram_l2_adapter.py`（409） | 改 import 后原样搬；选"adapter 自带压缩"后，`submit_store_bytes` / `load_bytes` 的用例改成测压缩存取 |
| `test_compress_iaxl.py`（246） | 改 import 后搬；里面"StorageManager 用 `skip_l1` 存、再经 `dram` L2 prefetch"的用例依赖注册方式，要改成先调插件的注册函数 |
| `test_dram_l2_serde_flow.py`（249） | "自带 wrapper"阶段可用（去掉 Zero-copy 断言）；选"adapter 自带压缩"后改写 |
| `test_dram_partition.py`（179） | 预算计算的用例原样搬；命令行接线的用例改成测启动入口脚本的命令行改写；"`--enable-pressure-eviction` 必须和 `--total-memory-budget-gb` 一起用"的用例改成测启动入口脚本 |
| （PR 里没有，要新写） | 测 `L1EvictionController.start` 的装饰器：开关打开时，发布 `EventType.L1_ALLOCATION_FAILED` 事件后发生一次 L1 淘汰；开关关闭时不订阅 |
| `test_prefetch_pipelined_fill.py`（220） | 改写成测 `finish_write_and_reserve_read` 的装饰器和失败清理线程 |
| `test_multi_l1.py` 追加的 37 行 | 改写成测读者装饰器 |
| `l2_adapters/test_serde_wrapper.py` 追加的 274 行 | 选"拷贝 wrapper"才搬；否则不搬 |
| `test_lmcache_driven_transfer_skip.py` 的 1 行 | 不搬 |

每个动态装饰器配一个"契约测试"：断言被装饰的 LMCache 主仓库函数存在、参数名和 4.10 节一致。LMCache 主仓库改了函数，契约测试先失败。

文档：PR 的 `accel_kv_compress.md` 搬进插件的 `docs/`，改掉里面的路径、配置写法和"All code lives in `lmcache/v1/distributed/`"这类描述。

### 5.8 `--enable-pressure-eviction`【设计草案】

用户 2026-12-02 的决定："这个估计得做，你先写文档里面吧"。

背景：

- L1 是 `lmcache server` 里存未压缩 KV 的内存池。LMCache 主仓库已有的 L1 淘汰由类 `L1EvictionController` 负责（文件 `lmcache/v1/distributed/storage_controllers/eviction_controller.py`）：方法 `eviction_loop` 每 1 秒（`time.sleep(1)`）检查一次 L1 使用率，超过 `--eviction-trigger-watermark` 就按 `--eviction-ratio` 淘汰一批。【源代码】
- 两次检查之间 L1 被占满时，`StorageManager.reserve_write` 申请不到空间的 KV 不进缓存（不报错），并发布事件 `EventType.L1_ALLOCATION_FAILED`（`lmcache/v1/distributed/storage_manager.py` 第 345 行附近）。【源代码】
- `--enable-pressure-eviction` 是同事 PR 新加的参数，默认关。作用：收到 `L1_ALLOCATION_FAILED` 事件时立刻跑一次 L1 淘汰（按 `eviction_ratio`，不看水位），不等下一次 1 秒检查。【源代码：PR 对 `eviction_controller.py` 的 diff】
- 同事 PR 规定 `--enable-pressure-eviction` 必须和 `--total-memory-budget-gb` 一起用，否则报错 "--enable-pressure-eviction requires --total-memory-budget-gb"。【源代码：PR 对 `config.py` 的 diff】
- 同事加这个参数的原因：同事推荐的配置里 L1 只占总内存预算的 30%（`--l1-fraction` 默认 0.3），L1 小，容易被占满。【源代码推断】
- 触发事件的那一次 store 本身仍然被跳过，腾出的空间给后面的 store 用。【源代码推断：事件在申请失败之后才发布，PR 里没有重试】

同事 PR 的实现（共约 53 行）：

- `L1EvictionController.trigger_pressure_eviction()`：取 `self._eviction_config.eviction_ratio`；调 `self._eviction_policy.get_eviction_actions(eviction_ratio, key_eligible_filter=self._l1_manager.is_key_evictable)`；对每个 action 调 `self.execute_eviction_action(action)`。
- `L1EvictionController.enable_pressure_eviction()`：`self._event_bus.subscribe(EventType.L1_ALLOCATION_FAILED, <调 trigger_pressure_eviction 的回调>)`，只订阅一次。
- `StorageManager.__init__`：对每个 L1 的 `L1EvictionController`，在 `start()` 之前，如果 `config.enable_pressure_eviction` 为真就调 `enable_pressure_eviction()`。

插件的做法：

1. 启动入口脚本从命令行里取走 `--enable-pressure-eviction`（LMCache 主仓库 dev 不认识这个参数，留着会报错），检查命令行里同时有 `--total-memory-budget-gb`，把"开关打开"记在插件的一个模块级变量里。
2. 加 1 个动态装饰器：包装 `L1EvictionController.start`。开关打开时，先订阅 `EventType.L1_ALLOCATION_FAILED`，再调原来的 `start`。LMCache 主仓库 dev 的 `StorageManager.__init__` 对每个 L1 的 `L1EvictionController` 都调 `start()`（`storage_manager.py` 第 159–166 行附近），所以每个 L1 都会订阅，和同事 PR 的行为相同。【源代码】
3. 回调的内容照抄同事 PR 的 `trigger_pressure_eviction`，写成插件里的一个函数，参数是 `L1EvictionController` 实例。

示意代码（未运行）：

```python
def install_pressure_eviction_hook() -> None:
    original_start = L1EvictionController.start

    def start_with_pressure_eviction(self):
        if pressure_eviction_enabled():
            self._event_bus.subscribe(
                EventType.L1_ALLOCATION_FAILED,
                make_pressure_eviction_callback(self),
            )
        original_start(self)

    L1EvictionController.start = start_with_pressure_eviction
```

依赖和没核实的点：

- 插件要读 `L1EvictionController` 的 4 个私有属性：`_event_bus`、`_eviction_config`、`_eviction_policy`、`_l1_manager`（都在 `L1EvictionController.__init__` 里赋值），以及公开方法 `execute_eviction_action`。契约测试要断言 4 个私有属性和 `start`、`execute_eviction_action` 存在。【源代码】
- 【未核实】`start` 定义在父类 `EvictionController` 里还是 `L1EvictionController` 里（上一个 AI 只读了 `eviction_controller.py` 第 60 行以后）。如果在父类里，要写成给 `L1EvictionController` 这个类赋值 `start`（像示意代码那样），不能改父类，否则会影响 L2 的淘汰控制器。
- 【未核实】事件回调在哪个线程执行；回调和 `eviction_loop` 线程可能同时调 `get_eviction_actions`（同事 PR 有同样的并发，同事 PR 没有加锁）。
- 【未核实】`EventType.L1_ALLOCATION_FAILED` 还会在 `lmcache/v1/multiprocess/modules/p2p_controller.py` 第 474 行发布；同事 PR 的文档说 "Only store-side reservations (`StorageManager.reserve_write`) publish that event"，两处说法不一致，要核对。

没有被选中的备选：往 LMCache 主仓库提约 53 行的 PR。

### 5.9 第一版不做的东西

- `fs` + 压缩（SSD）。用户 2026-12-02 确认"QAT 压缩后放 SSD"不是第一版必须的。LMCache 主仓库 dev 的 `fs` adapter 把短读当成失败（PR 的 diff 里被删掉的 `if num_read != expected: ... "Incomplete read"`），所以 `fs` + `accel_kv_compress` 在未修改的 LMCache 主仓库上取不回数据。等 LMCache #6740 合并后，让插件的 serde 按 #6740 的方式声明"接受短读"。【源代码推断：没有运行】
- `logging/l2.py` 的 debug 日志。

---

## 6. 实施步骤

每一步开始前先给用户方案并等批准；每一步结束后汇报并等用户点头。验收里的"测试"要先问用户能不能跑、在哪个环境跑。

| 步骤 | 内容 | 验收 |
| --- | --- | --- |
| 0 | 读 8.1 节（用户已经决定的，不要再问）和 8.3 节（还没定的）。8.3 节的事到了"什么时候必须定"的那一步再问，问法遵守 8.2 节 | — |
| 1 | 定基线和工作目录（8.3 节第 2、3 件事）：用哪个 LMCache 主仓库版本、在哪个目录 / 分支写代码、在哪个容器里跑测试 | 用户确认 |
| 2 | 插件加统一的启动入口脚本（5.2 节），先只做"调 `lmcache.cli.main.main(argv)`" | `lmcache-layerwise server ...` 和 `lmcache server ...` 行为相同 |
| 3 | 搬 `pending_fill.py`，改插件 `object_group_transfer.py` 第 23 行和测试、文档里的 import；搬 `test_pending_fill.py` | 插件在未修改的 LMCache 主仓库上能 import |
| 4 | 搬 `compress_adapters/`、`dram_l2_adapter.py` 和对应测试；启动入口脚本里注册；用 LMCache 主仓库自带的 `SerdeL2AdapterWrapper`（5.4 节"自带 wrapper"） | LMCache 主仓库一行不改；`dram` L2 + `accel_kv_compress` 存取往返数据一致；0 个动态装饰器 |
| 5 | 去掉 L1 临时缓冲区（5.4 节）。开始前先定 8.3 节第 1 件事（`dram` 的配置写法） | 存取往返数据一致；L1 不再分配临时缓冲区 |
| 6 | 流水解压（5.5 节）：adapter 提前报告 + 动态装饰器 + 失败清理线程 + 线程局部标志 + 测试 | 契约测试通过；解压成功 / 解压失败 / 请求取消三种情况下 L1 对象的 read lock 数和删除行为与 PR 的 `test_prefetch_pipelined_fill.py` 描述一致 |
| 7 | DRAM 预算参数（5.6 节） | 同样的预算参数算出的 L1 大小、`dram` 大小、水位与 PR 的 `test_dram_partition.py` 一致 |
| 8 | `--enable-pressure-eviction`（5.8 节）。依赖步骤 7 的 `--total-memory-budget-gb` | 开关打开时，发布 `L1_ALLOCATION_FAILED` 事件后立刻发生一次 L1 淘汰；命令行里没有 `--total-memory-budget-gb` 时启动报错；契约测试通过 |
| 9 | LMCache-Layerwise-dsa-work 合到插件主线；DSA 的 H2D 路径加每批等待（4.5 节） | 和步骤 2–8 互不依赖，可以并行；验收沿用 `gdrcopy-cross-proc-bypass-design.zh-CN.md` 里已有的验收项 |
| 10 | 同事的 KV 压缩 PR 的去留：关闭，或缩成 LMCache 主仓库里一篇指向插件的文档 | 由用户和同事 zxue2 决定 |

基线的现状（步骤 1 要解决）：

- 插件主线需要 LMCache #5806（Open，未合并）。
- 同事的 KV 压缩 PR 基于 LMCache 主仓库 dev 11-11，不含 #5806。
- LMCache-Layerwise-dsa-work 跑在 LMCache 10-30 版上。
- 现有镜像 `qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix` 里是 LMCache 10-30 版 + 插件 11-01 版。【未核实】LMCache 10-30 版是否已经有 4.1 节的三个注册函数和 `BytesBufferMemoryObj`。
- 所以现在没有一个现成的环境能同时跑"插件主线的 native 代码"和"搬出来的压缩代码"。步骤 3、4、5、7、8 的单元测试只用 CPU，不需要插件的 native 代码，可以先在装了 LMCache 主仓库 dev 的环境里做。

---

## 7. 风险和没核实的点

1. **动态装饰器依赖 LMCache 主仓库的内部函数。** 一共包装 3 个函数：`finish_write_and_reserve_read`（定义在名为 `internal_api.py` 的文件里）、`StorageManager._read_objects`（私有方法）、`L1EvictionController.start`（包装里还要读 `L1EvictionController` 的 4 个私有属性）。LMCache 主仓库改名或改参数时插件会坏。先例：LMCache 在 11-10 到 11-12 之间挪动了模块文件，更新的插件和 LMCache 组合在 import 时失败（`HANDOFF-prompt.zh-CN.md` 第 4 节）。契约测试和启动检查只能让插件"坏得明显"，不能避免。
2. **IAXL 接口对不上**（4.8 节）。用户的重点是推 QAT；IAXL 接口定下来之前，所有测试只能用 zlib 替身，不能在真机上跑 QAT 压缩。要找同事 zxue2 和 IAXL 的 Yang Bin 定。
3. **上一个 AI 没有读过的代码**（实现前要读）：
   - PR 的 `blocked.py`、`backend.py` 的函数体；`dram_l2_adapter.py` 的 lookup、delete、eviction 部分；全部测试文件的内容。
   - LMCache 主仓库 dev 的 `SerdeL2AdapterWrapper` 全文、`PrefetchController._poll_load_results` 全文、`StorageManager.read_prefetched_results` 和 `_read_objects` 的函数体、`l1_manager/base.py` 第 672 行和 `l1_manager/shadow.py` 第 164 行的函数体、`run_http_server`。
   - LMCache-Layerwise-dsa-work 的 `dsa_transfer.py` 函数体。
   - GitHub 上 11-23 之后的 LMCache 主仓库 dev。
4. **本文所有【设计草案】都没有运行过。** 5.5 节的流水解压装饰器是风险最大的部分。
5. **配置写法可能变**（5.4 节选"adapter 自带压缩"时）。
6. **插件已有的限制仍然存在**：同一台 `lmcache server` 只能二选一（插件，或 LMCache 主仓库自带的传输模块）；L1 / L2 里的对象没有布局标记。见 `kvshrink-upstream-pr-status.zh-CN.md` 第 5.10 节。

---

## 8. 用户的决定和还没定的事

### 8.1 用户 2026-12-02 已经决定的（不要再问）

| 事项 | 用户的决定（原话） | 对计划的影响 |
| --- | --- | --- |
| 流水解压靠什么实现 | "流水解压暂定动态装饰器" | 按 5.5 节做，不往 LMCache 主仓库提 PR。"暂定"表示以后可能改；用户没说改之前，按动态装饰器做 |
| 第一版要不要"QAT 压缩后放 SSD" | "不是必须的" | 第一版只做"QAT 压缩后放内存"（L2 adapter `dram`）。`fs` + 压缩不做，等 LMCache #6740（5.9 节） |
| `--enable-pressure-eviction` | "这个估计得做，你先写文档里面吧" | 按 5.8 节做（步骤 8） |

用户还说过（原话）："我们主要是想推 qat 这个硬件加速器"。

### 8.2 问用户问题的规矩

用户 2026-12-02 对上一个 AI 的提问方式很不满，原话：

- "你不可以直接这样问我问题的，我都不知道你这个在说什么，你至少要告诉我一致和不一致的优缺点是什么吧？你问的这四个问题都没有前因后果的，我很不喜欢"
- "没有前因后果直接冒出来"
- "跟你说话很费劲"

上一个 AI 犯的错：直接丢出"X 可以吗"这种一句话问题，问题里的类名、参数名、人名（`SerdeL2AdapterWrapper`、`--enable-pressure-eviction`、ECMGit）用户都不知道是什么。

每个要用户决定的问题必须按下面的顺序写全：

1. 背景：为什么会有这个问题。用大白话；第一次出现的类名、参数名、人名，先用一句话说清楚是什么。
2. 有哪些做法。
3. 每种做法的优点和缺点（表格，一行一种做法）。
4. 你的建议和理由。
5. 最后才是要用户回答的那一句话。

能不问就不问：8.3 节里标了"不用单独问"的事，放进方案的 before / after 里让用户一起看。

### 8.3 还没定的事

| 事 | 什么时候必须定 |
| --- | --- |
| 第 1 件事：`dram` 的配置写法 | 做步骤 5 之前。步骤 2、3、4 不受影响 |
| 第 2 件事：在哪个 LMCache 主仓库版本上开发 | 步骤 1 |
| 第 3 件事：代码写在哪个目录或分支 | 步骤 1 |
| 第 4 件事：要不要先把方案给同事 zxue2 看 | 开工前 |
| 第 5 件事：命名 | 不用单独问 |

#### 第 1 件事：`dram` 的配置写法

用户 2026-12-02 看过下面的背景和表格，没有回答。

背景：

- "配置写法"是启动 `lmcache server` 时命令行里 `--l2-adapter` 的内容。同事 PR 的写法：

  ```text
  --l2-adapter '{"type": "dram", "max_size_gb": 14, "serde": {"type": "accel_kv_compress", "backend": "iaxl", "num_groups": 16, "pipelined_load": true}}'
  ```

- LMCache 主仓库的规则：配置里只要有 `"serde"` 这一层，LMCache 主仓库就用自带的类 `SerdeL2AdapterWrapper` 来安排压缩和解压的流程（4.2 节）。
- 自带的 `SerdeL2AdapterWrapper` 有两个缺点：
  - 压缩数据要先放进 L1 里的临时缓冲区，再拷进 `dram`；取的时候反过来。多一次内存拷贝，每个正在存取的 chunk 在 L1 里占约 2 倍空间。
  - 一定等全部解压完才报告"加载完成"，做不了流水解压。
- 同事的 PR 为了去掉两个缺点，改了 LMCache 主仓库的 `SerdeL2AdapterWrapper` 217 行。我们不改 LMCache 主仓库，所以要换办法。

| 做法 | 配置写法 | 插件要做什么 | 优点 | 缺点 |
| --- | --- | --- | --- | --- |
| 用自带的 `SerdeL2AdapterWrapper`，不改（5.4 节"自带 wrapper"） | 和同事 PR 一致 | 不用做 | 最简单 | 多一次拷贝，L1 占用约 2 倍，没有流水解压 |
| 去掉 `"serde"` 这一层，`dram` 自己压缩和解压（5.4 节"adapter 自带压缩"） | 不一致：压缩参数直接写在 `dram` 里 | 在 `dram` 的代码里加压缩和解压 | 没有临时缓冲区，能做流水解压，不拷贝 LMCache 主仓库的文件 | 写法和同事 PR 的文档、示例不同 |
| 把同事 PR 版的 `serde_wrapper.py` 整个拷进插件，启动时替换自带的类（5.4 节"拷贝 wrapper"） | 一致 | 维护一份约 900 行的拷贝（估计值） | 写法一致，没有临时缓冲区，能做流水解压 | LMCache 主仓库以后修 `SerdeL2AdapterWrapper`，拷贝不会自动跟上；拷贝有 bug 会影响 LMCache 别的 serde |
| `dram` 自己压缩和解压，同时启动入口脚本把同事 PR 的写法自动翻译过去 | 一致 | `dram` 里加压缩和解压，再加一段翻译代码 | 写法一致，内部不拷贝 LMCache 主仓库的文件 | 报错信息里的配置和用户写的不一样，排查问题时容易困惑 |

不一致写法的例子：

```text
--l2-adapter '{"type": "dram", "max_size_gb": 14, "backend": "iaxl", "num_groups": 16, "pipelined_load": true}'
```

- "一致"的唯一价值：已经按同事 PR 的写法写好的启动脚本、文档不用改。
- 同事的 PR 还没合并，也没有任何 review。【未核实】有没有客户或同事已经在用同事 PR 的写法。
- 上一个 AI 的建议：步骤 4 先用自带的 `SerdeL2AdapterWrapper` 跑通，步骤 5 改成"`dram` 自己压缩和解压"（写法不一致）。
- 要用户回答的一句话：有没有人已经在用同事 PR 的写法？没有的话，写法不一致没有实际损失。
- 注意：流水解压（步骤 6）做不到"自带的 `SerdeL2AdapterWrapper`"上，所以这件事不定，步骤 5 和步骤 6 都不能开工。

#### 第 2 件事：在哪个 LMCache 主仓库版本上开发

背景：三份代码各自基于不同的 LMCache 主仓库版本，现在没有一个现成的环境能同时跑三份代码（第 6 节"基线的现状"）。

- 插件主线（11-11）需要同事的 native API PR（LMCache #5806，还没合并）。
- 同事的 KV 压缩 PR 基于 LMCache 主仓库 dev 11-11，不含 #5806。
- LMCache-Layerwise-dsa-work 跑在 LMCache 10-30 版上。

| 做法 | 优点 | 缺点 |
| --- | --- | --- |
| 先在本地的 LMCache 主仓库 dev（11-23）上只做 CPU 单元测试 | 不用 fetch，不用重编镜像；步骤 3、4、5、7、8 的单元测试不需要 GPU，也不需要插件的 native 代码 | 不能做带 vLLM 的端到端测试；流水解压和插件逐层 retrieve 的配合测不到 |
| LMCache 主仓库最新的 dev + #5806 最新的头，重新编镜像 | 是最终要交付的组合，能做端到端测试 | 要 `git fetch`、要建 worktree、要重编镜像（`layerwise-image-build.zh-CN.md`）；#5806 还没合并，内容还在变 |
| 现有镜像里的 LMCache 10-30 版 + 插件 11-01 版 | 镜像现成；LMCache-Layerwise-dsa-work 就跑在这一对版本上 | 插件主线（11-11）在 LMCache 10-30 版上 import 失败（`HANDOFF-prompt.zh-CN.md` 第 4 节）；【未核实】LMCache 10-30 版有没有 4.1 节的注册函数 |

- 上一个 AI 的建议：先用第一种做法做完 CPU 能测的步骤，到要做端到端测试时再换第二种做法。
- 要用户回答的一句话：同意先只做 CPU 单元测试吗？CPU 单元测试在哪个容器里跑？
- 【未核实】CPU 单元测试的环境怎么装：PR 的 `dram_l2_adapter.py` 要 import `lmcache.lmcache_native`（C++ 扩展），LMCache 主仓库的 `AGENTS.md` 写的 CPU-only 安装命令是 `NO_GPU_EXT=1 pip install -e . --no-build-isolation`。

#### 第 3 件事：代码写在哪个目录或分支

背景：用户的规矩是分支名由用户给，AI 不准自己建分支、起分支名。现在放插件代码的地方有两种。

| 做法 | 优点 | 缺点 |
| --- | --- | --- |
| 在插件仓库的本地 clone（`LMCache-Layerwise`，当前在 main）上新建分支 | 有 git 历史；以后能直接给插件仓库提 PR；基于插件主线，已经包含 11-10 的两个提交 | 要用户给分支名；现有的 DSA 测试脚本挂载的是 LMCache-Layerwise-dsa-work 目录，不是这个 clone |
| 新建一个不是 git 仓库的工作目录（像 LMCache-Layerwise-dsa-work） | 可以只读挂载进容器、覆盖容器里已安装的插件，现有的 DSA 测试脚本就是这样做的 | 没有历史；以后还要再合一次 |

- 上一个 AI 的建议：第一种做法。
- 要用户回答的一句话：分支叫什么名字？
- LMCache-Layerwise-dsa-work 什么时候合进来（步骤 9）：和别的步骤互不依赖，做步骤 9 之前再问。

#### 第 4 件事：要不要先把方案给同事 zxue2 看

背景：

- 同事 zxue2 是 KV 压缩 PR 的作者，也是插件仓库的维护者，插件仓库的 PR 最后要同事 review。
- 同事约 3 周前在 KV 压缩 PR 下面回复过 "Pls keep it. refactoring ongoing"。【原文：GitHub 页面】所以同事自己可能也在重构同一个 PR。
- IAXL 接口的问题（4.8 节）也要找同事定。

| 做法 | 优点 | 缺点 |
| --- | --- | --- |
| 开工前先把 5.1 节的表发给同事 | 避免和同事的重构重复或冲突 | 要等同事回复 |
| 做完再给同事 | 不用等 | 可能和同事正在做的重构撞车；做完的代码最后仍要同事 review |

- 上一个 AI 的建议：开工前先发。
- 要用户回答的一句话：由谁、什么时候告诉同事？

#### 第 5 件事：命名（不用单独问）

放进步骤 2、3、4 的方案里让用户一起看。上一个 AI 的建议值：

- 启动入口脚本：`lmcache_layerwise/cli.py`，命令 `lmcache-layerwise`。
- 新代码的目录：`lmcache_layerwise/v1/distributed/`。

---

## 9. 复查命令（都是只读）

```bash
cd /home/pese/qiuyu/lmcache-upstream

# 各仓库的版本
git -C LMCache --no-pager log -1 --format='%h %ad %s' --date=short pr-4264
git -C LMCache --no-pager log -1 --format='%h %ad %s' --date=short dev
git -C LMCache-Layerwise --no-pager log -1 --format='%h %ad %s' --date=short

# GitHub 上的最新提交（不改本地仓库）
git -C LMCache ls-remote origin refs/heads/dev refs/pull/4264/head refs/pull/5806/head
git -C LMCache-Layerwise ls-remote origin

# PR 的文件清单和某个文件的改动
BASE=$(git -C LMCache merge-base pr-4264 dev)
git -C LMCache --no-pager diff --stat=200 $BASE pr-4264
git -C LMCache --no-pager diff $BASE pr-4264 -- lmcache/v1/distributed/l2_adapters/serde_wrapper.py
git -C LMCache --no-pager show pr-4264:docs/design/v1/distributed/compress_adapters/accel_kv_compress.md

# LMCache-Layerwise-dsa-work 和插件的差别
diff -rq --exclude=build --exclude='*.so' --exclude=__pycache__ --exclude=.git --exclude='*.egg-info' LMCache-Layerwise-1101 LMCache-Layerwise-dsa-work
diff -rq --exclude=build --exclude='*.so' --exclude=__pycache__ --exclude=.git --exclude='*.egg-info' LMCache-Layerwise LMCache-Layerwise-dsa-work

# 插件主线对 PR 的依赖
grep -rn "pending_fill\|reads_filling_objects" LMCache-Layerwise/lmcache_layerwise LMCache-Layerwise/tests

# IAXL 导出的压缩接口
grep -rn "zip_compress_into\|zip_decompress_into\|zip_max_block_size\|\"compress_tensors\"\|\"decompress_tensors\"" /home/pese/qiuyu/intel-accel-for-llm-1119/iaxl
```
