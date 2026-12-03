# GDRCopy 跨进程 CUDA IPC 映射与 Intel DSA 实测汇总

## 表 1：GDRCopy 跨进程 CUDA IPC 映射与读写正确性结果（测试 1、2、3）

| 测试编号 | 进程模式 | CUDA IPC 方式 | GPU 卡数（张） | 映射显存大小（每卡） | `gdr_pin_buffer` 结果 | `gdr_map` 结果 | H2D DSA 逐字节校验 | D2H DSA 逐字节校验 | 失败错误码或备注 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1-same-proc | 同进程（模拟 KVShrink） | 无（同进程 PyTorch tensor） | 1 | 64 MB | 成功 | 成功 | 通过 | 通过 | map=0.26ms, sync_rc=0 |
| T1-cross-pytorch | 跨进程（模拟 LMCache `lmcache_driven`） | PyTorch `_share_cuda_()` | 1 | 64 MB | 失败 | 失败 | 未执行 | 未执行 | gpu2: pin_rc=22, map_rc=-999, info_rc=-999 |
| T2-cross-raw | 跨进程（模拟 LMCache `lmcache_driven`） | 原生 `cudaIpcGetMemHandle` | 1 | 64 MB | 失败 | 失败 | 未执行 | 未执行 | gpu2: pin_rc=22, map_rc=-999, info_rc=-999 |
| T2-cross-vmm | 跨进程（模拟 LMCache `lmcache_driven`） | CUDA VMM（POSIX FD） | 1 | 64 MB | 失败 | 失败 | 未执行 | 未执行 | gpu2: pin_rc=22, map_rc=-999, info_rc=-999 |

## 表 2：单进程多卡跨 NUMA 亲和性带宽对比（测试 4，GPU 2 与 GPU 6，每次搬运 256 MB，20 次实测中位数）

测试 4 未运行或失败：跨进程 GDRCopy 映射未通过测试 1，跳过大显存与跨 NUMA 带宽测试
