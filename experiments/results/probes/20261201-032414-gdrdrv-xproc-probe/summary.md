# `gdrdrv_xproc.ko` 跨进程显存映射 + Intel DSA 阶段 2 实测报告（2026-12-01）

## 1. 实验目的与环境配置

- **验证问题**：验证只修改 `gdrdrv` 内核驱动（独立测试模块 `gdrdrv_xproc.ko`，与宿主机原版 `gdrdrv.ko` 并存，完全不动 `nvidia.ko`），在“进程 A 同进程 `gdr_pin_buffer` + `GDRDRV_IOC_EXPORT_MR` 导出匿名 fd → Unix socket `SCM_RIGHTS` 传给进程 B → 进程 B `mmap` 映射 BAR1 并驱动 Intel DSA SVA 搬运”模式下，安全性、跨进程字节正确性、跨进程内存序可见性、多块显存注册以及双方正常/异常（`kill -9`）退出时的内核稳定性与显存回收是否全部达标。
- **测试程序与硬件**：
  - 探针代码：`gdr_xproc_probe.c`（在 `iaxl.vllm` 容器内以 `-Wall -Wextra` 零告警编译为 `libgdr_xproc_probe.so`）+ `probe_gdr_xproc.py`（`multiprocessing` `spawn` 模式启动独立进程 A 与进程 B）。
  - 硬件绑定：GPU 6（NVIDIA RTX 6000D，PCIe `0000:c8:00.0`，NUMA 节点 1，85,651 MiB VRAM / 131,072 MiB BAR1）+ Intel DSA 队列 `wq12.0`（`dsa12`，NUMA 节点 1，`mode=dedicated`，`block_on_fault=1`，`max_batch_size=1024`）。
  - 驱动并存隔离：`gdrdrv_xproc.ko` 临时通过 `insmod` 加载（动态主设备号 494，设备节点 `/dev/gdrdrv_xproc`），宿主机原版 `gdrdrv.ko`（主设备号 504，设备节点 `/dev/gdrdrv`）全程未卸载、未改动；测试完成后已干净执行 `rmmod gdrdrv_xproc` 并删除 `/dev/gdrdrv_xproc`。

## 2. 全部 7 项实测用例结果汇总（`X0`–`X6`，7/7 全部通过）

| 用例编号 | 验证目标 | 显存规模与层数 | 进程 B 是否建立 CUDA 上下文 | 核心实测数据 | 结束后 `nv_get_pages_refcount` / `active_export_count` | 结束后 GPU 6 显存占用（MiB） / BAR1 占用（MiB） | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `X0-security` | 跨进程安全隔离与非法参数拒绝（8 项子检查） | 4 MB × 1 块 | 否 | 跨进程调原 fd `ioctl`/`mmap` 均返 `EACCES(13)`；`export_fd` 调 `ioctl` 返 `ENOTTY(25)`；非零偏移/错长度/`MAP_PRIVATE` 均返 `EINVAL(22)`；第 1 次 `mmap` 成功、第 2 次 `mmap` 返 `EBUSY(16)` | `0 / 0` | `0 / 0` | **通过（8/8）** |
| `X1-basic-dsa` | 跨进程 `mmap` + Intel DSA 32 KB 分块批量 D2H/H2D 逐字节校验（位置相关非均匀数据） | 64 MB × 1 块 | 否 | 进程 A `pin+export=0.182 ms`（`sync_rc=0`）；进程 B `mmap=0.094 ms`；Intel DSA D2H **33.22 GB/s**（64 MB 零错误）；Intel DSA H2D **27.10 GB/s**（进程 A `cudaMemcpy` 校验 64 MB 零错误） | `0 / 0` | `0 / 0` | **通过** |
| `X2-ordering` | 跨进程内存序可见性（进程 A 仅用 PyTorch GPU kernel `torch.equal`，零 `cudaMemcpy`；反向经 CUDA IPC event 同步后 DSA D2H） | 16 MB × 1 块，每模式 100 轮（共 200 轮往返） | 是（仅用于导入 CUDA IPC event） | `no-flush` 模式（仅等 DSA completion，不加 BAR1 读回）：H2D GPU kernel **100/100 通过**，D2H DSA **100/100 通过**；`bar1-read-flush` 模式（加 1 次 BAR1 32 位只读 + `sfence`，均值开销 **2.40 μs**）：H2D **100/100 通过**，D2H **100/100 通过** | `0 / 0` | `0 / 0` | **通过（200/200）** |
| `X3-multi-mr` | 多层独立显存注册与 `SCM_RIGHTS` 分批（16 fd/批）传递，每层唯一数据种子防串扰 | 4 MB × 64 层（共 256 MB） | 否 | 64 层 `pin+export` 总耗时 **61.45 ms**；64 层跨进程 `mmap` 总耗时 **0.60 ms**；D2H 逐字节校验 **64/64 通过**；H2D 后进程 A GPU kernel 校验 **64/64 通过** | `0 / 0` | `0 / 0` | **通过（64/64）** |
| `X4-normal-exit` | 两种正常退出顺序（先 B 后 A；以及先 A `unpin` + `cudaFree` + 彻底退出后，进程 B 晚 1 秒再做 DSA D2H 再关闭） | 64 MB × 1 块（每种顺序各 1 次） | 否 | `B_first`：B 关后中间计数 `1 / 0`，A 退后 `0 / 0`；`A_first`：A 彻底退出 1 秒后中间计数仍为 `1 / 1`，B 继续完成 64 MB Intel DSA D2H 校验 **100% 一致**，B 关闭后释放归零 | `0 / 0` | `0 / 0` | **通过（2/2）** |
| `X5-worker-kill9` | 进程 B 持续运行 64 MB Intel DSA D2H+H2D 循环期间对进程 A 发 `SIGKILL`（`kill -9`） | 64 MB × 1 块 | 否 | 进程 A `exitcode=-9`；杀前完成 14 轮、**杀后继续完成 22 轮 64 MB 往返搬运**，`dsa_errors=0`，`verify_errors=0`；A 死后 B 存活期计数 `1 / 1`；B 关闭后自动归零且显存完全回收 | `0 / 0` | `0 / 0` | **通过** |
| `X6-server-kill9` | 进程 B 持续运行 64 MB Intel DSA D2H 循环期间对进程 B 发 `SIGKILL`（`kill -9`） | 64 MB × 1 块 | 否 | 进程 B `exitcode=-9`；B 死后立刻观察 `nv_get_pages_refcount=1`、`active_export_count=0`；进程 A GPU 校验原 64 MB 完好且可正常 GPU 改写与 `unpin`（`unpin_errno=0`） | `0 / 0` | `0 / 0` | **通过** |

表列说明：`用例编号` = 测试用例唯一标识；`验证目标` = 该用例覆盖的核心技术或安全风险点；`显存规模与层数` = 每次测试分配并映射的 GPU 显存大小与块数；`进程 B 是否建立 CUDA 上下文` = 模拟 `lmcache server` 的进程 B 是否初始化 CUDA（选“否”证明纯 Linux 用户态进程无 CUDA 上下文也能用 Intel DSA 搬运进程 A 的 GPU 显存）；`核心实测数据` = 该用例实测耗时、带宽、错误数与通过轮次；`结束后 nv_get_pages_refcount / active_export_count` = 从 `/proc/driver/gdrdrv_xproc/params` 读出的驱动内部资源计数；`结束后 GPU 6 显存占用（MiB） / BAR1 占用（MiB）` = `nvidia-smi -q -i 6` 读出的显存和 BAR1 窗口残留占用；`结论` = 用例通过状态。

## 3. 内核健康度与卸载复原核查

- **全过程内核日志（`dmesg_step2_full.log`）**：从 `insmod gdrdrv_xproc.ko` 到跑完 `X0`–`X6` 再到 `rmmod gdrdrv_xproc`，全过程仅输出 9 行驱动日志（4 行 `gdrdrv_init` 信息、4 行 `X0-security` 故意触发的非法参数拒绝日志、1 行 `gdrdrv_cleanup` 注销信息），**0 条 `WARN_ON`、0 条内核 `Oops`、0 条 NVIDIA `Xid`、0 条 `PCIe AER`、0 条 IOMMU 页错误**。
- **宿主机复原确认**：`rmmod gdrdrv_xproc` 一次成功，`/dev/gdrdrv_xproc` 与 `/proc/driver/gdrdrv_xproc` 已清除，宿主机原版 `gdrdrv`（主设备号 504）与 `/dev/gdrdrv` 全程未受影响，GPU 6 显存与 BAR1 占用均回归 `0 MiB`。
