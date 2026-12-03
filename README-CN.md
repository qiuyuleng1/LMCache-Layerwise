# LMCache-Layerwise

> 本文是 `README.md` 的中文翻译（原文：LMCache-Layerwise main 0f9f1fd）。代码名、文件名、参数名保留英文。

为 LMCache 多进程（MP）模式提供按层排列（layer-major）的 KV 存储和逐层（layer-wise）KV 读取，打包成一个 LMCache 插件（包名 `lmcache-layerwise`，import 名 `lmcache_layerwise`）。

存储（store）时，每个 LMCache object 都按层排列写入（同一个模型层的所有 KV cache 字节放在一起）。读取（retrieve）时每次拷贝一批模型层，并用一个 IPC event 通知每一批，这样 vLLM 可以在后面的层还在加载时，就开始算前面几层的 attention。

## 本仓库包含什么，LMCache 提供什么

插件只拥有逐层加载特有的部分：

- `csrc/layerwise_ops.cu`
  - `upload_object_ptrs`：把 LMCache object 的指针放进一个设备端数组，这样一次 launch 最多能覆盖 1024 个 object（LMCache 自带的 launch 最多在寄存器里放 4 个）。
  - `LayerMajorObjectOffset`：交错的 `[L, 2, T, D]` 布局所用的 object 偏移策略；对于每层包含多个 kernel group 的 layer-major object，可以带一个层跨度（layer stride）。
  - 一个 launch 回调：用上面两个策略运行 LMCache 的 kernel。
- `lmcache_layerwise/v1/multiprocess/`
  - `layer_major_plan.py`：每一层在 layer-major object 里的位置。
  - `object_group_transfer.py`：layer-major 存储，以及分批的逐层读取。
  - `modules/layerwise_transfer.py`：传输模块和 `layerwise.*` 这几个 server-module 方法，通过 `--server-module` 加载。
  - `transfer_context/worker_transfer.py`：worker 侧及其逐层 future。
- `lmcache_layerwise/v1/platform/`：layer-major 的 CUDA cache context 和 IPC event 池。
- `lmcache_layerwise/integration/vllm/`：vLLM connector 和 worker adapter。

其余全部复用 LMCache：

- 传输 kernel 和 launcher，以只含头文件的模板形式提供（`lmcache.get_include()` 下的 `cuda/mp_mem_kernels_detail.cuh`）；
- plan executor（staging 拷贝、越界检查、launch 顺序、阶段计时），通过 `lmcache.cuda_ops._ext_api` 函数表（`cuda/lmcache_ext_api.h`）调用；
- plan 类型（`KernelGroupSpec`、`BatchStep` 等），由 `lmcache.lmcache_native` 和 `lmcache.cuda_ops` 绑定；
- 存储和读取流程（`LMCacheDrivenTransferModule`）、cache context（`GPUCacheContext`）、worker transfer context 和 vLLM connector，通过它们的扩展钩子复用；
- 替换 server 的 LMCache-driven 传输模块：配置的 server module 如果是某个内置模块的子类、并保留该内置模块的 `module_name`，就会代替该内置模块被构建；
- server-module RPC（`server_module_call`、`server_module_affinity_call`）。

设计见 [docs/design-CN.md](docs/design-CN.md)（英文原文 [docs/design.md](docs/design.md)）。

## 依赖

- 一个附带 native 扩展 API（`lmcache.get_include()` 和 `lmcache.cuda_ops._ext_api`）的 LMCache 构建，并安装了它的 CUDA 扩展。
- CUDA，且 `nvcc` 与已安装 torch 的 CUDA 版本一致。

## 构建

```bash
pip install --no-build-isolation -e .
```

扩展针对已安装的 torch 和 lmcache 编译，两者任何一个变化都必须重新编译。针对不同的 LMCache native 扩展 API 加载扩展时，会抛出 `ImportError`。

## 使用

Server：

```bash
lmcache server ... --server-module '{
  "module_path": "lmcache_layerwise.v1.multiprocess.modules.layerwise_transfer",
  "config": {"batch_layers": 4}
}'
```

`batch_layers`（默认 4）是每个发出信号的批次覆盖多少个模型层。`frames_port`（默认 0，即随机选一个空闲端口）是 frame 通道的 TCP 端口（见[协议](#协议)）；当 worker 只能访问 server 的已知端口时（例如容器发布的端口），要设置它，例如 `"frames_port": 5556`。`enqueue_per_batch`（默认 `false`）让每个层批次一建好就立即入队并发信号，而不是在一次 native 调用里把一个 object group 的所有批次一起入队；当那一次调用要入队很多次拷贝时（例如 `batch_layers` 较小时），这样做划算。插件需要 `--supported-transfer-mode lmcache_driven` 或 `auto`。object 按层排列存储，所以一个 server 要么运行本插件，要么运行 LMCache 自带的传输，不能两者都用。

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

每个 KV cache 的名字都必须带有它的模型层号（`model.layers.<n>`）。

在 server 和 vLLM 上都设置 `LMCACHE_LAYERWISE_DEBUG=1`，就会在每次读取时记录 server 的批次、launch 和入队时间，以及 worker 的逐层等待和 frame 到达时间。vLLM 还会在注册时记录各个 KV cache 及其层号；server 会在每个 object group 第一次读取时，记录该 object group 的 kernel group 分段。

## 协议

| 方法 | RPC | 作用 |
| --- | --- | --- |
| `layerwise.set_model_depths` | `server_module_call` | 每个 KV cache 的模型层号；在 `register_kv_cache` 之前发送。 |
| `layerwise.register_events` | `server_module_call` | 创建该实例的 IPC event 池；返回池的 handle 和 frame 通道的端口。 |
| `layerwise.probe_frames` | `server_module_call` | 发布一个探测 frame；worker 注册时反复调用，直到收到一个探测 frame。 |
| `layerwise.retrieve` | `server_module_affinity_call` | 读取本身；应答里还带有每个 KV cache 的 event 序号。 |

读取进行时，server 从这次读取自己的线程，为每个层批次发布一个 frame（call id、event 序号、KV caches）。frame 发在一个 ZMQ PUB socket 上，该 socket 绑定在 server 的 `--host` 和 `frames_port` 上，每个 worker 实例一个 topic。worker 在它的请求 server URL 所在的主机上订阅，所以请求端口能访问到的地方，frame 端口也必须能访问到。注册时会反复探测这个通道，直到收到探测 frame，这样第一次读取之前订阅就已经生效；如果在请求超时时间内一直没收到，worker 打印警告，它的逐层等待退回到依赖应答。frame 没有确认机制，未读超过 1000 个时仍可能被丢弃；丢掉一个 frame 只会把该层的等待推迟到应答到达，而应答里也带有每一层的 event。

载荷是 `lmcache_layerwise/v1/multiprocess/protocol.py` 里的 msgpack 结构体。LMCache 普通的 `retrieve` 会被拒绝，因为它读不了 layer-major object。

## 测试

```bash
pytest tests
```

`tests/` 下的所有测试都在 CPU 上运行，以下三个除外：`tests/test_layerwise_ops.py` 和 `tests/v1/platform/devices/cuda/test_layerwise_cache_context_gpu.py` 需要 CUDA 设备和已编译的扩展；`tests/integration/vllm/test_lmcache_mp_connector.py` 需要 vLLM。不满足条件时，这三个测试会跳过。
