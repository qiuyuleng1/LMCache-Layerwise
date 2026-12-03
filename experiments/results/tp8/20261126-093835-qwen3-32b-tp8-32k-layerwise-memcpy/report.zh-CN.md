# Qwen3-32B TP8、32k 文档、KV 全部在 CPU 内存命中时的 TTFT 对比

运行时间：2026-11-26 10:10–10:42 UTC（北京时间 18:10–18:42）。
本目录下 `summary.md` 由 `bench_layerwise_memcpy_tp8_summary.py` 自动生成；本文件在 `summary.md` 的基础上补充了实验说明、每列含义、命中核实、服务端耗时的样本数和平均值。

---

## 1. 实验说明

- **要回答的问题**：Qwen3-32B 用 8 张 GPU 做 tensor parallel（TP=8），32k token 长文档的 KV 已经全部存在 CPU 内存里时，几种"把 KV 从 CPU 内存搬回 GPU"的方式，首 token 时间（TTFT）各是多少。
- **跑的程序**：
  - 真实的 vLLM 0.33 服务，8 张 GPU，`--no-enable-prefix-caching`（关掉 GPU 侧前缀缓存，所以每个命中都来自 CPU 内存里的缓存），`--gpu-memory-utilization 0.9`，`--max-model-len 36000`。
  - LMCache 的 3 种方法：LMCache server 的 L1 内存 280 GB，chunk size 256 token。`lmcache-layerwise-b4` 和 `lmcache-layerwise-b1` 开着 `LMCACHE_LAYERWISE_DEBUG=1`，服务端耗时日志靠这个开关输出。
  - KVShrink：DDR 池 280 GB，scratch 池 64 GB，DSA 经 GDRCopy 拷贝（`IAXL_DSA_GD_ENABLE=1`），所有压缩关闭。
  - 发请求的程序：`lmcache bench engine --workload long-doc-qa`，24 篇文档，每篇 32,000 token，`--seed 42`。每个请求 = 一篇文档 + 一个问题。每个请求输出 128 个 token（`lmcache-layerwise-b4` 并发 1 的 `bench_summary.json`：24 个请求共输出 3072 个 token）。
- **一次 bench 运行**（一种方法、一个并发数）分两步：
  1. 预热：24 篇文档各发一次，把 KV 存进 CPU 内存里的缓存。
  2. 正式测量：每篇文档再发 `queries_per_doc` 次，同时在途的请求数保持为并发数。

  | 并发数 | `queries_per_doc` | 正式请求数 |
  |---|---|---|
  | 1 | 1 | 24 |
  | 8 | 2 | 48 |
  | 16 | 2 | 48 |
  | 32 | 3 | 72 |
  | 48 | 4 | 96 |

  结果表只统计正式测量的请求，预热请求不计入。
- **变量**：方法（4 种，其中 `lmcache-layerwise-b1` 没有数据）× 并发数（1、8、16、32、48）。每种组合只跑 1 次。
- **`lmcache-layerwise-b1` 为什么没有数据**：测试脚本 `bench_layerwise_memcpy_tp8.sh` 的 `stop_lmcache` 函数在 `lmcache-layerwise-b4` 测完后执行 `docker rm -f`，LMCache server 容器过了 23 秒才真正退出，脚本没等它退出就启动 `lmcache-layerwise-b1`，新容器和旧容器同名，Docker 报 `Conflict. The container name "/qwen3-32b-tp8-lmcache-server" is already in use`。脚本已于 11-27 修改，`lmcache-layerwise-b1` 还没补跑。
- **本实验不能说明的**：
  - 没有检查输出内容是否正确（没有逐字节比较命中前后的输出）。
  - 每种组合只跑 1 次，没有重复，不知道同一组合两次运行之间的波动有多大。
  - 每种方法开始前，脚本检查过 8 张 GPU 显存都低于 1 GB；测试期间 CPU 和 DSA 上有没有别人的程序，没有检查。

---

## 2. 结果主表（表头与 `summary.md` 一致）

| method | chunk size（token） | layer-wise/chunk-wise | batch_layers | concurrency | 拷贝方式 | 有无压缩 | 命中请求数（个） | 平均 TTFT（ms）（vllm默认thinking打开） | P50 TTFT（ms） | P95 TTFT（ms） | 服务端 retrieve 中位数（ms） | 服务端入队总耗时中位数（ms） | C++ native 提交耗时中位数（ms） | vLLM 等层阻塞耗时中位数（ms） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| lmcache-layerwise-b4 | 256 | layer-wise | 4 | 1 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 24 | 230.72 | 229.90 | 234.98 | 47.00 | 25.27 | 16.12 | 48.34 |
| lmcache-layerwise-b4 | 256 | layer-wise | 4 | 8 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 48 | 642.65 | 707.47 | 1017.97 | 52.00 | 42.13 | 16.94 | 58.40 |
| lmcache-layerwise-b4 | 256 | layer-wise | 4 | 16 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 48 | 1129.16 | 1112.08 | 1629.72 | 51.00 | 42.83 | 16.98 | 56.68 |
| lmcache-layerwise-b4 | 256 | layer-wise | 4 | 32 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 72 | 2034.00 | 2736.17 | 3336.34 | 56.00 | 49.17 | 16.78 | 59.94 |
| lmcache-layerwise-b4 | 256 | layer-wise | 4 | 48 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 96 | 2784.26 | 2785.06 | 4811.58 | 55.50 | 49.39 | 16.73 | 59.93 |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 1 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 缺失 |  |  |  |  |  |  |  |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 8 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 缺失 |  |  |  |  |  |  |  |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 16 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 缺失 |  |  |  |  |  |  |  |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 32 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 缺失 |  |  |  |  |  |  |  |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 48 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 缺失 |  |  |  |  |  |  |  |
| lmcache-perchunk | 256 | chunk-wise | 不适用 | 1 | lmcache `direct` 路径（`cudaMemcpyBatchAsync`） | 无压缩 | 24 | 1041.03 | 1048.63 | 1081.64 | 828.50 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk | 256 | chunk-wise | 不适用 | 8 | lmcache `direct` 路径（`cudaMemcpyBatchAsync`） | 无压缩 | 48 | 4372.46 | 4545.13 | 6840.83 | 786.00 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk | 256 | chunk-wise | 不适用 | 16 | lmcache `direct` 路径（`cudaMemcpyBatchAsync`） | 无压缩 | 48 | 10675.58 | 11382.64 | 15227.90 | 762.00 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk | 256 | chunk-wise | 不适用 | 32 | lmcache `direct` 路径（`cudaMemcpyBatchAsync`） | 无压缩 | 72 | 25584.06 | 27609.52 | 36059.78 | 838.00 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk | 256 | chunk-wise | 不适用 | 48 | lmcache `direct` 路径（`cudaMemcpyBatchAsync`） | 无压缩 | 96 | 36426.37 | 39883.98 | 51177.98 | 815.00 | 不适用 | 不适用 | 不适用 |
| kvshrink-nozip-dsa | 16 | layer-wise | 1 | 1 | Intel DSA（经 GDRCopy） | 无压缩 | 24 | 184.48 | 181.46 | 196.98 | 不适用 | 不适用 | 不适用 | 不适用 |
| kvshrink-nozip-dsa | 16 | layer-wise | 1 | 8 | Intel DSA（经 GDRCopy） | 无压缩 | 48 | 469.41 | 443.90 | 878.47 | 不适用 | 不适用 | 不适用 | 不适用 |
| kvshrink-nozip-dsa | 16 | layer-wise | 1 | 16 | Intel DSA（经 GDRCopy） | 无压缩 | 48 | 886.40 | 644.49 | 1964.95 | 不适用 | 不适用 | 不适用 | 不适用 |
| kvshrink-nozip-dsa | 16 | layer-wise | 1 | 32 | Intel DSA（经 GDRCopy） | 无压缩 | 72 | 1565.83 | 1049.66 | 4202.68 | 不适用 | 不适用 | 不适用 | 不适用 |
| kvshrink-nozip-dsa | 16 | layer-wise | 1 | 48 | Intel DSA（经 GDRCopy） | 无压缩 | 96 | 2311.83 | 1589.53 | 6260.99 | 不适用 | 不适用 | 不适用 | 不适用 |

### 结果主表每列的含义

- **method**：方法名。
  - `lmcache-layerwise-b4`：LMCache 按层取 KV，每批搬 4 层。
  - `lmcache-layerwise-b1`：LMCache 按层取 KV，每批搬 1 层。
  - `lmcache-perchunk`：LMCache 原有方式，先把整个请求的 KV 全部搬到 GPU，再开始计算。
  - `kvshrink-nozip-dsa`：KVShrink 按层取 KV，DSA 搬运，不压缩。
- **chunk size（token）**：缓存存取的最小单位，多少个 token 的 KV 存成一块。LMCache 是 256；KVShrink 是 16（等于 vLLM 的 block size）。
- **layer-wise/chunk-wise**：layer-wise = GPU 算第 i 层时，后面几层的 KV 还在搬；chunk-wise = KV 全部搬完才开始算。
- **batch_layers**：layer-wise 方式每批搬几层。
- **concurrency**：同时在途的请求数（`lmcache bench` 参数 `--ldqa-num-inflight-requests`）。
- **拷贝方式**：
  - lmcache `kernel` 路径：先用 `cudaMemcpyAsync` 拷到 GPU 上的一块临时区，再用一个 GPU kernel 把数据分散写进 vLLM 的 KV block。
  - lmcache `direct` 路径：用 `cudaMemcpyBatchAsync` 一次提交多段拷贝，直接写进 vLLM 的 KV block。
  - Intel DSA（经 GDRCopy）：CPU 上的 DSA 引擎通过 GDRCopy 映射的显存地址，直接写进显存。
- **有无压缩**：KV 存在 CPU 内存时是否压缩。本次全部不压缩。
- **命中请求数（个）**：正式测量中成功完成的请求数，从 `inflight*/bench_results.csv` 的 `successful` 列数出来。**`bench_layerwise_memcpy_tp8_summary.py` 只数成功请求，这一列本身不能证明命中**；命中情况见第 3 节，用 vLLM 计数器单独核实。
- **平均 / P50 / P95 TTFT（ms）**：TTFT = 请求发出到收到第一个输出 token 的时间。对一次 bench 运行里所有正式请求分别取平均值、中位数、95 分位（线性插值）。样本数等于"命中请求数（个）"列。
- **服务端 retrieve 中位数（ms）**：`lmcache_server.log` 里每行 `Retrieved N tokens in X seconds` 的 X，只取本次 bench 运行时间段（第一个正式请求发出到最后一个正式请求结束）内的行，取中位数。
- **服务端入队总耗时中位数（ms）**：`lmcache_server.log` 里每行 `layerwise[group …]: … enqueued in X ms (Y ms in the native executor)` 的 X，取中位数。
- **C++ native 提交耗时中位数（ms）**：同一行日志括号里的 Y，取中位数。
- **vLLM 等层阻塞耗时中位数（ms）**：`vllm.log` 里每行 `layerwise-wait: … blocked for X ms` 的 X，即 vLLM 算到某层时这层 KV 还没到、停下来等的时间，取中位数。
- **不适用**：该方法没有这个步骤。`lmcache-perchunk` 不按层取 KV，没有 `enqueued` 和 `layerwise-wait` 日志；`kvshrink-nozip-dsa` 不经过 LMCache server，没有 `Retrieved` 日志。

---

## 3. 命中核实（实测）

测试脚本在每次 bench 运行结束后，把 vLLM `/metrics` 里的以下计数器存进 `metrics-after-inflight*.txt`：

- `vllm:external_prefix_cache_queries_total`：vLLM 向外部缓存（LMCache 或 KVShrink 的 connector）查询的 token 总数。
- `vllm:external_prefix_cache_hits_total`：外部缓存回答"有"的 token 总数。

表中数字 = 本次 bench 运行结束时的计数 − 上一次 bench 运行结束时的计数，包含预热和正式测量两步。

| 并发数 | 请求数（预热 + 正式） | 查询 token 数 | 命中 token 数（`lmcache-layerwise-b4`、`lmcache-perchunk`） | 命中 token 数（`kvshrink-nozip-dsa`） |
|---|---|---|---|---|
| 1 | 24 + 24 | 1,536,388 | 761,856 | 767,616 |
| 8 | 24 + 48 | 2,304,738 | 2,304,000 | 2,304,000 |
| 16 | 24 + 48 | 2,304,738 | 2,304,000 | 2,304,000 |
| 32 | 24 + 72 | 3,073,088 | 3,072,000 | 3,072,000 |
| 48 | 24 + 96 | 3,841,390 | 3,840,000 | 3,840,000 |

- 并发 1 是每种方法服务启动后的第一次 bench 运行，预热的 24 个请求第一次见到这些文档，不可能命中，所以命中 token 全部来自正式测量的 24 个请求：占正式请求输入 token（768,326）的 99.2%（LMCache 两种方法）和 99.9%（KVShrink）。
- 并发 8 及以上：文档已在缓存里，预热请求和正式请求都命中，命中 token 占查询 token 的约 99.97%。没命中的部分是问题文本，以及最后不满一个 chunk（LMCache 256 token、KVShrink 16 token）的尾部。
- `vllm:prefix_cache_queries_total` 和 `vllm:prefix_cache_hits_total`（GPU 侧前缀缓存）在所有 bench 运行中都是 0，GPU 侧前缀缓存确实关闭。
- "预热 24 个请求"是推断：查询 token 数 ÷ 每个请求约 32,010 token = 24 + 正式请求数。

---

## 4. 服务端耗时：样本数、平均值、中位数（实测）

计算方法与第 2 节相同（同样的日志行、同样的时间段），只是增加样本数和平均值。

| method | concurrency | 样本数（retrieve 行数 / layerwise-wait 行数） | 服务端 retrieve 平均 / 中位（ms） | 服务端入队总耗时 平均 / 中位（ms） | C++ native 提交耗时 平均 / 中位（ms） | vLLM 等层阻塞耗时 平均 / 中位（ms） |
|---|---|---|---|---|---|---|
| lmcache-layerwise-b4 | 1 | 192 / 192 | 44.40 / 47.00 | 28.22 / 25.27 | 17.10 / 16.12 | 51.17 / 48.34 |
| lmcache-layerwise-b4 | 8 | 387 / 392 | 57.56 / 52.00 | 46.85 / 42.13 | 18.70 / 16.94 | 63.94 / 58.40 |
| lmcache-layerwise-b4 | 16 | 386 / 392 | 57.85 / 51.00 | 46.99 / 42.83 | 18.40 / 16.98 | 64.81 / 56.68 |
| lmcache-layerwise-b4 | 32 | 579 / 584 | 62.45 / 56.00 | 54.65 / 49.17 | 18.93 / 16.78 | 68.60 / 59.94 |
| lmcache-layerwise-b4 | 48 | 770 / 776 | 72.03 / 55.50 | 65.57 / 49.39 | 26.12 / 16.73 | 75.70 / 59.93 |
| lmcache-perchunk | 1 | 192 / 不适用 | 750.59 / 828.50 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk | 8 | 385 / 不适用 | 736.81 / 786.00 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk | 16 | 386 / 不适用 | 709.43 / 762.00 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk | 32 | 577 / 不适用 | 785.91 / 838.00 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk | 48 | 772 / 不适用 | 770.29 / 815.00 | 不适用 | 不适用 | 不适用 |

- **样本数**：本次 bench 运行时间段内匹配到的日志行数。`Retrieved`、`enqueued` 两种日志行数相同，所以 retrieve、入队、native 三列共用第一个数。
- 样本数约等于正式请求数 × 8（8 张 GPU），推断每行日志对应"一个请求在一张 GPU 上"的一次操作；没有读源码确认。比正式请求数 × 8 多出的几行，推断来自时间段结束处多留的 0.5 秒。

---

## 5. 从数字直接能看到的（实测）

- 并发 1，平均 TTFT：`kvshrink-nozip-dsa` 184 ms < `lmcache-layerwise-b4` 231 ms < `lmcache-perchunk` 1041 ms。
- 并发 48：
  - `kvshrink-nozip-dsa`：平均 2312 ms，P50 1590 ms，P95 6261 ms。
  - `lmcache-layerwise-b4`：平均 2784 ms，P50 2785 ms，P95 4812 ms。
  - `lmcache-perchunk`：平均 36426 ms。
- 并发 16 起，`kvshrink-nozip-dsa` 的平均 TTFT 和 P50 TTFT 低于 `lmcache-layerwise-b4`，但 P95 TTFT 高于 `lmcache-layerwise-b4`（并发 48：6261 ms 对 4812 ms）。
- `lmcache-perchunk` 的服务端 retrieve 中位数在 762–838 ms，不随并发数变化；`lmcache-layerwise-b4` 在 47–56 ms。
