*8x RTX 6000D (h8263-6000d), Qwen3-32B, TP=8, input=32000 tokens (long-doc-qa, seed=42)*

## 1. Mean / P50 TTFT (ms) vs lmcache-perchunk-kernel

| 配置名称 | 并发 1（24 个命中请求）平均 / P50（ms） | 并发 8（48 个命中请求）平均 / P50（ms） | 并发 16（48 个命中请求）平均 / P50（ms） | 并发 32（72 个命中请求）平均 / P50（ms） | 并发 48（96 个命中请求）平均 / P50（ms） |
| --- | --- | --- | --- | --- | --- |
| lmcache-perchunk-kernel | 217.15 / 215.66 | 578.92 / 550.41 | 921.92 / 897.80 | 1421.96 / 1078.71 | 1994.80 / 1436.67 |
| kvshrink-nozip-dsa | 184.48 / 181.46 (-15.0%) | 469.41 / 443.90 (-18.9%) | 886.40 / 644.49 (-3.9%) | 1565.83 / 1049.66 (+10.1%) | 2311.83 / 1589.53 (+15.9%) |
| step0-sync-switch-paired | 179.46 / 179.31 (-17.4%) | 508.33 / 537.69 (-12.2%) | 1148.18 / 1353.65 (+24.5%) | 1693.98 / 1553.04 (+19.1%) | 2824.46 / 3059.79 (+41.6%) |
| lmcache-layerwise-dsa-b1-step1-wait-all | 178.56 / 175.52 (-17.8%) | 540.51 / 528.53 (-6.6%) | 877.87 / 769.65 (-4.8%) | 1486.09 / 977.09 (+4.5%) | 2312.68 / 1441.71 (+15.9%) |
| lmcache-layerwise-dsa-b1-step2-early-promote | 178.97 / 177.10 (-17.6%) | 422.58 / 354.79 (-27.0%) | 703.56 / 468.11 (-23.7%) | 1392.27 / 780.89 (-2.1%) | 2213.01 / 1364.93 (+10.9%) |
| lmcache-layerwise-dsa-b1-step3-priority-queue | 182.04 / 173.82 (-16.2%) | 449.23 / 446.28 (-22.4%) | 801.03 / 721.89 (-13.1%) | 1547.36 / 1807.01 (+8.8%) | 1916.19 / 1605.05 (-3.9%) |

## 2. Step-by-Step Delta vs Step 0 Sync Baseline (step0-sync-switch-paired)

| 配置名称 | 并发 1（24 个命中请求）平均 / P50（ms） | 并发 8（48 个命中请求）平均 / P50（ms） | 并发 16（48 个命中请求）平均 / P50（ms） | 并发 32（72 个命中请求）平均 / P50（ms） | 并发 48（96 个命中请求）平均 / P50（ms） |
| --- | --- | --- | --- | --- | --- |
| step0-sync-switch-paired | 179.46 / 179.31 | 508.33 / 537.69 | 1148.18 / 1353.65 | 1693.98 / 1553.04 | 2824.46 / 3059.79 |
| lmcache-layerwise-dsa-b1-step1-wait-all | 178.56 / 175.52 (-0.5%) | 540.51 / 528.53 (+6.3%) | 877.87 / 769.65 (-23.5%) | 1486.09 / 977.09 (-12.3%) | 2312.68 / 1441.71 (-18.1%) |
| lmcache-layerwise-dsa-b1-step2-early-promote | 178.97 / 177.10 (-0.3%) | 422.58 / 354.79 (-16.9%) | 703.56 / 468.11 (-38.7%) | 1392.27 / 780.89 (-17.8%) | 2213.01 / 1364.93 (-21.6%) |
| lmcache-layerwise-dsa-b1-step3-priority-queue | 182.04 / 173.82 (+1.4%) | 449.23 / 446.28 (-11.6%) | 801.03 / 721.89 (-30.2%) | 1547.36 / 1807.01 (-8.7%) | 1916.19 / 1605.05 (-32.2%) |

## 3. Per-Config Execution Health & Mode Evidence

| Config | c | ok/total | hit_rate (%) | early_promotes | wait_64 | wait_0 | stream_waits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| lmcache-layerwise-dsa-b1-step1-wait-all | 1 | 24/24 | 49.59 | 0 | 192 | 0 | 0 |
| lmcache-layerwise-dsa-b1-step1-wait-all | 8 | 48/48 | 99.97 | 0 | 30 | 376 | 0 |
| lmcache-layerwise-dsa-b1-step1-wait-all | 16 | 48/48 | 99.97 | 0 | 40 | 376 | 0 |
| lmcache-layerwise-dsa-b1-step1-wait-all | 32 | 72/72 | 99.96 | 0 | 40 | 568 | 0 |
| lmcache-layerwise-dsa-b1-step1-wait-all | 48 | 96/96 | 99.96 | 0 | 40 | 760 | 0 |
| lmcache-layerwise-dsa-b1-step2-early-promote | 1 | 24/24 | 49.59 | 0 | 192 | 0 | 0 |
| lmcache-layerwise-dsa-b1-step2-early-promote | 8 | 48/48 | 99.97 | 316 | 291 | 124 | 0 |
| lmcache-layerwise-dsa-b1-step2-early-promote | 16 | 48/48 | 99.97 | 296 | 193 | 223 | 0 |
| lmcache-layerwise-dsa-b1-step2-early-promote | 32 | 72/72 | 99.96 | 378 | 243 | 362 | 0 |
| lmcache-layerwise-dsa-b1-step2-early-promote | 48 | 96/96 | 99.96 | 406 | 264 | 535 | 0 |
| lmcache-layerwise-dsa-b1-step3-priority-queue | 1 | 24/24 | 49.59 | 0 | 192 | 0 | 0 |
| lmcache-layerwise-dsa-b1-step3-priority-queue | 8 | 48/48 | 99.97 | 316 | 303 | 109 | 0 |
| lmcache-layerwise-dsa-b1-step3-priority-queue | 16 | 48/48 | 99.97 | 334 | 308 | 105 | 0 |
| lmcache-layerwise-dsa-b1-step3-priority-queue | 32 | 72/72 | 99.96 | 510 | 453 | 148 | 0 |
| lmcache-layerwise-dsa-b1-step3-priority-queue | 48 | 96/96 | 99.96 | 711 | 610 | 186 | 0 |
