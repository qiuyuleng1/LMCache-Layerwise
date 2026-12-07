*8x RTX 6000D (h8263-6000d), Qwen3-32B, TP=8, input=32000 tokens (long-doc-qa, seed=42)*

## 1. Mean / P50 TTFT (ms) vs lmcache-perchunk-kernel

| Config | c=1 mean / p50 | c=8 mean / p50 | c=16 mean / p50 | c=32 mean / p50 | c=48 mean / p50 |
| --- | --- | --- | --- | --- | --- |
| lmcache-perchunk-kernel | 217.15 / 215.66 | 578.92 / 550.41 | 921.92 / 897.80 | 1421.96 / 1078.71 | 1994.80 / 1436.67 |
| kvshrink-nozip-dsa | 184.48 / 181.46 (-15.0%) | 469.41 / 443.90 (-18.9%) | 886.40 / 644.49 (-3.9%) | 1565.83 / 1049.66 (+10.1%) | 2311.83 / 1589.53 (+15.9%) |
| step0-sync-switch-paired | 179.46 / 179.31 (-17.4%) | 508.33 / 537.69 (-12.2%) | 1148.18 / 1353.65 (+24.5%) | 1693.98 / 1553.04 (+19.1%) | 2824.46 / 3059.79 (+41.6%) |
| lmcache-layerwise-dsa-b4-step1-wait-all | 185.32 / 182.50 (-14.7%) | 509.53 / 464.55 (-12.0%) | 725.68 / 592.30 (-21.3%) | 1375.82 / 978.55 (-3.2%) | 2050.59 / 1392.15 (+2.8%) |
| lmcache-layerwise-dsa-b4-step2-early-promote | 182.24 / 182.27 (-16.1%) | 440.88 / 438.04 (-23.8%) | 651.07 / 452.85 (-29.4%) | 1306.00 / 911.14 (-8.2%) | 1952.74 / 1282.36 (-2.1%) |
| lmcache-layerwise-dsa-b4-step3-priority-queue | 183.10 / 175.78 (-15.7%) | 440.44 / 460.94 (-23.9%) | 739.06 / 724.59 (-19.8%) | 1322.77 / 1343.28 (-7.0%) | 1721.56 / 1616.33 (-13.7%) |

## 2. Step-by-Step Delta vs Step 0 Sync Baseline (step0-sync-switch-paired)

| Config | c=1 mean / p50 | c=8 mean / p50 | c=16 mean / p50 | c=32 mean / p50 | c=48 mean / p50 |
| --- | --- | --- | --- | --- | --- |
| step0-sync-switch-paired | 179.46 / 179.31 | 508.33 / 537.69 | 1148.18 / 1353.65 | 1693.98 / 1553.04 | 2824.46 / 3059.79 |
| lmcache-layerwise-dsa-b4-step1-wait-all | 185.32 / 182.50 (+3.3%) | 509.53 / 464.55 (+0.2%) | 725.68 / 592.30 (-36.8%) | 1375.82 / 978.55 (-18.8%) | 2050.59 / 1392.15 (-27.4%) |
| lmcache-layerwise-dsa-b4-step2-early-promote | 182.24 / 182.27 (+1.6%) | 440.88 / 438.04 (-13.3%) | 651.07 / 452.85 (-43.3%) | 1306.00 / 911.14 (-22.9%) | 1952.74 / 1282.36 (-30.9%) |
| lmcache-layerwise-dsa-b4-step3-priority-queue | 183.10 / 175.78 (+2.0%) | 440.44 / 460.94 (-13.4%) | 739.06 / 724.59 (-35.6%) | 1322.77 / 1343.28 (-21.9%) | 1721.56 / 1616.33 (-39.0%) |

## 3. Per-Config Execution Health & Mode Evidence

| Config | c | ok/total | hit_rate (%) | early_promotes | wait_64 | wait_0 | stream_waits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| lmcache-layerwise-dsa-b4-step1-wait-all | 1 | 24/24 | 49.59 | 0 | 192 | 0 | 0 |
| lmcache-layerwise-dsa-b4-step1-wait-all | 8 | 48/48 | 99.97 | 0 | 37 | 376 | 0 |
| lmcache-layerwise-dsa-b4-step1-wait-all | 16 | 48/48 | 99.97 | 0 | 37 | 376 | 0 |
| lmcache-layerwise-dsa-b4-step1-wait-all | 32 | 72/72 | 99.96 | 0 | 36 | 568 | 0 |
| lmcache-layerwise-dsa-b4-step1-wait-all | 48 | 96/96 | 99.96 | 0 | 36 | 760 | 0 |
| lmcache-layerwise-dsa-b4-step2-early-promote | 1 | 24/24 | 49.59 | 0 | 192 | 0 | 0 |
| lmcache-layerwise-dsa-b4-step2-early-promote | 8 | 48/48 | 99.97 | 262 | 223 | 190 | 0 |
| lmcache-layerwise-dsa-b4-step2-early-promote | 16 | 48/48 | 99.97 | 290 | 237 | 173 | 0 |
| lmcache-layerwise-dsa-b4-step2-early-promote | 32 | 72/72 | 99.96 | 322 | 170 | 430 | 0 |
| lmcache-layerwise-dsa-b4-step2-early-promote | 48 | 96/96 | 99.96 | 358 | 249 | 544 | 0 |
| lmcache-layerwise-dsa-b4-step3-priority-queue | 1 | 24/24 | 49.59 | 0 | 192 | 0 | 0 |
| lmcache-layerwise-dsa-b4-step3-priority-queue | 8 | 48/48 | 99.97 | 311 | 325 | 87 | 0 |
| lmcache-layerwise-dsa-b4-step3-priority-queue | 16 | 48/48 | 99.97 | 330 | 317 | 95 | 0 |
| lmcache-layerwise-dsa-b4-step3-priority-queue | 32 | 72/72 | 99.96 | 544 | 402 | 202 | 0 |
| lmcache-layerwise-dsa-b4-step3-priority-queue | 48 | 96/96 | 99.96 | 676 | 591 | 205 | 0 |
