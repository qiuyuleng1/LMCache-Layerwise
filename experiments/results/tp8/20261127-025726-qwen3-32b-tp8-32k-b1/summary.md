| method | chunk size（token） | layer-wise/chunk-wise | batch_layers | concurrency | 拷贝方式 | 有无压缩 | 命中请求数（个） | 平均 TTFT（ms）（vllm默认thinking打开） | P50 TTFT（ms） | P95 TTFT（ms） | 服务端 retrieve 中位数（ms） | 服务端入队总耗时中位数（ms） | C++ native 提交耗时中位数（ms） | vLLM 等层阻塞耗时中位数（ms） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 1 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 24 | 336.05 | 334.12 | 337.24 | 144.00 | 96.94 | 35.20 | 144.66 |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 8 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 48 | 1199.81 | 1507.19 | 1716.66 | 146.00 | 115.78 | 36.84 | 156.51 |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 16 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 48 | 2188.30 | 2234.00 | 3426.38 | 144.00 | 117.28 | 37.10 | 155.31 |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 32 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 72 | 4168.50 | 5920.00 | 6408.33 | 138.00 | 121.94 | 36.89 | 144.80 |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 48 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 96 | 6816.56 | 7103.44 | 9296.07 | 139.00 | 136.31 | 36.17 | 144.16 |
