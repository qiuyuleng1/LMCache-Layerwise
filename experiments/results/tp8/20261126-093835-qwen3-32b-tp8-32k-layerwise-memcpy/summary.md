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
