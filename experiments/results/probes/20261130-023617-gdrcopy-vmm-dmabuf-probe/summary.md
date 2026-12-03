# CUDA VMM (`gpuDirectRDMACapable=1`) 与 Linux `dma-buf` `mmap()` 跨进程映射补测汇总

## 设备与驱动能力查询（GPU 2）

| 能力项 | 返回值 |
| --- | --- |
| `cuDriverGetVersion` | 13020 |
| `VIRTUAL_MEMORY_MANAGEMENT_SUPPORTED (102)` | 1 |
| `GPU_DIRECT_RDMA_WITH_CUDA_VMM_SUPPORTED (116)` | 1 |
| `HANDLE_TYPE_POSIX_FILE_DESCRIPTOR_SUPPORTED (103)` | 1 |
| `DMA_BUF_SUPPORTED (124)` | 1 |
| `DMA_BUF_MMAP_SUPPORTED (152)` | 0 (cuDeviceGetAttribute rc=1) |

## 实测结果表

| 测试编号 | 进程模式 | 显存共享与映射方式 | GPU 卡数（张） | 映射显存大小（每卡） | 导出或 `gdr_pin_buffer` | CPU 地址映射（`gdr_map` / `mmap`） | H2D DSA 逐字节校验 | D2H DSA 逐字节校验 | 失败错误码或备注 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| V1-same-vmm-rdma0 | 同进程 | CUDA VMM (`gpuDirectRDMACapable=0`) + `gdrdrv` | 1 | 64 MB | 失败 | 失败 | 未执行 | 未执行 | pin_rc=22, map_rc=-999, info_rc=-999 |
| V1-same-vmm-rdma1 | 同进程 | CUDA VMM (`gpuDirectRDMACapable=1`) + `gdrdrv` | 1 | 64 MB | 成功 | 成功 | 通过 | 通过 | map=0.24ms, sync_rc=801 |
| V2-cross-vmm-rdma1 | 跨进程 | CUDA VMM (`gpuDirectRDMACapable=1`, POSIX FD) + `gdrdrv` | 1 | 64 MB | 失败 | 失败 | 未执行 | 未执行 | gpu2: pin_rc=22, map_rc=-999, info_rc=-999 |
| D1-same-dmabuf-cudamalloc-f0 | 同进程 | Linux `dma-buf` FD + `mmap()`（分配=cudaMalloc, flags=0） | 1 | 64 MB | 成功 | 失败 | 未执行 | 未执行 | export_ok(fd=71), mmap_errno=524 (Unknown error 524) |
| D1-same-dmabuf-cudamalloc-pcie | 同进程 | Linux `dma-buf` FD + `mmap()`（分配=cudaMalloc, flags=0x1） | 1 | 64 MB | 失败 | 失败 | 未执行 | 未执行 | cuMemGetHandleForAddressRange_rc=801 |
| D2-cross-dmabuf-cudamalloc-f0 | 跨进程 | Linux `dma-buf` FD（`SCM_RIGHTS`）+ `mmap()`（分配=cudaMalloc, flags=0） | 1 | 64 MB | 成功 | 失败 | 未执行 | 未执行 | gpu2: export_ok, mmap_errno=524 (Unknown error 524) |
| D2-cross-dmabuf-cudamalloc-pcie | 跨进程 | Linux `dma-buf` FD（`SCM_RIGHTS`）+ `mmap()`（分配=cudaMalloc, flags=0x1） | 1 | 64 MB | 失败 | 失败 | 未执行 | 未执行 | export_failed rc=801 gpu=2 |
| D3-same-dmabuf-vmm-f0 | 同进程 | Linux `dma-buf` FD + `mmap()`（分配=VMM-rdma1, flags=0） | 1 | 64 MB | 成功 | 失败 | 未执行 | 未执行 | export_ok(fd=71), mmap_errno=524 (Unknown error 524) |
| D3-same-dmabuf-vmm-pcie | 同进程 | Linux `dma-buf` FD + `mmap()`（分配=VMM-rdma1, flags=0x1） | 1 | 64 MB | 失败 | 失败 | 未执行 | 未执行 | cuMemGetHandleForAddressRange_rc=801 |
| D4-cross-dmabuf-vmm-f0 | 跨进程 | Linux `dma-buf` FD（`SCM_RIGHTS`）+ `mmap()`（分配=VMM-rdma1, flags=0） | 1 | 64 MB | 成功 | 失败 | 未执行 | 未执行 | gpu2: export_ok, mmap_errno=524 (Unknown error 524) |
| D4-cross-dmabuf-vmm-pcie | 跨进程 | Linux `dma-buf` FD（`SCM_RIGHTS`）+ `mmap()`（分配=VMM-rdma1, flags=0x1） | 1 | 64 MB | 失败 | 失败 | 未执行 | 未执行 | export_failed rc=801 gpu=2 |
