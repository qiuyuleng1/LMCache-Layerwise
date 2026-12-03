# 双路 Xeon 6767P 服务器 Intel DSA 与 GPU 分跨 I/O Die 导致小块 H2D 掉速调查报告

日期：2026-12-02  
涉及主机：`h8263-6000d`（8× NVIDIA RTX 6000D，双路 Intel Xeon 6767P）、`L20x8`（`10.239.23.130`，8× NVIDIA L20，双路 Intel Xeon 6767P）  
对照主机：Folsom B300 服务器（8× NVIDIA B300 SXM6 AC，双路 Intel Xeon 6740P）

---

## 1. 一句话结论（执行摘要）

在双路 Intel Xeon 6767P 服务器（`h8263-6000d` 与 `L20x8`）上，每颗 CPU Socket 内部包含 **2 块独立 I/O Die（I/O Die 0 与 I/O Die 1）**，每块 I/O Die 各集成 2 颗片上 Intel DSA，但主板把全部 8 张 GPU 均挂在两个 Socket 的 **I/O Die 0** 下、**I/O Die 1 上没有插任何 GPU**【实测】。

当位于 I/O Die 1 的 4 颗 Intel DSA（`dsa4`、`dsa6`、`dsa12`、`dsa14`）向位于 I/O Die 0 的 GPU BAR1 发起 **H2D（主机内存 → 显存）写拷贝** 时，每条描述符固定多出约 `0.22 µs` 的跨片内 I/O Die 写通路开销，导致小块粒度（`1K / 4K / 8K`）吞吐大幅衰减【实测】：
- **单卡 TP=1 8K H2D**：I/O Die 0 的 `dsa0/2/8/10` 为 **31.0–32.4 GB/s**，I/O Die 1 的 `dsa4/6/12/14` 掉至 **17.2–17.8 GB/s**（慢约 **1.8×**；4K 时为 `20.8–22.1 GB/s` vs `10.2–10.5 GB/s`，慢约 **2.1×**）【实测】。
- **8 卡并发 TP=8 8K H2D（`Qwen3-32B` TP=8 实际 KV block 大小）**：I/O Die 0 对应 4 卡为 **21.0–21.3 GB/s**，I/O Die 1 对应 4 卡掉至 **15.6–15.9 GB/s**；由于 TP=8 每层计算必须 8 卡同步（`AllReduce`），**整机 8 卡同步有效 H2D 带宽被 4 颗慢 DSA 卡死在约 `14.4–15.9 GB/s`/卡（拖慢约 25%–30%）**【实测；实测推断】。
- **相同问题同时影响 `LMCache-Layerwise + Intel DSA` 与 `KVShrink`（`intel-accel-for-llm`）**，且已在独立主机 `L20x8` 上 100% 复现【实测】。
- **已排除所有软件/配置/硬件故障因素**：IOMMU 配置完全合规、8 颗 DSA 硬件 BAR0 MMIO 寄存器逐位一致、4 个引擎 25% 均分负载、Uncore 全满频，且纯主机内存 `DRAM → DRAM` 8K 拷贝与 `D2H`（GPU → 主机）8 颗 DSA 几乎完全一致【实测】。

---

## 2. 硬件拓扑图解：为什么一半 DSA 快、一半 DSA 慢

先用大白话说明 2 个硬件名词：
- **I/O Die（输入输出芯片片）**：Intel Xeon 6767P（Granite Rapids）每颗 CPU 封装内部由多块硅片组成（2 块计算 Die + 2 块 I/O Die）；PCIe 插槽与片上加速器（DSA / QAT / IAA）分别分布在 2 块 I/O Die 上。
- **PCIe Root Bus / Root Port（根总线 / 根端口）**：CPU 芯片内引出 PCIe 通道的根出口；可通过读取各 Root Bus 上 IIO 控制器的硬件寄存器（偏移 `0x4e8`）直接确认该总线归属哪块 I/O Die。

```mermaid
flowchart TB
    subgraph S0["Socket 0 (NUMA 0) — Intel Xeon 6767P"]
        subgraph S0_IOD0["I/O Die 0 (寄存器 0x4e8 = 0x01..0x06)"]
            DSA0["dsa0 (00:01.0) / dsa2 (05:01.0)<br/>快 DSA：单卡 8K H2D 31-32 GB/s"]
            SW0["PCIe Switch 36:00.0 (bus 35)<br/>GPU 0, GPU 1 (Gen5x16 2:1)"]
            SW1["PCIe Switch 46:00.0 (bus 45)<br/>GPU 2, GPU 3 (Gen5x16 2:1)"]
        end
        subgraph S0_CD["Compute Dies (2500 MHz) + 本地 DDR (756 GB)"]
            MEM0["片内互连 Mesh"]
        end
        subgraph S0_IOD1["I/O Die 1 (寄存器 0x4e8 = 0x21..0x26)"]
            DSA4["dsa4 (0a:01.0) / dsa6 (0f:01.0)<br/>慢 DSA：单卡 8K H2D 17-18 GB/s"]
            EMPTY0["bus 55 (2x Gen5x8 空) / bus 65 (Gen5x16 空)<br/>无 GPU"]
        end
        DSA0 -- "同 I/O Die H2D (快)" --> SW0
        DSA0 -- "同 I/O Die H2D (快)" --> SW1
        DSA4 -. "跨 I/O Die 写 GPU BAR1 (+0.22 us/desc 瓶颈)" .-> MEM0
        MEM0 -. "跨片内互连到 I/O Die 0" .-> SW1
    end

    subgraph S1["Socket 1 (NUMA 1) — Intel Xeon 6767P（完全镜像对称）"]
        subgraph S1_IOD0["I/O Die 0 (寄存器 0x4e8 = 0x01..0x06)"]
            DSA8["dsa8 (80:01.0) / dsa10 (85:01.0)<br/>快 DSA：单卡 8K H2D 31-32 GB/s"]
            SW2["PCIe Switch b6:00.0 (bus b5)<br/>GPU 4, GPU 5 (Gen5x16 2:1)"]
            SW3["PCIe Switch c6:00.0 (bus c5)<br/>GPU 6, GPU 7 (Gen5x16 2:1)"]
        end
        subgraph S1_CD["Compute Dies (2500 MHz) + 本地 DDR (756 GB)"]
            MEM1["片内互连 Mesh"]
        end
        subgraph S1_IOD1["I/O Die 1 (寄存器 0x4e8 = 0x21..0x26)"]
            DSA12["dsa12 (8a:01.0) / dsa14 (8f:01.0)<br/>慢 DSA：单卡 8K H2D 17-18 GB/s"]
            EMPTY1["bus d5 (Gen5x16, 仅插 1G 网卡) / bus e5 (2x Gen5x8 空)<br/>无 GPU"]
        end
        DSA8 -- "同 I/O Die H2D (快)" --> SW2
        DSA8 -- "同 I/O Die H2D (快)" --> SW3
        DSA12 -. "跨 I/O Die 写 GPU BAR1 (+0.22 us/desc 瓶颈)" .-> MEM1
        MEM1 -. "跨片内互连到 I/O Die 0" .-> SW3
    end
```

### `h8263-6000d` 与 `L20x8` 双 I/O Die 拓扑对照表【实测】

通过读取 `h8263-6000d` 全部 20 条 Root Bus 上 Intel IIO 设备 `0000:<bus>:00.0` 的配置空间寄存器 `0x4e8`（高字节 `0x01–0x06` 为 I/O Die 0，`0x21–0x26` 为 I/O Die 1）并结合 `hw_topo.py` 实测汇总如下：

| CPU Socket | 片内 I/O Die（寄存器 `0x4e8` 高字节） | 归属 Intel DSA 总线与设备 | 归属 PCIe Root Bus | `h8263-6000d` 实际挂载设备 | `L20x8` 实际挂载设备 |
| --- | --- | --- | --- | --- | --- |
| Socket 0（NUMA 0） | I/O Die 0（`0x01–0x06`） | bus `00`（`dsa0`）、bus `05`（`dsa2`） | `15`、`25`、`35`、`45` | `15`=NVMe，`25`=BMC，**`35`=GPU 0–1，`45`=GPU 2–3** | **`15`=GPU 0–1，`35`=GPU 2–3** |
| Socket 0（NUMA 0） | I/O Die 1（`0x21–0x26`） | bus `0a`（`dsa4`）、bus `0f`（`dsa6`） | `55`、`65` | 空置（无 GPU） | 无 GPU |
| Socket 1（NUMA 1） | I/O Die 0（`0x01–0x06`） | bus `80`（`dsa8`）、bus `85`（`dsa10`） | `95`、`a5`、`b5`、`c5` | **`b5`=GPU 4–5，`c5`=GPU 6–7** | **`95`=GPU 4–5，`b5`=GPU 6–7** |
| Socket 1（NUMA 1） | I/O Die 1（`0x21–0x26`） | bus `8a`（`dsa12`）、bus `8f`（`dsa14`） | `d5`、`e5` | `d5`=1G 网卡 I350，`e5`=空置（无 GPU） | 无 GPU |

表 2-1 逐列说明：`CPU Socket` = CPU 插槽与 NUMA 节点；`片内 I/O Die` = 从 `0000:<bus>:00.0` 偏移 `0x4e8` 读出的片内 Die 编码；`归属 Intel DSA 总线与设备` = 位于该 I/O Die 的 2 颗片上 DSA；`归属 PCIe Root Bus` = 位于该 I/O Die 的 PCIe 根总线号；后两列 = 两台服务器在该组总线上实际挂载的 GPU 与外设。

---

## 3. 标准化复现与图文证据（原版 `IAXL tensor_xfer` 实测）

为彻底排除 `LMCache-Layerwise` 或跨进程 `gdrdrv_xproc.ko` 的代码影响，以下两张图均直接调用**未做任何修改的 `intel-accel-for-llm-1119/benchmark/tensor_xfer`**（纯原版 `gdrdrv 2.6` + `IAXL DSA` 后端）在 `h8263-6000d` 实测生成【实测】。

### 3.1 图 1：TP=1 单卡同 GPU 逐 DSA 全尺寸对比图（最直观证据）

![h8263-6000d TP=1 同卡逐 DSA 带宽对比图](../../experiments/tensor_xfer_dsa_compare/tensor_xfer_tp1_per_dsa.png)

- **图 1 实验方式与坐标说明**：横轴为单次拷贝片段大小 `Fragment size (bytes)`（对数刻度，`1K, 4K, 8K, 16K, 32K, 64K, 128K, 256K, 512K, 1M, 2M`），纵轴为有效带宽 `Bandwidth (GB/s)`，浅黄区域标出常见 KV block 尺寸 `KV <= 64K`；上子图为 `H2D`（主机 DDR → GPU BAR1），下子图为 `D2H`（GPU BAR1 → 主机 DDR）。NUMA 0 固定使用 `GPU 0` + 本地 NUMA 0 内存依次测试 `dsa0/2/4/6`，NUMA 1 固定使用 `GPU 4` + 本地 NUMA 1 内存依次测试 `dsa8/10/12/14`；**实线 = I/O Die 0 的 4 颗 DSA，虚线 = I/O Die 1 的 4 颗 DSA**【实测】。
- **关键观察**：
  1. 上子图 `H2D` 在 `1K–64K` 清晰分裂为上下两束：`4K` 差 **2.1×**、`8K` 差 **1.8×**、`16K` 差 **1.6×**，到 `512K–2M` 后因为单条描述符搬运数据量大、`+0.22 µs/条` 被摊薄，8 条曲线重新收敛到 `~44 GB/s`【实测】。
  2. 下子图 `D2H` 8 条曲线从 `1K` 到 `2M` 几乎完全重合，说明 8 颗 DSA 设备本体及 BAR1 读通路均完全健康【实测】。
  3. 更换另一颗 PCIe Switch 上的 `GPU 2`（`48:00.0`）交叉验证：`GPU 2 + wq0.0` 的 8K H2D 仍为 `31.08 GB/s`，`GPU 2 + wq4.0` 仍为 `17.63 GB/s`，确认快慢严格绑定在 DSA 所在的 I/O Die 而非 GPU 编号【实测】。

### 3.2 图 2：TP=8 8 卡并发逐 rank / 逐 DSA 对比图（模拟真实 TP=8 满载）

![h8263-6000d TP=8 8 卡并发逐 rank/DSA 带宽对比图](../../experiments/tensor_xfer_dsa_compare/tensor_xfer_tp8_per_rank_dsa.png)

- **图 2 实验方式与坐标说明**：横轴为单次拷贝片段大小 `Fragment size (bytes)`（`1K` 到 `2M`），纵轴为每张卡实测并发带宽 `Per-rank Bandwidth (GB/s)`；直接调用 `tensor_xfer_benchmark.sh --ranks 8 --methods iaxl`，8 个独立进程同时起跑（`rank 0–7` 分别绑定 `GPU 0–7` 与 `wq0.0–wq14.0`，与 `KVShrink` TP=8 线上绑定 100% 相同）；**实线 = I/O Die 0（`rank 0, 1, 4, 5`），虚线 = I/O Die 1（`rank 2, 3, 6, 7`）**【实测】。
- **关键观察**：
  1. 在 `1K / 4K / 8K` H2D 下，`rank 2, 3, 6, 7`（走 I/O Die 1 的 `dsa4/6/12/14`）明显掉队：8K 时 `rank 0, 1, 4, 5` 达到 **20.99–21.25 GB/s**，而 `rank 2, 3, 6, 7` 仅 **15.58–15.91 GB/s**【实测】。
  2. 在 `>= 16K` H2D 及全部 `D2H` 下，由于每 2 张 GPU 共享 1 颗 Broadcom Gen5 Switch 的 `Gen5x16` 上行（2:1 超配），8 张卡共同被 Switch 上行压在 **20.6–22.3 GB/s**，I/O Die 1 的衰减恰好被 Switch 上限掩盖【实测】。

### 3.3 两张图的关键片段数值汇总表【实测】

| 场景与方向 | 片段大小（字节） | I/O Die 0（`dsa0/2/8/10`）实测范围（GB/s） | I/O Die 1（`dsa4/6/12/14`）实测范围（GB/s） | 差异倍数（Die 0 ÷ Die 1） |
| --- | --- | --- | --- | --- |
| TP=1 单卡 H2D | 1K（1,024） | 11.80–12.50 | 6.61–6.73 | 约 1.8× |
| TP=1 单卡 H2D | 4K（4,096） | 20.83–22.11 | 10.16–10.51 | 约 2.1× |
| TP=1 单卡 H2D | **8K（8,192）** | **30.98–32.40** | **17.24–17.83** | **约 1.8×** |
| TP=1 单卡 H2D | 16K（16,384） | 40.46–41.92 | 26.11–26.74 | 约 1.6× |
| TP=1 单卡 H2D | 32K（32,768） | 43.02–43.16 | 34.44–35.46 | 约 1.2× |
| TP=1 单卡 H2D | 2M（2,097,152） | 44.38–44.39 | 43.81–43.85 | 约 1.01× |
| TP=1 单卡 D2H | 8K（8,192） | 37.22–37.54 | 35.17–35.76 | 约 1.05× |
| TP=8 并发 H2D | 4K（4,096） | 18.40–19.55 | 9.96–10.21 | 约 1.9× |
| TP=8 并发 H2D | **8K（8,192）** | **20.99–21.25** | **15.58–15.91** | **约 1.34×** |
| TP=8 并发 H2D | 16K（16,384） | 21.61–21.87 | 20.61–21.32 | 约 1.04× |
| TP=8 并发 D2H | 8K（8,192） | 20.21–20.28 | 20.04–20.09 | 约 1.01× |

表 3-1 逐列说明：`场景与方向` = TP=1 单卡或 TP=8 8 卡并发与传输方向；`片段大小（字节）` = 每条 DSA 描述符搬运块大小；`I/O Die 0 实测范围（GB/s）` = `dsa0/2/8/10` 4 颗实测带宽最小至最大值；`I/O Die 1 实测范围（GB/s）` = `dsa4/6/12/14` 4 颗实测带宽最小至最大值；`差异倍数` = 两组带宽区间中值之比。数据取自 `tp1_per_dsa.csv` 与 `tp8_per_rank_dsa.csv`【实测】。

---

## 4. 真实推理端到端影响：TP=8 8 卡同步木桶效应实测

在 `h8263-6000d` 真实双容器 `vLLM 0.33.0` + `LMCache-Layerwise + Intel DSA` 跑 `Qwen3-32B` TP=8（32k token = 125 chunk = 每卡 `1.0486 GB`，每 block 8 KiB，128,000 条描述符/卡/请求）时，日志直接暴露出木桶效应【实测】：

| Intel DSA 队列 | 所属 Socket 与 I/O Die | 32k 请求 H2D 中位耗时（ms，360 次样本） | 折合单卡有效带宽（GB/s） | 同请求 `vllm.log` 逐层等待耗时示例（`inflight=1`） |
| --- | --- | --- | --- | --- |
| `wq0.0` | Socket 0，I/O Die 0 | 38.91 | 26.95 | 42.30–44.82 ms |
| `wq2.0` | Socket 0，I/O Die 0 | 38.30 | 27.38 | 42.30–44.82 ms |
| `wq4.0` | **Socket 0，I/O Die 1** | **73.01** | **14.36** | **73.41–78.63 ms** |
| `wq6.0` | **Socket 0，I/O Die 1** | **71.59** | **14.65** | **73.41–78.63 ms** |
| `wq8.0` | Socket 1，I/O Die 0 | 39.58 | 26.50 | 42.30–44.82 ms |
| `wq10.0` | Socket 1，I/O Die 0 | 39.47 | 26.57 | 42.30–44.82 ms |
| `wq12.0` | **Socket 1，I/O Die 1** | **71.52** | **14.66** | **73.41–78.63 ms** |
| `wq14.0` | **Socket 1，I/O Die 1** | **69.45** | **15.10** | **73.41–78.63 ms** |

表 4-1 逐列说明：`Intel DSA 队列` = 物理队列名；`所属 Socket 与 I/O Die` = 物理归属；`32k 请求 H2D 中位耗时（ms）` = `lmcache-layerwise-dsa-b4-unpinned` 全部 360 次 125-chunk 请求的纯 C++ Intel DSA H2D 中位耗时；`折合单卡有效带宽（GB/s）` = `1.048576 GB ÷ 中位耗时`；`同请求 vllm.log 逐层等待耗时示例` = `inflight=1` 同一请求（`04:02:39`）8 个 vLLM worker 实际 `layerwise-wait` 耗时范围【实测】。

**对 `KVShrink` 的同等影响【实测；实测推断】**：
- 核查 2026-11-26 `kvshrink-nozip-dsa` 的 TP=8 实测日志 `serve.log`，确认 `KVShrink` 绑定了完全相同的 8 条队列（`wq0.0|wq2.0|wq4.0|wq6.0|wq8.0|wq10.0|wq12.0|wq14.0`），且实际 KV 描述符块大小同样是 `8.00 KB`（`[kv_xfer] copy_chunks_batch: contiguous block size = 8.00 KB`），因此 `KVShrink` 在 `Qwen3-32B` TP=8 场景下同样受到完全一样的 4 颗慢 DSA 木桶限制。

---

## 5. 跨机器复现验证：`L20x8` 服务器（同款 `Xeon 6767P`）

为排除 `h8263-6000d` 单机故障、内核版本或 BIOS 版本问题，在另一台同款双路 `Xeon 6767P` 服务器 `L20x8`（`10.239.23.130`，内核 `6.8.0-100-generic`、BIOS `BH0.09.00`、8× NVIDIA L20 Gen4x16、原版 `gdrdrv 2.6`）上使用原版 `libgdrapi` 跑 128 MiB 单卡测试，**100% 复现完全相同的“4 快 4 慢”分裂**【实测】：

| `L20x8` 测试对（GPU PCIe 地址 + DSA 队列） | H2D 4K（GB/s） | H2D 8K（GB/s） | H2D 16K（GB/s） | D2H 4K（GB/s） | D2H 8K（GB/s） |
| --- | --- | --- | --- | --- | --- |
| GPU 0（`18:00.0`，bus `15`）+ `wq0.0` / `wq2.0` | **19.48 / 19.64** | **20.96 / 20.99** | 21.72 / 21.73 | 18.65 / 18.93 | 20.03 / 20.12 |
| GPU 0（`18:00.0`，bus `15`）+ `wq4.0` / `wq6.0` | **9.48 / 10.01** | **16.05 / 16.90** | 21.47 / 21.53 | 18.57 / 18.65 | 19.77 / 19.85 |
| GPU 2（`38:00.0`，bus `35`）+ `wq0.0` / `wq2.0` | **19.65 / 19.63** | **21.05 / 20.99** | 21.70 / 21.73 | 18.88 / 18.85 | 20.06 / 20.10 |
| GPU 2（`38:00.0`，bus `35`）+ `wq4.0` / `wq6.0` | **9.53 / 9.77** | **15.99 / 16.61** | 21.52 / 21.47 | 18.58 / 18.68 | 19.67 / 19.81 |
| GPU 4（`98:00.0`，bus `95`）+ `wq8.0` / `wq10.0` | **19.70 / 19.75** | **21.05 / 21.04** | 21.75 / 21.73 | 18.78 / 18.89 | 19.99 / 20.07 |
| GPU 4（`98:00.0`，bus `95`）+ `wq12.0` / `wq14.0` | **9.52 / 9.85** | **16.03 / 16.72** | 21.50 / 21.51 | 18.54 / 18.62 | 19.65 / 19.78 |
| GPU 6（`b8:00.0`，bus `b5`）+ `wq8.0` / `wq10.0` | **19.76 / 19.66** | **21.03 / 21.02** | 21.71 / 21.71 | 18.79 / 18.91 | 20.07 / 20.09 |
| GPU 6（`b8:00.0`，bus `b5`）+ `wq12.0` / `wq14.0` | **9.42 / 9.77** | **15.89 / 16.61** | 21.51 / 21.49 | 18.54 / 18.64 | 19.62 / 19.77 |

表 5-1 逐列说明：`L20x8 测试对` = `L20x8` 服务器被测 GPU 编号、PCIe 地址、所在 Root Bus 与 Intel DSA 队列；其余列 = 经原版 `libgdrapi` 搬运 128 MiB（3 次取最快）的有效带宽，单位 GB/s【实测】。

---

## 6. 排错清单与硬件底层证据链（已排除全部软件与配置嫌疑）

在定位到 I/O Die 拓扑之前，我们已逐项排除所有软件、驱动、频率与配置可能【实测】：

| 排查项 | 检查方法 | 实测结论 |
| --- | --- | --- |
| IOMMU 内核启动参数与域类型 | 检查 `/etc/default/grub`、`/proc/cmdline`、`dmesg`、`/sys/bus/pci/devices/*/iommu_group/type`、20 个 `dmar0`–`dmar19` 的 `cap`/`ecap` | 100% 合规：`intel_iommu=on,sm_on iommu=pt`、Scalable Mode 启用、20 个 DMAR 能力寄存器完全相同、全部 8 颗 DSA / 8 张 GPU / 4 颗 Switch 均为 `identity` 透传域、8 颗 DSA 均为 `pasid=1` / `ats_disable=0` / `prs_disable=0` / `bof=1` |
| `accel-config` 与 `lspci -vvv` 配置 | 对比 8 颗 DSA 的 `accel-config list`、sysfs 属性、`lspci -vvv` | 除设备编号与 MMIO 基址外 **0 项差异**（每颗均 4 engine 划入 `group*.0`、`read_buffers_allowed=192`、`tc_a=tc_b=1`、`wq*.0` `dedicated/user/size=256/max_batch=1024`、`MaxPayload=512B`、`ATS+/PASID+/PRI+`） |
| 硬件 BAR0 MMIO 寄存器 | 直接只读 `mmap` 8 颗 DSA 的 `resource0` 寄存器 | 8 颗 DSA 的 `VERSION`、`GENCAP`、`WQCAP`、`GRPCAP`、`ENGCAP`、`GENCFG`、`grp0`（`eng_bmp=0xf`、`flags=0xc000009`）、`wq0` 全部逐位一致 |
| 4 个硬件引擎负载均衡 | 通过 Linux `perf_event_open` 读 DSA PMU（`cat=1, bit=2, filter_eng=1<<e`） | `dsa0` 与 `dsa4` 均为 4 个引擎精确 25% 均分描述符（无单引擎卡死） |
| Uncore Die 实时频率 | 压测 `dsa0` 与 `dsa4` 期间实时读取 `uncore00..07/current_freq_khz` | 4 块 I/O Die 均锁定满频 `2,200 MHz`，4 块 Compute Die 均锁定满频 `2,500 MHz` |
| 纯主机内存 `DRAM → DRAM` 8K 拷贝 | 8 颗 DSA 逐一跑 13,107 × 8 KiB（107.4 MB）拷贝 | 8 颗 DSA 全部在 **46.06–47.38 GB/s**（差异 `< 0.2%`），证实 8 颗 DSA 自身完全正常 |
| 队列深度（QD）扫描与硬件 PMU | 用非批量纯 C 压测程序 `dsa_gpu_bench` 扫 `QD=1..64` 并读 DSA PMU | `QD=1` 差距微弱（`1.3 µs` vs `1.5 µs`）；`QD>=8` 时 `dsa0` 达 `34.6 GB/s` 而 `dsa4` 在 `18.3 GB/s` 撞墙；PMU `cat=2 bit=22` 每描述符周期数 D2H 几乎相等（`958` vs `1,007`），H2D 暴涨 **1.91×**（`1,335` vs `2,548`） |
| 跨 NUMA 交叉测试 | 测 `dsa0/2/4/6`（NUMA 0）写 `GPU 4`（NUMA 1）8K H2D | `dsa0/2` 跨 UPI 写 GPU 4 仍有 `22.5–22.6 GB/s`，反而快于 `dsa4/6` 同 Socket 写 GPU 0 的 `17.9–18.4 GB/s`（`dsa4/6` 跨 UPI 写 GPU 4 进一步掉到 `14.3 GB/s`） |

表 6-1 逐列说明：`排查项` = 被排查的可能根因；`检查方法` = 实际执行的命令或硬件读取手段；`实测结论` = 实测读出的证据与排除结果【实测】。

---

## 7. 为什么此前未发现 & 为什么 GPU 全在 I/O Die 0

1. **为什么之前 `KVShrink` 开发与测试没有暴露该问题【实测；源代码】**：
   - TP=1 / TP=2 时 `auto_config.sh` 仅顺序取到 `wq0.0`、`wq2.0`（全在 I/O Die 0），未用到 `wq4/6/12/14`；
   - B300 服务器是 4 NUMA × 1 颗 DSA（共 4 颗），不存在单 NUMA 内 4 颗 DSA 分跨 2 块 I/O Die；
   - `KVShrink` 线上日志未按队列打印 H2D 毫秒耗时，`tensor_xfer_benchmark_multi_ranks.py` 默认折线图仅画 `avg/max/min` 三条汇总线且 `>= 16K` 时被 PCIe Switch 2:1 掩盖；
   - 本次在 `LMCache-Layerwise` 数据面增加了逐队列耗时日志，才在 TP=8 首轮压测中一眼抓出。
2. **为什么两台 8 卡机器都把 GPU 插在 I/O Die 0【实测；实测推断】**：
   - `Xeon 6767P` 每颗 CPU 的 I/O Die 0 有 4 组 PCIe Root Bus（`15/25/35/45`），I/O Die 1 只有 2 组（`55/65`）；
   - 对于 4 颗 PCIe Switch（2:1 超配）接 8 张 GPU 的主板，每颗 CPU 只需 2 组 `Gen5x16` 上行；主板厂默认把同 Socket 的 2 颗 GPU Switch 都接在同一块 I/O Die 0 上以优化同 Socket GPU 间 P2P / NCCL AllReduce，将 I/O Die 1 留给网卡与扩展槽。

---

## 8. 解决思路与可行性评估

### 8.1 排除的不可行方案：4 颗快 DSA 各开 2 条 WQ 给 8 张 GPU 共用【实测】
- 参考 Folsom B300 服务器 `tensor_xfer_20261118_025858` 实测数据：4 张 GPU 独占 4 颗 DSA 时 8K H2D 为 **31.02 GB/s**，当 8 张 GPU 每 2 张共享 1 颗 DSA（各开 2 条 WQ）时，8K H2D 骤降为 **16.09 GB/s**（反而与当前慢队列差不多，且 D2H 也从 `35.02` 跌至 `24.15 GB/s`），因此不可行。

### 8.2 硬件方案：评估能否将 4 张 GPU（2 颗 PCIe Switch）改接到 I/O Die 1【实测；不确定】

`h8263-6000d` 两个 Socket 的 I/O Die 1 当前 PCIe Root Port 状态实测如下：

| CPU Socket | I/O Die 1 Root Port | 硬件通道能力（`LnkCap`） | 当前状态（`SltSta`） | 当前占用设备 |
| --- | --- | --- | --- | --- |
| Socket 0（NUMA 0） | `0000:55:02.0`、`0000:55:06.0` | 2 个 `Gen5x8`（合 16 通道） | `PresDet-`（空置） | 无 |
| Socket 0（NUMA 0） | `0000:65:02.0` | **`Gen5x16`**（32 GT/s） | `PresDet-`（空置） | 无 |
| Socket 1（NUMA 1） | `0000:d5:02.0` | **`Gen5x16`**（32 GT/s） | `PresDet+`（已用） | Intel I350 1G 网卡（仅占 `Gen2x4`，`SLOT12`） |
| Socket 1（NUMA 1） | `0000:e5:02.0`、`0000:e5:06.0` | 2 个 `Gen5x8`（合 16 通道） | `PresDet-`（空置） | 无 |

表 8-1 逐列说明：`CPU Socket` = CPU 插槽与 NUMA 编号；`I/O Die 1 Root Port` = 归属 I/O Die 1 的根端口 PCIe 地址；`硬件通道能力` = `lspci -vvv` 实测最大速率与通道数；`当前状态` = 在位检测位；`当前占用设备` = 当前挂接外设【实测】。

- **预期收益（若物理上可改线）**：将 Socket 0 的 Switch `46:00.0`（GPU 2–3）改接到 `65:02.0`、Socket 1 的 Switch `c6:00.0`（GPU 6–7）改接到 `d5:02.0`（1G 网卡移至他槽）或合并为 x16 后的 `e5:02.0`，使每块 I/O Die 呈现 **2 颗 DSA 对 2 张本地 GPU**；TP=8 8K H2D 木桶短板预计从 **`14.4–15.9 GB/s` 提升至 `21.0–21.3 GB/s`（+35%–45%）**，整机 8 卡同步有效带宽从 `~115–127 GB/s` 提升至 `~168–170 GB/s`，`KVShrink` 与 `LMCache-Layerwise + DSA` 共同受益【实测推断】。
- **待硬件/机房同事现场确认的事项【不确定】**：① 主板与 4 颗 Broadcom Switch 之间是可插拔 MCIO 线缆还是固定 PCB 背板；② 改线后 I/O Die 1 上本地 DSA 写本地 GPU 的实测验证；③ 同 Socket GPU 间 NCCL P2P 跨 I/O Die 的影响评估。

### 8.3 软件侧说明（若暂无法改动硬件）
- 在 `16 KiB` 及以上块大小时，8 卡并发本身受 Broadcom PCIe Switch 2:1 上行压在 `~21–22 GB/s`，I/O Die 1 衰减基本消失【实测】；
- 在 `8 KiB` TP=8 场景下，可在服务端核查关闭 H2D 描述符 `IDXD_OP_FLAG_CC` 或调整 `traffic_class` 是否有局部缓解（尚待实测验证）【不确定】；但更核心的高并发 TTFT 瓶颈来自 `LMCache-Layerwise` 当前的同步加载（`load_async=False`）护航效应，应独立通过动态同步/异步加载优化解决。

---

## 9. 原始数据、复现脚本与文件绝对路径索引

```text
本报告路径: /home/pese/qiuyu/lmcache-upstream/xeon6767p-dsa-gpu-iodie-mismatch.zh-CN.md
图 1（TP=1 逐 DSA 对比图）: /home/pese/qiuyu/lmcache-upstream/tensor_xfer_dsa_compare/tensor_xfer_tp1_per_dsa.png
图 2（TP=8 逐 rank/DSA 对比图）: /home/pese/qiuyu/lmcache-upstream/tensor_xfer_dsa_compare/tensor_xfer_tp8_per_rank_dsa.png
TP=1 原始日志与 CSV: /home/pese/qiuyu/lmcache-upstream/tensor_xfer_dsa_compare/tp1_raw.log
TP=1 汇总 CSV: /home/pese/qiuyu/lmcache-upstream/tensor_xfer_dsa_compare/tp1_per_dsa.csv
TP=8 原始日志: /home/pese/qiuyu/lmcache-upstream/tensor_xfer_dsa_compare/tp8_raw.log
TP=8 汇总 CSV: /home/pese/qiuyu/lmcache-upstream/tensor_xfer_dsa_compare/tp8_per_rank_dsa.csv
独立采集与画图脚本: /home/pese/qiuyu/lmcache-upstream/tensor_xfer_dsa_compare/run_and_plot_per_dsa.py
一键复现入口脚本: /home/pese/qiuyu/lmcache-upstream/tensor_xfer_dsa_compare/run_per_dsa_tensor_xfer.sh
TP=8 端到端实测结果目录: /home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261202-034151-qwen3-32b-tp8-32k-dsa-numa
历史 KVShrink TP=8 服务日志: /home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261126-093835-qwen3-32b-tp8-32k-layerwise-memcpy/kvshrink-nozip-dsa/serve.log
B300 tensor_xfer 历史对照目录: /home/pese/qiuyu/B300/intel-accel-for-llm-b300/bench-results/tensor_xfer_20261118_025858
```
