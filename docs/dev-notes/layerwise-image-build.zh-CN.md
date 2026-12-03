# LMCache-Layerwise 插件镜像编译记录

更新时间：2026-11-26。第 1 ~ 7 节用功能和日期说明，commit 号只放在括号里；查找过程的细节（大量 commit 号）放在最后的附录。

## 1. 现在的状态

- 目的：编一个 docker 镜像，镜像里的 LMCache 和同事 zxue2（Zhan Xue）写的 LMCache-Layerwise 插件（按层取 KV）互相配套，然后用 Qwen3-32B 小规模试跑。
- 镜像已编好（2026-11-25 09:19），编完后的导入检查通过：插件能在镜像里的 LMCache 上正常加载。
- 镜像名：

```text
qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101
```

| 镜像里的组件 | 版本 | 说明 |
|---|---|---|
| vLLM | 0.33.0 | 底座是 vLLM 官方镜像 `vllm/vllm-openai:v0.33.0`，torch 2.14.0+cu130 |
| LMCache | 同事"插件接口"PR 在 10-30 推送的版本（LMCache 仓库 commit `f7a4efb`） | 基于 10-30 的 LMCache，加上同事给插件用的 LMCache 接口。wheel 里记的版本号是 `0.5.7.dev0+pr5806.gf7a4efb3`，只编了 sm_120（RTX 6000D） |
| 插件 | 插件仓库 11-01 的版本（插件仓库 commit `f00e7fc`） | 包名 `lmcache-layerwise` 0.1.0.dev0 |

镜像名各段：`v0.33.0` = vLLM 版本；`lmcache-f7a4efb-1030` = LMCache 仓库 commit 和日期；`layerwise-f00e7fc-1101` = 插件仓库 commit 和日期。

编完后的导入检查输出（编译日志 `layerwise-image/logs/build-20261125-091443.log` 最后几行）：

```text
vllm 0.33.0 lmcache 0.5.7.dev0+pr5806.gf7a4efb3 lmcache-layerwise 0.1.0.dev0 torch 2.14.0+cu130
lmcache.get_include(): /usr/local/lib/python3.12/dist-packages/lmcache/include ['cuda', 'engine_kv_format.h', 'kv_transfer_plan_types.h', 'kv_transfer_types.h']
lmcache.cuda_ops._ext_api: PyCapsule
lmcache_layerwise._C: lmcache_layerwise._C
import OK
```

- 小规模试跑与 benchmark 现状（2026-11-25 ~ 11-26，详见第 7 节）：
  - 第一次试跑（11-25）vLLM 启动失败：插件 11-01 版本的注册函数不认识 LMCache 10-30 版本多传的参数 `lmcache_chunk_tokens`。照抄同事插件 11-10 的写法补了 2 行，重编出带 `-chunkfix` 后缀的镜像（下面的镜像名）。
  - 补丁后初次试跑（11-25）命中后输出乱码（大段 `000…`）。11-26 已查明乱码原因是配置问题，不是插件 bug：`lmcache server` 默认只有 1 个 GPU 工作线程，TP2 下两张卡共用该线程触发了插件 `upload_object_ptrs` 里 `thread_local` CUDA event 的跨卡错误（详见第 7.8 节）。
  - 给 `lmcache server` 加上 `--max-gpu-workers 2`（不小于 TP 卡数）后，TP2 试跑命中输出与按 chunk 取完全一致（零乱码），Qwen3-32B TP2 的 issue #5729 TTFT benchmark 也已完成（详见 `lmcache-tech-qa.zh-CN.md` 第 11 节）。
- 当前使用的镜像（插件带上述 2 行补丁）：

```text
qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix
```

- 未补丁的镜像 `qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101` 还在，里面的插件在 vLLM 启动时报错，已无用，是否删除待用户决定。
- 第一次编失败的镜像 `vllm-openai-lmcache:v0.33.0-lmcache0.5.7-layerwise` 已按用户要求删除。

## 2. 为什么不用插件仓库的最新代码

- 插件最新代码（11-11）是同事 11-10、11-11 在他自己电脑上的一份 LMCache 上写的。
- LMCache 在 11-10 到 11-12 之间，把插件要用的几个文件挪了位置；同事后来把 GitHub 上的 LMCache PR 都更新到了挪完之后的 LMCache 上，插件代码没跟着改。
- 插件最新代码还要用同事另一个"KV 压缩"PR（未合并）里的一个文件。
- 结果：GitHub 上找不到任何一份 LMCache 能让插件最新代码直接加载；同事本地那份 LMCache 没上传，本机（h8263-6000d）用 root 查过也没留下。
- 所以退回到插件 11-01 的版本，并找到与插件 11-01 版本同时期、接口对得上的 LMCache（同事"插件接口"PR 在 10-30 推送的版本）。

## 3. 插件 11-01 版本比插件最新代码少了什么

依据：插件仓库每一次提交的说明和改动文件，逐个看过。

| 插件最新代码多出来的改动 | 是新功能，还是跟着 LMCache 改写法 | 对"只测按层取 KV、不压缩"的影响 |
|---|---|---|
| 边解压边拷贝：KV 压缩存放时，取 KV 不用等整块解压完，先解压好的几层先拷进 GPU（插件 11-11，commit `5ca9f1b`） | 新功能，唯一的一个 | 没有影响：只有同时装了同事的"KV 压缩"PR 才生效 |
| 跟着 LMCache 11-10 挪文件位置改 import，并跟着 LMCache 的接口改动多传两个参数、去掉一处解锁（插件 11-10，commit `36c4cfd`） | 跟着改写法 | 没有影响：镜像里的 LMCache 是 10-30 的，文件还在旧位置 |

插件 11-01 版本已经包含：按层排列存储、按层批次读取、跨进程逐层就绪信号（IPC event + frame），以及适配合并后的"插件接入 LMCache 的写法"。

## 4. 怎么确认两个版本配得上

1. 插件 Python 代码里从 LMCache 导入的东西共 52 处，全部在 10-30 的 LMCache 里找到。检查脚本 `layerwise-image/check_plugin_imports.py`（静态解析，不运行代码）；先拿第一次编失败的那一对版本验证过脚本，脚本查出 10 处问题，正好就是第一次加载失败的地方。
2. 插件改写的 LMCache 接口共 8 个（例如"插件模块替换 LMCache 自带模块""给 vLLM 端换 worker adapter"），都在。
3. 插件 C++ 代码用到的 LMCache 函数和类型共 6 个，都在。
4. 镜像编完后在 GPU 上导入检查通过（第 1 节的输出）。

这套核对的漏洞：只查"名字存不存在"，不查函数参数对不对得上。第一次试跑漏掉的 `lmcache_chunk_tokens` 正是参数不匹配（第 7.1 节）。

## 5. 和 issue #5729 测试组合的差别

| 组件 | issue #5729 里同事测的 | 本镜像 |
|---|---|---|
| 插件 | 插件 10-19 的版本（commit `3b2f448`） | 插件 11-01 的版本：功能相同，只多了跟着 LMCache 合并后写法的适配 |
| LMCache | 10-16 的 LMCache（commit `d75ab6f`）+ 同事 4 个插件接口 PR 当时的版本 | 10-30 的 LMCache + 同事"插件接口"PR 10-30 的版本。多了这两周里别人合进 LMCache 的改动，性能数字可能略有不同 |
| vLLM | issue 没写 | 0.33.0 |

插件 10-19 的版本配不上任何能拿到的 LMCache：插件 10-19 版本用的是同事 PR 合并前的旧接入写法，而同事 PR 当时的版本后来被同事覆盖更新，找不全（附录 C）。

## 6. 涉及的两个仓库和脚本

| 简称 | 地址 | 内容 |
|---|---|---|
| LMCache 主仓库 | github.com/LMCache/LMCache | LMCache 本体。zxue2 的 PR #5803、#5805、#5806、#5807、#6197、#4264 都提在 LMCache 主仓库 |
| 插件仓库 | github.com/LMCache/LMCache-Layerwise | zxue2 写的按层取 KV 的插件 `lmcache_layerwise`（Python 包 + C++ 扩展 `_C`） |

镜像由三部分叠成：vLLM 官方镜像 `vllm/vllm-openai:v0.33.0` 做底，装 LMCache 主仓库编出的 wheel，再装插件仓库编出的包。

脚本目录：

```text
/home/pese/qiuyu/lmcache-upstream/layerwise-image/
```

| 文件 | 作用 |
|---|---|
| `Dockerfile.vllm-0.33.0-layerwise` | 在 vLLM 0.33.0 镜像里编 LMCache wheel（`CUDA_ARCH=12.0`）和插件 |
| `build_layerwise_image.sh` | `git archive` 两个仓库的源码，`docker build`，然后在 GPU 上做导入检查 |
| `run_layerwise_pilot.sh` | Qwen3-32B TP2 小规模试跑，检查输出乱码；默认按层取（插件），`MODE=perchunk` 改用 LMCache 自带的按 chunk 取 |
| `build_and_pilot.sh` | 先编镜像，成功后自动试跑；日志在 `logs/` |
| `check_plugin_imports.py` | 静态检查插件里每一处 `from lmcache... import` 在某份 LMCache 源码里是否存在 |
| `bench_scatter_kernel.py` | 测 LMCache 分散写 kernel 的耗时（已写好，还没跑） |

本镜像用的两份源码目录（git worktree）：

```text
LMCache: /home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030     (LMCache 仓库 commit f7a4efb，10-30)
插件:    /home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-1101  (插件仓库 commit f00e7fc，11-01)
```

只编镜像（不试跑）的命令，用户 11-25 09:14 就是这样启动的：

```text
cd /home/pese/qiuyu/lmcache-upstream/layerwise-image
bash build_layerwise_image.sh 2>&1 | tee logs/build-<时间>.log
```

## 7. 小规模试跑结果（2026-11-25）

### 7.1 第一次试跑：vLLM 启动失败（09:24）

- 现象：vLLM 启动到"向 LMCache 注册 KV 显存"这一步报错退出：

```text
TypeError: LayerwiseTransferContext.register() got an unexpected keyword argument 'lmcache_chunk_tokens'
```

- 原因：LMCache 10-30 版本调用插件的注册函数时，多传了参数 `lmcache_chunk_tokens`（一个 chunk 有多少 token），插件 11-01 版本的注册函数没有这个参数。同事在插件 11-10 的提交里修过这一处，提交说明原文："Accept and forward register()'s lmcache_chunk_tokens, which LMCache's adapter now always passes"。
- 修法（用户同意）：在插件 11-01 版本上只补 2 行，照抄同事 11-10 的写法：注册函数加参数 `lmcache_chunk_tokens: int | None = None`，再原样转给 LMCache 的注册函数。补之前核对过：LMCache 10-30 版本的注册函数里，该参数正好排在 `engine_type` 之后。
- 同一次 11-10 提交里另外 3 处改动（import 位置、解锁函数、fd channel 路径），10-30 的 LMCache 都不需要，已逐条查过。
- 补丁在本机插件目录 `/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-1101` 做了一次本地提交（插件仓库 commit `8675b2f`，没有推送），因为编译脚本只打包已提交的代码。
- 重编时 LMCache 那一层直接复用缓存，只重编插件那一层（约 1 分钟），得到 `-chunkfix` 镜像。

### 7.2 试跑做了什么

- 两个容器，都用 GPU 0、1：
  - `lmcache server`：L1 60 GB，LRU 淘汰；
  - `vllm serve`：Qwen3-32B，TP2，`--no-enable-prefix-caching`（关掉 vLLM 自己的前缀缓存，KV 只能从 LMCache 来），`kv_load_failure_policy` 设为 `recompute`。
- 两种模式：
  - 按层取（插件）：`lmcache server` 加载插件 server module，`batch_layers` 4；vLLM 用插件的 `LMCacheLayerwiseMPConnector`。
  - 按 chunk 取（LMCache 自带）：不加载插件；vLLM 用 LMCache 原有的 `LMCacheMPConnector`。命令 `MODE=perchunk bash run_layerwise_pilot.sh`。
- 请求（`client_check.py`）：3 篇文档（LMCache 自带文档的文字，每篇约 1 万 token），每篇发两次：
  - 第一次没有缓存，完整计算，KV 存进 LMCache；
  - 中间调用 vLLM 的 `reset_prefix_cache`；
  - 第二次从 LMCache 命中。
  - 两次都是 temperature 0、`max_tokens` 400、`enable_thinking` false。

### 7.3 结果

| 文档 | 按 chunk 取（不用插件）：命中后与首次输出相同的开头长度 | 按层取（插件）：命中后与首次输出相同的开头长度 |
|---|---|---|
| doc0（9,613 token） | 1610 字符，整段完全相同 | 0 字符，输出 `' List:1000000…'` |
| doc1（10,334 token） | 前 1190 字符相同 | 0 字符，输出 `' 000000…'` |
| doc2（9,564 token） | 前 392 字符相同 | 0 字符，输出 `' Frequently … localhost:8000000…'` |
| 第二次的 LMCache 命中 | 29,184 / 29,511 token（98.9%） | 29,184 / 29,511 token（98.9%） |
| 第二次单个请求总耗时（含生成 400 token） | 12.0 ~ 12.2 秒（第一次 14.5 ~ 14.8 秒） | 15.4 ~ 15.8 秒（输出是乱的，耗时没有参考意义） |

列说明：

- "与首次输出相同的开头长度"：第二次（命中）的输出和第一次（完整计算）的输出，从头开始有多少个字符完全一样。
- 按 chunk 取的 doc1、doc2 在几百、上千字符之后开始不同，后面仍是通顺的正常文字。原因是"从缓存取 KV"和"完整计算"数值上有极小差别，temperature 0 下也会在某处选出不同的词，属于正常现象。
- 按层取第 1 个字符就不同，而且是大段重复的 `0`，说明取回给 vLLM 的 KV 是错的。

插件路径确实生效（`LMCACHE_LAYERWISE_DEBUG=1` 的日志）：

- `lmcache server` 日志：`layerwise[group 0]: 37 object(s) in 16 batch(es) of up to 4 depth(s), 16 launch(es) over 16 pass(es)`，即一次读取分 16 批、每批 4 层。
- vLLM 日志：`layerwise-wait: 128 call(s), 32 stream wait(s) ... 16 frame(s) for 64 KV cache(s)`，即 vLLM 按批等待。

### 7.4 结论

- 实测：LMCache 10-30 版本 + vLLM 0.33.0 用 LMCache 自带的按 chunk 取，命中后输出正常；问题只出在插件的按层取这条路径。
- 和 issue #5729 的对比：同事在 issue #5729 里用他的版本组合（插件 10-19 版本 + 10-16 的 LMCache + 同事 4 个插件接口 PR 当时的版本）测了 GSM8K，准确率没有问题：

| 模型 | 只用 vLLM | LMCache 按 chunk 取 | 插件按层取 |
|---|---|---|---|
| Qwen3-32B（5-shot，256 token） | 0.635 / 0.640 | 0.645 / 0.630 | 0.620 / 0.625 |
| DeepSeek-V4-Flash（16-shot，512 token） | 0.970 / 0.960 | 0.955 / 0.965 | 加 `--separate-object-groups`：0.965 / 0.955；不加：0.980 / 0.960 |

  每格两个数是两次运行的准确率（200 道题）；同事写明差异都在随机波动范围内（约 ±3 个百分点）。issue 没写 GSM8K 测试时 LMCache 命中了多少，也没写 vLLM 版本。
- 11-25 曾推断乱码来自本机拼出的版本组合；11-26 已证伪并定位为服务端线程数配置问题：TP2 下 `lmcache server` 未设置 `--max-gpu-workers 2` 导致跨卡 CUDA event 报错（详见第 7.8 节）。加上该参数后，同一 `-chunkfix` 镜像的按层取输出与按 chunk 取完全一致。

### 7.5 检查脚本的误报

- 试跑脚本在 `client_check.py` 之外新加了一项检查：输出里有连续 30 个以上相同字符就标 `REPEATED-CHAR`，结果写在结果目录的 `outputs_preview.txt`。
- 这项检查把按 chunk 取 doc2 的第一次输出误标成了 `REPEATED-CHAR`：实际是模型输出的代码块里有一串对齐用的空格（`Health:                OK`），属于正常内容。之后要改成不计空白字符。

### 7.6 排查结论与后续进展（11-26 更新）

- 11-25 曾计划在修好乱码前暂停 benchmark。11-26 通过第 7.8 节的两卡对照排查已确认乱码由 `--max-gpu-workers` 默认为 1 引起，不需要修改插件或镜像代码。
- 加上 `--max-gpu-workers 2` 后，Qwen3-32B TP2 的按层取试跑和 issue #5729 TTFT benchmark 已全部跑通。

### 7.7 结果目录

```text
第一次试跑（vLLM 启动失败）:   /home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261125-092448-pilot-qwen3-32b-tp2-batch4
按层取（插件，-chunkfix 镜像）: /home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261125-093312-pilot-qwen3-32b-tp2-batch4
按 chunk 取（不用插件）:        /home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261125-094242-pilot-qwen3-32b-tp2-perchunk
```

每个结果目录里：`client.log`（请求与对比结果）、`requests/`（每个请求的原始请求和回复）、`vllm.log`、`lmcache_server.log`、`layerwise_evidence.txt`、`run_info.txt`；按 chunk 取的目录里另有 `outputs_preview.txt`。

### 7.8 乱码的原因：多卡时 `lmcache server` 只有 1 个线程（配置问题，2026-11-26 查清）

用户的定性：这不算 bug，是之前没搞清楚的配置问题。**多卡跑插件时，`lmcache server` 必须加 `--max-gpu-workers N`，N 不小于 TP 卡数。**

- `lmcache server` 是一个进程，同时服务所有 rank；存取由进程里的 GPU 线程池处理，线程数 = `--max-gpu-workers`（没设时取 `--max-workers`，默认 1）。默认 1 个线程时，两个 rank 共用这一个线程（服务端日志 "with 1 worker slots"、"wrapped onto worker slot 0"）。
- 插件 C++ 函数 `upload_object_ptrs`（`csrc/layerwise_ops.cu`）里有 4 个"每个线程一份"的 CUDA event（`static thread_local`），在该线程第一次使用时创建在当时那张卡上，之后不重建。一次 kernel 超过 4 个 object 时才走这个函数。
- 一个线程先给卡 0 读取（event 建在卡 0），再给卡 1 读取时把卡 0 的 event 插进卡 1 的 stream，CUDA 报错 `invalid resource handle ... event did not come from expected device context`；卡 1 的读取失败，vLLM 重算，输出乱码。
- 实测对照：

| 试跑 | 服务端线程数 | CUDA 报错次数 | 命中后与首次输出相同的开头长度（doc0 / doc1 / doc2） |
|---|---|---|---|
| TP2，默认参数（11-25） | 1（两个 rank 共用） | 3 | 0 / 0 / 0（乱码） |
| TP2，`--max-gpu-workers 2`（11-26，E4） | 2 | 0 | 1610 / 1190 / 392（与按 chunk 取相同） |
| TP1 单卡（11-26） | 1 | 0 | 1468 / 408 / 392 |
| TP2，`batch_layers` 64（11-26，E3） | 1 | 0 | 1456 / 408 / 392（一批全部层时每次 kernel 不超过 4 个 object，不走该函数） |
| TP2，LMCache 自带按 chunk 取（11-25） | 1 | 0 | 1610 / 1190 / 392（LMCache 自己的 C++ 代码没有 `thread_local`，kernel 一次最多 4 个 object） |

- 两卡复现测试：`layerwise-image/debug/test_event_pool_two_gpu.py`（同一线程先卡 0 后卡 1、每次 8 个 object → 卡 1 报同样的错）。
- 同事 issue #5729 的测试是 TP2 / TP4，插件代码里同样有这段；推断（未证实）同事给 `lmcache server` 设了足够的线程数，issue 没写服务端参数。

# 附录：查找过程的细节（含 commit 号，供核对）

## 附录 A. 第一次编译（2026-11-25 08:00，失败）

| 组件 | 所属仓库 | 用的 commit |
|---|---|---|
| LMCache | LMCache 主仓库 | 3d5f9c0b：PR #5806 当前最新版本，基于 LMCache dev 3bfa771a（11-13），中间夹着 PR #6197 的一个版本 237e97ce |
| 插件 | 插件仓库 | 0f9f1fd：插件 main 分支（11-11） |
| vLLM | vLLM | v0.33.0 |

结果：

- `docker build` 成功，生成镜像 `vllm-openai-lmcache:v0.33.0-lmcache0.5.7-layerwise`（35.5 GB）。
- 导入检查失败：LMCache 部分（`lmcache.cuda_ops`、`lmcache.get_include()`、`_ext_api`）和插件 C++ 扩展 `lmcache_layerwise.native.load()` 都成功；插件 Python 部分失败：

```text
ModuleNotFoundError: No module named 'lmcache.v1.gpu_connector.utils'
```

原因：插件 main 0f9f1fd 按 LMCache 主仓库的旧文件位置 import，而 LMCache 主仓库在 11-10 到 11-12 之间合了 4 个挪目录的 PR；另外插件 main 0f9f1fd 还 import 只存在于 PR #4264 里的 `pending_fill`。

| 插件 main 0f9f1fd import 的 LMCache 文件或名字 | LMCache 主仓库里的变化 |
|---|---|
| `lmcache/v1/multiprocess/futures.py` | LMCache #6502（11-10）挪到 `lmcache/v1/transport/futures.py` |
| `lmcache/v1/multiprocess/protocols/` | LMCache #6466（11-10）挪到 transport |
| `lmcache/v1/gpu_connector/utils.py`（`LayoutHints`） | LMCache #6530（11-11）挪到 `lmcache/v1/common/utils.py` |
| `lmcache/v1/multiprocess/custom_types.py` 里的 `IPCCacheServerKey`、`KVCache` | LMCache #6574（11-12）挪到 `lmcache/v1/common/custom_types.py` |
| `lmcache/v1/distributed/pending_fill.py` | LMCache dev 里从来没有，只在 zxue2 未合并的 PR #4264 里有 |

查过的 LMCache 主仓库版本（都不能同时满足插件 main 0f9f1fd 的全部 import）：PR #5806 当前版本 3d5f9c0b、PR #4264 当前版本 1817645、PR #6197 当前版本 127baec，以及 zxue2 的 LMCache fork 里的 layerwise-reference、enable_kv_layerwise、enable_kv_load_per_layer、layerwise/4-transfer-factory、dev 共 5 个分支。

本机（h8263-6000d）用 root 查过：没有 zxue2 留下的源码目录、git 仓库、shell 历史、docker 镜像或容器。

## 附录 B. issue #5729 写的测试组合

LMCache issue #5729 "Performance and accuracy" 一节原文：

```text
Baseline: LMCache per-chunk, core origin/dev d75ab6f
Layerwise Plugin: LMCache-Layerwise layerwise-initial 3b2f448 (LMCache-Layerwise#1)
  + LMCache core integrations (#5803, #5805, #5806, #5807) on top of d75ab6f
TTFT: lmcache bench long-doc-qa, 10,000-token documents, in ms
Models: DeepSeek-V4-Flash TP4 (fp8 KV cache, batch_layers 8); Qwen3-32B TP2 (batch_layers 4)
--no-enable-prefix-caching configured
vllm feat(DSv4): wait for per-layer KV loads before attention vllm-project/vllm#56762
Device RTX6000D
```

| 组件 | 所属仓库 | issue #5729 写的版本 | 能否拿到 |
|---|---|---|---|
| LMCache 底座 | LMCache 主仓库 | d75ab6f（10-16，标题 "Align XPU MP eval with CUDA ... (#5761)"） | 能，在 LMCache dev 上 |
| PR #5803、#5805、#5807 | LMCache 主仓库 | 10-16 前后的 PR 版本 | 只能拿到 10-21 合入 dev 后的正式版本（b28250e7、151c6c4f、12ade888），合入版本与插件 3b2f448 用的接口不同，见附录 D |
| PR #5806 | LMCache 主仓库 | 10-16 前后的 PR 版本 | 没拿到，见附录 C.2 |
| 插件 | 插件仓库 | layerwise-initial 分支的 3b2f448 | 能，见附录 C.1 |
| vLLM | vLLM | issue 没写版本 | — |

issue #5729 的组合里没有 PR #4264（IAXL 压缩、DRAM L2、流水线加载）和 PR #6197（搬运 kernel 的对象规则模板）：

- 插件 3b2f448 不 import `pending_fill`，不需要 PR #4264。不含 PR #4264 就没有压缩。
- 插件 3b2f448 需要 kernel 的对象规则（插件 `csrc/layerwise_ops.cu` 定义 `LayerMajorObjectOffset`，内部调用 `lmcache_mp::TwoLTDObjectOffset`）。PR #5806 早期版本的第一个 commit 已经带了这套规则（见附录 C.2 的 LMCache 主仓库 commit 69131221），所以不用单独加 PR #6197。从 PR #5806 后来版本的 commit 标题看，zxue2 后来把这部分拆成了 PR #5954（kernel 移进头文件）、#6180（launcher 移进头文件）、#6197（对象规则模板）。

## 附录 C. 找回的 commit

### C.1 插件 3b2f448（插件仓库）

- 完整号 `3b2f448808ce63b9a07f7714135e479fad8e8875`，作者日期 10-19，提交日期 10-20，标题 "Add layer-major KV store and layer-wise retrieve for LMCache MP mode"。
- 插件仓库现有分支里都没有 3b2f448（layerwise-initial 分支被 force-push 覆盖过），通过 GitHub API 由短号查出完整号后 `git fetch` 拿到。
- 本地分支：插件仓库克隆 `/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise` 的 `issue5729-3b2f448`。

### C.2 PR #5806 的历史版本（LMCache 主仓库）

PR #5806 在 GitHub 时间线上记录了 12 次 force-push。force-push 记录只给"推送之后"的 commit 号，所以 10-16 开 PR 时的最初版本没有记录；要找最初版本，需要查 reviewer 评论时记录的 commit 号，GitHub API 当时被限流（本机出口 IP 共享，未登录每小时 60 次），未查到。

| 推送时间（UTC） | 推送后的 commit（LMCache 主仓库） | 基于的 LMCache dev commit | PR 自己的 commit |
|---|---|---|---|
| 10-21 12:09 | 6d52a46 | 12ade888（10-21，PR #5807 合入） | 69131221 "split mp kernel internals into a header with object policies"；6d52a46 "ship native extension API headers and export the plan executor" |
| 10-21 14:26 | 8522a94 | 12ade888 | 3 个：kernel 拆头文件、对象规则模板、ship headers |
| 10-21 14:36 | 6fc4f6e | 12ade888 | 4 个：kernel 移进头文件、launcher 移进头文件、对象规则模板、ship headers |
| 10-21 14:53 | 1dccf11 | 12ade888 | 同上 4 个（commit 号不同） |
| 10-21 15:22 | 08f34c0 | 151c6c4f（10-21，PR #5805 合入） | 同上 4 个 |
| 10-22 01:32 | a0cc3d0 | 151c6c4f | 同上 4 个 |
| 10-24 03:29 | a09d8b6 | 未查 | 未查 |
| 10-24 03:30 | 3d53ca5 | 未查 | 未查 |
| 10-29 12:33 | a6787d4 | 未查 | 未查 |
| 10-30 08:47 | f7a4efb | 未查 | 未查 |
| 11-13 06:33 | 717193d | 未查 | 未查 |
| 11-14 03:11 | 3d5f9c0b（当前版本） | 3bfa771a（11-13） | 237e97ce（对象规则模板）、3d5f9c0b（ship headers） |

列说明：

- 推送时间：zxue2 force-push 到 PR #5806 分支的时间。
- 推送后的 commit：推送之后 PR #5806 分支的最新 commit。
- 基于的 LMCache dev commit：该版本从 LMCache dev 分叉出来的 commit（`git merge-base`）。

前 6 个版本已拉到 LMCache 主仓库克隆的本地分支 `pr5806-v-<7 位号>`。最早的 6d52a46 已检出为工作目录：

```text
/home/pese/qiuyu/lmcache-upstream/LMCache-issue5729
```

LMCache 6d52a46 具备插件 3b2f448 编译需要的文件：`csrc/cuda/lmcache_ext_api.h`、`csrc/cuda/mp_mem_kernels_detail.cuh`（第 191 行 `struct TwoLTDObjectOffset`）、`lmcache.get_include()`；也还有旧位置的 `futures.py`、`gpu_connector/utils.py`、`protocols/server_module.py`。

## 附录 D. 插件 3b2f448 与插件 main 0f9f1fd 的差别（插件仓库）

插件仓库 main 分支的历史（从旧到新）：

| commit（插件仓库） | 日期 | 内容 | 适配的 LMCache 主仓库变化 |
|---|---|---|---|
| 0faf0c0 | 10-14 | first commit | — |
| bedd0ca | 作者 10-19，提交 10-22 | 与 3b2f448 同标题，在 3b2f448 基础上改了 6 个文件（+50/−30），改法见下表 | 适配合入版的 PR #5807 和 LMCache 新的 worker adapter 钩子 |
| 3c0776c | 10-31 | 只改测试：测试里的 key 用打包后的 token id | LMCache #5150（token id 改成打包的 uint32 字节） |
| f00e7fc | 11-01 | `csrc/layerwise_ops.cu` 改 1 行：对象指针改成 `uintptr_t` | LMCache #5672（`KernelGroupSpec::lmcache_objects_ptrs` 改成 `std::vector<uintptr_t>`） |
| 36c4cfd | 11-10 | 改 import 位置、传 fd channel 路径、转发 `lmcache_chunk_tokens`、去掉 retrieve 被拒时的解锁 | LMCache #6384、#6471（transfer context 挪到 `lmcache.v1.client.worker_transfer`）、#6266、#6252 |
| 5ca9f1b | 11-11 | 取 KV 时，对象还在后台解压就按层批次等待：第 g 批层解压完就拷进 GPU，同时解压第 g+1 批 | 依赖 PR #4264 的 `pending_fill` |
| 0f9f1fd | 11-11 | 插件 PR #1 的合并 commit（父 commit 为 0faf0c0 和 5ca9f1b），代码与 5ca9f1b 完全相同 | — |

3b2f448 不在 main 历史上。3b2f448 和 bedd0ca 的父 commit 都是 0faf0c0，两者的差别：

| 位置 | 插件 3b2f448 | 插件 bedd0ca |
|---|---|---|
| 插件 server 模块替换 LMCache 自带模块的方式（`layerwise_transfer.py`） | `module_name = "layerwise_transfer"` + `replaces = LMCacheDrivenTransferModule`；启动时检查 `DiscoverableModule` 有没有 `replaces`，没有就报错 | 继承 `LMCacheDrivenTransferModule` 并保留同名 `module_name`，由 LMCache 按同名替换（合入版 PR #5807 的做法） |
| vLLM connector 指定 worker adapter 的方式（`lmcache_mp_connector.py`） | 类属性 `_worker_adapter_cls = LMCacheLayerwiseMPWorkerAdapter` | 重写方法 `create_lmcache_mp_worker_adapter(**adapter_kwargs)` |
| README、design.md、2 个测试文件 | 按上面两种旧做法描述 | 按上面两种新做法描述 |

所以从插件 3b2f448 到插件 main 0f9f1fd，3b2f448 缺少：

1. 适配合入版 PR #5807 的模块替换方式，和 `create_lmcache_mp_worker_adapter` 钩子（bedd0ca）。
2. 适配 LMCache 主仓库 10-31 到 11-10 间的 4 处接口变化（3c0776c 只改测试，f00e7fc、36c4cfd 改代码）。
3. 流水线解压时按层批次等待（5ca9f1b，依赖 PR #4264）。

## 附录 E. LMCache 6d52a46 与两个插件版本的配套检查

| 插件需要的 LMCache 接口 | LMCache 主仓库 6d52a46 里有没有 | 插件 3b2f448 用的 | 插件 bedd0ca 用的 |
|---|---|---|---|
| `DiscoverableModule.replaces` | 没有（`engine_module.py` 是按同名 `module_name` 替换） | 用，没有就启动报错 | 不用 |
| 按同名 `module_name` 替换 | 有 | 不用 | 用 |
| connector 的 `_worker_adapter_cls` | 没有 | 用 | 不用 |
| connector 的 `create_lmcache_mp_worker_adapter` | 没有（`lmcache_mp_connector.py` 第 764 行直接写死 `LMCacheMPWorkerAdapter(`）；11-13 的 LMCache dev 3bfa771a 里有（第 996 行） | 不用 | 用 |

结论：LMCache 6d52a46 与插件 3b2f448、插件 bedd0ca 都不完全配套。

- 插件 3b2f448 需要 10-16 前后 PR #5805、#5807 的早期版本（带 `replaces` 和 `_worker_adapter_cls`），两个早期版本和 PR #5806 的最初版本都还没找回。
- 插件 bedd0ca 需要 `create_lmcache_mp_worker_adapter`，该钩子进入 LMCache dev 的时间在 10-21 之后、11-13 之前，具体 commit 未查。

## 附录 F. 最终选定的配对：LMCache f7a4efb + 插件 f00e7fc

- LMCache 主仓库 f7a4efb：PR #5806 在 10-30 08:47 UTC 推送的版本，基于 LMCache dev 8a85b8c9（10-30，"[MP][gRPC] Keep a client's affinity calls in order in native"），上面 3 个 commit：1b7d9b83 launcher 移进头文件、fc79cd7c 对象规则模板、f7a4efb3 ship headers。
- 插件仓库 f00e7fc：插件 main 历史上 11-01 的 commit，在附录 D 表格里位于 36c4cfd（11-10）之前。

| 检查项 | LMCache f7a4efb 里的情况 | 插件 f00e7fc 的需要 |
|---|---|---|
| connector 的 `create_lmcache_mp_worker_adapter` | 有 | 需要（bedd0ca 起使用） |
| `KernelGroupSpec::lmcache_objects_ptrs` 类型 | `std::vector<uintptr_t>` | f00e7fc 正是改成 `uintptr_t` 的那次提交 |
| transfer context 位置 | 还在 `lmcache/v1/multiprocess/transfer_context/`（LMCache #6384、#6471 尚未挪动） | 按旧位置 import（36c4cfd 才改到新位置） |
| 插件全部 52 处 `from lmcache... import` | `check_plugin_imports.py` 结果 "OK: all resolve" | — |
| 8 个扩展钩子、6 个 C++ 符号 | 全部存在（`MemoryObj4`、`TwoLTDObjectOffset`、`launch_multi_layer_block_transfer` 等） | — |
| `--server-module`、`--supported-transfer-mode`、`--http-host`、`--http-port`、`--eviction-policy`、`--l1-size-gb`，connector 配置 `lmcache.mp.host` / `lmcache.mp.port` | 全部存在（试跑脚本要用） | 插件 server module 配置 `batch_layers`、`frames_port` 存在 |

找到 f7a4efb 的过程：`git merge-base` 查 PR #5806 各历史版本所基于的 LMCache dev 日期，10-29（a6787d4，基于 a5043db0）和 10-30（f7a4efb，基于 8a85b8c9）两个版本与插件 10-31 / 11-01 的提交时间最接近；再按上表核对接口。
