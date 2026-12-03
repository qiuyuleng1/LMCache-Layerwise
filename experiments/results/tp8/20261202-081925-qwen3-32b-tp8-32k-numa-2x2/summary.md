*6000D，Qwen3-32B，TP8，32k输入，chunk 256，batch_layers=4，固定 DSA_WQS，thinking=on

| concurrency（个） | 命中请求数（个） | `groupA-single-unpinned` 平均 / P50（ms） | `groupB-dual-unpinned` 平均 / P50（ms） | `groupC-single-pinned` 平均 / P50（ms） | `groupD-dual-pinned` 平均 / P50（ms） |
| --- | --- | --- | --- | --- | --- |
| 1 | 24 | 176.50 / 176.40 | 176.41 / 176.74（-0.1%） | 177.57 / 177.44（+0.6%） | 182.48 / 181.54（+3.4%） |
| 16 | 48 | 1,029.45 / 1,095.70 | 1,000.04 / 806.53（-2.9%） | 1,072.23 / 1,100.27（+4.2%） | 1,074.78 / 1,186.40（+4.4%） |
| 48 | 96 | 3,021.04 / 3,215.58 | 2,955.10 / 2,676.21（-2.2%） | 2,939.65 / 2,776.86（-2.7%） | 3,203.84 / 3,341.54（+6.1%） |

### 服务端逐组件拆解（2×2 单变量消融）

| 实验组 | L1 池 | 线程绑核 | concurrency（个） | wave1 均 TTFT（ms） | later 均 TTFT（ms） | Prefetch 中位/P95（ms） | IOD0 DSA 中位（ms） | IOD1 DSA 中位（ms） | 批间 Python gap 中位/均值/P95（ms） | Retrieved-H2D 中位（ms） | 墙钟（s） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `groupA-single-unpinned` | 单L1池(280G) | `false` | 1 | 175.62 | 176.54 | 0.30 / 0.50 | 41.39 | 74.58 | 1.26 / 1.67 / 4.69 | 5.68 | 55.7 |
| `groupA-single-unpinned` | 单L1池(280G) | `false` | 16 | 1,268.41 | 909.97 | 13.40 / 56.50 | 40.54 | 74.58 | 1.89 / 3.59 / 13.55 | 3.93 | 16.2 |
| `groupA-single-unpinned` | 单L1池(280G) | `false` | 48 | 3,430.51 | 2,611.57 | 63.00 / 296.50 | 39.89 | 74.06 | 2.12 / 8.80 / 18.19 | 2.29 | 25.6 |
| `groupB-dual-unpinned` | 双NUMA L1池(140G×2) | `false` | 1 | 177.29 | 176.37 | 0.30 / 0.30 | 41.45 | 74.80 | 1.59 / 1.94 / 4.97 | 4.99 | 55.8 |
| `groupB-dual-unpinned` | 双NUMA L1池(140G×2) | `false` | 16 | 1,297.34 | 851.39 | 11.20 / 62.80 | 41.17 | 75.06 | 2.24 / 4.22 / 17.36 | 3.83 | 16.2 |
| `groupB-dual-unpinned` | 双NUMA L1池(140G×2) | `false` | 48 | 3,574.33 | 2,335.87 | 41.70 / 138.70 | 40.20 | 74.39 | 2.54 / 6.75 / 34.26 | 2.35 | 25.7 |
| `groupC-single-pinned` | 单L1池(280G) | `true` | 1 | 177.67 | 177.57 | 0.30 / 0.40 | 41.44 | 74.38 | 1.61 / 1.98 / 4.77 | 5.94 | 55.6 |
| `groupC-single-pinned` | 单L1池(280G) | `true` | 16 | 1,150.31 | 1,033.19 | 12.45 / 57.10 | 40.73 | 74.11 | 2.25 / 5.08 / 25.14 | 3.76 | 16.3 |
| `groupC-single-pinned` | 单L1池(280G) | `true` | 48 | 3,408.18 | 2,471.12 | 50.90 / 251.80 | 40.22 | 74.06 | 2.40 / 9.33 / 43.44 | 2.38 | 25.7 |
| `groupD-dual-pinned` | 双NUMA L1池(140G×2) | `true` | 1 | 184.51 | 182.39 | 0.30 / 0.50 | 41.89 | 74.79 | 1.67 / 2.10 / 5.70 | 7.41 | 55.8 |
| `groupD-dual-pinned` | 双NUMA L1池(140G×2) | `true` | 16 | 1,164.69 | 1,029.82 | 14.40 / 54.10 | 41.31 | 76.55 | 2.88 / 6.86 / 29.02 | 4.16 | 16.4 |
| `groupD-dual-pinned` | 双NUMA L1池(140G×2) | `true` | 48 | 3,699.83 | 2,707.85 | 40.80 / 151.10 | 40.86 | 74.55 | 3.78 / 8.79 / 45.83 | 2.64 | 26.0 |

### 现场 `/proc/<pid>/numa_maps` 与 DSA 队列核验摘要

#### `groupA-single-unpinned`
```text
server_pid=7 use_dual_l1=0 use_pin_threads=0
single_l1_large_anon_regions=1
  7c202dffb000 default anon=73400325 dirty=73400325 active=0 N0=8072635 N1=65327690 kernelpagesize_kB=4
pinned_affinity_threads=0
[PASS] Verified 0 pinned affinity threads
assigned_dsa_wqs=8
  cuda:5 -> wq12.0 (numa=None)
  cuda:7 -> wq14.0 (numa=None)
  cuda:4 -> wq8.0 (numa=None)
  cuda:0 -> wq0.0 (numa=None)
  cuda:6 -> wq10.0 (numa=None)
  cuda:2 -> wq2.0 (numa=None)
  cuda:3 -> wq6.0 (numa=None)
  cuda:1 -> wq4.0 (numa=None)
[PASS] Verified deterministic Switch-balanced DSA WQ mapping
```
#### `groupB-dual-unpinned`
```text
server_pid=7 use_dual_l1=1 use_pin_threads=0
numa_alloc_log_matches=2
numa_maps[numa0] size=150323855360 ptr=0x7bf164000000 vmas=1 pages_by_node={0: 36700160, 1: 0}
  7bf164000000 bind:0 anon=36700160 dirty=36700160 active=0 N0=36700160 kernelpagesize_kB=4
numa_maps[numa1] size=150323855360 ptr=0x7bce30000000 vmas=1 pages_by_node={0: 0, 1: 36700160}
  7bce30000000 bind:1 anon=36700160 dirty=36700160 active=0 N1=36700160 kernelpagesize_kB=4
[PASS] Verified 100% NUMA-local dual L1 pools
pinned_affinity_threads=0
[PASS] Verified 0 pinned affinity threads
assigned_dsa_wqs=8
  cuda:5 -> wq12.0 (numa=None)
  cuda:2 -> wq2.0 (numa=None)
  cuda:3 -> wq6.0 (numa=None)
  cuda:6 -> wq10.0 (numa=None)
  cuda:4 -> wq8.0 (numa=None)
  cuda:1 -> wq4.0 (numa=None)
  cuda:7 -> wq14.0 (numa=None)
  cuda:0 -> wq0.0 (numa=None)
[PASS] Verified deterministic Switch-balanced DSA WQ mapping
```
#### `groupC-single-pinned`
```text
server_pid=7 use_dual_l1=0 use_pin_threads=1
single_l1_large_anon_regions=1
  71ac01ffb000 default anon=73400325 dirty=73400325 active=0 N0=37916245 N1=35484080 kernelpagesize_kB=4
pinned_affinity_threads=8
  thread=affinity-pool-0-0 tid=98 cuda:6 -> NUMA 1 (128 CPUs)
  thread=affinity-pool-0-3 tid=101 cuda:2 -> NUMA 0 (128 CPUs)
  thread=affinity-pool-0-2 tid=100 cuda:5 -> NUMA 1 (128 CPUs)
  thread=affinity-pool-0-1 tid=99 cuda:7 -> NUMA 1 (128 CPUs)
  thread=affinity-pool-0-4 tid=102 cuda:0 -> NUMA 0 (128 CPUs)
  thread=affinity-pool-0-5 tid=103 cuda:1 -> NUMA 0 (128 CPUs)
  thread=affinity-pool-0-7 tid=108 cuda:3 -> NUMA 0 (128 CPUs)
  thread=affinity-pool-0-6 tid=104 cuda:4 -> NUMA 1 (128 CPUs)
[PASS] Verified 8 pinned affinity threads (4 N0 + 4 N1)
assigned_dsa_wqs=8
  cuda:6 -> wq10.0 (numa=None)
  cuda:7 -> wq14.0 (numa=None)
  cuda:2 -> wq2.0 (numa=None)
  cuda:5 -> wq12.0 (numa=None)
  cuda:0 -> wq0.0 (numa=None)
  cuda:1 -> wq4.0 (numa=None)
  cuda:4 -> wq8.0 (numa=None)
  cuda:3 -> wq6.0 (numa=None)
[PASS] Verified deterministic Switch-balanced DSA WQ mapping
```
#### `groupD-dual-pinned`
```text
server_pid=7 use_dual_l1=1 use_pin_threads=1
numa_alloc_log_matches=2
numa_maps[numa0] size=150323855360 ptr=0x7a45ec000000 vmas=1 pages_by_node={0: 36700160, 1: 0}
  7a45ec000000 bind:0 anon=36700160 dirty=36700160 active=0 N0=36700160 kernelpagesize_kB=4
numa_maps[numa1] size=150323855360 ptr=0x7a22b4000000 vmas=1 pages_by_node={0: 0, 1: 36700160}
  7a22b4000000 bind:1 anon=36700160 dirty=36700160 active=0 N1=36700160 kernelpagesize_kB=4
[PASS] Verified 100% NUMA-local dual L1 pools
pinned_affinity_threads=8
  thread=affinity-pool-0-0 tid=101 cuda:4 -> NUMA 1 (128 CPUs)
  thread=affinity-pool-0-1 tid=102 cuda:6 -> NUMA 1 (128 CPUs)
  thread=affinity-pool-0-2 tid=103 cuda:5 -> NUMA 1 (128 CPUs)
  thread=affinity-pool-0-3 tid=104 cuda:7 -> NUMA 1 (128 CPUs)
  thread=affinity-pool-0-4 tid=105 cuda:1 -> NUMA 0 (128 CPUs)
  thread=affinity-pool-0-5 tid=106 cuda:2 -> NUMA 0 (128 CPUs)
  thread=affinity-pool-0-6 tid=107 cuda:3 -> NUMA 0 (128 CPUs)
  thread=affinity-pool-0-7 tid=108 cuda:0 -> NUMA 0 (128 CPUs)
[PASS] Verified 8 pinned affinity threads (4 N0 + 4 N1)
assigned_dsa_wqs=8
  cuda:4 -> wq8.0 (numa=None)
  cuda:6 -> wq10.0 (numa=None)
  cuda:5 -> wq12.0 (numa=None)
  cuda:7 -> wq14.0 (numa=None)
  cuda:1 -> wq4.0 (numa=None)
  cuda:2 -> wq2.0 (numa=None)
  cuda:3 -> wq6.0 (numa=None)
  cuda:0 -> wq0.0 (numa=None)
[PASS] Verified deterministic Switch-balanced DSA WQ mapping
```
