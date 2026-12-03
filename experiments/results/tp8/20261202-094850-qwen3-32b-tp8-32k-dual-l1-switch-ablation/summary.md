*6000D，Qwen3-32B，TP8，32k输入，chunk 256，thinking=on

| concurrency（个） | 命中请求数（个） | `lmcache-perchunk-kernel` 平均 / P50（ms） | `kvshrink-nozip-dsa` 平均 / P50（ms） | `lmcache-layerwise-dsa-b4-unpinned` 平均 / P50（ms） | `lmcache-layerwise-dsa-b4-numa` 平均 / P50（ms） | `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` 平均 / P50（ms） | `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` 平均 / P50（ms） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 24 | 217.15 / 215.66 | 184.48 / 181.46（-15.0%） | 181.66 / 182.80（-16.3%） | 183.77 / 183.87（-15.4%） | 180.26 / 180.20（-17.0%） | **179.46 / 179.31（-17.4%）** |
| 8 | 48 | 578.92 / 550.41 | **469.41 / 443.90（-18.9%）** | 481.92 / 462.03（-16.8%） | 499.92 / 530.60（-13.6%） | 515.93 / 568.49（-10.9%） | 508.33 / 537.69（-12.2%） |
| 16 | 48 | 921.92 / 897.80 | **886.40 / 644.49（-3.9%）** | 930.51 / 749.74（+0.9%） | 1,124.79 / 1,376.25（+22.0%） | 1,100.14 / 1,073.28（+19.3%） | 1,148.18 / 1,353.65（+24.5%） |
| 32 | 72 | **1,421.96 / 1,078.71** | 1,565.83 / 1,049.66（+10.1%） | 1,887.94 / 1,973.66（+32.8%） | 2,025.68 / 2,032.96（+42.5%） | 1,838.31 / 1,977.07（+29.3%） | 1,693.98 / 1,553.04（+19.1%） |
| 48 | 96 | **1,994.80 / 1,436.67** | 2,311.83 / 1,589.53（+15.9%） | 3,122.21 / 3,414.16（+56.5%） | 3,477.35 / 3,638.41（+74.3%） | 2,879.53 / 2,199.85（+44.4%） | 2,824.46 / 3,059.79（+41.6%） |

### 本次两条配置服务端搬运与命中核查

| 配置 | concurrency（个） | 成功/总请求数（个） | 本档外部缓存命中 / 查询 token | P95 TTFT（ms） | DSA H2D 中位耗时（ms） | 估算单卡 H2D 带宽中位（GB/s） | 批间 Python 间隔合计中位（ms） | vLLM 等层阻塞中位（ms） | vLLM stream wait 总次数 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | 1 | 24/24 | 761,856 / 1,536,388 | 182.28 | 57.82 | 19.07 | 1.22 | 60.20 | 0 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | 8 | 48/48 | 2,304,000 / 2,304,738 | 769.37 | 63.95 | 16.40 | 1.93 | 80.33 | 0 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | 16 | 48/48 | 2,304,000 / 2,304,738 | 1,721.29 | 62.50 | 16.78 | 3.29 | 73.03 | 0 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | 32 | 72/72 | 3,072,000 / 3,073,088 | 3,429.44 | 62.77 | 16.71 | 2.39 | 83.09 | 0 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | 48 | 96/96 | 3,840,000 / 3,841,390 | 5,252.57 | 60.71 | 17.27 | 2.31 | 68.66 | 0 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | 1 | 24/24 | 761,856 / 1,536,388 | 181.21 | 63.19 | 16.58 | 1.72 | 67.94 | 0 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | 8 | 48/48 | 2,304,000 / 2,304,738 | 723.66 | 65.79 | 15.94 | 2.93 | 78.07 | 0 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | 16 | 48/48 | 2,304,000 / 2,304,738 | 1,679.23 | 65.44 | 16.02 | 4.37 | 75.18 | 0 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | 32 | 72/72 | 3,072,000 / 3,073,088 | 3,324.01 | 64.86 | 16.17 | 4.14 | 75.59 | 0 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | 48 | 96/96 | 3,840,000 / 3,841,390 | 4,714.28 | 64.52 | 16.25 | 3.81 | 72.78 | 0 |

### 逐 DSA 队列 H2D（32k）与 D2H（32-chunk）消融对比（Switch 1快1慢 vs KVShrink 顺序 2快/2慢）

| 配置 | Intel DSA 队列 | 绑定 GPU | 32k H2D 样本数 | 32k H2D 纯 DSA 中位（ms） | 32k H2D 批间 Python 间隔中位（ms） | 32-chunk D2H 样本数 | 32-chunk D2H 纯 DSA 中位（ms） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | wq0.0 | cuda:0 | 384 | 39.50 | 1.78 | 75 | 28.92 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | wq2.0 | cuda:2 | 384 | 39.41 | 1.42 | 75 | 27.79 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | wq4.0 | cuda:1 | 384 | 74.75 | 1.32 | 75 | 32.79 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | wq6.0 | cuda:3 | 384 | 72.56 | 1.56 | 75 | 32.90 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | wq8.0 | cuda:4 | 384 | 39.40 | 2.04 | 75 | 28.46 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | wq10.0 | cuda:6 | 384 | 39.16 | 1.89 | 75 | 27.63 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | wq12.0 | cuda:5 | 384 | 75.12 | 2.28 | 75 | 32.94 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-balanced` | wq14.0 | cuda:7 | 384 | 72.61 | 1.81 | 75 | 32.73 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | wq0.0 | cuda:0 | 384 | 49.36 | 2.57 | 72 | 30.95 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | wq2.0 | cuda:1 | 384 | 49.88 | 3.02 | 72 | 30.99 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | wq4.0 | cuda:2 | 384 | 69.07 | 2.24 | 72 | 30.92 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | wq6.0 | cuda:3 | 384 | 68.30 | 2.81 | 72 | 30.94 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | wq8.0 | cuda:4 | 384 | 49.57 | 2.76 | 72 | 30.95 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | wq10.0 | cuda:5 | 384 | 49.75 | 3.59 | 72 | 30.96 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | wq12.0 | cuda:6 | 384 | 67.74 | 2.49 | 72 | 30.88 |
| `lmcache-layerwise-dsa-b4-dual-l1-switch-paired` | wq14.0 | cuda:7 | 384 | 67.50 | 3.42 | 72 | 30.91 |
