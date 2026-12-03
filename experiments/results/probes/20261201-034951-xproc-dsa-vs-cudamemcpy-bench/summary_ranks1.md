# Cross-Process Transfer Benchmark Summary (ranks=1, 256 MiB/GPU)

- Warmup iterations: 2, Timed iterations: 5 (best wall-clock per rank)

| 搬运方向 | 并发卡数（GPU 数） | 单卡总搬运量（MiB） | 单次搬运大小（KiB） | 传输方式 | 跨进程模式 | 计时样本数（次） | 单卡最短耗时（ms） | CUDA Event 耗时（ms） | 单卡平均带宽（GB/s） | 最慢卡带宽（GB/s） | 最快卡带宽（GB/s） | 逐字节校验 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| H2D | 1 | 256 | 4 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 10.870 | N/A | 24.70 | 24.70 | 24.70 | FAIL |
| H2D | 1 | 256 | 4 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 10.882 | N/A | 24.67 | 24.67 | 24.67 | FAIL |
| H2D | 1 | 256 | 4 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 112.070 | 112.064 | 2.40 | 2.40 | 2.40 | PASS |
| H2D | 1 | 256 | 4 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 111.085 | 111.078 | 2.42 | 2.42 | 2.42 | FAIL |
| H2D | 1 | 256 | 8 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.643 | N/A | 35.12 | 35.12 | 35.12 | FAIL |
| H2D | 1 | 256 | 8 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.644 | N/A | 35.12 | 35.12 | 35.12 | FAIL |
| H2D | 1 | 256 | 8 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 55.732 | 55.725 | 4.82 | 4.82 | 4.82 | PASS |
| H2D | 1 | 256 | 8 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 55.483 | 55.476 | 4.84 | 4.84 | 4.84 | FAIL |
| H2D | 1 | 256 | 16 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 6.075 | N/A | 44.18 | 44.18 | 44.18 | FAIL |
| H2D | 1 | 256 | 16 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 6.120 | N/A | 43.86 | 43.86 | 43.86 | FAIL |
| H2D | 1 | 256 | 16 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 31.289 | 31.281 | 8.58 | 8.58 | 8.58 | PASS |
| H2D | 1 | 256 | 16 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 31.182 | 31.175 | 8.61 | 8.61 | 8.61 | FAIL |
| H2D | 1 | 256 | 32 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 6.048 | N/A | 44.38 | 44.38 | 44.38 | FAIL |
| H2D | 1 | 256 | 32 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 6.048 | N/A | 44.39 | 44.39 | 44.39 | FAIL |
| H2D | 1 | 256 | 32 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 18.420 | 18.412 | 14.57 | 14.57 | 14.57 | PASS |
| H2D | 1 | 256 | 32 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 18.450 | 18.442 | 14.55 | 14.55 | 14.55 | FAIL |
| H2D | 1 | 256 | 64 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 6.041 | N/A | 44.44 | 44.44 | 44.44 | FAIL |
| H2D | 1 | 256 | 64 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 6.040 | N/A | 44.44 | 44.44 | 44.44 | FAIL |
| H2D | 1 | 256 | 64 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 11.793 | 11.785 | 22.76 | 22.76 | 22.76 | PASS |
| H2D | 1 | 256 | 64 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 11.725 | 11.718 | 22.89 | 22.89 | 22.89 | FAIL |
| H2D | 1 | 256 | 128 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 6.040 | N/A | 44.44 | 44.44 | 44.44 | FAIL |
| H2D | 1 | 256 | 128 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 6.043 | N/A | 44.42 | 44.42 | 44.42 | FAIL |
| H2D | 1 | 256 | 128 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 8.289 | 8.281 | 32.39 | 32.39 | 32.39 | PASS |
| H2D | 1 | 256 | 128 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 8.198 | 8.190 | 32.74 | 32.74 | 32.74 | FAIL |
| H2D | 1 | 256 | 256 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 6.052 | N/A | 44.36 | 44.36 | 44.36 | FAIL |
| H2D | 1 | 256 | 256 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 6.054 | N/A | 44.34 | 44.34 | 44.34 | FAIL |
| H2D | 1 | 256 | 256 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 6.588 | 6.581 | 40.74 | 40.74 | 40.74 | PASS |
| H2D | 1 | 256 | 256 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 6.557 | 6.550 | 40.94 | 40.94 | 40.94 | FAIL |
| H2D | 1 | 256 | 512 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 6.048 | N/A | 44.39 | 44.39 | 44.39 | FAIL |
| H2D | 1 | 256 | 512 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 6.051 | N/A | 44.36 | 44.36 | 44.36 | FAIL |
| H2D | 1 | 256 | 512 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 5.727 | 5.719 | 46.87 | 46.87 | 46.87 | PASS |
| H2D | 1 | 256 | 512 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 5.712 | 5.704 | 46.99 | 46.99 | 46.99 | FAIL |
| H2D | 1 | 256 | 1024 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 6.036 | N/A | 44.48 | 44.48 | 44.48 | FAIL |
| H2D | 1 | 256 | 1024 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 6.051 | N/A | 44.36 | 44.36 | 44.36 | FAIL |
| H2D | 1 | 256 | 1024 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 5.301 | 5.294 | 50.63 | 50.63 | 50.63 | PASS |
| H2D | 1 | 256 | 1024 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 5.282 | 5.275 | 50.82 | 50.82 | 50.82 | FAIL |
| H2D | 1 | 256 | 2048 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 6.036 | N/A | 44.47 | 44.47 | 44.47 | FAIL |
| H2D | 1 | 256 | 2048 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 6.035 | N/A | 44.48 | 44.48 | 44.48 | FAIL |
| H2D | 1 | 256 | 2048 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 5.084 | 5.077 | 52.80 | 52.80 | 52.80 | PASS |
| H2D | 1 | 256 | 2048 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 5.085 | 5.077 | 52.79 | 52.79 | 52.79 | FAIL |
| H2D | 1 | 256 | 4096 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 6.048 | N/A | 44.39 | 44.39 | 44.39 | FAIL |
| H2D | 1 | 256 | 4096 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 6.048 | N/A | 44.39 | 44.39 | 44.39 | FAIL |
| H2D | 1 | 256 | 4096 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 4.976 | 4.968 | 53.95 | 53.95 | 53.95 | PASS |
| H2D | 1 | 256 | 4096 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 4.979 | 4.971 | 53.91 | 53.91 | 53.91 | FAIL |
| H2D | 1 | 256 | 8192 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 6.050 | N/A | 44.37 | 44.37 | 44.37 | FAIL |
| H2D | 1 | 256 | 8192 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 6.045 | N/A | 44.41 | 44.41 | 44.41 | FAIL |
| H2D | 1 | 256 | 8192 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 4.901 | 4.893 | 54.77 | 54.77 | 54.77 | PASS |
| H2D | 1 | 256 | 8192 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 4.924 | 4.916 | 54.51 | 54.51 | 54.51 | FAIL |
| D2H | 1 | 256 | 4 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.579 | N/A | 35.42 | 35.42 | 35.42 | FAIL |
| D2H | 1 | 256 | 4 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.585 | N/A | 35.39 | 35.39 | 35.39 | FAIL |
| D2H | 1 | 256 | 4 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 97.154 | 97.148 | 2.76 | 2.76 | 2.76 | PASS |
| D2H | 1 | 256 | 4 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 109.214 | 109.208 | 2.46 | 2.46 | 2.46 | FAIL |
| D2H | 1 | 256 | 8 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.433 | N/A | 36.12 | 36.12 | 36.12 | FAIL |
| D2H | 1 | 256 | 8 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.426 | N/A | 36.15 | 36.15 | 36.15 | FAIL |
| D2H | 1 | 256 | 8 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 48.397 | 48.392 | 5.55 | 5.55 | 5.55 | PASS |
| D2H | 1 | 256 | 8 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 54.632 | 54.624 | 4.91 | 4.91 | 4.91 | FAIL |
| D2H | 1 | 256 | 16 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.419 | N/A | 36.18 | 36.18 | 36.18 | FAIL |
| D2H | 1 | 256 | 16 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.418 | N/A | 36.19 | 36.19 | 36.19 | FAIL |
| D2H | 1 | 256 | 16 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 24.189 | 24.182 | 11.10 | 11.10 | 11.10 | PASS |
| D2H | 1 | 256 | 16 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 27.409 | 27.403 | 9.79 | 9.79 | 9.79 | FAIL |
| D2H | 1 | 256 | 32 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.417 | N/A | 36.19 | 36.19 | 36.19 | FAIL |
| D2H | 1 | 256 | 32 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.415 | N/A | 36.20 | 36.20 | 36.20 | FAIL |
| D2H | 1 | 256 | 32 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 12.164 | 12.157 | 22.07 | 22.07 | 22.07 | PASS |
| D2H | 1 | 256 | 32 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 13.714 | 13.706 | 19.57 | 19.57 | 19.57 | FAIL |
| D2H | 1 | 256 | 64 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.411 | N/A | 36.22 | 36.22 | 36.22 | FAIL |
| D2H | 1 | 256 | 64 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.414 | N/A | 36.21 | 36.21 | 36.21 | FAIL |
| D2H | 1 | 256 | 64 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 6.186 | 6.180 | 43.39 | 43.39 | 43.39 | PASS |
| D2H | 1 | 256 | 64 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 7.744 | 7.736 | 34.67 | 34.67 | 34.67 | FAIL |
| D2H | 1 | 256 | 128 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.412 | N/A | 36.22 | 36.22 | 36.22 | FAIL |
| D2H | 1 | 256 | 128 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.411 | N/A | 36.22 | 36.22 | 36.22 | FAIL |
| D2H | 1 | 256 | 128 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 5.256 | 5.248 | 51.07 | 51.07 | 51.07 | PASS |
| D2H | 1 | 256 | 128 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 6.626 | 6.618 | 40.51 | 40.51 | 40.51 | FAIL |
| D2H | 1 | 256 | 256 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.468 | N/A | 35.94 | 35.94 | 35.94 | FAIL |
| D2H | 1 | 256 | 256 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.472 | N/A | 35.92 | 35.92 | 35.92 | FAIL |
| D2H | 1 | 256 | 256 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 4.956 | 4.949 | 54.16 | 54.16 | 54.16 | PASS |
| D2H | 1 | 256 | 256 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 5.725 | 5.717 | 46.89 | 46.89 | 46.89 | FAIL |
| D2H | 1 | 256 | 512 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.469 | N/A | 35.94 | 35.94 | 35.94 | FAIL |
| D2H | 1 | 256 | 512 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.465 | N/A | 35.96 | 35.96 | 35.96 | FAIL |
| D2H | 1 | 256 | 512 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 4.823 | 4.815 | 55.66 | 55.66 | 55.66 | PASS |
| D2H | 1 | 256 | 512 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 5.192 | 5.184 | 51.70 | 51.70 | 51.70 | FAIL |
| D2H | 1 | 256 | 1024 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.466 | N/A | 35.96 | 35.96 | 35.96 | FAIL |
| D2H | 1 | 256 | 1024 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.466 | N/A | 35.95 | 35.95 | 35.95 | FAIL |
| D2H | 1 | 256 | 1024 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 4.753 | 4.745 | 56.48 | 56.48 | 56.48 | PASS |
| D2H | 1 | 256 | 1024 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 4.936 | 4.928 | 54.39 | 54.39 | 54.39 | FAIL |
| D2H | 1 | 256 | 2048 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.470 | N/A | 35.93 | 35.93 | 35.93 | FAIL |
| D2H | 1 | 256 | 2048 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.468 | N/A | 35.94 | 35.94 | 35.94 | FAIL |
| D2H | 1 | 256 | 2048 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 4.716 | 4.709 | 56.92 | 56.92 | 56.92 | PASS |
| D2H | 1 | 256 | 2048 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 4.813 | 4.806 | 55.77 | 55.77 | 55.77 | FAIL |
| D2H | 1 | 256 | 4096 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.465 | N/A | 35.96 | 35.96 | 35.96 | FAIL |
| D2H | 1 | 256 | 4096 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.463 | N/A | 35.97 | 35.97 | 35.97 | FAIL |
| D2H | 1 | 256 | 4096 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 4.699 | 4.692 | 57.12 | 57.12 | 57.12 | PASS |
| D2H | 1 | 256 | 4096 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 4.746 | 4.739 | 56.56 | 56.56 | 56.56 | FAIL |
| D2H | 1 | 256 | 8192 | `XProc DSA (Scattered)` | Process A export_fd -> Process B BAR1 (random) | 5 | 7.463 | N/A | 35.97 | 35.97 | 35.97 | FAIL |
| D2H | 1 | 256 | 8192 | `XProc DSA (Contiguous)` | Process A export_fd -> Process B BAR1 (linear) | 5 | 7.466 | N/A | 35.95 | 35.95 | 35.95 | FAIL |
| D2H | 1 | 256 | 8192 | `LMCache Kernel-Front (4-slot)` | Process A live, Process B local 4-slot temp GPU | 5 | 4.692 | 4.684 | 57.22 | 57.22 | 57.22 | PASS |
| D2H | 1 | 256 | 8192 | `CUDA Copy (Scattered IPC)` | Process A cudaIpc -> Process B cudaMemcpyAsync | 5 | 4.714 | 4.707 | 56.94 | 56.94 | 56.94 | FAIL |

表列说明：`搬运方向` = H2D（主机到显存）或 D2H（显存到主机）；`并发卡数（GPU 数）` = 同时起跑的 GPU 与进程对数量；`单卡总搬运量（MiB）` = 单次计时迭代中单卡搬运的总字节量；`单次搬运大小（KiB）` = 单次 DSA 片段或单次 `cudaMemcpyAsync` chunk 大小；`传输方式` = 搬运方法名称；`跨进程模式` = 进程 A 与进程 B 的跨进程显存分工；`计时样本数（次）` = 预热后正式计时的重复次数；`单卡最短耗时（ms）` = 单卡取最短墙钟耗时，多卡取各卡最短墙钟耗时的调和平均；`CUDA Event 耗时（ms）` = 仅 CUDA 路径记录的 `cudaEventElapsedTime` 耗时，Intel DSA 路径为 N/A；`单卡平均带宽（GB/s）` = 按十进制 `单卡总搬运量（字节） ÷ (耗时（秒） × 10^9)` 计算的各卡算术平均；`最慢卡带宽（GB/s）` 与 `最快卡带宽（GB/s）` = 并发各卡中的最小与最大单卡带宽；`逐字节校验` = 64 位位置相关种子校验全通过为 PASS。
