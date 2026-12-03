| method | chunk size（token） | layer-wise/chunk-wise | batch_layers | concurrency | 拷贝方式 | 有无压缩 | 命中请求数（个） | 平均 TTFT（ms）（vllm默认thinking打开） | P50 TTFT（ms） | P95 TTFT（ms） | 服务端 retrieve 中位数（ms） | 服务端入队总耗时中位数（ms） | C++ native 提交耗时中位数（ms） | vLLM 等层阻塞耗时中位数（ms） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| lmcache-engine-driven-shm | 256 | chunk-wise | 不适用 | 1 | lmcache `engine_driven` SHM（GPU SM 直读锁页共享内存） | 无压缩 | 24 | 320.22 | 311.54 | 345.77 | 43.50 | 不适用 | 不适用 | 不适用 |
| lmcache-engine-driven-shm | 256 | chunk-wise | 不适用 | 8 | lmcache `engine_driven` SHM（GPU SM 直读锁页共享内存） | 无压缩 | 48 | 1141.65 | 1223.53 | 1419.32 | 29.50 | 不适用 | 不适用 | 不适用 |
| lmcache-engine-driven-shm | 256 | chunk-wise | 不适用 | 16 | lmcache `engine_driven` SHM（GPU SM 直读锁页共享内存） | 无压缩 | 48 | 2233.34 | 2558.99 | 2865.35 | 29.00 | 不适用 | 不适用 | 不适用 |
| lmcache-engine-driven-shm | 256 | chunk-wise | 不适用 | 32 | lmcache `engine_driven` SHM（GPU SM 直读锁页共享内存） | 无压缩 | 72 | 3890.27 | 4756.36 | 5245.12 | 35.00 | 不适用 | 不适用 | 不适用 |
| lmcache-engine-driven-shm | 256 | chunk-wise | 不适用 | 48 | lmcache `engine_driven` SHM（GPU SM 直读锁页共享内存） | 无压缩 | 96 | 6600.56 | 7514.23 | 7753.36 | 36.00 | 不适用 | 不适用 | 不适用 |
