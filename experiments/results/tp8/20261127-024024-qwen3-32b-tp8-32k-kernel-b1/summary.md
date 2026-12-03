| method | chunk size（token） | layer-wise/chunk-wise | batch_layers | concurrency | 拷贝方式 | 有无压缩 | 命中请求数（个） | 平均 TTFT（ms）（vllm默认thinking打开） | P50 TTFT（ms） | P95 TTFT（ms） | 服务端 retrieve 中位数（ms） | 服务端入队总耗时中位数（ms） | C++ native 提交耗时中位数（ms） | vLLM 等层阻塞耗时中位数（ms） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 1 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 缺失 |  |  |  |  |  |  |  |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 8 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 缺失 |  |  |  |  |  |  |  |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 16 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 缺失 |  |  |  |  |  |  |  |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 32 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 缺失 |  |  |  |  |  |  |  |
| lmcache-layerwise-b1 | 256 | layer-wise | 1 | 48 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 缺失 |  |  |  |  |  |  |  |
| lmcache-perchunk-kernel | 256 | chunk-wise | 不适用 | 1 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 24 | 217.15 | 215.66 | 227.81 | 12.00 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk-kernel | 256 | chunk-wise | 不适用 | 8 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 48 | 578.92 | 550.41 | 1087.40 | 14.00 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk-kernel | 256 | chunk-wise | 不适用 | 16 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 48 | 921.92 | 897.80 | 1568.17 | 20.00 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk-kernel | 256 | chunk-wise | 不适用 | 32 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 72 | 1421.96 | 1078.71 | 2998.35 | 19.00 | 不适用 | 不适用 | 不适用 |
| lmcache-perchunk-kernel | 256 | chunk-wise | 不适用 | 48 | lmcache `kernel` 路径（`cudaMemcpyAsync` + 分散写 kernel） | 无压缩 | 96 | 1994.80 | 1436.67 | 4510.04 | 19.00 | 不适用 | 不适用 | 不适用 |
