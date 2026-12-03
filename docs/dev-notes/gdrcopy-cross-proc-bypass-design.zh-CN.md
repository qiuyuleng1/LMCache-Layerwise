# 交接文档：调研修改 GPUDirect RDMA / `gdrdrv` 源码绕过 `gdr_pin_buffer` 与 `gdr_map` 跨进程限制（2026-11-30）

你接手用户 qiuyu 的一项专题调研任务。请先完整读完本文件，再根据需要阅读第 6 节列出的源码和报告，然后再回复用户。

---

## 目录

**常用快速入口**：
- [总进度表（全部阶段与 Sub-step 状态）](#93-细粒度-sub-step-推进清单与当前进度每完成一个-sub-step-汇报一次)
- [阶段 3 各 Sub-step 验收标准与 Confidence Level](#108-细粒度实施步骤分步验收标准与每步-confidence-level-评估)
- [评审修订总表（实施必看）](#10108-按原文章节汇总的修订清单) · [PoC Fail-Fast 拍板规则](#101010-用户拍板修订2026-12-01poc-阶段-fail-fast直接-abort严禁静默回退) · [Sub-step 3.1 验收](#1011-sub-step-31-真实-gpu--intel-dsa-硬件验收记录2026-12-01-实测88-全部通过宿主机已复原) · [Sub-step 3.2 验收](#1012-sub-step-32-控制面实测验收记录2026-12-01-实测全部通过宿主机已复原) · [Sub-step 3.3 验收](#1013-sub-step-33-数据面与单卡真实-vllm-端到端验收记录2026-12-01-实测全部通过宿主机已复原) · [Sub-step 3.4 阶段 1（TP=2）验收与对比](#1014-sub-step-34-阶段-1tp2-qwen3-32b验收与横向性能对比记录2026-12-02-实测) · [多 L1 NUMA 方案与验证](#1015-tp8-双-numa-亲和性优化方案与实现多-l1-池按-gpu-rank-路由--亲和线程-cpu-绑核) · [TP=8 32k 首轮实测与对比](#1016-sub-step-34-阶段-2--41tp8-32k-qwen3-32b首轮实测与横向性能对比2026-12-02-实测) · [后续 2 项核心 TODO](#1017-后续-2-项核心-todo排查-dsa-4-快-4-慢-队列原因--拆解--numa-变慢归因)

**完整章节导航**：
- [1. 和用户沟通的硬性规则](#1-和用户沟通的硬性规则必须严格遵守高于一切)
- [2. 本次新会话的核心任务](#2-本次新会话的核心任务)
- [3. 已经实测和源码核实完毕的事实](#3-已经实测和源码核实完毕的事实请直接采信无需重复验证)
  - [3.1 宿主机与驱动环境](#31-宿主机与驱动环境实测)
  - [3.2 原版 `gdrdrv` 与 `dma-buf` 跨进程探针全部实测结果](#32-原版-gdrdrv-与-dma-buf-跨进程探针全部实测结果实测)
  - [3.3 为什么原版拒绝跨进程的完整官方源码证据链](#33-为什么原版拒绝跨进程的完整官方源码证据链原文源代码)
- [4. 3 条“改源码绕过”技术候选路径](#4-新会话应重点分析的-3-条改源码绕过技术候选路径)
  - [候选路径 1：只改 `gdrdrv.c`（Pin 在 worker、Map 在 server，已拍板采用）](#候选路径-1最值得优先深入研究只改-gdrdrvc拆分pin-在-vllm-workermap-在-lmcache-server)
  - [候选路径 2：修改本机 `nv-dmabuf.c`](#候选路径-2修改本机-nvidia-驱动胶水层-usrsrcnvidia-5959107nvidianv-dmabufc)
  - [候选路径 3：修改 `open-gpu-kernel-modules` 的 `p2p.c` / `third_party_p2p.c`](#候选路径-3修改-nvidiaopen-gpu-kernel-modules-的-p2pc--third_party_p2pc)
- [5. `lmcache_driven` 目标性能参照（TP=8 32k 已测基线）](#5-lmcache_driven-目标性能参照tp8-32k-已测基线)
- [6. 关键文件绝对路径索引](#6-关键文件绝对路径索引)
- [7. 底层概念、本机 BAR 实测与函数调用链核实](#7-底层概念本机-bar-实测与函数调用链核实2026-12-01-补充)
  - [7.1 已建立的本地源码工作副本](#71-已建立的本地源码工作副本实测)
  - [7.2 关键底层名词大白话说明](#72-关键底层名词大白话说明)
  - [7.3 `gdr_pin_buffer` 与 `gdr_map` 完整分层调用链核实](#73-gdr_pin_buffer-与-gdr_map-完整分层调用链核实拆分为-3-张独立表)
  - [7.4 宿主机内核编译环境、Docker 隔离边界与 Linux 6.8 内核符号核实](#74-宿主机内核编译环境docker-隔离边界与-linux-68-内核符号核实2026-12-01-实测)
- [8. 改法二（仅修改 `gdrdrv.ko`）4 阶段完整实现计划](#8-改法二仅修改-gdrdrvko4-阶段完整实现计划2026-12-01-拟定待审批)
  - [8.1 总体路线与 4 阶段总览](#81-总体路线与-4-阶段总览)
  - [8.2 阶段 1：`gdrdrv_xproc.ko` 最终实施设计](#82-阶段-1gdrdrvhgdrdrvcmakefile-最终实施设计完整安全方案--独立并存模块-gdrdrv_xprocko)
  - [8.3 阶段 2：双进程最小探针 6 项实测用例](#83-阶段-2双进程最小探针-6-项实测用例)
  - [8.4 阶段 3：`LMCache-Layerwise` 插件改造落点](#84-阶段-3lmcache-layerwise-插件改造落点不动-vllm-与-lmcache-主仓)
  - [8.5 阶段 4：TP=8 性能基准对比与部署演进](#85-阶段-4tp8-性能基准对比与部署演进)
- [9. 已拍板的设计决策、各阶段信心评估与分步推进清单](#9-已拍板的设计决策各阶段信心评估与分步推进清单2026-12-01-更新)
  - [9.1 已拍板的设计决策](#91-已拍板的设计决策)
  - [9.2 各阶段信心水平评估（实测前基线）](#92-各阶段信心水平评估2026-12-01-实测前基线)
  - [9.3 细粒度 Sub-step 推进清单与当前进度](#93-细粒度-sub-step-推进清单与当前进度每完成一个-sub-step-汇报一次)
  - [9.4 阶段 1 验收记录](#94-阶段-1-验收记录2026-12-01-实测)
  - [9.5 阶段 2 实测验收记录（7/7 全部通过）](#95-阶段-2-实测验收记录2026-12-01-实测77-全部通过零内核告警)
  - [9.6 跨进程单卡带宽摸底、变种 1 vs 变种 2 对齐与关键核查结论](#96-跨进程单卡带宽摸底变种-1-vs-变种-2-对齐与关键核查结论2026-12-01)
- [10. 阶段 3 变种 2 详细设计方案：`LMCache-Layerwise` 接入跨进程 Intel DSA 替换整条路径](#10-阶段-3-变种-2-详细设计方案lmcache-layerwise-接入跨进程-intel-dsa-替换整条路径2026-12-01待-review)
  - [10.1 设计目标与不可逾越的硬性约束](#101-设计目标与不可逾越的硬性约束)
  - [10.2 从 `intel-accel-for-llm-1119` 吸收的 Intel DSA 启用经验与单进程多卡改造要点](#102-从-intel-accel-for-llm-1119-吸收的-intel-dsa-启用经验与单进程多卡改造要点源代码)
  - [10.3 整体架构与零侵入扩展点核查](#103-整体架构与零侵入扩展点核查已核实目标服务镜像内-lmcache-f7a4efb-全部接口实测源代码)
  - [10.4 控制面设计：启动注册期跨进程 BAR1 导出、去重、`SCM_RIGHTS` 通道与回收](#104-控制面设计启动注册期跨进程-bar1-导出去重scm_rights-通道与回收)
  - [10.5 数据面设计：`L2TD` ↔ Paged KV 寻址、无 GIL 批量展开、不做相邻块合并与自动回退](#105-数据面设计l2td--paged-kv-寻址无-gil-批量展开不做相邻块合并与自动回退)
  - [10.6 同步与事务一致性设计](#106-同步与事务一致性设计重点防竞态与防踩坑)
  - [10.7 涉及仓库与文件改动清单](#107-涉及仓库与文件改动清单)
  - [10.8 细粒度实施步骤、分步验收标准与每步 Confidence Level 评估](#108-细粒度实施步骤分步验收标准与每步-confidence-level-评估)
  - [10.9 已知局限性与请外部 AI Reviewer 重点审阅的 6 个硬核问题](#109-已知局限性与请外部-ai-reviewer-重点审阅的-6-个硬核问题)
  - [10.10 评审结论与修订说明（实施以此节为准）](#1010-评审结论与修订说明2026-12-01-评审第-96-节与第-101109-节原文保持不动实施时凡与第-1010-节冲突之处一律以第-1010-节为准)
    - [10.10.1 评审范围、方式与总结论](#10101-评审范围方式与总结论)
    - [10.10.2 第 10.10 节用到的名词（大白话）](#10102-第-1010-节用到的名词大白话)
    - [10.10.3 8 个高风险问题与修订方法](#10103-8-个高风险问题问题证据对第-101109-节原文的修订方法)
    - [10.10.4 优化建议（不阻塞实施）](#10104-优化建议不阻塞实施)
    - [10.10.5 第 10.9 节 6 个疑点的结论](#10105-第-109-节-6-个疑点的结论)
    - [10.10.6 第 10.8 节 Confidence Level 的修订](#10106-第-108-节-confidence-level-的修订)
    - [10.10.7 第 9.6 节与第 10 节里需要更正或补充的事实](#10107-第-96-节与第-10-节里需要更正或补充的事实)
    - [10.10.8 按原文章节汇总的修订清单](#10108-按原文章节汇总的修订清单)
    - [10.10.9 评审对照用到的文件](#10109-评审对照用到的文件)
    - [10.10.10 用户拍板修订：PoC 阶段 Fail-Fast（直接 `abort()`，严禁静默回退）](#101010-用户拍板修订2026-12-01poc-阶段-fail-fast直接-abort严禁静默回退)
  - [10.11 Sub-step `3.1` 真实 GPU + Intel DSA 硬件验收记录](#1011-sub-step-31-真实-gpu--intel-dsa-硬件验收记录2026-12-01-实测88-全部通过宿主机已复原)
  - [10.12 Sub-step `3.2` 控制面实测验收记录](#1012-sub-step-32-控制面实测验收记录2026-12-01-实测全部通过宿主机已复原)
  - [10.13 Sub-step `3.3` 数据面与单卡真实 vLLM 端到端验收记录](#1013-sub-step-33-数据面与单卡真实-vllm-端到端验收记录2026-12-01-实测全部通过宿主机已复原)
  - [10.14 Sub-step `3.4` 阶段 1（TP=2 `Qwen3-32B`）验收与横向性能对比记录](#1014-sub-step-34-阶段-1tp2-qwen3-32b验收与横向性能对比记录2026-12-02-实测)
  - [10.15 TP=8 双 NUMA 亲和性优化方案与实现（多 L1 池 + 亲和线程绑核）](#1015-tp8-双-numa-亲和性优化方案与实现多-l1-池按-gpu-rank-路由--亲和线程-cpu-绑核)
  - [10.16 Sub-step `3.4` 阶段 2 + `4.1`（TP=8 32k `Qwen3-32B`）首轮实测与横向性能对比](#1016-sub-step-34-阶段-2--41tp8-32k-qwen3-32b首轮实测与横向性能对比2026-12-02-实测)
  - [10.17 后续 2 项核心 TODO：排查 DSA “4 快 4 慢”队列原因 + 拆解 `*-numa` 变慢归因](#1017-后续-2-项核心-todo排查-dsa-4-快-4-慢-队列原因--拆解--numa-变慢归因)

---

## 1. 和用户沟通的硬性规则（必须严格遵守，高于一切）

1. **全程用中文回答。**
2. **禁止代词、禁止回指、保持完整主谓宾**：
   - 不写“它 / 这个 / 那块 / 两者 / 前者 / 后者 / 这一步 / 上面那张表 / 第 3 节说的 / 方案 B”。
   - 每次提到某个函数、变量、代码行、路径或方案，都重新写出完整名称、所在文件和具体作用；每条回复必须能脱离上下文单独读懂。
3. **每条结论必须标注信息来源，严禁把猜测说成事实**：
   - 必须使用明确标签：`【实测】`、`【原文】`（须核对原文确有其话）、`【源代码】`（写明文件与行号）、`【源代码推断】`（写出推理链和薄弱点）、`【记忆】`、`【不确定】`。
   - 不确定的内容必须在开头直接说“不确定”。
4. **讲底层原理用大白话**：用户不熟悉 C++、Linux 内核驱动、页表和多线程术语，使用 `tgid`、`VMA`、`PFN`、`BAR1`、`SVA`、`SCM_RIGHTS` 等概念前，先用一句大白话解释清楚含义。
5. **不要埋头做事，多与用户交互**：
   - 用户提问时，先给出基于已有证据的回答和下一步方案，然后停下来等用户决定；**严禁未经用户批准自己写测试脚本、编译内核模块或开跑实验**。
   - 不要一次连续做超过 2–3 步的长链路深挖而不向用户汇报。
6. **表格规范**：
   - 一行 = 一个配置/方案；每个变化维度单独占一列，带全名和单位；表后必须逐列解释列名含义、单位和计算方式；禁止出现未定义的符号（如 `n`）。
7. **文件路径格式**：
   - 给出文件路径时，统一写成绝对路径并放在 ```text 代码块里（一行一项），不要在正文里把路径渲染成可点击链接或行内代码。
8. **共享宿主机与内核模块操作红线（极其重要）**：
   - 本机 `h8263-6000d` 是多人共用服务器（别的用户会不定期用 GPU 0–3）。
   - **绝对不能修改 `/usr/src/gdrdrv-2.6/` 或 `/usr/src/nvidia-595.91.07/` 原目录**（若后续经用户批准做实验，须复制到 `/home/pese/qiuyu/lmcache-upstream/` 下独立工作目录）。
   - **绝对不能擅自编译、卸载或重载 `gdrdrv.ko` / `nvidia.ko` 内核模块**；任何涉及 `sudo` 或内核模块变更的操作，必须先给出完整安全评估和回滚方案，由用户确认并由用户自己在终端执行 `sudo`（禁止在自动化终端里跑需要输密码的 `sudo`）。
   - 不做 `git commit`、`git push`，删除任何文件前先问用户。

---

## 2. 本次新会话的核心任务

- **大背景与已定路线**：
  - 我们的最终目标是把 Intel KVShrink（IAXL，核心是 Intel QAT 硬件压缩 + Intel DSA 硬件 DMA 拷贝 + 逐层加载流水线）更好地集成到 LMCache MP 模式中。
  - **重要战略决定（2026-11-30 用户已明确拍板）**：**不走 `engine_driven` 路线，坚持走 `lmcache_driven` 路线**（与 LMCache CUDA 默认路线、同事 zxue2 的 `LMCache-Layerwise` 插件路线保持一致）。请新会话**不要再向用户建议转回 `engine_driven` 路线**，把全部精力聚焦在如何在 `lmcache_driven` 模式下打通跨进程显存映射与 Intel DSA 拷贝。
- **为什么遇到跨进程限制**：
  - LMCache MP 模式默认的 `lmcache_driven` 路径中，vLLM worker 进程持有 GPU KV 显存，独立运行的 `lmcache server` 进程通过 CUDA IPC 访问这块显存并执行数据搬运；同事 zxue2 的 `LMCache-Layerwise` 逐层加载插件也基于 `lmcache_driven` 路径。
  - 在 KVShrink 中，Intel DSA 通过 GDRCopy（`gdr_pin_buffer` + `gdr_map`）把 GPU 显存映射到 PCIe BAR1 并挂入当前进程的 CPU 页表，再由 Intel DSA 以共享虚拟地址（SVA）直接做 DDR ↔ GPU BAR1 搬运，完全不占 GPU SM 和 GPU 拷贝引擎（CE）。
  - 但我们已通过实测与官方源码证明：**未修改的原版 `gdrdrv 2.6` + NVIDIA 驱动 `595.91.07`（CUDA 13.2）拒绝在 `lmcache server` 独立进程中对 vLLM worker 的跨进程显存做 `gdr_pin_buffer` / `gdr_map`**。
- **本会话要回答的核心问题（任务 1）**：
  1. **能不能通过修改 GPUDirect RDMA 相关源码（特别是开源的 `gdrdrv` 内核驱动、或者 NVIDIA 驱动 `nv-dmabuf.c` / `open-gpu-kernel-modules`）来绕过 `gdr_pin_buffer` 和 `gdr_map` 不支持跨进程的限制，从而在 `lmcache_driven` 模式下让 `lmcache server` 进程直接用 Intel DSA 搬运 vLLM worker 的 GPU 显存？**
  2. 如果技术上能绕过，具体需要改哪些源码位置、怎么设计跨进程生命周期与内存安全（避免进程异常退出导致内核 Oops / 显存泄漏 / IOMMU 页错误）、怎么设计跨进程授权安全边界（不破坏普通进程隔离），以及如何与 Intel DSA SVA 和 `CU_POINTER_ATTRIBUTE_SYNC_MEMOPS` 配合？
  3. 明确每条改造路径（改 `gdrdrv.ko` vs 改 `nv-dmabuf.c` vs 改 `open-gpu-kernel-modules` `p2p.c` vs 未来升级 CUDA 13.3+ 原生 `dma-buf mmap()`）的改动范围、风险与后续验证步骤。

---

## 3. 已经实测和源码核实完毕的事实（请直接采信，无需重复验证）

### 3.1 宿主机与驱动环境【实测】
- 宿主机：`h8263-6000d`，8 张 NVIDIA RTX 6000D（每卡 85,651 MiB VRAM，PCIe BAR1 窗口 131,072 MiB = 128 GiB），2 颗 Xeon CPU / 2 个 NUMA 节点（GPU 0–3 在 NUMA 0，GPU 4–7 在 NUMA 1），1.5 TB 内存，ACS 已关。
- NVIDIA 驱动版本：`595.91.07`，`cuDriverGetVersion = 13020`（CUDA 13.2）。
- GDRCopy 内核驱动：`/proc/driver/gdrdrv/params` 实测内容：`Version: 2.6`、`Built for NVIDIA driver flavor: opensource`、`Use persistent mapping: yes`。
- Intel DSA 队列：8 个专用队列 `wq0.0` 到 `wq14.0`（`mode=dedicated`、`block_on_fault=1`、`max_batch_size=1024`，`wq0.0`–`wq6.0` 在 NUMA 0，`wq8.0`–`wq14.0` 在 NUMA 1）。
- 本机内核源码树现状【实测】：
  - `/usr/src/gdrdrv-2.6/`：完整开源源码，许可证 `Dual MIT/GPL`（`modinfo gdrdrv` 实测）。`gdrdrv.ko` 只由 1 个 C 文件 + 1 个头文件编译而成：`gdrdrv.c` **1,976 行**（约 61 KB，全部驱动逻辑都在这一个文件里）、`gdrdrv.h` **188 行**（`ioctl` 命令号与结构体）；另有 `Makefile` 88 行、`dkms.conf` 6 行；目录里的 `nv-p2p-dummy.c`（138 行）是单独编译的测试桩模块 `nv-p2p-dummy.o`，不进 `gdrdrv.ko`（`Makefile` 第 25–26 行 `obj-m := nv-p2p-dummy.o` / `obj-m += gdrdrv.o`）。
  - 本机加载的模块：`/lib/modules/6.8.0-136-generic/updates/dkms/nvidia.ko`（`595.91.07`，`Dual MIT/GPL`）与 `/lib/modules/6.8.0-136-generic/updates/dkms/gdrdrv.ko`（`2.6`，"built for opensource NVIDIA driver"），均为 DKMS 安装。
  - `/usr/src/nvidia-595.91.07/nvidia/`：包含 Linux 内核胶水层 C 源码（`nv-p2p.c`、`nv-dmabuf.c`、`nv.c` 等），但 RM 核心已预编译为二进制 `nv-kernel.o_binary`（17 MB），不含 `p2p.c` / `third_party_p2p.c` 的 C 源码（完整 RM 开源代码在 GitHub `NVIDIA/open-gpu-kernel-modules`）。
- 可用于编译 C/CUDA/GDRCopy 探针的容器：`iaxl.vllm`（包含 `libgdrapi.so.2`、`/usr/include/gdrapi.h`、`/usr/local/cuda/include`、`torch 2.13.0+cu130`、宿主机 `/home/pese/qiuyu/intel-accel-for-llm-1119/_data` 映射为容器 `/_data`）。

### 3.2 原版 `gdrdrv` 与 `dma-buf` 跨进程探针全部实测结果【实测】
已在 GPU 2（RTX 6000D）+ `wq4.0`（NUMA 0）跑完两轮 C + Python 探针（每用例映射 64 MB 显存，测试 H2D 和 D2H Intel DSA 32 KB 分块批量搬运与逐字节校验）：

| 探针批次与编号 | 进程模式 | 显存分配与跨进程共享方式 | 映射方式 | `gdr_pin_buffer` 或导出 | `gdr_map` 或 `mmap()` | Intel DSA H2D / D2H 逐字节校验 | 实测结果与错误码 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `T1-same-proc` | 同进程 | PyTorch tensor | `gdrdrv` | 成功 | 成功 | 全部通过 | `map=0.26 ms`，`sync_rc=0` |
| `V1-same-vmm-rdma0` | 同进程 | CUDA VMM（`gpuDirectRDMACapable=0`） | `gdrdrv` | 失败 | 失败 | 未执行 | `pin_rc=22 (EINVAL)` |
| `V1-same-vmm-rdma1` | 同进程 | CUDA VMM（`gpuDirectRDMACapable=1`） | `gdrdrv` | 成功 | 成功 | 全部通过 | `map=0.24 ms`，`sync_rc=801` |
| `T1-cross-pytorch` | 跨进程 | PyTorch `_share_cuda_()` | `gdrdrv` | 失败 | 失败 | 未执行 | `pin_rc=22 (EINVAL)` |
| `T2-cross-raw` | 跨进程 | 原生 `cudaIpcGetMemHandle` | `gdrdrv` | 失败 | 失败 | 未执行 | `pin_rc=22 (EINVAL)` |
| `V2-cross-vmm-rdma1` | 跨进程 | CUDA VMM（`gpuDirectRDMACapable=1`，POSIX FD） | `gdrdrv` | 失败 | 失败 | 未执行 | `pin_rc=22 (EINVAL)` |
| `D1/D2/D3/D4 (flags=0)` | 同进程与跨进程 | `cudaMalloc` 与 `VMM-rdma1` 导出 `dma-buf` fd | `mmap(dmabuf_fd)` | 导出成功 | 失败 | 未执行 | 全部返回 `errno=524 (ENOTSUPP)` |
| `D1/D2/D3/D4 (flags=0x1)` | 同进程与跨进程 | 同上加 `CU_MEM_RANGE_FLAG_DMA_BUF_MAPPING_TYPE_PCIE` | `mmap(dmabuf_fd)` | 导出失败 | 失败 | 未执行 | `cuMemGetHandleForAddressRange` 返回 `rc=801` |

- 设备能力查询：`VIRTUAL_MEMORY_MANAGEMENT_SUPPORTED=1`、`GPU_DIRECT_RDMA_WITH_CUDA_VMM_SUPPORTED=1`、`HANDLE_TYPE_POSIX_FILE_DESCRIPTOR_SUPPORTED=1`、`DMA_BUF_SUPPORTED=1`，但 `DMA_BUF_MMAP_SUPPORTED (152) = 0`（返回 `rc=1`），与 `NVIDIA/gdrcopy` 源码硬编码要求 `GDR_CUDA_DMABUF_MMAP_MIN_VERSION = 13030`（CUDA 13.3+）一致【实测；源代码】。

### 3.3 为什么原版拒绝跨进程的完整官方源码证据链【原文；源代码】
1. **NVIDIA 官方 GPUDirect RDMA 文档（3.6 节）**："When no tokens are used, the NVIDIA driver limits the Kernel API to the process which owns the memory allocation."
2. **本机 `/usr/src/gdrdrv-2.6/gdrdrv.c`**：
   - 第 828–882 行：本机开启 persistent mapping，非零 `p2p_token`/`va_space` 直接被拒（`-EINVAL`），随后调 `nvidia_p2p_get_pages_persistent(mr->va, mr->mapped_size, &page_table, get_pages_flags)`。
   - 第 468–479、538、1377、1604 行：`gdrdrv` 打开 `/dev/gdrdrv` 时记录创建者的 `info->tgid = task_tgid(current)`；此后在 `gdrdrv_ioctl`（第 1377 行）和 `gdrdrv_mmap`（第 1604 行）开头都会执行 `if (!gdrdrv_check_same_process(info, current))` 检查，直接拒绝非同一进程使用同一个 `/dev/gdrdrv` 文件描述符。
3. **本机 `/usr/src/nvidia-595.91.07/nvidia/nv-p2p.c` 与官方 `NVIDIA/open-gpu-kernel-modules` `src/nvidia/src/kernel/gpu/bus/p2p.c`**：
   - `nvidia_p2p_get_pages_persistent` 进入 `RmP2PGetPagesPersistent` → `RmP2PGetInfoWithoutToken`（第 917–985 行），调用 `NvU32 processId = osGetCurrentProcess();` + `CliNextThirdPartyP2PInfoWithPid(pGpu, processId, 0, ...)`，只在当前进程的 `ThirdPartyP2P->pAddressRangeTree` 中查找已注册显存；跨进程 CUDA IPC / VMM 导入地址查不到条目返回 `NV_ERR_OBJECT_NOT_FOUND`，经本机 `nv-p2p.c` 第 62–76 行 `nvidia_status_mappings` 映射为 `-EINVAL`（22）。
4. **本机 `/usr/src/nvidia-595.91.07/nvidia/nv-dmabuf.c`**：
   - 第 1230–1474 行：`nv_dma_buf_ops` 已实现 `.mmap = nv_dma_buf_mmap`，该函数**不检查调用方 PID**，只检查 `priv->map_attrs.can_mmap`（第 1252 行）；但第 1511、1548–1560 行将 `allow_mmap = params->bAllowMmap`，若用户态未置 `bAllowMmap`（CUDA 13.2 未开放），驱动把 `can_mmap` 强制清零导致 `mmap()` 返回 `-ENOTSUPP`（524）。

---

## 4. 新会话应重点分析的 3 条“改源码绕过”技术候选路径

### 候选路径 1（最值得优先深入研究）：只改 `gdrdrv.c`，拆分“Pin 在 vLLM worker、Map 在 `lmcache server`”
- **核心发现（已查本机 `/usr/src/gdrdrv-2.6/gdrdrv.c` 第 1600–1745 行）**：
  - `gdrdrv_mmap()` **完全不调用 NVIDIA 驱动**！它只做两件事：第 1604 行做进程身份检查 `gdrdrv_check_same_process(info, current)`，然后把之前 `gdr_pin_buffer` 保存在 `mr->page_table->pages[p]->physical_address` 里的 PCIe BAR1 物理页地址，通过 `gdrdrv_remap_gpu_mem()`（底层 `io_remap_pfn_range`）映射进调用者的用户态虚拟地址空间。
  - 这意味着可以采用 **Pin/Map 跨进程分离**：
    1. vLLM worker 进程对自己的 GPU KV 显存调用 `gdr_open()` + `gdr_pin_buffer()` + `cuPointerSetAttribute(CU_POINTER_ATTRIBUTE_SYNC_MEMOPS)`（同进程调用，NVIDIA 驱动放行，内核 `mr->page_table` 拿到全部 BAR1 物理地址，且 persistent mapping 会在 RM 内对 `hMemory` 增加内核引用计数）；
    2. vLLM worker 通过 Unix socket `SCM_RIGHTS` 把 `/dev/gdrdrv` fd（或改造 `gdrdrv` 新增一个只读/可控的 per-MR 导出 fd）和 handle 传给 `lmcache server`；
    3. `lmcache server` 调用 `mmap()`（经改版 `gdrdrv_mmap`），把同一批 BAR1 物理页表直接映射进 `lmcache server` 进程的 CPU 虚拟地址空间，供 `lmcache server` 里的 Intel DSA 硬件做 DMA 搬运。
- **用户已确认理解的要点（向用户解释时必须讲清楚，避免误会）**：
  - “Pin 在 vLLM worker、Map 在 `lmcache server`”**不是**把推理期的 KV 拷贝拆到两个进程里做：`gdr_pin_buffer` 和 `gdr_map` 都只在 vLLM 启动、KV 注册（`register()`）时各做 1 次；**推理期所有 store / retrieve 的 Intel DSA 搬运 100% 在 `lmcache server` 进程里完成**，仍是 `lmcache_driven` 模式。原版 `lmcache_driven` 在注册时本来就要 vLLM worker 调一次 `cudaIpcGetMemHandle` 并把句柄发给 `lmcache server`，本方案只是把这一次导出动作换成 `gdr_pin_buffer` + `SCM_RIGHTS` 传 fd。
  - 为什么不把 `gdr_pin_buffer` 也放在 `lmcache server` 里做（“改法一”）：`gdr_pin_buffer` 一定进入 NVIDIA 主驱动 `nvidia.ko` 的 `nvidia_p2p_get_pages_persistent`，`nvidia.ko` 按调用进程 PID 查显存登记表；而闭源用户态 `libcuda.so` 从不把 `lmcache server` 经 CUDA IPC 导入的新虚拟地址登记进 `lmcache server` 的登记表。所以“改法一”必须修改并重编替换整台机器的 `nvidia.ko`（本机 `/usr/src/nvidia-595.91.07/` 中 RM 核心是 17 MB 预编译二进制 `nv-kernel.o_binary`，须从 `NVIDIA/open-gpu-kernel-modules` 拉完整源码重编），每次升级 NVIDIA 驱动都要重打补丁。“改法二”（本候选路径 1）完全不动 `nvidia.ko`，内核改动只收敛在 1,976 行的 `gdrdrv.c` 里。
- **改法二各仓库改动归属（已核查 `LMCache-Layerwise` 源码确认）**：

  | 软件组件 / 仓库 | 改法二是否需要修改 | 具体放什么代码 |
  | --- | --- | --- |
  | `vLLM` 仓库 | 不需要（常规全注意力模型） | 无（注：Qwen3.8-27B 的 GDN 层、DeepSeek-V4 补 `wait_for_layer_load` 是逐层加载本身的需求，与本方案无关） |
  | `LMCache` 主仓库 | 不需要 | 无，直接复用 `LMCache-Layerwise` 已在用的扩展点：子类替换内置模块（`LayerwiseTransferModule(LMCacheDrivenTransferModule)`）、插件自定义 RPC（`_server_module_call`）、`transfer_object_group` |
  | `LMCache-Layerwise` 插件仓库 | 全部用户态代码放这里 | (1) `lmcache_layerwise/v1/multiprocess/transfer_context/worker_transfer.py` 的 `LayerwiseTransferContext.register()`（第 321–375 行，`super().register()` 之后已经用 `_server_module_call(protocol.REGISTER_EVENTS, ...)` 做插件自定义 RPC 握手）里做同进程 `gdr_pin_buffer` + `CU_POINTER_ATTRIBUTE_SYNC_MEMOPS` + Unix socket `SCM_RIGHTS` 发 fd；(2) `lmcache_layerwise/v1/multiprocess/modules/layerwise_transfer.py` 的 `LayerwiseTransferModule`（第 163 行起，继承并替换 `LMCacheDrivenTransferModule`）接收 fd 并 `gdr_map`；(3) `GPULayerwiseCacheContext.transfer_object_group()` 改调 IAXL 的 Intel DSA 做逐层 H2D / D2H |
  | 宿主机 `gdrdrv.ko`（`gdrdrv.c` 1,976 行） | 需要小幅修改 | 受控放宽跨进程 `gdrdrv_mmap` 授权（第 1604 行附近）+ 完善多进程 VMA 追踪与安全释放 |
  | 宿主机 `nvidia.ko` | 不需要 | 保持官方原版 |

  表列说明：`软件组件 / 仓库` = 端到端链路涉及的代码仓库或宿主机内核模块；`改法二是否需要修改` = 采用“注册时 worker 调 `gdr_pin_buffer`、服务端调 `gdr_map`”时该组件是否要改代码；`具体放什么代码` = 需要修改时承担的功能。
- **已核查的跨进程释放证据（支持改法二可行）**：本机 `/usr/src/nvidia-595.91.07/nvidia/nv-p2p.c` 第 740–766 行 `nvidia_p2p_put_pages_persistent` 与 `NVIDIA/open-gpu-kernel-modules` `p2p.c` 的 `RmP2PPutPagesPersistent` 用内核指针 `p2pObject` 释放，**不调用 `osGetCurrentProcess()` 查 PID**，所以由 `lmcache server` 关闭 fd 触发释放理论上不会因 PID 不匹配失败【源代码；仍需实测】。
- **当前会话的可行性判断（供参考）**：根据 `gdrdrv_mmap()` 不调用 `nvidia.ko`、释放路径不查 PID，技术上跑通的可能性较高【源代码推断；未实测】；剩余不确定性主要是跨进程 Intel DSA SVA 访问 BAR1 的字节正确性与可见性、以及多进程异常退出时 `gdrdrv.c` 的内核健壮性，二者都必须实测。
- **新会话必须逐项核查的 7 个硬核问题（决定成败与安全性）**：
  1. **释放路径是否查 PID**：核查本机 `/usr/src/nvidia-595.91.07/nvidia/nv-p2p.c` 的 `nvidia_p2p_put_pages_persistent` 和 `open-gpu-kernel-modules` 的 `RmP2PPutPagesPersistent`：如果 vLLM worker 先退出而 `lmcache server` 后关闭 fd，在 `lmcache server` 的 `gdrdrv_release` 进程上下文里调用 `nvidia_p2p_put_pages_persistent(mr->va, page_table, 0)` 会不会失败、泄漏 BAR1 或触发内核 panic？
  2. **多进程 VMA 追踪与失效清理**：原版 `gdrdrv.c` 第 436 行假设每个 MR 只有一个 `mr->vma` 且在同一个进程里（`gdr_mr_destroy_all_mappings`）；如果允许跨进程 map（甚至两个进程都 map），`mr->vma`、`filp->f_mapping`、`unmap_mapping_range` 以及 `gdrdrv_vma_close` 应该怎么改才不会出现悬空指针、double-unmap 或内核崩溃？
  3. **非 persistent 模式（如果有回调）与进程异常崩溃（`SIGKILL`）**：如果 vLLM worker 被 `kill -9`、或调用了 `cudaFree`，在 persistent mapping 下 `lmcache server` 正在跑的 Intel DSA DMA 能否安全完成不触发 PCIe AER / GPU Xid 错误？
  4. **Intel DSA SVA + IOMMU 兼容性**：进程 A pin、进程 B `io_remap_pfn_range` 出来的 `VM_IO | VM_PFNMAP` BAR1 VMA，交给进程 B 里的 Intel DSA 硬件（SVA / PASID）执行 H2D 和 D2H，是否和同进程实测一样稳定且字节一致？
  5. **内存序可见性**：进程 A 设了 `CU_POINTER_ATTRIBUTE_SYNC_MEMOPS = 1`，进程 B 通过 BAR1 WC 映射由 Intel DSA 写入后，进程 A 的 GPU kernel 同步读取是否存在额外缓存/写合并刷出（`sfence` / PCIe read-after-write flush）需求？
  6. **安全模型怎么设计**：GDRCopy 官方 `tests/sanity.cpp` 专门测试禁止跨进程分享 fd。如果改版 `gdrdrv` 需要对外开源或给客户用，用什么机制避免破坏安全隔离（例如：专门的 `ioctl` 显式导出单个 MR 为一次性/受控 fd，仅允许通过 `SCM_RIGHTS` 授权传递，且 `lmcache server` 不能反过来对这个 fd 调 `PIN_BUFFER`）？
  7. **打包与维护方式**：如果采用改版 `gdrdrv`（DKMS 内核模块），如何在宿主机上以最小改动与标准 NVIDIA 驱动配合安装、升级及回滚，以及能否与未来 CUDA 13.3+ 的原生 `dma-buf mmap()` 平滑切换？

### 候选路径 2：修改本机 NVIDIA 驱动胶水层 `/usr/src/nvidia-595.91.07/nvidia/nv-dmabuf.c`
- 核查 `nv-dmabuf.c` 第 418–457 行和第 1511–1560 行：在当前 `595.91.07` 驱动的 `nv-kernel.o_binary` 里，`rm_dma_buf_dup_mem_handle` 返回的 `can_mmap` 到底是不是已经是 `NV_TRUE`（只是被 CUDA 13.2 用户态没传 `bAllowMmap=1` 拦住了）？如果是，绕过 `allow_mmap` 检查是否可行？缺点是必须重新编译并替换整个宿主机 `nvidia.ko`（需重启或杀掉全部 GPU 进程），对客户部署侵入性远大于改 `gdrdrv.ko`。

### 候选路径 3：修改 `NVIDIA/open-gpu-kernel-modules` 的 `p2p.c` / `third_party_p2p.c`
- 核查官方开源驱动中已有的 `NV503C_CTRL_CMD_REGISTER_PID`（`src/common/sdk/nvidia/inc/ctrl/ctrl503c.h` 第 171 行，`third_party_p2p_ctrl.c` 第 173 行）和 `RmP2PGetInfoWithoutToken`（`p2p.c` 第 917 行）：NVIDIA RM 内部本身就有 `pidClientList[256]` 允许给一个 `ThirdPartyP2P` 对象注册多个 PID！新会话可以一并查清这个已有机制为何没暴露给用户态 CUDA API，以及改动开源驱动的风险与部署成本。

---

## 5. `lmcache_driven` 目标性能参照（TP=8 32k 已测基线）

供新会话了解为什么要在 `lmcache_driven` 下接入 Intel DSA（Qwen3-32B，TP=8，32k 文档，chunk 256，vLLM 默认 thinking 打开）【实测】：

- `kvshrink-nozip-dsa`（Intel DSA + 逐层加载）：并发 `1 / 8 / 16 / 32 / 48` 平均 TTFT = **184.48 / 469.41 / 886.40 / 1,565.83 / 2,311.83 ms**。
- `lmcache-perchunk-kernel`（`lmcache_driven` `kernel` 路径）：**217.15 / 578.92 / 921.92 / 1,421.96 / 1,994.80 ms**。
- `lmcache-layerwise-b4`（`lmcache_driven` `kernel` 路径逐层）：**230.72 / 642.65 / 1,129.16 / 2,034.00 / 2,784.26 ms**。
- `lmcache-layerwise-b1`（`lmcache_driven` `kernel` 路径逐层）：**336.05 / 1,199.81 / 2,188.30 / 4,168.50 / 6,816.56 ms**。
- （注：已放弃的 `engine_driven` 原生 SHM 路线实测平均 TTFT 为 **320.22 / 1,141.65 / 2,233.34 / 3,890.27 / 6,600.56 ms**，团队已明确不走 `engine_driven`。）

---

## 6. 关键文件绝对路径索引

```text
本文档（原 HANDOFF-20261130-gdrcopy-cross-proc-bypass.zh-CN.md 已改名）:
/home/pese/qiuyu/lmcache-upstream/gdrcopy-cross-proc-bypass-design.zh-CN.md

工作区内的内核源码工作副本与只读参考副本（后续阅读与改造均操作此处，不碰 /usr/src/）:
/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/gdrdrv.c
/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/gdrdrv.h
/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/Makefile
/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/dkms.conf
/home/pese/qiuyu/lmcache-upstream/_ref/nvidia-595.91.07-p2p/nv-p2p.c
/home/pese/qiuyu/lmcache-upstream/_ref/nvidia-595.91.07-p2p/nv-p2p.h

待深入调研总清单（Todo）:
/home/pese/qiuyu/lmcache-upstream/lmcache-investigation-todo.zh-CN.md

本机实装内核模块源码（只读参考，严禁直接修改原文件）:
/usr/src/gdrdrv-2.6/gdrdrv.c
/usr/src/gdrdrv-2.6/gdrdrv.h
/usr/src/nvidia-595.91.07/nvidia/nv-p2p.c
/usr/src/nvidia-595.91.07/nvidia/nv-dmabuf.c
/usr/src/nvidia-595.91.07/common/inc/nv-ioctl.h
/proc/driver/gdrdrv/params

已写好的双进程 GDRCopy + Intel DSA 探针代码与两轮实测结果:
/home/pese/qiuyu/lmcache-upstream/layerwise-image/gdrcopy_ipc_probe/gdr_dsa_probe.c
/home/pese/qiuyu/lmcache-upstream/layerwise-image/gdrcopy_ipc_probe/probe_gdrcopy_ipc.py
/home/pese/qiuyu/lmcache-upstream/layerwise-image/gdrcopy_ipc_probe/probe_vmm_dmabuf.py
/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261127-052659-gdrcopy-cuda-ipc-probe/summary.md
/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261130-023617-gdrcopy-vmm-dmabuf-probe/summary.md

改法二用户态代码落点（LMCache-Layerwise 插件仓库）:
/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise/lmcache_layerwise/integration/vllm/lmcache_mp_connector.py
/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise/lmcache_layerwise/v1/multiprocess/transfer_context/worker_transfer.py
/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise/lmcache_layerwise/v1/multiprocess/modules/layerwise_transfer.py
/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise/lmcache_layerwise/v1/platform/devices/cuda/cache_context.py

IAXL 现有 GDRCopy + Intel DSA 生产实现参考:
/home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/csrc/dsa_gd/dsa_gd.c
/home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/csrc/dsa/dsa_memcpy.c

官方线上参考仓库与文档:
https://github.com/NVIDIA/gdrcopy (src/gdrdrv/gdrdrv.c, src/gdrapi.c, tests/sanity.cpp)
https://github.com/NVIDIA/open-gpu-kernel-modules (src/nvidia/src/kernel/gpu/bus/p2p.c, third_party_p2p.c, third_party_p2p_ctrl.c)
https://docs.nvidia.com/cuda/gpudirect-rdma/index.html
```

---

## 7. 底层概念、本机 BAR 实测与函数调用链核实（2026-12-01 补充）

### 7.1 已建立的本地源码工作副本【实测】
- 已把宿主机原版 GDRCopy 驱动源码目录只读复制到工作区目录 `/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/`，把 NVIDIA 驱动 P2P 胶水层源码只读复制到 `/home/pese/qiuyu/lmcache-upstream/_ref/nvidia-595.91.07-p2p/`；宿主机系统目录未做任何改动。

### 7.2 关键底层名词大白话说明
- **`gdrdrv` 与 `libgdrapi.so`**：
  - `gdr` = GPUDirect RDMA（NVIDIA 提供的 GPU 显存直接访问技术）【记忆】；
  - `drv` = driver（驱动程序）【记忆】；
  - `gdrdrv.ko` = GDRCopy 内核态驱动程序（`gdrdrv.c` 第 377 行 `MODULE_DESCRIPTION("GDRCopy kernel-mode driver ...")`【源代码】），运行在 Linux 内核里，负责和 `nvidia.ko` 对接并把 GPU 显存的 BAR1 物理地址写进进程页表；
  - `libgdrapi.so` = GDRCopy 用户态动态库（`api` = Application Programming Interface，应用程序编程接口），对外提供 `gdr_open`、`gdr_pin_buffer`、`gdr_map` 等 C 函数，内部通过 `/dev/gdrdrv` 设备文件向内核态 `gdrdrv.ko` 发指令【记忆】。
- **BAR0 / BAR1 / BAR2 与“PCIe 显存映射窗口”**：
  - BAR = Base Address Register（基地址寄存器），是 PCIe 总线的硬件标准【记忆】。开机时主板 BIOS 和 Linux 内核会给服务器上的 DDR 内存以及每张 PCIe 显卡分配互不重叠的系统物理地址区间；每张 PCIe 设备最多有 6 个 32 位槽位（槽位 0 到 5），64 位物理地址会把相邻 2 个 32 位槽位合并成一个 64 位 BAR【记忆】。
  - 显卡为什么把显存窗口叫做 BAR1：历史上早期显卡 BAR0 只占 1 个 32 位槽位（槽位 0），紧跟在 BAR0 后面的显存窗口从槽位 1 开始，因此 NVIDIA 把第一段控制寄存器叫 BAR0、第二段显存窗口叫 BAR1、第三段内部管理区叫 BAR2；现代显卡 BAR0 升级成 64 位（占槽位 0–1），显存窗口在硬件上顺延占槽位 2–3，但 NVIDIA 驱动与 `nvidia-smi` 仍沿用 BAR1 这一命名【实测；记忆】。
  - 在 `h8263-6000d` 上对 0 号 RTX 6000D 显卡（PCIe 设备 `0000:38:00.0`）读取 `/sys/bus/pci/devices/0000:38:00.0/resource`、`lspci -d 10de: -v` 与 `nvidia-smi -q -i 0`，实测 BAR0 / BAR1 / BAR2 布局如下【实测】：

  | NVIDIA 命名 | 占用的 PCIe 32 位硬件槽位 | 0 号 RTX 6000D 起始物理地址（16 进制） | 0 号 RTX 6000D 区间大小 | 硬件用途 |
  | --- | --- | --- | --- | --- |
  | BAR0 | 槽位 0 与槽位 1 合并（64 位） | `0x000024d000000000` | 64 MiB | 显卡控制与状态寄存器区；NVIDIA 驱动通过 BAR0 给 GPU 发命令和读状态，不存放模型 KV 数据【记忆】 |
  | BAR1 | 槽位 2 与槽位 3 合并（64 位） | `0x0000248000000000` | 128 GiB（131,072 MiB） | 对外暴露显存（VRAM）的 PCIe 映射窗口；GDRCopy 映射与 Intel DSA 搬运读写的正是 BAR1 区间【实测；记忆】 |
  | BAR2 | 槽位 4 与槽位 5 合并（64 位） | `0x000024d064000000` | 32 MiB | NVIDIA 驱动内部管理区（管理 GPU 页表等内部控制结构），用户程序与 KV 拷贝不使用 BAR2【记忆】 |

  表列说明：`NVIDIA 命名` = NVIDIA 驱动和 `nvidia-smi` 对各段 PCIe 地址区间的名称；`占用的 PCIe 32 位硬件槽位` = `0000:38:00.0` 的 PCIe 资源表槽位占用结果；`0 号 RTX 6000D 起始物理地址（16 进制）` = Linux 内核分配给 `0000:38:00.0` 的系统物理地址起点；`0 号 RTX 6000D 区间大小` = 按“结束物理地址减起始物理地址加 1”计算出的区间容量（单位 MiB 或 GiB，其中 BAR1 的 131,072 MiB 与 `nvidia-smi -q -i 0` 的 `BAR1 Memory Usage: Total 131072 MiB` 一致）；`硬件用途` = 各段 BAR 在 NVIDIA GPU 硬件中的分工。

  - **什么叫“窗口”（Aperture / Window）**：显卡的 85,651 MiB 显存焊接在显卡板卡内部，CPU 与 Intel DSA 隔着 PCIe 总线看不到显存颗粒内部物理地址；BAR1 本身不是额外内存芯片，而是显卡对外开放的地址转发入口——调用 `gdr_pin_buffer` 时，NVIDIA 驱动在 GPU 内部建立“BAR1 物理地址 → 显存物理页”的映射表，后续 Intel DSA 读写 BAR1 地址时由显卡硬件转译到对应显存【记忆；源代码推断】。传统小 BAR1 显卡只有 256 MiB 窗口，像小窗户一样每次只能露出部分显存；而 `h8263-6000d` 的 RTX 6000D BAR1 窗口高达 131,072 MiB（128 GiB），大于整卡 85,651 MiB 显存，能一次性把全部 KV 显存敞开映射，无需推理期反复挪窗口【实测；源代码推断】。空闲 0 号卡实测 `BAR1 Memory Usage: Used 0 MiB / Free 131072 MiB`【实测】。
- **其余内核与系统术语**：
  - **VMA（虚拟内存区域，`struct vm_area_struct`）**：Linux 内核为每个进程维护的一段 CPU 虚拟地址映射登记条目，标明进程内某一段虚拟地址映射到哪段物理地址（例如显卡 BAR1）。
  - **`tgid`（线程组 ID）**：Linux 内核区分“是不是同一个进程”的标识；同一进程内多线程共享同一个 `tgid`，vLLM worker 进程和 `lmcache server` 进程拥有不同 `tgid`。
  - **`ioctl`（设备控制调用）**：用户态程序通过设备文件向内核驱动发送自定义控制指令的系统调用。
  - **`kref`（内核引用计数）**：Linux 内核安全计数器，记录当前有多少持有者在使用同一份内核对象；计数归零时才真正执行资源销毁，防止某一方提前退出释放另一方仍在使用的资源。
  - **`anon_inode_getfd`**：Linux 内核标准函数，让驱动生成一个不对应磁盘文件的匿名文件描述符（fd），精确绑定驱动内部某一个指定对象（例如单块已 pin 的显存 MR），专门用于授权传递与 `mmap`。
  - **`SCM_RIGHTS`**：Linux 本机 Unix domain socket 附带传递文件描述符的内核机制，只授权接收方，第三方进程无法窃取。
  - **SVA / PASID（共享虚拟地址 / 进程地址空间 ID）**：Intel DSA 硬件直接按提交任务进程的 CPU 虚拟地址执行 DMA，由硬件携带该进程的 PASID 查该进程的页表（经 IOMMU 翻译成 DDR 或 BAR1 物理地址）。
  - **`BUG_ON` 与 `WARN_ON`**：Linux 内核断言；`BUG_ON` 触发会强制内核报错崩溃（风险波及共享宿主机），`WARN_ON` 只在 `dmesg` 记录堆栈而不宕机。

### 7.3 `gdr_pin_buffer` 与 `gdr_map` 完整分层调用链核实（拆分为 3 张独立表）

先明确 4 个参与运行的软件组件的分工：
- **业务程序（用户态）**：测试探针或 `LMCache-Layerwise` 插件本身，负责发起调用。
- **`libgdrapi.so`（用户态动态库）**：GDRCopy 官方提供的 C 接口库，把业务函数调用翻译成 Linux 系统调用发给内核。
- **`gdrdrv.ko`（内核态驱动，来自工作副本 `gdrdrv.c`）**：GDRCopy 自己的内核驱动，负责对接 `nvidia.ko` 和把 BAR1 物理地址写进进程页表。
- **`nvidia.ko`（内核态显卡主驱动，包含胶水层 `nv-p2p.c` 与预编译核心 `nv-kernel.o_binary`）**：NVIDIA 官方显卡主驱动，真正掌管 GPU 硬件、显存登记表和 BAR1 窗口。

#### 表 1：`gdr_pin_buffer` 的完整调用链（从第 1 步到第 6 步，按顺序逐层往下调）

| 调用步骤 | 运行态 | 所属软件组件 | 源码文件名与行号 | 具体函数名 | 具体操作说明（大白话） | 跨进程调用时是否被拦截 |
| --- | --- | --- | --- | --- | --- | --- |
| 第 1 步 | 用户态 | 业务程序 | `gdr_dsa_probe.c` 第 125 行【源代码】 | 业务代码调用 `gdr_pin_buffer()` | 业务程序把 GPU 显存地址和长度传给 GDRCopy 用户态库，请求把显存锁进显卡 BAR1 窗口【源代码】 | 否 |
| 第 2 步 | 用户态 | `libgdrapi.so`（GDRCopy 用户态库） | GDRCopy 仓库 `gdrapi.c`（本机仅装二进制库）【记忆】 | `gdr_pin_buffer()` | 把 GPU 显存地址和长度打成结构体 `GDRDRV_IOC_PIN_BUFFER_PARAMS`，通过 Linux 系统调用 `ioctl()` 发往内核驱动 `gdrdrv.ko`【记忆；源代码推断：`gdrdrv.h` 第 60–70 行】 | 否 |
| 第 3 步 | 内核态 | `gdrdrv.ko`（GDRCopy 内核驱动） | `gdrdrv.c` 第 1359 行（入口）、第 1377 行（检查）【源代码】 | `gdrdrv_ioctl()` | 接收用户态发来的 `ioctl` 指令；第 1377 行先调用 `gdrdrv_check_same_process()`（第 468 行）检查当前进程是不是当初打开 `gdrdrv` 设备文件的同一个进程，通过后把指令分发给 `gdrdrv_pin_buffer()`【源代码】 | **是（拦截点 2）**：非同一进程返回 `-EACCES`（错误码 13）【源代码】 |
| 第 4 步 | 内核态 | `gdrdrv.ko`（GDRCopy 内核驱动） | `gdrdrv.c` 第 1014 行、第 798 行、第 882 行【源代码】 | `gdrdrv_pin_buffer()` → `__gdrdrv_pin_buffer()` | 从用户态拷贝参数、按 64 KB 对齐地址与长度、分配显存记录结构体 `gdr_mr_t`；随后在第 882 行跨模块调用 `nvidia.ko` 导出的函数 `nvidia_p2p_get_pages_persistent()`【源代码】 | 否（只负责把请求转交给 `nvidia.ko`） |
| 第 5 步 | 内核态 | `nvidia.ko`（NVIDIA 主驱动胶水层） | `nv-p2p.c` 第 672 行、第 388 行、第 500 行、第 520 行【源代码】 | `nvidia_p2p_get_pages_persistent()` → `nv_p2p_get_pages()` | 准备接收物理页地址的数组，依次调用 NVIDIA 核心层函数 `rm_p2p_get_gpu_info()`（第 500 行）和 `rm_p2p_get_pages_persistent()`（第 520 行），向 GPU 硬件申请把显存锁到 BAR1 窗口【源代码】 | 否（由第 6 步核心层返回错误后，在 `nv-p2p.c` 第 72 行转换成 `-EINVAL`） |
| 第 6 步 | 内核态 | `nvidia.ko`（NVIDIA 主驱动预编译 RM 核心 `nv-kernel.o_binary`） | 对应开源仓 `p2p.c` 第 917–985 行【原文；源代码】 | `RmP2PGetPagesPersistent()` → `RmP2PGetInfoWithoutToken()` | 调用 `osGetCurrentProcess()` 取得当前进程 PID，去 NVIDIA 驱动登记表里查找“当前进程自己创建的显存”；找到后把显存锁进 BAR1 并把 BAR1 物理页地址表写回给 `gdrdrv.ko` 的 `mr->page_table`【原文；源代码】 | **是（拦截点 1）**：跨进程导入的显存不在当前进程登记表里，返回 `NV_ERR_OBJECT_NOT_FOUND`，经 `nv-p2p.c` 第 72 行映射为 `-EINVAL`（错误码 22）【实测；源代码】 |

表 1 逐列说明：`调用步骤` = 调用一次 `gdr_pin_buffer()` 时逐层往下执行的顺序编号；`运行态` = 用户态或内核态；`所属软件组件` = 函数编入的具体程序、动态库或内核模块；`源码文件名与行号` = 函数所在文件与 1-based 行号；`具体函数名` = 实际执行的 C 函数名；`具体操作说明（大白话）` = 该步完成的功能；`跨进程调用时是否被拦截` = 非显存创建进程调用到该步时是否被拒及错误码。

#### 表 2：`gdr_map` / `gdrdrv_mmap` 的完整调用链（从第 1 步到第 5 步，全程不进入 `nvidia.ko`）

| 调用步骤 | 运行态 | 所属软件组件 | 源码文件名与行号 | 具体函数名 | 具体操作说明（大白话） | 跨进程调用时是否被拦截 |
| --- | --- | --- | --- | --- | --- | --- |
| 第 1 步 | 用户态 | 业务程序 | 原版：`gdr_dsa_probe.c` 第 130 行【源代码】；改法二：`lmcache server` 插件代码 | 原版调 `gdr_map()`；改法二直接调 Linux `mmap()` | 请求把已经锁进 BAR1 窗口的显存映射进当前进程的 CPU 虚拟地址空间，拿到一个 CPU 虚拟指针给 Intel DSA 使用【源代码】 | 否 |
| 第 2 步 | 用户态 | `libgdrapi.so`（GDRCopy 用户态库） | GDRCopy 仓库 `gdrapi.c`（本机仅装二进制库）【记忆】 | `gdr_map()`（注：改法二中 `lmcache server` 直接对 `export_fd` 调 `mmap()`，跳过 `libgdrapi.so`） | 把 `gdr_pin_buffer` 返回的 `handle` 换算成文件偏移量，发起 Linux 标准系统调用 `mmap()` 进入内核驱动 `gdrdrv.ko`【记忆；源代码推断：`gdrdrv.c` 第 772–778 行】 | 否 |
| 第 3 步 | 内核态 | `gdrdrv.ko`（GDRCopy 内核驱动） | `gdrdrv.c` 第 1585 行（入口）、第 1604 行（检查）、第 1707 行（调用映射）【源代码】 | `gdrdrv_mmap()` | 第 1604 行先调用 `gdrdrv_check_same_process()`（第 468 行）检查当前进程是不是当初打开 `gdrdrv` 设备文件的同一个进程；通过检查后，直接读取内存里早已存好的 `mr->page_table->pages[p]->physical_address`（BAR1 物理页地址），不调用 `nvidia.ko` 任何函数，在第 1707 行调 `gdrdrv_remap_gpu_mem()`【源代码】 | **是（拦截点 3）**：非同一进程返回 `-EACCES`（错误码 13）【源代码】 |
| 第 4 步 | 内核态 | `gdrdrv.ko`（GDRCopy 内核驱动） | `gdrdrv.c` 第 1535 行、第 1495 行、第 1479 行【源代码】 | `gdrdrv_remap_gpu_mem()` → `gdrdrv_io_remap_pfn_range()` → `__gdrdrv_io_remap_pfn_range()` | 把当前进程页表权限设成 Write-Combining（写合并模式，适合 CPU/DSA 往 PCIe BAR1 写数据），并按主机页大小拆分调用 Linux 内核页表映射函数【源代码】 | 否 |
| 第 5 步 | 内核态 | Linux 内核本身 | Linux 6.8 内核内存管理子系统（非 `nvidia.ko`）【源代码：`gdrdrv.c` 第 1482 行】 | `io_remap_pfn_range()` | Linux 内核直接把 BAR1 物理页地址写入当前调用进程的 CPU 页表，返回可用的 CPU 虚拟地址给用户态进程【源代码；记忆】 | 否（Linux 内核不关心最初是谁在 NVIDIA 驱动里锁的显存） |

表 2 逐列说明：`调用步骤` = 建立 BAR1 到进程 CPU 页表映射时的执行顺序编号（全程不进入 `nvidia.ko`）；其余各列定义与表 1 相同。

#### 表 3：全部 3 处跨进程拦截点汇总与改法二解决方案

| 拦截点编号 | 所属内核模块与精确位置 | 发生在哪条调用链 | 原版为什么拦截（及错误码） | 改法二是否需要修改对应内核模块 | 改法二的具体解决方式 |
| --- | --- | --- | --- | --- | --- |
| 拦截点 1 | `nvidia.ko`（RM 核心 `RmP2PGetInfoWithoutToken`，对应开源仓 `p2p.c` 第 917–985 行；错误码转换在 `nv-p2p.c` 第 72 行）【原文；源代码】 | `gdr_pin_buffer` 链（表 1 第 6 步） | NVIDIA 驱动按当前进程 PID 查显存登记表；若让 `lmcache server` 调 `gdr_pin_buffer`，登记表查不到 vLLM worker 的显存，返回 `-EINVAL`（22）【实测；源代码】 | **不修改 `nvidia.ko`**（保留官方原版） | **错开调用进程，不正面撞墙**：启动注册阶段把 `gdr_pin_buffer()` 放在真正拥有 KV 显存的 **vLLM worker 进程里自己调用**（每个 KV 显存块只调 1 次），同进程调用 `nvidia.ko` 天然放行【实测；源代码推断】 |
| 拦截点 2 | `gdrdrv.ko`（`gdrdrv.c` 第 1377 行 `gdrdrv_ioctl()` 里的 `gdrdrv_check_same_process()`）【源代码】 | `gdr_pin_buffer` 链与所有 `ioctl` 指令（表 1 第 3 步） | 拒绝非打开进程对进程 A 打开的 `gdrdrv` 设备文件描述符发 `ioctl` 指令，返回 `-EACCES`（13）【源代码】 | **保留原版检查不删，只新增 1 条同进程导出指令** | vLLM worker 在同进程里执行 `gdr_pin_buffer` 和新增的 `GDRDRV_IOC_EXPORT_MR`（两步都合法通过第 1377 行检查），拿到单块显存专用匿名 fd `export_fd` 经 `SCM_RIGHTS` 传给 `lmcache server`；`lmcache server` 不发 `ioctl`，不破坏原版隔离【源代码推断】 |
| 拦截点 3 | `gdrdrv.ko`（`gdrdrv.c` 第 1604 行 `gdrdrv_mmap()` 里的 `gdrdrv_check_same_process()`）【源代码】 | `gdr_map` / `gdrdrv_mmap` 链（表 2 第 3 步） | 拒绝非打开进程对 `gdrdrv` 设备文件描述符调用 `mmap()`，返回 `-EACCES`（13）【源代码】 | **只改这里（修改 `gdrdrv.ko` 源码）** | 为匿名 `export_fd` 编写新的映射入口 `gdrdrv_export_mmap()`，不做 `gdrdrv_check_same_process()` 校验（`export_fd` 本身即 vLLM worker 经 `SCM_RIGHTS` 主动递交的授权凭证），直接把 `mr->page_table` 的 BAR1 物理页映射到 `lmcache server` 页表，并用 `kref` 引用计数管理释放生命周期【源代码推断】 |

表 3 逐列说明：`拦截点编号` = 跨进程链路中的 3 个拦截位置编号；`所属内核模块与精确位置` = 触发拦截的模块、文件名、函数名与行号；`发生在哪条调用链` = 对应的调用链与步骤；`原版为什么拦截（及错误码）` = 原版拒绝原因与 Linux 错误码；`改法二是否需要修改对应内核模块` = 明确零修改 `nvidia.ko`、仅改 `gdrdrv.ko`；`改法二的具体解决方式` = 针对单个拦截点的工程解决方式。

- **释放路径核查补充**：`nvidia_p2p_put_pages_persistent()`（`nv-p2p.c` 第 740–766 行）→ `nv_p2p_put_pages()`（第 295–305 行）通过内核指针 `mem_info->private` 与 `page_table->gpu_uuid` 调用 `rm_p2p_put_pages_persistent()` 与 `nvidia_dev_put_uuid()`，代码中未按当前进程 PID 查找【源代码】；跨进程先后退出时的 RM 内部实际行为留待阶段 2 用例 `X4-normal-exit` 与 `X5-worker-kill9` 实测确认【不确定】。

### 7.4 宿主机内核编译环境、Docker 隔离边界与 Linux 6.8 内核符号核实（2026-12-01 实测）
- **宿主机内核与编译前提【实测】**：
  - 当前宿主机内核版本：`6.8.0-136-generic`，内核头文件 `/lib/modules/6.8.0-136-generic/build`、NVIDIA 驱动头文件 `/usr/src/nvidia-595.91.07/nvidia`、`gcc 12.3.0` 全部齐备。
  - NVIDIA 驱动符号版本表 `/var/lib/dkms/nvidia/595.91.07/6.8.0-136-generic/x86_64/module/Module.symvers` 存在；编译 `gdrdrv_xproc.ko` 时通过 `KBUILD_EXTRA_SYMBOLS` 引入该符号表，可在编译期校验与宿主机 `nvidia.ko` 的 ABI 一致性。
  - Linux 6.8 `/lib/modules/6.8.0-136-generic/build/Module.symvers` 已核实导出以下全部 5 个内核符号：`get_unused_fd_flags`（`EXPORT_SYMBOL`）、`put_unused_fd`（`EXPORT_SYMBOL`）、`fd_install`（`EXPORT_SYMBOL`）、`anon_inode_getfile`（`EXPORT_SYMBOL_GPL`）、`anon_inode_getfd`（`EXPORT_SYMBOL_GPL`）。因 `gdrdrv.c` 第 376 行声明 `MODULE_LICENSE("Dual MIT/GPL")`，可合法调用上述全部接口。
- **Docker 与内核模块的隔离边界【记忆；实测】**：
  - 阶段 1 本地编译生成 `.ko` 文件只在工作副本目录执行，无需 `sudo`，不触碰宿主机运行中内核，对同机其他用户零影响；因编译内核模块需匹配宿主机内核头文件，不必放进 Docker。
  - 阶段 2 加载内核模块（`insmod`）时，宿主机与所有 Docker 容器共用唯一 Linux 内核，Docker 无法隔离内核模块崩溃风险；因此采用**独立模块名 `gdrdrv_xproc.ko`（独立设备 `/dev/gdrdrv_xproc`、独立状态目录 `/proc/driver/gdrdrv_xproc/`）与宿主机原版 `gdrdrv.ko` 并存**、不卸载原版、零 `BUG_ON`、先审代码再由用户手动 `sudo insmod`、测完立刻 `sudo rmmod gdrdrv_xproc` 的策略把共享宿主机风险降到最低。
  - 阶段 2 的双进程 C / Python 探针程序与阶段 3 的 `LMCache-Layerwise` 插件均属于用户态程序，放在 `iaxl.vllm` 容器里编译运行。

---

## 8. 改法二（仅修改 `gdrdrv.ko`）4 阶段完整实现计划（2026-12-01 拟定，待审批）

### 8.1 总体路线与 4 阶段总览
- **核心架构**：启动注册期（`LayerwiseTransferContext.register()` 执行 1 次）由 vLLM worker 在同进程内做 `gdr_pin_buffer` + `CU_POINTER_ATTRIBUTE_SYNC_MEMOPS` + 导出每块显存的专用匿名 fd，经 Unix socket `SCM_RIGHTS` 传给 `lmcache server`，`lmcache server` 对每个导出 fd 做 1 次 `mmap` 建立 BAR1 页表映射；**推理期 100% 的 store / layerwise retrieve 数据搬运都在 `lmcache server` 进程内用 Intel DSA 完成**，严格遵循 `lmcache_driven` 路线。

| 阶段编号 | 阶段名称 | 涉及修改的仓库或内核模块 | 阶段核心产出 | 放行到下一阶段的验收标准 |
| --- | --- | --- | --- | --- |
| 阶段 1 | `gdrdrv` 内核驱动改造与本地编译 | 仅修改 `/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/` 下的 `gdrdrv.h`、`gdrdrv.c`、`Makefile` | 编译产出支持跨进程受控导出与 `kref` 生命周期管理的新驱动模块（测试期建议命名为独立模块 `gdrdrv_xproc.ko`） | 本地无报错、无告警编译出 `.ko`；人工逐行审查全部锁顺序、引用计数、错误路径，确认零 `BUG_ON` 误杀风险 |
| 阶段 2 | 双进程 C + Python 最小探针全面实测 | 仅扩展 `/home/pese/qiuyu/lmcache-upstream/layerwise-image/gdrcopy_ipc_probe/` 探针（不改 `LMCache-Layerwise`） | 6 项硬核实测报告（跨进程 map、Intel DSA H2D/D2H 校验、内存序可见性、多块 MR、正常退出顺序、双方 `kill -9` 异常退出） | 6 项实测全部零字节错误、`dmesg` 无 `Oops`/`WARN`/Xid/AER、模块可干净 `rmmod` 且 `nv_get_pages_refcount` 归零 |
| 阶段 3 | `LMCache-Layerwise` 插件接入改法二 | 仅修改 `LMCache-Layerwise` 插件仓库（不动 `vLLM`、不动 `LMCache` 主仓、不动 `nvidia.ko`） | `worker_transfer.py` 注册期 pin+导出+传 fd、`layerwise_transfer.py` 接收+map、`cache_context.py` 接入 Intel DSA 逐层 H2D/D2H | 单卡 / 多卡 vLLM + `lmcache server` 端到端启动、store/retrieve 正确、输出文本与原版对齐 |
| 阶段 4 | TP=8 性能基准对比与部署打包方案 | 仅编写基准测试脚本（由用户决定何时在 tmux 运行）+ 打包回滚文档 | Qwen3-32B TP=8 32k 下与已有 `kvshrink-nozip-dsa` 和 `lmcache-layerwise-b4` 基线的 TTFT 对比；DKMS 打包与 CUDA 13.3+ `dma-buf mmap()` 平滑切换设计 | 实测 TTFT 达到预期目标；用户确认生产部署方式 |

表列说明：`阶段编号` = 串行推进的阶段序号；`阶段名称` = 阶段工作主题；`涉及修改的仓库或内核模块` = 该阶段允许修改的代码范围（未列出的系统目录与仓库严格零改动）；`阶段核心产出` = 阶段结束时的交付物；`放行到下一阶段的验收标准` = 必须全部满足才能进入下一阶段的量化或可观测条件。

### 8.2 阶段 1：`gdrdrv.h`、`gdrdrv.c`、`Makefile` 最终实施设计（完整安全方案 + 独立并存模块 `gdrdrv_xproc.ko`）
1. **给 `gdr_mr_t` 引入内核引用计数 `struct kref refcount`**：
   - 原版 `gdrdrv.c` 第 410 行 `struct gdr_mr` 无引用计数，进程 A `unpin` 或退出时 `gdrdrv_release()`（第 620–641 行）直接调用 `gdr_free_mr_unlocked()` 归还 BAR1 并 `kfree(mr)`【源代码】。
   - 改造后在 `__gdrdrv_pin_buffer()` 初始化 `kref_init(&mr->refcount)`（值 1，代表进程 A 的 `info->mr_list` 引用）。
   - 进程 A 摘除 `mr`（`__gdrdrv_unpin_buffer`）或关闭 `/dev/gdrdrv_xproc`（`gdrdrv_release`）时，先在锁内把 `mr` 从 `info->mr_list` 摘除并清理进程 A 自身映射 `gdr_mr_destroy_all_mappings(mr)`，**释放 `mr->sem` 与 `info->lock` 后**，再在无锁状态下调用 `kref_put(&mr->refcount, gdr_mr_release_kref)`。
   - 仅当所有引用（进程 A 与全部跨进程 `export_fd`）归零时，`gdr_mr_release_kref()` 执行一次 `nvidia_p2p_put_pages_persistent()`（或非 persistent 的 `nvidia_p2p_put_pages()`）、递减 `gdrdrv_nv_get_pages_refcount` 并 `kfree(mr)`；释放路径全部使用 `WARN_ON` 替代 `BUG_ON`。
2. **新增 `GDRDRV_IOC_EXPORT_MR` 命令（`gdrdrv.h` 与 `gdrdrv.c`）**：
   - 结构体 `struct GDRDRV_IOC_EXPORT_MR_PARAMS`：输入 `gdr_hnd_t handle`；输出 `__s32 export_fd`、`__u32 page_size`、`__u64 va`、`__u64 mapped_size`。
   - 入口走原版 `gdrdrv_ioctl()`，继续受第 1377 行 `gdrdrv_check_same_process(info, current)` 保护，确保只有拥有该显存的 vLLM worker 进程能导出自己的 MR；同时检查 `gdr_use_persistent_mapping()` 为真（否则返回 `-EOPNOTSUPP`），排除非 persistent 异步回调竞态；检查 `mr->cb_flag == 0`、`mr->page_table != NULL`、`mr->page_table->entries > 0`、`mr->offset == 0`。
   - 分配独立对象 `struct gdr_export_obj`（保存 `gdr_mr_t *mr`、`gdr_mr_type_t cpu_mapping_type`、`atomic_t mmap_called`），递增 `kref_get(&mr->refcount)` 与全局诊断计数器 `gdrdrv_active_export_count`。
   - 使用 Linux 内核标准无竞态 4 步返回 fd：`get_unused_fd_flags(O_RDWR | O_CLOEXEC)` → `anon_inode_getfile("gdrdrv_xproc-mr", &gdrdrv_export_fops, exp, O_RDWR | O_CLOEXEC)` → `copy_to_user` 写回参数（若失败则调 `fput(file)` 与 `put_unused_fd(fd)` 自动清理，无泄漏且无 double-free）→ 最后 `fd_install(fd, file)`。
   - 不篡改 `anon_inode` 的 `filp->f_mapping`（persistent 模式无需 `unmap_mapping_range` 抢占式 zap，保持 Linux 6.8 `anon_inode` 原生生命周期）。
3. **新增受限操作表 `gdrdrv_export_fops`（给 `lmcache server` 使用）**：
   - 声明 `.owner = THIS_MODULE`（由 Linux 内核 `anon_inode_getfile` / `__fput` 自动配对维护模块引用计数，确保还有进程持有 `export_fd` 或活跃 `mmap` 时 `rmmod` 安全返回忙而不会卸载正在执行的代码）、`.mmap = gdrdrv_export_mmap`、`.release = gdrdrv_export_release`，不注册 `.unlocked_ioctl`。
   - `gdrdrv_export_mmap()` 不检查调用者 `tgid`（`export_fd` 是 vLLM worker 经 `SCM_RIGHTS` 主动颁发的权限凭证），校验 `vma->vm_pgoff == 0`、映射长度严格等于 `mr->mapped_size`，用 `atomic_cmpxchg(&exp->mmap_called, 0, 1) != 0` 禁止重复 `mmap`（不存单个 `vma` 指针，天然免疫 `mprotect` 等操作拆分 VMA 引起的指针悬空问题），并在 `down_read(&mr->sem)` 保护下复用原版 `gdrdrv_remap_gpu_mem()` 将 `mr->page_table` 的 BAR1 物理页以 `GDR_MR_WC` 映射进 `lmcache server` 页表；若映射中途失败则将 `exp->mmap_called` 复位为 0。
   - `gdrdrv_export_release()` 仅在 `lmcache server` 完成 `munmap` 且 `close(export_fd)`（或进程退出由内核自动清理全部 VMA 和 fd）后由内核触发，在其中递减 `gdrdrv_active_export_count`、调用 `kref_put(&exp->mr->refcount, gdr_mr_release_kref)` 并 `kfree(exp)`。
4. **多人共用宿主机的独立模块隔离、诊断计数与零 `BUG_ON` 保护**：
   - 编译为独立模块名 `gdrdrv_xproc.ko`（`Makefile` 仅编 `gdrdrv_xproc.o`，不覆盖、不卸载宿主机原版 `gdrdrv.ko`，不改 DKMS）；`DEVNAME` 设为 `"gdrdrv_xproc"`，使用动态主设备号、独立设备节点 `/dev/gdrdrv_xproc` 与独立状态目录 `/proc/driver/gdrdrv_xproc/`。
   - 将 `gdrdrv_procfs_init()` 第 1844 行 `char gdrdrv_proc_dir_name[20]` 扩大为 `char gdrdrv_proc_dir_name[64]`，防止 `"driver/gdrdrv_xproc"`（19 字符 + 终止符）贴边截断。
   - 在 `/proc/driver/gdrdrv_xproc/params` 中直接打印 `nv_get_pages_refcount` 与 `active_export_count`，并无条件创建 `/proc/driver/gdrdrv_xproc/nv_get_pages_refcount`，无需开启刷屏日志即可随时检查资源归零。
   - 将 `gdrdrv_cleanup()` 第 1966 行原版 `BUG_ON(0 != last_nv_get_pages_refcount)` 以及新路径所有断言改为 `WARN_ON`，杜绝卸载或异常路径误伤多人共用宿主机。

### 8.3 阶段 2：双进程最小探针 6 项实测用例
在空闲 GPU 与同 NUMA 的 Intel DSA 队列上验证交接文档提出的全部硬核风险：

| 用例编号 | 验证目标 | 进程 A（模拟 vLLM worker）动作 | 进程 B（模拟 `lmcache server`）动作 | 通过判定标准 |
| --- | --- | --- | --- | --- |
| `X1-basic-dsa` | 跨进程 `mmap` + Intel DSA SVA 读写正确性 | 分配 64 MB PyTorch CUDA tensor，同进程 `gdr_pin_buffer` + `CU_POINTER_ATTRIBUTE_SYNC_MEMOPS=1` + `GDRDRV_IOC_EXPORT_MR`，经 `SCM_RIGHTS` 发 `export_fd` | 接收 `export_fd` 并 `mmap`，用 Intel DSA 32 KB 分块批量写 H2D（DDR → BAR1）和读 D2H（BAR1 → DDR） | `mmap` 成功；H2D 后进程 A `cudaMemcpy` 读回 64 MB 逐字节一致；进程 A 改写后进程 B Intel DSA D2H 读回逐字节一致 |
| `X2-ordering` | 跨进程内存序可见性（无 `cudaMemcpy` 介入） | 在 GPU 上用 PyTorch CUDA kernel 直接读取进程 B 刚写完的 64 MB 显存并算校验和；再由 GPU kernel 改写显存并记录 CUDA IPC event 通知进程 B | Intel DSA H2D 完成（分别测无额外 BAR1 读 flush 与有 1 次 BAR1 读 flush）后立即通知进程 A；反向等进程 A CUDA IPC event 完成后立刻做 Intel DSA D2H | 连续 100 轮循环校验和 100% 匹配；明确是否需要 1 次 BAR1 读回或 `sfence` 刷写合并缓冲 |
| `X3-multi-mr` | 多块显存模拟多模型层注册 | 连续分配并导出 64 块独立 GPU tensor（模拟 64 层 KV cache），分批经 `SCM_RIGHTS` 发送 64 个 `export_fd` | 接收并 `mmap` 全部 64 个 `export_fd`，逐层执行 Intel DSA 搬运 | 64 块全部映射成功、互不串扰、逐字节校验通过 |
| `X4-normal-exit` | 正常关闭顺序（先 B 后 A、以及先 A 后 B） | 测试两种顺序：① 等进程 B `munmap` + `close(export_fd)` 后再 `unpin` + `cudaFree`；② 进程 A 先 `unpin` + `close` + `cudaFree`，进程 B 晚 1 秒再 `munmap` + `close(export_fd)` | 配合按两种顺序完成 `munmap` 与 `close(export_fd)` | 两种顺序均无报错；`dmesg` 无错误；`/proc/driver/gdrdrv_xproc/nv_get_pages_refcount` 归零 |
| `X5-worker-kill9` | 模拟 vLLM worker 异常崩溃（`kill -9`） | 导出后在进程 B 持续跑 Intel DSA DMA 期间直接对进程 A 发 `SIGKILL` | 跑完当前批次 Intel DSA 搬运后执行 `munmap` + `close(export_fd)` | 无内核 `Oops`、无 PCIe AER、无 GPU Xid；进程 B 关闭 fd 后 `nv_get_pages_refcount` 归零且显存完全回收 |
| `X6-server-kill9` | 模拟 `lmcache server` 异常崩溃（`kill -9`） | 保持存活，等进程 B 被杀后继续用 GPU 读写显存，随后正常 `unpin` + `cudaFree` | `mmap` 并在搬运中途被发 `SIGKILL` | 进程 A 显存正常可用不崩；进程 A `unpin` 后 `nv_get_pages_refcount` 归零且可成功 `rmmod` |

表列说明：`用例编号` = 阶段 2 探针测试项唯一编号；`验证目标` = 对应的技术或内核安全风险点；`进程 A（模拟 vLLM worker）动作` = 显存持有方进程的执行步骤；`进程 B（模拟 lmcache server）动作` = 跨进程映射并驱动 Intel DSA 的执行步骤；`通过判定标准` = 同时覆盖字节正确性、内核健康度与引用计数归零的验收条件。

### 8.4 阶段 3：`LMCache-Layerwise` 插件改造落点（不动 `vLLM` 与 `LMCache` 主仓）
1. **vLLM worker 侧（`worker_transfer.py` 的 `LayerwiseTransferContext.register()`，第 321–375 行）**：在 `super().register(...)` 之后，对每层 KV cache tensor（按 64 KB 对齐）同进程执行 `gdr_pin_buffer` + `CU_POINTER_ATTRIBUTE_SYNC_MEMOPS=1` + `GDRDRV_IOC_EXPORT_MR`，经本机 Unix socket `SCM_RIGHTS` 分批（每次少于 253 个 fd）把每层 `export_fd` 与对齐偏移传给 `lmcache server`；`close()` 时统一 `unpin` 并关闭驱动句柄。
2. **`lmcache server` 侧注册与映射（`layerwise_transfer.py` 的 `LayerwiseTransferModule`，第 163–342 行）**：沿用现有 `LayerwiseServerModule` + `@server_module_handler` 扩展点，接收每实例的各层 `export_fd` 并立即 `mmap` 保存 BAR1 虚拟地址表；在 `drop_instance_state()` 与 `close()` 时统一 `munmap` 并 `close(export_fd)`。
3. **`lmcache server` 侧逐层搬运与同步（`cache_context.py` 的 `GPULayerwiseCacheContext.transfer_object_group()`，第 255–307 行）**：store（D2H）开始前同步 vLLM 传入的 CUDA IPC event，确认 GPU 写完 KV 后由 Intel DSA 读取；layerwise retrieve（H2D）按 `batch_layers` 由 Intel DSA 完成搬运（若 `X2-ordering` 测出需要则加 BAR1 flush）后再发 ZMQ frame 通知 vLLM worker 立即计算对应层注意力。

### 8.5 阶段 4：TP=8 性能基准对比与部署演进
- 在 Qwen3-32B TP=8 32k 文档（chunk 256）场景下，对比已有 `kvshrink-nozip-dsa` 与 `lmcache-layerwise-b4` 基线 TTFT（脚本由代理编写，测试由用户在 tmux 运行）。
- 总结生产打包与回滚文档，并在插件层抽象“跨进程 BAR1 映射后端”接口，以便未来升级 CUDA 13.3+ 时平滑切换为原生 `dma-buf mmap()` 而无需改上层逻辑。

---

## 9. 已拍板的设计决策、各阶段信心评估与分步推进清单（2026-12-01 更新）

### 9.1 已拍板的设计决策
1. **驱动改法选型（已拍板）**：直接实现**完整安全方案**（新增 `GDRDRV_IOC_EXPORT_MR` 匿名导出 fd + `kref` 引用计数 + 单 `export_fd` 防重复 `mmap` + 全链路零 `BUG_ON`），不采用省去 `kref` 的极简临时改法，确保在多人共用宿主机上做跨进程先后退出和 `kill -9` 测试时不会发生释放后使用（use-after-free）。
2. **测试期模块并存隔离（已拍板）**：阶段 1 与阶段 2 严格编译为独立模块名 **`gdrdrv_xproc.ko`**（独立设备节点 `/dev/gdrdrv_xproc`、独立状态目录 `/proc/driver/gdrdrv_xproc/`），与宿主机原版 `gdrdrv.ko` 并存，不卸载、不覆盖宿主机原版 `gdrdrv.ko`；其他用户走 `/dev/gdrdrv` 与原版 `gdrdrv.ko`，零干扰。

### 9.2 各阶段信心水平评估（2026-12-01 实测前基线）

| 阶段编号与名称 | 估算信心水平（百分比） | 信心成立的前提 | 主要支持依据 | 扣分项与当前最大不确定点 |
| --- | --- | --- | --- | --- |
| 阶段 1：`gdrdrv_xproc.ko` 驱动改造与本地编译 | **90%** | 无前置前提 | 宿主机内核头文件（`6.8.0-136-generic`）、NVIDIA `Module.symvers`、`gcc 12.3.0` 与 Linux 6.8 导出符号 `anon_inode_getfile`/`get_unused_fd_flags`/`put_unused_fd`/`fd_install` 全部已实测确认【实测】 | 编译期间需确保 `gdrdrv_xproc.ko` 零编译告警、全部锁与引用计数人工审计零漏洞 |
| 阶段 2（子项 A）：跨进程 `mmap` + Intel DSA 读写（`X1-basic-dsa`、`X3-multi-mr`） | **80%–85%** | 阶段 1 通过并由用户加载 `gdrdrv_xproc.ko` | 同进程 `gdrdrv` + Intel DSA SVA 64 MB 读写已在 `h8263-6000d` 实测通过；跨进程调用同一 `io_remap_pfn_range` 填 BAR1 物理页【实测；源代码推断】 | 尚未实测 Intel IOMMU / SVA 对跨进程 BAR1 VMA 是否存在意外硬件限制【不确定】 |
| 阶段 2（子项 B）：跨进程内存序可见性（`X2-ordering`） | **70%–75%** | `X1-basic-dsa` 通过 | 进程 A 设了 `CU_POINTER_ATTRIBUTE_SYNC_MEMOPS = 1`，若仅等 DSA completion 不够可补做 1 次 BAR1 读 flush【源代码推断】 | 尚不确定是否必须额外加 1 次 BAR1 读回或 `sfence` 才满足 100 轮零错【不确定】 |
| 阶段 2（子项 C）：跨进程先后退出与 `kill -9`（`X4`、`X5`、`X6`） | **60%–65%** | `X1-basic-dsa` 通过 | `nv-p2p.c` 第 295–305 行、第 740–766 行显示释放函数按内核指针释放、胶水层未查 PID【源代码】 | 预编译 RM 核心 `nv-kernel.o_binary` 在进程 A 被 `kill -9` 后如何处理仍被进程 B 持有的 persistent BAR1 映射，实测前不确定【不确定】 |
| 阶段 3：`LMCache-Layerwise` 插件接入改法二 | **80%** | 阶段 2 全部 6 项通过 | 插件 3 处落点（`worker_transfer.py`、`layerwise_transfer.py`、`cache_context.py`）与自定义 RPC 扩展点已核实【源代码】 | 需细致设计 Intel DSA 脱离 GPU stream 后的 store/retrieve 逐层同步机制【不确定】 |
| 阶段 4：TP=8 32k 性能基准对比与部署演进 | **60%–70%** | 阶段 3 端到端正确跑通 | `kvshrink-nozip-dsa` 基线显著快于 GPU copy kernel 路径【实测】 | 高并发 32/48 下 ZMQ IPC 与 Python 调度开销占比尚待实测验证【不确定】 |

表列说明：`阶段编号与名称` = 实施阶段划分；`估算信心水平（百分比）` = 满足前置前提条件下的主观工程成功概率估计；`信心成立的前提` = 依赖的前置条件；`主要支持依据` = 已有源码或实测证据；`扣分项与当前最大不确定点` = 尚未消除的核心未知风险。

### 9.3 细粒度 Sub-step 推进清单与当前进度（每完成一个 Sub-step 汇报一次）

| Sub-step 编号 | 所属阶段 | 具体工作内容 | 当前状态 |
| --- | --- | --- | --- |
| `1.1` | 阶段 1 | 更新设计文档（3 张调用链拆分表、决策定稿、信心表），并核实 Linux 6.8 内核符号导出与 NVIDIA `Module.symvers` | **已完成（2026-12-01）** |
| `1.2` | 阶段 1 | 修改工作副本 `gdrdrv-2.6-work/` 下的 `gdrdrv.h`、`gdrdrv.c`、`Makefile`（实现 `gdrdrv_xproc.ko`、`kref`、`GDRDRV_IOC_EXPORT_MR`、`gdrdrv_export_fops`、零 `BUG_ON`、`/proc` 计数） | **已完成（2026-12-01）** |
| `1.3` | 阶段 1 | 在工作副本目录无 `sudo` 本地编译生成 `gdrdrv_xproc.ko`（带 `KBUILD_EXTRA_SYMBOLS` 校验），执行 `modinfo` 与逐行代码安全审查清单核对 | **已完成（2026-12-01，阶段 1 全部达标）** |
| `2.1` | 阶段 2 | 编写双进程跨进程探针（C 辅助库 + Python 测试脚本，覆盖 `X0`–`X6` 共 7 项用例，放在 `layerwise-image/gdrcopy_ipc_probe/` 新文件中，不破坏原有探针）并在 `iaxl.vllm` 容器内编译探针 `.so` | **已完成（2026-12-01，零告警编过）** |
| `2.2` | 阶段 2 | 在宿主机与原版 `gdrdrv.ko` 并存加载 `gdrdrv_xproc.ko`（主设备号 494，创建 `/dev/gdrdrv_xproc`）并核验 `/proc/driver/gdrdrv_xproc/params` 与原版 `/dev/gdrdrv` 零冲突 | **已完成（2026-12-01）** |
| `2.3` | 阶段 2 | 在空闲 GPU 6 + 同 NUMA 的 `wq12.0` 实测 `X0-security`、`X1-basic-dsa`、`X2-ordering`、`X3-multi-mr`、`X4-normal-exit`，核验数据、计数与 `dmesg` | **已完成（2026-12-01，5/5 全部通过）** |
| `2.4` | 阶段 2 | 实测异常强杀用例 `X5-worker-kill9`、`X6-server-kill9`，核验 `dmesg`、显存回收、计数归零，并干净卸载 `gdrdrv_xproc.ko` 与删除 `/dev/gdrdrv_xproc` | **已完成（2026-12-01，2/2 全部通过，阶段 2 全部达标）** |
| `3.1` | 阶段 3 | 复制独立插件工作目录 `LMCache-Layerwise-dsa-work`；实现并编译独立 C++ 扩展 `lmcache_layerwise._dsa`（worker 侧 pin/export/unpin、server 侧 mmap/munmap、每 GPU 独立 `DsaQueueContext`、无 GIL `producer_event` 同步、L2TD↔Paged 固定块展开）并跑通双进程逐字节单测 | **已完成（2026-12-01，纯 CPU 4/4 + 真实 GPU/DSA 4/4 全部通过，含 62.93 GiB + CUDA IPC 共存与单服双卡双线程并发，模块已干净卸载）** |
| `3.2` | 阶段 3 | 接入控制面握手：新增独立 Unix socket `SCM_RIGHTS` 通道 `dsa_fd_channel.py` 与同 NUMA 专用 WQ 分配池 `dsa_wq_manager.py`，打通 `register()` 导出/映射与全路径释放（默认 `dsa_enable=False`） | **已完成（2026-12-01，已有非 CUDA 回归 99/99 + 控制面纯 CPU 6/6 + 真实双进程 `MPCacheServer` 硬件场景 6/6 全部通过，模块已干净卸载）** |
| `3.3` | 阶段 3 | 接入数据面搬运：接通 `store`（D2H）与 `layerwise retrieve`（H2D）整段 Intel DSA 路径、`DSA_READY_LEADER = -2` 跳过 GPU event 等待、布局白名单与阈值自动回退，并完成单卡（TP=1）端到端冷热轮验证 | **已完成（2026-12-01，99/99 回归 + 双进程数据面 GPU kernel 逐字节校验 + 真实双容器 `vLLM` + `lmcache server` `Qwen2.5-7B-Instruct` TP=1 冷热轮 100% 命中无乱码、0 stream wait、0 告警，模块已干净卸载）** |
| `3.4` | 阶段 3 | 完成 TP=2 与 TP=8（跨双 NUMA、8 卡 8 条专属 Intel DSA 队列、`--max-gpu-workers 8`）多卡正确性、高并发稳定性、显存/计数归零与 `rmmod gdrdrv_xproc` 复原验收 | **已完成（2026-12-02，TP=2 见第 10.14 节，TP=8 见第 10.16 节；4 组 TP=8 全部零错误通过、计数归零、模块干净卸载）** |
| `4.1` | 阶段 4 | 在 Qwen3-32B TP=8 32k 文档（chunk 256，并发 `1/8/16/32/48`）同条件下对比 `lmcache-layerwise-dsa-b4`/`b1` 与已有基线 TTFT 并汇总报告 | **首轮 4 组对比已完成（2026-12-02，见第 10.16 节）；后续优化与归因 TODO 见第 10.17 节** |

表列说明：`Sub-step 编号` = 子步骤唯一编号；`所属阶段` = 归属的总体阶段；`具体工作内容` = 该子步骤的单一明确交付任务；`当前状态` = 实时执行状态（每完成一项更新并向用户汇报）。

### 9.4 阶段 1 验收记录（2026-12-01 实测）
- **本地编译结果【实测】**：在工作副本目录 `/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/` 以普通用户身份（无 `sudo`）执行 `make clean && make build`，使用宿主机内核头文件 `/usr/src/linux-headers-6.8.0-136-generic`、`NVIDIA_SRC_DIR=/usr/src/nvidia-595.91.07/nvidia`、`NVIDIA_IS_OPENSOURCE=y`、`NVIDIA_SYMVERS=/var/lib/dkms/nvidia/595.91.07/6.8.0-136-generic/x86_64/module/Module.symvers`，一次编译产出 519 KB 的 `gdrdrv_xproc.ko`，零 C 编译错误、零 C 编译告警、零 MODPOST 符号告警。
- **`modinfo` 与符号 CRC 校验【实测】**：
  - `name: gdrdrv_xproc`、`version: 2.6`、`license: Dual MIT/GPL`、`depends: nvidia`、`vermagic: 6.8.0-136-generic SMP preempt mod_unload modversions`。
  - 全部 5 个 NVIDIA P2P 内核符号的 CRC 校验值与宿主机正在运行的原版 `/lib/modules/6.8.0-136-generic/updates/dkms/gdrdrv.ko` 逐字一致：`nvidia_p2p_get_pages_persistent` (`0xfec75bb0`)、`nvidia_p2p_put_pages_persistent` (`0x50bb92cd`)、`nvidia_p2p_get_pages` (`0x8561e0cf`)、`nvidia_p2p_put_pages` (`0xf128f5e3`)、`nvidia_p2p_free_page_table` (`0xf91e26e6`)。
  - Linux 6.8 匿名 fd 与页表符号全部匹配：`anon_inode_getfile` (`0x7b610683`)、`get_unused_fd_flags` (`0xa843805a`)、`put_unused_fd` (`0x3f4547a7`)、`fd_install` (`0x764a0225`)、`fput` (`0xf6a89574`)、`pat_enabled` (`0x550ce709`)。
- **加载前内核安全审查核对【实测；源代码】**：
  1. 宿主机原版 `gdrdrv` 仍正常挂载（`lsmod` 实测 `gdrdrv 28672 0`），`/usr/src/gdrdrv-2.6/` 未触碰，`gdrdrv_xproc.ko` 尚未加载进内核。
  2. 全文件零 `BUG_ON`（`grep -n "BUG_ON"` 结果为空），杜绝内核断言触发共享宿主机宕机。
  3. 锁顺序无死锁风险：进程 A 侧锁序恒为 `mm_A->mmap_lock` → `info->lock` → `mr->sem`，进程 B 侧 `gdrdrv_export_mmap()` 不触碰 `info` 且锁序恒为 `mm_B->mmap_lock` → `mr->sem`，`gdrdrv_export_mr()` 中 `copy_from_user` 与 `copy_to_user` 均在无锁区间执行。
  4. 模块引用计数防误卸载：`gdrdrv_fops.owner` 与 `gdrdrv_export_fops.owner` 均设为 `THIS_MODULE`，任何 `/dev/gdrdrv_xproc` fd、`export_fd` 或跨进程 `mmap` 尚未释放时，内核自动阻止 `rmmod gdrdrv_xproc`。
  5. 防 VMA 继承与防重复映射：`gdrdrv_remap_gpu_mem()` 保持 `VM_DONTCOPY` 防止 `fork()` 继承 BAR1 映射，`gdrdrv_export_mmap()` 强制要求 `MAP_SHARED`、`vm_pgoff == 0`、`size == mr->mapped_size`，并通过 `atomic_cmpxchg(&exp->mmap_called, 0, 1)` 保证单个 `export_fd` 仅允许一次成功映射。

### 9.5 阶段 2 实测验收记录（2026-12-01 实测，7/7 全部通过，零内核告警）
- **实测配置【实测】**：
  - GPU 6（NVIDIA RTX 6000D，`0000:c8:00.0`，NUMA 1）+ Intel DSA 队列 `wq12.0`（`dsa12`，NUMA 1，`dedicated`，`block_on_fault=1`，`max_batch_size=1024`）。
  - 探针代码在 `iaxl.vllm` 容器内以 `-Wall -Wextra` 零告警编译为 `libgdr_xproc_probe.so`；采用独立 `spawn` 子进程模拟 vLLM worker（进程 A）与 `lmcache server`（进程 B）。
  - 宿主机加载 `gdrdrv_xproc.ko`（动态主设备号 494，`/dev/gdrdrv_xproc`）与原版 `gdrdrv.ko`（主设备号 504，`/dev/gdrdrv`）并存；测试结束后已执行 `rmmod gdrdrv_xproc` 并清除 `/dev/gdrdrv_xproc`，宿主机完全复原。
- **全部 7 项用例实测汇总【实测】**：
  - `X0-security`（8/8 通过）：跨进程对进程 A 的 `/dev/gdrdrv_xproc` fd 调 `ioctl`/`mmap` 均返 `EACCES(13)`；对 `export_fd` 调 `ioctl` 返 `ENOTTY(25)`；非零偏移、错长度、`MAP_PRIVATE` 均返 `EINVAL(22)`；第 1 次 `mmap` 成功、第 2 次 `mmap` 返 `EBUSY(16)`。
  - `X1-basic-dsa`（通过，进程 B 零 CUDA 上下文）：64 MB 显存，进程 A `pin+export=0.182 ms`（`sync_rc=0`），进程 B `mmap=0.094 ms`；Intel DSA 32 KB 批量 D2H **33.22 GB/s**（64 MB 逐字节一致），H2D **27.10 GB/s**（进程 A `cudaMemcpy` 读回 64 MB 逐字节一致）。
  - `X2-ordering`（200/200 轮通过，零 `cudaMemcpy`）：16 MB 显存，`no-flush` 模式（仅等 DSA completion，不加 BAR1 读回）下进程 A GPU kernel `torch.equal` **100/100 通过**、反向经 CUDA IPC event 同步后进程 B DSA D2H **100/100 通过**；`bar1-read-flush` 模式（1 次 BAR1 32 位只读 + `sfence`，均值开销 **2.40 μs**）同样 **100/100 + 100/100 通过**。
  - `X3-multi-mr`（64/64 层通过）：64 块 4 MB 独立 GPU tensor（共 256 MB），`pin+export` 总耗时 **61.45 ms**，`SCM_RIGHTS` 分批（16 fd/批）传递，进程 B 全部 `mmap` 总耗时 **0.60 ms**，64 层独立种子 D2H/H2D 逐字节全过。
  - `X4-normal-exit`（2/2 顺序通过）：先 B 后 A、以及先 A `unpin` + `cudaFree` + 彻底退出 1 秒后 B 仍完成 64 MB DSA D2H 全字节校验再关闭，两种顺序下驱动计数均精准归零（`nv_get_pages_refcount=0`、`active_export_count=0`），GPU 6 显存与 BAR1 占用均回归 `0 MiB`。
  - `X5-worker-kill9`（通过）：进程 B 持续做 64 MB DSA D2H+H2D 循环期间对进程 A 发 `SIGKILL`（`exitcode=-9`），进程 B 杀前跑 14 轮、杀后继续跑完 22 轮零 DSA 错误零校验错误；B 关闭后自动归零，GPU 6 显存与 BAR1 均回归 `0 MiB`。
  - `X6-server-kill9`（通过）：进程 B 跑 64 MB DSA D2H 期间对进程 B 发 `SIGKILL`（`exitcode=-9`），`active_export_count` 立刻降为 0、进程 A 显存完好且可正常 GPU 改写与 `unpin`，全部结束后计数归零且 GPU 6 显存与 BAR1 均回归 `0 MiB`。
- **全过程 `dmesg` 与卸载核查【实测】**：整个阶段 2 仅产生 9 行驱动日志（4 行加载、4 行 `X0` 故意触发的参数拒绝、1 行卸载注销），0 条 `WARN_ON` / `Oops` / `Xid` / `PCIe AER` / IOMMU 错误；`rmmod gdrdrv_xproc` 一次卸载成功。
- **阶段 2 结果归档目录**：`/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261201-032414-gdrdrv-xproc-probe`。

### 9.6 跨进程单卡带宽摸底、变种 1 vs 变种 2 对齐与关键核查结论（2026-12-01）
- **单卡带宽预看实测（`20261201-034951-xproc-dsa-vs-cudamemcpy-bench`，GPU 0 + `wq0.0`，单卡总搬运量 256 MiB，预热 2 次、计时 5 次取最短墙钟耗时）【实测】**：
  - `XProc DSA (Scattered)`（跨进程 `gdrdrv_xproc.ko` 随机分散直写/直读进程 A 显存，对应变种 2）：H2D 在 `4K / 8K / 16K / 128K / 512K / 8M` 为 `24.70 / 35.12 / 44.18 / 44.44 / 44.39 / 44.37 GB/s`；D2H 为 `35.42 / 36.12 / 36.18 / 36.22 / 35.94 / 35.97 GB/s`。`XProc DSA (Contiguous)` 与随机分散曲线几乎重合。
  - `LMCache Kernel-Front (4-slot)`（`lmcache_memcpy_async` 读写进程 B 本地 4 槽 `_TempGPUBuffer`，仅含前半段，不含后半段 GPU SM 分散/聚合 kernel）：H2D 在 `4K / 8K / 16K / 128K / 512K / 8M` 为 `2.40 / 4.82 / 8.58 / 32.39 / 46.87 / 54.77 GB/s`；D2H 为 `2.76 / 5.55 / 11.10 / 51.07 / 55.66 / 57.22 GB/s`。
  - 注：该次基准运行因脚本内校验函数 `bench_cuda_memcpy_sync()` 单次 `cudaMemcpy` 跨越了 4 段独立的 64 MiB `cudaHostRegister` 区间而报校验 `FAIL` 并提前中止了 `ranks=8`（脚本缺陷已查明，用户确认无需再改或重跑该微基准，直接推进阶段 3；内核 `dmesg_bench.log` 零错误且模块已自动卸载复原）【实测；源代码】。
- **变种 1 vs 变种 2 路线对齐与最终拍板【实测；源代码；用户决策】**：
  - **变种 1（Intel DSA 只替换前半段、读写 `lmcache server` 本地 4 槽 `_TempGPUBuffer`）**：因 `_TempGPUBuffer` 由 `lmcache server` 进程自己分配（`LMCache` `cache_context.py` 第 118–122 行），同进程用原版 `gdrdrv.ko` 即可映射、**不需要修改 `gdrdrv.c`**；但在 Qwen3-32B TP=8 的 `128K`（`b1`）/ `512K`（`b4`）/ `8M`（`perchunk`）单次大小下，单队列 Intel DSA 带宽在大多数档位低于 `cudaMemcpyAsync`，且仍保留后半段 GPU SM kernel 争抢算力并新增 CPU↔GPU 槽位复用同步气泡。**已明确放弃变种 1**。
  - **变种 2（Intel DSA 替换整条路径、取消 `_TempGPUBuffer` 与后半段 GPU SM kernel）**：通过 `gdrdrv_xproc.ko` 跨进程直写/直读 vLLM worker 的 paged KV 显存，零 GPU SM 占用、零 GPU CE 占用，在小块分页粒度（`4K/8K`）比跨进程 `cudaMemcpyAsync` 快 7–10 倍。**用户于 2026-12-01 明确拍板采用变种 2**。
- **两项关键架构事实核实与设计约束记录【源代码；原文；用户决策】**：
  1. **`lmcache server` 是单进程服务全部 TP 卡，多卡不乱码依赖 `--max-gpu-workers >= TP`**：`layerwise-image-build.zh-CN.md` 第 208–217 行与 `HANDOFF-prompt.zh-CN.md` 第 123–130 行证实，单个 vLLM TP=8 实例只配 **1 个 `lmcache server` 进程**，由进程内 `AffinityThreadPool` 按 `--max-gpu-workers 8` 分配 8 条线程（每张 GPU 独占 1 条线程，避免 `csrc/layerwise_ops.cu` `upload_object_ptrs` 的 `thread_local` CUDA event 跨卡报错导致乱码）。因此本设计必须在单进程 `lmcache server` 内为每张 GPU 实例分配独立的 Intel DSA 队列上下文，严禁使用进程级全局单锁或共享描述符缓冲。
  2. **KVShrink 未做相邻连续块自动合并，阶段 3 当前也明确不做合并**：核查 `intel-accel-for-llm-1119` 源码（`iaxl/kvflow/flow.py` 第 255–259、356–371 行；`iaxl/csrc/torch_ext/xfer.cpp` 第 9–28 行；`iaxl/csrc/kv_xfer/dsa.cpp` 第 104–129 行；`iaxl/csrc/dsa_gd/dsa_memcpy.c` 第 395–433 行），确认 KVShrink 从 Python 到 Intel DSA 提交层全程未做相邻连续块合并，每块按固定 `inner_size` 单独生成 1 条描述符【源代码】。结合单卡实测（Intel DSA D2H `4K–8M` 均稳定在 `35.4–36.2 GB/s`、H2D `16K–8M` 均稳定在 `44.2–44.5 GB/s`，吞吐几乎不随块大小上涨），用户明确要求**阶段 3 当前不做相邻连续块合并**，保持每 `(chunk, layer, kv_plane, block)` 固定生成 1 条 `DSA_OPCODE_MEMMOVE` 描述符的简洁实现。

---

## 10. 阶段 3 变种 2 详细设计方案：`LMCache-Layerwise` 接入跨进程 Intel DSA 替换整条路径（2026-12-01，待 Review）

### 10.1 设计目标与不可逾越的硬性约束
1. **代码修改边界红线**：
   - **`vLLM` 仓库**：**0 行改动**（常规全注意力模型直接沿用 `LMCacheLayerwiseMPConnector`）。
   - **`LMCache` 主仓库**：**0 行改动**（若未来遇到主仓未直接暴露的扩展点，仅允许在 `LMCache-Layerwise` 插件内以子类重写或轻量动态装饰器/monkey-patch 方式适配，不得改动 `LMCache` 源码）。
   - **宿主机 `nvidia.ko`**：**0 行改动**（保持官方原版 `595.91.07`）。
   - **宿主机原版 `gdrdrv.ko` 与 `/usr/src/gdrdrv-2.6/`**：**0 行改动**，测试期继续以独立并存模块 `gdrdrv_xproc.ko`（`/dev/gdrdrv_xproc`）与原版 `gdrdrv.ko`（`/dev/gdrdrv`）并行加载。
   - **全部用户态改造收敛在独立工作目录 `/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/`**（从匹配当前 35.5 GB 服务镜像 `qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix` 的 `LMCache-Layerwise-1101` 复制新建，挂载进现有镜像增量编译，不污染原目录，同时保持代码易向前移植至新版 `LMCache-Layerwise`）。
2. **默认开关与向后兼容**：
   - `dsa_enable` 默认为 `False`；关闭时插件行为、协议与原有 `LMCache-Layerwise` 100% 一致。
   - 开启 `dsa_enable=True` 时，遇到不支持零转置的布局（例如多头 `HND`）、尾部残缺块 `unfull_chunk`、GDN/Mamba 辅助对象组、或超过 `dsa_h2d_crossover_kb` / `dsa_d2h_crossover_kb` 阈值的块，无缝自动回退到原有的 `LMCache-Layerwise` CUDA `kernel` 路径。
3. **当前明确不做的功能**：
   - **不做相邻连续块合并**（按用户拍板，逐 block 固定 `block_bytes` 生成描述符，避免过早复杂化）。
   - **不在此阶段接入 QAT/IAA 压缩**（保持与 `pending_fill` 兼容接口，压缩留待后续阶段对接）。

### 10.2 从 `intel-accel-for-llm-1119` 吸收的 Intel DSA 启用经验与单进程多卡改造要点【源代码】
核查 `intel-accel-for-llm-1119`（`tools/setup_dsa.sh`、`tools/auto_config.sh`、`setvars.sh`、`iaxl/utils/affinity.py`、`iaxl/csrc/dsa_gd/dsa_gd.c`、`iaxl/csrc/dsa_gd/dsa_memcpy.c`、`iaxl/csrc/kv_xfer/dsa.cpp`、`iaxl/csrc/kv_xfer/cuda.cpp`），总结 5 项直接复用的设计原则与 1 项核心差异改造：

| 设计维度 | `intel-accel-for-llm-1119` 现有做法【源代码】 | `LMCache-Layerwise` 变种 2 适配设计 |
| --- | --- | --- |
| 硬件队列发现与 NUMA 绑定 | `tools/auto_config.sh` `dsa_auto_detect()` 扫描 `/sys/bus/dsa/devices/dsa*/` 与 `wq*.*`，筛选 `type=user`、`state=enabled`、`mode=dedicated`，严格按 GPU PCIe `numa_node` 分配且分散到不同物理 DSA，拒绝跨 NUMA 回退 | 在插件内新建 `dsa_wq_manager.py`，在 `lmcache server` 启动时按完全相同的 sysfs 规则扫描建立 `numa_node -> 可用 WQ 列表` 池；支持显式配置 `dsa_wqs`（如 `"0:wq0.0,1:wq2.0,..."`）或 `"auto"` 按 `cache_context.device.index` 对应 PCIe `numa_node` 自动分配 1 条专属 WQ，释放时归还池 |
| 多卡并发隔离（**核心架构差异**） | KVShrink 是每 TP rank 1 个独立进程，因此 `dsa_memcpy.c` 使用进程级全局 `g_wq_portal[]`、`g_subs[]` 与全局锁 `g_async_mutex` | LMCache MP 是 **1 个 `lmcache server` 进程 + `--max-gpu-workers >= TP` 条线程并发服务全部 GPU**；因此 C++ 扩展中改为**每 GPU 实例独立 `DsaQueueContext` C++ 对象**（独立 `portal`、`DSA_BATCH_DEPTH=2` 双缓冲 `subs/comps/bcomps`），8 张卡零锁真并行 |
| BAR1 映射生命周期与去重 | `dsa.cpp` 在 `kv_pool` 注册 hook 里一次性 `dsa_gd_default_register` 并缓存 `gpu_base -> bar_base`，避免每次拷贝重复 pin 耗尽句柄 | vLLM worker 在 `register()` 里按底层 GPU 存储 `(storage.data_ptr(), storage.nbytes())` 去重，对每个唯一物理分配做 1 次 `GDRDRV_IOC_PIN_BUFFER` + `CU_POINTER_ATTRIBUTE_SYNC_MEMOPS=1` + `GDRDRV_IOC_EXPORT_MR`，`lmcache server` 一次性 `mmap` 并缓存每层 `layer_bar_addrs` |
| 硬件提交与故障保护 | `dsa_memcpy.c`：`DSA_BATCH_DEPTH=2` 双缓冲流水；`dedicated` 走 `movdir64b`、`shared` 走 `enqcmd`；`block_on_fault=1` 启动校验；子描述符带 `IDXD_OP_FLAG_BOF`、batch 描述符不带 `BOF`；8 字节对齐校验；10 秒超时与失败子描述符 `fault_addr` 转储 | 在插件独立 C++ 扩展 `csrc/dsa_xproc_ops.cpp` 中 100% 沿用上述提交原语与保护机制；全程在 `py::gil_scoped_release` 下运行，绝不持有 GIL 等待硬件完成 |
| 开关与交叉阈值 | `IAXL_DSA_GD_ENABLE`、`IAXL_DSA_H2D_CROSSOVER_KB`、`IAXL_DSA_D2H_CROSSOVER_KB`（`<=0` 表示全走 DSA，正值表示 `block_bytes >= crossover_kb * 1024` 回退 CUDA） | 通过 `--server-module` 的 `config`（并支持同名环境变量兜底）提供：`dsa_enable`（默认 `False`）、`gdrdrv_dev`（默认 `"/dev/gdrdrv_xproc"`）、`dsa_wqs`（默认 `"auto"`）、`dsa_bar1_flush`（默认 `True`）、`dsa_h2d_crossover_kb`（默认 `0`）、`dsa_d2h_crossover_kb`（默认 `0`） |

表 10.2 逐列说明：`设计维度` = 启用 Intel DSA 必须处理的工程模块；`intel-accel-for-llm-1119 现有做法` = 经源码核实的 KVShrink 实现方式；`LMCache-Layerwise 变种 2 适配设计` = 针对单进程 `lmcache server` + 跨进程 `gdrdrv_xproc.ko` 形态的具体落地方案。

### 10.3 整体架构与零侵入扩展点核查（已核实目标服务镜像内 `LMCache f7a4efb` 全部接口）【实测；源代码】
已在宿主机现有服务镜像 `qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix` 内实际运行 Python 探针核实以下全部扩展点均存在，**不需要修改 `LMCache` 任何源码，也不需要写脆弱的 monkey-patch**：
1. `LayerwiseTransferModule(LMCacheDrivenTransferModule)` 保持 `module_name = "lmcache_driven_transfer"`，由 `lmcache server` 自动替换内置传输模块【源代码：`LMCache-Layerwise-1101` `layerwise_transfer.py` 第 163–215 行】。
2. `LMCacheDrivenTransferModule.store()` 内部调用 `self.store_with_chunk_mask(...)`，因此子类重写 `store_with_chunk_mask()` 可直接拦截所有 `store` 请求；`retrieve_layerwise()` 本身已是插件自定义 RPC handler【实测：`f7a4efb` 镜像源码】。
3. `LMCacheDrivenTransferModule.store_with_chunk_mask()` 与 `retrieve()` 在调用 `cache_context.transfer_object_group(...)` 时，**均已传入 `block_ids_host=gpu_block_ids`**（且经 `downsample_and_stage_block_ids()` 原地裁剪，已按 `blocks_per_window` 对齐每 chunk 块数）【实测：`f7a4efb` 镜像源码】。
4. `GPUCacheContext` 在镜像中已暴露 `get_shape_desc(kg)`、`get_engine_kv_format(kg)`、`get_slots_per_chunk_in_sw(kg)`、`get_kernel_group_kv_pointer_list(kg)`、`device`、`stream`、`close()`；`reap_stale_instances()` 清理僵死 worker 时保证调用 `entry.cache_context.close()`【实测：`f7a4efb` 镜像源码】。
5. 服务镜像内已预装 `/usr/include/linux/idxd.h`、`/usr/local/cuda/include/cuda.h`、`gcc`、`g++`，可直接编译独立的纯 C++（无 nvcc 依赖）pybind11 扩展 `lmcache_layerwise._dsa`【实测】。

### 10.4 控制面设计：启动注册期跨进程 BAR1 导出、去重、`SCM_RIGHTS` 通道与回收
#### 1. 为什么在插件内建独立的 `DsaFdChannelServer`（`/dev/shm/lmcache_layerwise_dsa_<port>.sock`）
- 镜像内 `LMCache f7a4efb` 尚未合入新版主仓的 `FdChannelServer`（`LMCacheDrivenTransferModule.__init__` 仅接受 `ctx` 一个参数）【实测】。
- 在插件内新增 `dsa_fd_channel.py`（约 130 行，采用 `AF_UNIX` + `SOCK_SEQPACKET` + `SCM_RIGHTS`，路径 `/dev/shm/lmcache_layerwise_dsa_<port>.sock`，`chmod 0o666`，复用部署已开启的 `--ipc host` 共享 `/dev/shm` 跨容器通信）：
  - 启动时清理死残留 socket 文件（沿用 `LMCache` `fd_channel.py` 的 `_remove_stale_socket` 探测逻辑，避免误删活进程 socket）；
  - worker 每发一批 `(token_16bytes, alloc_idx, mapped_size, export_fd)` 后等待 1 字节 ACK，服务端把 `(export_fd, owner_conn)` 暂存在待认领表里；若连接意外断开而 fd 未被 RPC 认领，服务端自动 `os.close(export_fd)`，杜绝任何异常路径 fd 泄漏。

#### 2. 启动期注册完整时序（每启动 vLLM 只执行 1 次）
1. **worker 调 `SET_MODEL_DEPTHS` → `super().register(...)` → `REGISTER_EVENTS`**（完全沿用原有逻辑，保留 CUDA IPC 映射作为回退与 `unfull_chunk` 兜底）。
2. **`REGISTER_EVENTS` 响应（`protocol.RegisterEventsResponse` 新增两个带默认值的向后兼容字段）**：
   - `dsa_enabled: bool = False`
   - `dsa_fd_socket_path: str = ""`
3. **worker 侧导出与发送（`LayerwiseTransferContext._register_dsa_bar()`）**：
   - 仅当 `events.dsa_enabled` 为真且本地设备节点（默认 `/dev/gdrdrv_xproc`，可通过环境变量 `LMCACHE_LAYERWISE_GDRDRV_DEV` 覆盖）可打开时执行；若本机无 `/dev/gdrdrv_xproc` 或 pin 失败，记 `WARNING` 日志并**自动回退原版 CUDA `kernel` 路径**，不阻断 vLLM 启动。
   - 遍历 `kv_caches`（注册顺序 `0..N-1`）：
     - 先提取实际底层存储键 `(storage.data_ptr(), storage.nbytes())` 去重；
     - 对每个唯一底层存储调用 C++ `_dsa.worker_pin_export(gdr_fd, storage_ptr, storage_nbytes)`：内部执行 `GDRDRV_IOC_PIN_BUFFER` + `cuPointerSetAttribute(CU_POINTER_ATTRIBUTE_SYNC_MEMOPS=1)` + `GDRDRV_IOC_EXPORT_MR`，得到 `(mr_handle, export_fd, aligned_va, mapped_size)`；
     - 为每层记录 `layer_bar_specs[layer_idx] = (alloc_idx, tensor.data_ptr() - aligned_va, tensor_storage_span_bytes)`；
     - 在 `try / finally` 保护下：通过 `DsaFdChannelClient` 连接 `events.dsa_fd_socket_path`，以随机 16 字节 `session_token` 逐个发送所有唯一分配的 `export_fd`，发送后立刻在 worker 侧 `os.close(export_fd)`（worker 侧保留 `gdr_fd` 和 `mr_handles` 直到 `close()`）；
     - 保持 `DsaFdChannelClient` 连接打开期间，发起新增 RPC `layerwise.register_dsa_bar(RegisterDsaBarRequest(instance_id, session_token, alloc_mapped_sizes, layer_alloc_indices, layer_bar_offsets))`；RPC 返回后关闭 `DsaFdChannelClient` 连接。
4. **server 侧认领、`mmap` 与绑 WQ（`LayerwiseTransferModule.register_dsa_bar()`）**：
   - 查到对应 `entry = self.get_and_touch_context_entry(instance_id)`（若已重复注册过旧 BAR1 映射，先释放旧映射保证幂等不泄漏）；
   - 从 `DsaFdChannelServer` 按 `(session_token, alloc_idx)` 认领全部 `export_fd`，调用 C++ `_dsa.server_mmap_export(export_fd, mapped_size)` 得到 `alloc_bar_bases[alloc_idx]`（保存 `(export_fd, bar_addr, mapped_size)` 供后续释放；注：`mmap` 成功后内核已对 `file` 持引用，但保留 `export_fd` 到 `munmap` 后关闭更易诊断计数）；
   - 计算每层最终 BAR1 虚拟地址 `layer_bar_addrs[i] = alloc_bar_bases[alloc_idx] + layer_bar_offsets[i]`；
   - 按 `cache_context.device.index` 查 PCIe `numa_node`，从 `DsaWqManager` 分配 1 条同 NUMA 专属 WQ，创建 C++ `DsaQueueContext` 对象，并通过 `cache_context.attach_dsa_backend(...)` 绑定到 `GPULayerwiseCacheContext`；
   - 返回 `RegisterDsaBarResponse(enabled=True, wq_name=wq_name, num_allocs=len(alloc_bar_bases))`。
5. **全路径资源回收与防泄漏（正常退出 + 僵死回收 + 双方 `kill -9`）**：
   - `GPULayerwiseCacheContext.close()` 重写：在调用 `super().close()` 之前，调用 `self._close_dsa_backend()`——排空 `DsaQueueContext` → 销毁 `DsaQueueContext`（释放 portal `munmap` 与描述符内存）→ 对每块底层分配执行 `munmap(bar_addr, mapped_size)` + `os.close(export_fd)` → 把 WQ 归还给 `DsaWqManager`（幂等防重入）。
   - `LayerwiseTransferModule.unregister_kv_cache()` / `drop_instance_state()` / `close()` 均确保触发清理并关闭 `DsaFdChannelServer`。
   - vLLM worker 正常退出在 `LayerwiseTransferContext.close()` 中对全部 `mr_handles` 调 `unpin` 并关闭 `gdr_fd`；若 worker 或 server 任意一方被 `kill -9`，阶段 2 `X5`/`X6` 已实测证明 `gdrdrv_xproc.ko` 的 `kref` 与 Linux 内核自动回收机制能零告警归零全部资源。

### 10.5 数据面设计：`L2TD` ↔ Paged KV 寻址、无 GIL 批量展开、不做相邻块合并与自动回退
#### 1. 布局白名单与精确寻址（复用 `LMCache` `mp_mem_kernels.cu` `resolve_block_addressing` 公式）
针对 `GPULayerwiseCacheContext` 中某一个 `object_group_id` 下的每个 `kernel_group_id`，首次调用时由 `resolve_dsa_group_geometry()` 计算并缓存以下不变量【源代码：`LMCache` `mp_mem_kernels.cu` 第 270–330 行；`LMCache-Layerwise` `layer_major_plan.py`】：
- **准入条件（缺任意一条则该 `object_group_id` 自动回退原 `kernel` 路径，且仅打 1 次 INFO/WARNING 日志）**：
  1. `cache_context.dsa_backend` 已就绪（存在 `layer_bar_addrs` 与 `DsaQueueContext`）；
  2. `block_ids_host` 非空，且对象组内所有 `MemoryObj` 均非 `GDSMemoryObject`；
  3. 对该对象组内全部 `kernel_group` 检查 `engine_kv_format` 与 `shape_desc`：支持全部 `NHD` 布局（`NL_X_TWO_NB_BS_NH_HS`、`NL_X_NB_TWO_BS_NH_HS`、`NB_NL_TWO_BS_NH_HS`、MLA、`TWO_X_NL_X_NB_BS_NH_HS` 等）以及 `nh == 1` 的单头 `HND` 布局；**多头 `HND`（`nh > 1`）自动回退原 `kernel` 路径**；
  4. `block_bytes = bs * nh * hs * element_size` 满足 `block_bytes % 8 == 0`（Intel DSA 8 字节对齐要求）；
  5. 若配置了正数交叉阈值（`dsa_h2d_crossover_kb > 0` 或 `dsa_d2h_crossover_kb > 0`），当 `block_bytes >= crossover_kb * 1024` 时回退原 `kernel` 路径（默认 `0` 表示全部走 Intel DSA）。
- **每 `(chunk, layer, kv_plane, block_in_chunk)` 的精确双端地址计算（C++ 无 GIL 执行，不做相邻块合并）**：
  - 显存 BAR1 虚拟地址：
    $$\text{bar\_addr} = \text{layer\_bar\_base}(\text{kv}, \text{layer}) + \text{kv} \times \text{kv\_stride} + \text{layer} \times \text{layer\_stride} + \text{block\_id} \times \text{block\_stride}$$
    （其中 `block_stride` 取 `shape_desc.block_stride_elems * element_size`，兼容带 padding 的物理 block 步长；`layer_bar_base` 通过 `group.layer_indices[local]` 映射到注册期拿到的 `layer_bar_addrs`）。
  - 主机 `L2TD` `MemoryObj` 虚拟地址：
    $$\text{host\_addr} = \text{mo.data\_ptr} + \text{layer\_offset\_in\_object}(\text{kg}, \text{local}) + \text{kv} \times (\text{slots\_per\_chunk} \times \text{token\_bytes}) + b \times \text{block\_bytes}$$
    （其中 `b` 从该 chunk 的 `skip_blocks` 遍历到 `blocks_per_window - 1`，与 `LMCache-Layerwise` 现有 `L2TD` 布局字节级 100% 兼容，**无需修改 `L1`/`L2` 存储格式**；且 Intel DSA 经 SVA 走 CPU 页表，**不需要**按 `64 MiB` `PIN_CHUNK_SIZE` 切分拷贝）。
  - **严格不做相邻连续块合并**：每个 `(chunk, layer, kv_plane, b)` 固定追加 1 条长度为 `block_bytes` 的 `DSA_OPCODE_MEMMOVE` 描述符到线程局部预分配 `std::vector` 中，随后由本实例独占的 `DsaQueueContext` 按 `max_batch_size`（1,024 条）切片并以 `DSA_BATCH_DEPTH = 2` 双缓冲流水提交并等待完成。

#### 2. `store`（D2H）与 `layerwise retrieve`（H2D）执行流程
- **`store`（D2H，整对象组一次调用 C++）**：
  - 在 `GPULayerwiseCacheContext.transfer_object_group()` 中，`direction == D2H` 且满足 DSA 准入条件时，收集本对象组全部非 `None` 的 `(chunk_idx, mo.data_ptr, mo.get_size())`，一次进入 C++ `execute_dsa_layer_major_d2h()`（释放 GIL），把所有层、所有有效 chunk 的全部 block 按 `L2TD` 偏移从 BAR1 搬入主机 `MemoryObj`，全部硬件完成后返回。
- **`layerwise retrieve`（H2D，按 `plan.batches` 逐层批推进）**：
  - 复用 `GPULayerwiseCacheContext` 已建好的 `LayerwiseRetrievePlan.batches`（按模型深度每 `batch_layers` 层一组，如 `b4` 共 16 批、`b1` 共 64 批）；
  - 对每个 `batch`：
    1. 若存在 `pending_fill`（兼容未来 QAT 边解压边读），先等待 `fill.wait(batch.run_offset + batch.run_bytes)`；
    2. 一次进入 C++ `execute_dsa_layer_batch_h2d()`（释放 GIL），把全部命中 chunk 在该 `batch` 覆盖的层里的所有 block 从主机 `MemoryObj` 写入 BAR1 并等待硬件完成；
    3. 若 `dsa_bar1_flush=True`（默认开启），在 C++ 内对该 `batch` 最后写入的 BAR1 地址补做 1 次 32 位 `volatile` 只读 + `_mm_sfence()`（阶段 2 实测仅 `2.4 μs`/批，16 批合计 `0.038 ms`）；
    4. 立即回到 Python 调用 `signal.mark_dsa_ready(batch.layer_indices)`，经 ZMQ PUB 发出 `Frame(call_id, leader=protocol.DSA_READY_LEADER, layers=batch.layer_indices)` 通知 vLLM worker 立刻启动对应层的 attention 计算！

### 10.6 同步与事务一致性设计（重点防竞态与防踩坑）
1. **`producer_event` 前置无 GIL 同步（避免同进程双开 `cudaIpcOpenEventHandle`）**：
   - 在 `LayerwiseTransferModule.store_with_chunk_mask()` 与 `retrieve_layerwise()` 中，**在调用 `super().store_with_chunk_mask(...)` / `super().retrieve(...)` 之前**，若目标 `cache_context.dsa_active` 为真且 `event_ipc_handle` 非空：
     - 调用 C++ `_dsa.sync_ipc_event(device_idx, event_ipc_handle)`（释放 GIL → `cudaSetDevice` → `cudaIpcOpenEventHandle` → `cudaEventSynchronize` → `cudaEventDestroy`）。
   - **为什么必须前置同步而不是在 `transfer_object_group` 里再开一次**：
     - 父类 `super()` 内部会 `import_event(event_ipc_handle)` 并持有该事件直到 stream callback 销毁；若在 `super()` 内部再做一次 `cudaIpcOpenEventHandle`，会在同一进程同时存在两个指向同一 IPC 事件的句柄。前置同步并立即销毁后，既保证 Intel DSA 绝不早于 vLLM GPU 计算访问显存，又确保父类 `super()` 再 `import_event` + `wait_event` 时事件已完成（瞬间通过）且零双开句柄风险。
   - **事务与 `unfull_chunk` 完整性**：
     - 父类 `store_with_chunk_mask()` 与 `retrieve()` 在 `transfer_object_group()` 返回后，才会在 `cache_context.stream` 上执行 `unfull_chunk`（若有）、记录返回给 worker 的完成 `event`、提交 `finish_write` / `finish_read_by_owner`。由于 Intel DSA 搬运在 `transfer_object_group()` 返回前已全部由硬件完成，所有字节已安全落盘，L1 锁提交/释放与 `unfull_chunk` 语义 100% 保持完整。
2. **修复 `DSA_READY_LEADER` 与 `uncovered` 检测的潜在陷阱【源代码核查发现】**：
   - 原版 `layerwise_transfer.py` 第 376 行写的是 `uncovered = [i for i, leader in enumerate(leaders) if leader < 0]`，原版 `worker_transfer.py` 第 177 行写的是 `if not 0 <= layer < len(leaders) or leaders[layer] < 0:`【源代码】。
   - 若定义 `protocol.DSA_READY_LEADER = -2`（而未覆盖占位符保持 `-1`），必须同步把这两处 `< 0` 改为 `== -1`：
     - `layerwise_transfer.py`：`uncovered = [i for i, leader in enumerate(leaders) if leader == -1]`；
     - `worker_transfer.py` `_leader_of()`：`if not 0 <= layer < len(leaders) or leaders[layer] == -1:`；
     - `worker_transfer.py` `_wait_for_layer()`：当 `leader == protocol.DSA_READY_LEADER` 时，直接 `return False`，**跳过 `self._pool.wait(...)`**，零跨进程 CUDA event 等待！
     - 若某些层走回退路径（`leader >= 0`），则仍照常执行 `self._pool.wait(leader, torch_dev.current_stream())`。
3. **多卡 `--max-gpu-workers` 启动自检告警**：
   - `LayerwiseTransferModule` 在第 2 个及以上 GPU 实例注册时，记录并检查服务配置提示，确保文档与测试脚本强制传 `--max-gpu-workers $TP`（与 `AffinityThreadPool` 1 GPU = 1 线程 = 1 专属 Intel DSA 队列严格对齐）。

### 10.7 涉及仓库与文件改动清单
全部修改仅限于从 `LMCache-Layerwise-1101` 复制出的新目录 `/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-dsa-work/`：

| 文件路径（相对 `LMCache-Layerwise-dsa-work/`） | 动作类型 | 预估改动行数（行） | 核心职责 |
| --- | --- | --- | --- |
| `csrc/gdrdrv_xproc.h` | 新增 | ~35 | 复制 `GDRDRV_IOC_EXPORT_MR` 与相关 `ioctl` 结构体定义，供纯 C++ 扩展编译 |
| `csrc/dsa_xproc_ops.cpp` | 新增 | ~520 | 编译为独立 pybind11 扩展 `lmcache_layerwise._dsa`：worker 侧 pin/export/unpin；server 侧 mmap/munmap；每实例 `DsaQueueContext`（`DSA_BATCH_DEPTH=2`、`movdir64b`/`enqcmd`、10s 超时）；无 GIL `sync_ipc_event`；无 GIL `execute_dsa_layer_major_d2h` 与 `execute_dsa_layer_batch_h2d`（含可选 BAR1 只读 flush） |
| `setup.py` | 修改 | ~25 | 新增独立 `CppExtension("lmcache_layerwise._dsa", ...)`，链接 `cudart`/`cuda`，不触发原 CUDA `.cu` 文件重编 |
| `lmcache_layerwise/v1/multiprocess/dsa_fd_channel.py` | 新增 | ~140 | 独立 Unix socket `SCM_RIGHTS` 服务端/客户端，负责可靠传递 `export_fd` 与断连未认领 fd 自动关闭 |
| `lmcache_layerwise/v1/multiprocess/dsa_wq_manager.py` | 新增 | ~130 | 仿 `intel-accel-for-llm-1119` `dsa_auto_detect()`，扫描 sysfs 按 GPU PCIe `numa_node` 分配/归还专属 `dedicated` WQ |
| `lmcache_layerwise/v1/multiprocess/protocol.py` | 修改 | ~55 | 新增 `DSA_READY_LEADER = -2`、`REGISTER_DSA_BAR` 常量、`RegisterDsaBarRequest`/`Response`，扩展 `RegisterEventsResponse` 默认兼容字段 |
| `lmcache_layerwise/v1/multiprocess/transfer_context/worker_transfer.py` | 修改 | ~140 | `register()` 底层存储去重 pin+export+发送 fd+RPC；`close()` 释放 `mr_handles` 与 `gdr_fd`；`LayerwiseRetrieveFuture` 识别 `DSA_READY_LEADER = -2` 跳过 GPU event 等待 |
| `lmcache_layerwise/v1/multiprocess/modules/layerwise_transfer.py` | 修改 | ~160 | 解析 `dsa_*` 配置、管理 `DsaFdChannelServer` 与 `DsaWqManager`、新增 `register_dsa_bar` handler、重写 `store_with_chunk_mask` 与 `retrieve_layerwise` 做前置无 GIL `sync_ipc_event`、修正 `uncovered` 判断为 `== -1` |
| `lmcache_layerwise/v1/platform/devices/cuda/cache_context.py` | 修改 | ~110 | 挂载 `DsaBackend`、重写 `close()` 排空并 `munmap`/还 WQ、`transfer_object_group()` 保留 `block_ids_host` 并按准入条件分流 DSA 与回退 `kernel` 路径 |
| `lmcache_layerwise/v1/multiprocess/object_group_transfer.py` | 修改 | ~140 | 新增 `resolve_dsa_group_geometry()`（布局白名单与步长缓存）、`transfer_kv_layer_major_dsa_d2h()` 与 `transfer_kv_layerwise_dsa_h2d()` |

表 10.7 逐列说明：`文件路径（相对 LMCache-Layerwise-dsa-work/）` = 待新增或修改的具体文件相对路径；`动作类型` = 新增文件还是修改已有文件；`预估改动行数（行）` = 估算的新增/改动代码规模（总计约 1,450 行，其中约 820 行为独立新增文件、约 630 行为已有插件文件增量改动）；`核心职责` = 对应文件实现的功能。

### 10.8 细粒度实施步骤、分步验收标准与每步 Confidence Level 评估

| Sub-step 编号与名称 | 本步改动范围与交付物 | 明确的验收标准（全部达标才进入下一步） | 估算 Confidence Level（百分比） | 信心成立的前提 | 主要支撑依据 | 扣分项与主要潜在风险点 |
| --- | --- | --- | --- | --- | --- | --- |
| `3.1`：独立工作目录 + C++ 原生扩展 `lmcache_layerwise._dsa` 编译与双进程逐字节单测 | 从 `LMCache-Layerwise-1101` 复制建立 `LMCache-Layerwise-dsa-work/`；编写 `csrc/gdrdrv_xproc.h`、`csrc/dsa_xproc_ops.cpp`、`setup.py` 并在现有服务镜像内编译出 `_dsa` 扩展；编写独立双进程单元测试脚本（不启 vLLM）验证 `L2TD`↔Paged `D2H→清零→H2D` 与 2 卡双 `DsaQueueContext` 并发 | ① `-Wall -Wextra` 零错误零告警编过；② 在真实 `gdrdrv_xproc.ko` + 空闲 GPU/WQ 上验证与原版 `LMCache-Layerwise` `L2TD` 偏移公式逐字节 100% 一致（覆盖随机 `block_ids`、非零 `skip_first_n_tokens`、双卡并发）；③ 测完 `/proc/driver/gdrdrv_xproc/params` 两项计数归零、`dmesg` 零错误并自动卸载模块 | **90%** | 阶段 1–2 已通过的 `gdrdrv_xproc.ko` 可正常加载 | 阶段 2 已跑通完整 `gdrdrv_xproc` + `DSA_BATCH_DEPTH=2` 跨进程 C 代码；镜像内已实测具备 `idxd.h`、`cuda.h`、`g++`；`LMCache` `resolve_block_addressing` 与 `LayerMajorObjectOffset` 公式均已源码核对【实测；源代码】 | 需严格核对 `L2TD` `layer_offset_in_object` 与 `kv_stride`/`block_stride` 在所有布局枚举下的字节对齐细节，防止单字节偏移算错【源代码推断】 |
| `3.2`：控制面跨进程 BAR1 注册、去重、`SCM_RIGHTS` 通道、同 NUMA WQ 分配与全路径回收 | 新增 `dsa_fd_channel.py`、`dsa_wq_manager.py`；修改 `protocol.py`、`worker_transfer.py`、`layerwise_transfer.py`、`cache_context.py` 接入 `register()` 注册握手与 `close()` 释放（保持 `dsa_enable=False` 默认关闭、数据面暂不切走） | ① `dsa_enable=False` 时原有插件行为 100% 不变；② 开启 `dsa_enable=True` 跑双进程集成测试：64 层 KV 正确去重导出、server 侧 `mmap` 并拿到同 NUMA 专属 WQ；③ 正常 `unregister`、模拟 `reap_stale_instances()` 调 `cache_context.close()`、重注册幂等覆盖、worker `kill -9` 四种场景下计数全归零且 WQ 正常归还 | **85%** | `3.1` 验收通过 | 镜像内 `f7a4efb` 全部扩展点（`register_events`、`close()`、`_server_module_call`）已实测存在；`LMCache` 主仓 `fd_channel.py` 与 `intel-accel-for-llm-1119` `dsa_auto_detect()` 提供了成熟蓝本【实测；源代码】 | 跨 Docker 容器（vLLM 容器与 lmcache server 容器分离）经 `/dev/shm` Unix socket 传 fd 的权限、容器内 `/dev/gdrdrv_xproc` 和 `/dev/dsa/wq*` 挂载透传及重注册时序需实测核验【不确定】 |
| `3.3`：数据面整段 Intel DSA `store`/`retrieve` 接入、自动回退与 TP=1 端到端冷热轮验收 | 修改 `layerwise_transfer.py`、`cache_context.py`、`object_group_transfer.py`、`worker_transfer.py` 接通前置无 GIL `sync_ipc_event`、整段 DSA `store`/`retrieve`、`DSA_READY_LEADER=-2`、布局/阈值自动回退；跑真实 TP=1 `lmcache server` + `vllm serve` 冷热轮验收 | ① 单卡启动真实 vLLM + `lmcache server`（先小模型冒烟再 Qwen3-32B TP=1 或直接 Qwen3-32B TP=2 最小可放卡数），冷轮写入 → `POST /reset_prefix_cache` → 热轮 100% 走 Intel DSA 命中读取；② 日志确认走 Intel DSA 路径、无回退告警、贪婪解码（`temperature=0`）热轮与冷轮文本高度一致无乱码、`unfull_chunk` 混合场景不报错；③ 停服后显存/BAR1/驱动计数全归零、`dmesg` 零错误 | **75%–80%** | `3.2` 验收通过 | 阶段 2 `X2-ordering` 已实测 200/200 轮跨进程 GPU kernel 可见性通过；`downsample_and_stage_block_ids` 与 `uncovered == -1` 陷阱已提前查明规避【实测；源代码】 | 真实 vLLM 推理下存在连续批处理（chunked prefill + decode 混跑）、`skip_first_n_tokens > 0`（部分前缀已命中）、`unfull_chunk` 与整 chunk 混在同一事务里的真实边界条件，可能暴露 1–2 个边界同步细节；此外 Qwen3-32B 权重约 64 GB，单卡 85 GB 显存余量较紧，可能需适当调低 `max-model-len` 或直接以 TP=2 跑模型冒烟【不确定】 |
| `3.4`：TP=2 与 TP=8（跨双 NUMA、8 卡 8 条专属 WQ）多卡并发正确性与稳定性验收 | 在空闲时段加载 `gdrdrv_xproc.ko`，跑 Qwen3-32B TP=2（含 `bar1_flush` 开/关对比）与 TP=8（`--max-gpu-workers 8`，并发 16 多文档冷热压测） | ① TP=8 日志确认 GPU 0–3 绑 NUMA 0 的 `wq0.0`–`wq6.0`、GPU 4–7 绑 NUMA 1 的 `wq8.0`–`wq14.0`；② 并发 16 压测全程零超时、零 DSA 错误、零乱码、输出文本与原版一致；③ 停服后 8 卡显存与 BAR1 全归 `0 MiB`、驱动计数全归 `0`、`rmmod gdrdrv_xproc` 干净卸载、`dmesg` 零告警 | **75%** | `3.3` 验收通过 | `AffinityThreadPool` 1 卡 1 线程 + 每卡独立 `DsaQueueContext` 设计无共享锁；阶段 2 已验证多块显存与异常退出稳定性【实测；源代码】 | 8 张 GPU 对应 8 个独立线程同时在单个 `lmcache server` 进程内并发调用 `sync_ipc_event`、C++ DSA 提交与 ZMQ PUB 发 `Frame`，需实测排查高并发下 CUDA primary context 切换、ZMQ `_FramePublisher` 锁竞争或跨 NUMA L1 内存访问异常【不确定】 |
| `4.1`（阶段 4）：Qwen3-32B TP=8 32k 正式性能对比基准（对比 `kvshrink-nozip-dsa` 与 `lmcache-layerwise-b4`/`b1`） | 复用 `bench_layerwise_memcpy_tp8.sh` 同条件（Qwen3-32B、TP=8、32k 文档、chunk 256、并发 `1/8/16/32/48`），测 `lmcache-layerwise-dsa-b4` 与 `lmcache-layerwise-dsa-b1`，生成与已有基线的完整 TTFT 对比报告 | 跑完全部 5 档并发、零失败请求、产出完整平均/P50 TTFT 对比表与瓶颈拆解（明确 DSA 搬运耗时 vs ZMQ/Python 框架耗时占比） | **性能跑出完整数据：90%；TTFT 明显快于 `lmcache-layerwise-b4`：75%；追平 `kvshrink-nozip-dsa`：55%–65%** | `3.4` 验收通过 | 已有基线显示 `kvshrink-nozip-dsa`（`184/469/886/1566/2312 ms`）显著快于 `lmcache-layerwise-b4`（`231/643/1129/2034/2784 ms`）；变种 2 消除全部 GPU SM 争抢与小包 `cudaMemcpyAsync` 切碎【实测；源代码推断】 | ① 单块 4 KiB H2D 在 8 卡并发下的实际有效带宽尚未实测；② 单进程 `lmcache server` 的 L1 DDR 内存若集中在单个 NUMA 节点，NUMA 1 的 4 条 DSA 队列跨 UPI 读 NUMA 0 DDR 可能损失部分带宽；③ ZMQ RPC、L1 锁争抢和 Python 框架调度开销不随更换搬运后端而消除，可能限制最终与 `kvshrink-nozip-dsa` 的差距【不确定】 |

表 10.8 逐列说明：`Sub-step 编号与名称` = 阶段 3 与阶段 4 细化步骤编号与主题；`本步改动范围与交付物` = 本步骤涉及的文件和产出；`明确的验收标准（全部达标才进入下一步）` = 可实测核验的通过门槛；`估算 Confidence Level（百分比）` = 满足前提条件下达成验收标准的主观工程成功概率估计（`4.1` 按“顺利出数据 / 快过原版 `b4` / 追平 `kvshrink`”三个层次分别给出）；`信心成立的前提` = 前置依赖步骤；`主要支撑依据` = 支撑该信心水平的已核实事实或源码；`扣分项与主要潜在风险点` = 拉低信心水平的具体未知风险与需要重点排查的问题。

### 10.9 已知局限性与请外部 AI Reviewer 重点审阅的 6 个硬核问题
为便于外部模型做严格设计审查，主动列出本设计中最值得深挖的 6 个潜在薄弱点：
1. **前置 `sync_ipc_event` 是否会引入过多 `cudaIpcOpenEventHandle` 开销或阻塞 `AffinityThreadPool` 线程**：每次 `store` / `retrieve` 都打开并销毁一次 `event_ipc_handle`（`LMCache` 原本也每次 `import_event`），在 `store` 方向如果 vLLM prefill 尚未算完，`sync_ipc_event` 会阻塞该 GPU 的服务端亲和线程，是否可能拖慢后续排队的 `retrieve`？是否需要像 `LMCache` 主仓 `rocm_host_event_wait.py` 一样在必要时做异步轮询，还是同步等待对同卡 FIFO 已最优？
2. **retrieve 的 `producer_event` 与 vLLM 层的实际语义**：在 `LMCacheLayerwiseMPConnector` 发起 `layerwise.retrieve` 时，vLLM 传给 `lmcache server` 的 `event_ipc_handle` 究竟是在什么时机记录的（是否可能和 vLLM 当前 step 产生死锁）？
3. **跨容器运行 `lmcache server` 与 `vllm serve` 的设备与共享内存权限**：`bench_layerwise_memcpy_tp8.sh` 中 `lmcache server` 与 `vllm serve` 是两个独立 Docker 容器（`--network host --ipc host`），两容器均需挂载 `/dev/gdrdrv_xproc`，`lmcache server` 容器还需挂载 `/dev/dsa` 与 `/sys/bus/dsa`、`--privileged` 或对应设备权限。
4. **单卡 4 KiB H2D 在 8 卡并发且 L1 跨 NUMA 时的实际带宽**：当前单卡 `4 KiB` H2D 带宽为 `24.70 GB/s`，如果 8 卡满载并发叠加跨 NUMA 读 L1 DDR，会不会成为瓶颈？
5. **`LMCache-Layerwise-1101`（匹配现有镜像 `f7a4efb`）vs 最新 `LMCache-Layerwise`（匹配 `2a5d026c`）的接口差异**：确认我们的改动是否足够内聚，方便未来迁移到最新上游主仓（包括 `pending_fill` 与 `FdChannelServer`）。
6. **`unfull_chunk`、`skip_first_n_tokens > 0`、CUDA Graph 捕获期及非连续视图（`attempt_permute_to_contiguous_view`）下的指针与边界安全性**：特别是 worker 侧 `tensor.data_ptr()` 与 server 侧 `GPUCacheContext` 归一化后 `get_group_data_ptrs()` 之间的逐层对应关系是否 100% 严格一致。

### 10.10 评审结论与修订说明（2026-12-01 评审；第 9.6 节与第 10.1–10.9 节原文保持不动，实施时凡与第 10.10 节冲突之处一律以第 10.10 节为准）

#### 10.10.1 评审范围、方式与总结论
- **评审方式【实测】**：只读代码与已保存日志；没有修改任何源码，没有加载 `gdrdrv_xproc.ko`，没有跑新实验。
- **对照的代码版本【实测】**：
  - 插件 11-01 版：目录 `LMCache-Layerwise-1101`（HEAD `8675b2f`）。
  - LMCache 10-30 版：目录 `LMCache-pr5806-1030`（HEAD `f7a4efb3`，与服务镜像 `qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix` 内的 LMCache 是同一个提交）。第 10 节提到的全部 LMCache 接口都以目录 `LMCache-pr5806-1030` 为准；目录 `LMCache`（HEAD `2a5d026c`）是最新 LMCache，接口与服务镜像不同。
  - KVShrink：目录 `intel-accel-for-llm-1119`。
  - 已保存日志：基准运行 `20261127-025726-qwen3-32b-tp8-32k-b1`（Qwen3-32B、TP=8、32k 文档）的 `lmcache_server.log` 与 `vllm.log`。
- **总结论**：
  1. 没有发现让变种 2 整体不成立的致命阻塞。依据：阶段 2 的 7 项探针已实测通过【实测，第 9.5 节】；第 10.3 节列出的扩展点在 LMCache 10-30 版里核对到 3 处且都存在【源代码】：`store()` 调 `store_with_chunk_mask()`（`lmcache_driven_transfer.py` 第 574–591 行）、`store_with_chunk_mask()` 与 `retrieve()` 都传 `block_ids_host=gpu_block_ids`（第 807、1098 行）、`GPUCacheContext.get_kernel_group_kv_pointer_list()` 存在。
  2. 第 10.1–10.9 节不能按原文直接写代码：有 8 个高风险问题，问题与修订方法写在第 10.10.3 节；另有若干事实需要更正，写在第 10.10.7 节；按原文章节汇总的修订清单写在第 10.10.8 节。

#### 10.10.2 第 10.10 节用到的名词（大白话）
- **worker 实例**：1 个 vLLM worker 进程在 `lmcache server` 里登记的一份状态；TP=8 时共 8 份，每张 GPU 1 份。
- **亲和线程**：`lmcache server` 进程里固定服务某 1 个 worker 实例的线程；同一个 worker 实例的 store 和 retrieve 都在同一条亲和线程上按先后顺序执行【源代码：LMCache 10-30 版 `affinity_pool.py` 第 4–5 行】。
- **GIL**：Python 解释器的全局锁；1 个进程里同一时刻只有 1 条线程能执行 Python 代码。
- **producer event**：vLLM worker 提交 store 或 retrieve 之前，在 vLLM worker 自己的 GPU 流上记录的 CUDA 事件，含义是“记录之前排队的 GPU 计算已经做完”。
- **frame**：`lmcache server` 经 ZMQ 发给 vLLM worker 的小消息，含义是“某一批层的 KV 已经就绪”。
- **`abort()`**：C 语言函数，调用后整个进程直接异常退出。
- **`munmap`**：Linux 系统调用，把一段映射从进程页表里拆掉；拆掉之后再访问同一段地址，进程会被内核杀掉。
- **Intel DSA 队列入口**：`lmcache server` 把 `/dev/dsa/wqX.0` 映射进进程后得到的 1 页地址，往队列入口写 1 条描述符就等于向 Intel DSA 硬件提交 1 个任务。

#### 10.10.3 8 个高风险问题：问题、证据、对第 10.1–10.9 节原文的修订方法

**高风险 1：关闭 BAR1 映射与正在进行的 Intel DSA 搬运之间没有互斥**
- **问题**：第 10.2 节表格“多卡并发隔离”一行要求每张 GPU 的 `DsaQueueContext`“零锁”；第 10.4 节第 2 部分第 5 步又让 `GPULayerwiseCacheContext.close()` 排空并销毁 `DsaQueueContext`、`munmap` BAR1；第 10.4 节第 2 部分第 4 步让重新注册“先释放旧映射”。注销、僵死回收不在亲和线程上执行，会与亲和线程同时操作同一个 `DsaQueueContext`。`munmap` 之后亲和线程再做 BAR1 只读 flush，整个 `lmcache server` 进程会被内核杀掉，8 张卡一起受影响【源代码推断】。
- **证据【源代码】**：LMCache 10-30 版 `lmcache_driven_transfer.py` 里，`unregister_kv_cache()`（第 550–551 行，装饰器是不带亲和的 `@request_handler()`）和 `reap_stale_instances()`（第 355 行）都经 `_release_entries()`（第 402 行）调 `entry.cache_context.close()`（第 412 行）；`store` 与 `retrieve` 的装饰器带 `requires_client_affinity=True`（第 574、890 行）。KVShrink 自己在 `iaxl/csrc/kv_xfer/dsa.cpp` 第 61–74 行的 `dsa_on_unregister()` 里先持互斥锁 `dsa_context_mutex` 等完在途 Intel DSA 批次再解除映射。
- **修订方法**：
  1. 第 10.2 节表格“多卡并发隔离”一行的“8 张卡零锁真并行”修订为：不同 worker 实例之间没有共享锁；每个 worker 实例的 `GPULayerwiseCacheContext` 持有 1 把实例锁 `dsa_lock`（Python `threading.Lock`）和 1 个标志 `dsa_active`。
  2. 亲和线程每次进入 C++ `execute_dsa_layer_major_d2h()` 或 `execute_dsa_layer_batch_h2d()` 之前先拿 `dsa_lock` 并检查 `dsa_active`；`dsa_active` 为 False 时不进入 Intel DSA 路径；C++ 返回（全部描述符完成、可选的 BAR1 只读 flush 做完）之后再放 `dsa_lock`。等待 producer event 的时间不持 `dsa_lock`。
  3. 第 10.4 节第 2 部分第 5 步的 `_close_dsa_backend()` 修订为：第一步先拿 `dsa_lock`，把 `dsa_active` 置为 False，然后才销毁 `DsaQueueContext`、`munmap` BAR1、归还 WQ，最后放 `dsa_lock`。
  4. 第 10.4 节第 2 部分第 4 步的新增 RPC `layerwise.register_dsa_bar` 修订为：server 侧用 `@server_module_handler(protocol.REGISTER_DSA_BAR, requires_client_affinity=True)` 注册，worker 侧经 `self._req_client.server_module_affinity_call(...)` 调用，让重新注册在同一个 worker 实例的亲和线程上、排在同一个 worker 实例的 store 与 retrieve 之间执行【源代码：LMCache 10-30 版 `ext_server_module.py` 第 120–122 行】；释放旧映射时同样先拿 `dsa_lock`。
  5. 第 10.8 节 Sub-step `3.2` 验收标准增补 1 项：store 进行中，从另一条线程发 `unregister_kv_cache`，`lmcache server` 不崩溃，`/proc/driver/gdrdrv_xproc/params` 的 2 项计数归零。

**高风险 2：Intel DSA 超时会让整个 `lmcache server` 进程退出**
- **问题**：第 10.2 节表格“硬件提交与故障保护”一行写“100% 沿用上述提交原语与保护机制”。KVShrink 的 10 秒超时检查走 `IAXL_CHECK`，失败时调用 `abort()`。KVShrink 是每张卡 1 个进程；`lmcache server` 是 1 个进程服务全部卡并持有全部 L1 缓存，一次超时会让全部卡的服务和全部 L1 缓存一起丢失。
- **证据【源代码】**：`iaxl/csrc/include/iaxl_common.h` 第 13–20 行（`IAXL_CHECK` 失败调 `abort()`）；`iaxl/csrc/dsa_gd/dsa_memcpy.c` 第 129 行（超时检查用 `IAXL_CHECK`）。
- **修订方法**：
  1. 第 10.2 节表格“硬件提交与故障保护”一行修订为：沿用 KVShrink 的提交原语（`DSA_BATCH_DEPTH=2`、`movdir64b`/`enqcmd`、`IDXD_OP_FLAG_BOF` 只加在子描述符、8 字节对齐检查、10 秒超时计时、失败子描述符的 `fault_addr` 转储），不沿用 `abort()`；超时和子描述符失败都改为抛 C++ 异常，由 pybind11 转成 Python `RuntimeError`。
  2. 第 10.5 节增补“失败处理”：Python 侧捕获异常后，在持有 `dsa_lock` 的状态下把同一个 worker 实例的 `dsa_active` 置为 False 并销毁 `DsaQueueContext`（解除 Intel DSA 队列入口的映射），然后重新抛出异常。LMCache 10-30 版的 `store_with_chunk_mask()` 与 `retrieve()` 已有 `except Exception`，会把本次请求记为失败。同一个 worker 实例之后的请求全部走 `kernel` 路径，不自动恢复。
  3. 待验证【记忆】：Linux idxd 驱动在队列文件释放时会等硬件排空在途描述符。第 10.8 节 Sub-step `3.1` 验收标准增补 1 项单测：提交 1 批大描述符后立刻解除 Intel DSA 队列入口的映射，`munmap` 返回后全部在途描述符的完成记录都已非 0。若单测结果是“未排空”，超时处理改为：亲和线程不返回、不释放缓冲，继续等硬件完成，每 10 秒打 1 条 ERROR 日志。

**高风险 3：等待 producer event 的做法绑死了一种 event 实现，给出的理由也不成立**
- **问题 A**：第 10.6 节第 1 条让 C++ `_dsa.sync_ipc_event()` 直接调 `cudaIpcOpenEventHandle`。LMCache 10-30 版有 2 种跨进程 event 实现，由 `isolated_ipc` 开关选择【源代码：`lmcache/v1/platform/devices/cuda/__init__.py` 第 28–56 行】。`isolated_ipc` 打开时 `event_ipc_handle` 是 81 字节的自定义结构（格式 `"!B64sQQ"`），不是 CUDA event 句柄【源代码：`timeline_semaphore_event_ipc.py` 第 76 行】，C++ 直接打开会失败。基准脚本用默认值（`isolated_ipc` 关闭），所以默认配置能跑，换配置就坏。
- **问题 B**：第 10.6 节第 1 条给的理由是“避免同一进程同时打开 2 个指向同一 IPC event 的句柄”。未改动的 LMCache 10-30 版本来就会在同一进程里同时打开多个指向同一 IPC event 的句柄【源代码】：同一步里的全部 retrieve 共用 1 个 event（`lmcache/integration/vllm/lmcache_mp_connector.py` 第 967–972 行），同一步里的全部 store 也共用 1 个 event（第 1048–1050 行）；每个请求各自 `import_event` 并持有到 GPU 流回调才释放（`lmcache_driven_transfer.py` 第 720–724、1026–1030 行）。
- **修订方法**：
  1. 第 10.6 节第 1 条整条作废：不写 C++ `sync_ipc_event`，不在 `super().store_with_chunk_mask(...)` 与 `super().retrieve(...)` 之前预先等待，`LayerwiseTransferModule` 不为等待 producer event 而重写 `store_with_chunk_mask()`。
  2. 替换做法：`GPULayerwiseCacheContext` 重写公开方法 `hold_imported_event(self, event)`（基类定义在 LMCache 10-30 版 `lmcache/v1/platform/base/cache_context.py` 第 81 行）：先把 `event` 记到成员 `_pending_producer_event`，再返回 `super().hold_imported_event(event)`。LMCache 基类在 `import_event` 之后、`transfer_object_group()` 之前必定调用 `hold_imported_event()`（`lmcache_driven_transfer.py` 第 724、1030 行）。
  3. `transfer_object_group()` 走 Intel DSA 分支时，在第一次进入 C++ 之前取出并清空 `_pending_producer_event`；取到的 event 不为 None 时调用 `get_event_ipc_backend(self.device).synchronize_event(event, self.device)`（LMCache 10-30 版 `lmcache/v1/platform/base/event_ipc.py` 第 154、263 行）。同一次 store 或 retrieve 有多个对象组时只等待 1 次。
  4. 第 10.7 节相应修订：`csrc/dsa_xproc_ops.cpp` 删除 `sync_ipc_event`；`setup.py` 的 `_dsa` 扩展不再链接 `cudart` 与 `cuda`。
  5. 好处：2 种 event 实现都能用；`_dsa` 扩展不需要任何 CUDA 代码；LMCache 查 key、读 L1 的 CPU 准备时间与等待 producer event 的时间重叠。
  6. 待验证【记忆】：`torch.cuda.Event.synchronize()` 等待期间释放 GIL。第 10.8 节 Sub-step `3.1` 验收标准增补 1 项：用几行脚本验证等待期间别的 Python 线程能继续运行。若验证结果是“不释放 GIL”，等待改为循环调用 `event_backend.query_event(event)`，2 次查询之间 `time.sleep(50e-6)`。

**高风险 4：第 10 节引用了目标版本里不存在的功能**
- **问题【实测】**：LMCache 10-30 版的 `lmcache/v1/multiprocess/` 目录里没有 `unfull_chunk`（只有最新 LMCache `2a5d026c` 有）；插件 11-01 版里没有 `pending_fill`（只有最新插件 `0f9f1fd` 有）。Sub-step `3.3` 验收标准里的“`unfull_chunk` 混合场景不报错”在现有服务镜像上无法执行。
- **修订方法**：
  1. 第 10.1 节第 2 条“尾部残缺块 `unfull_chunk`”删去；第 10.1 节第 3 条“（保持与 `pending_fill` 兼容接口，压缩留待后续阶段对接）”删去。
  2. 第 10.4 节第 2 部分第 1 步“保留 CUDA IPC 映射作为回退与 `unfull_chunk` 兜底”修订为“保留 CUDA IPC 映射作为 `kernel` 回退路径”。
  3. 第 10.5 节第 2 部分 `layerwise retrieve` 的第 1 步（等待 `pending_fill`）整步删去。
  4. 第 10.6 节第 1 条里的“事务与 `unfull_chunk` 完整性”修订为：Intel DSA 搬运在 `transfer_object_group()` 返回前已全部完成，所以 LMCache 基类之后提交 `finish_write` 与 `finish_read_by_owner` 的时机和语义不变。
  5. 第 10.8 节 Sub-step `3.3` 验收标准②与扣分项里的 `unfull_chunk` 删去。
  6. 第 10.9 节第 5、6 条里的 `pending_fill` 与 `unfull_chunk` 移到“迁移到最新 LMCache 与最新插件时再处理”的清单，不属于阶段 3。

**高风险 5：真实规模和真实组合没有测过**
- **事实【实测，已保存日志】**：vLLM 0.33.0 把 64 层 KV 放在同一块显存里。`vllm.log` 第 318 行写 `Layer-wise KV caches occupy 1 allocation(s)`，第 203 行写 `Available KV cache memory: 62.93 GiB`；`lmcache_server.log` 第 89 行写 `storage_nbytes=67573907456`（62.93 GiB），8 张卡都相同。所以第 10.4 节的底层存储去重在真实配置下得到每张卡 1 块显存：只 pin 1 次、只导出 1 个 fd，但单次 pin 是 62.93 GiB。
- **未覆盖【源代码】**：阶段 2 探针 `probe_gdr_xproc.py` 单块最大 64 MiB（第 692 行），并且没有对被 pin 的显存同时做 CUDA IPC 共享；真实注册流程是先 CUDA IPC 共享（`super().register()`）、再 pin。
- **有利证据【源代码】**：KVShrink 在同进程里就是一次注册整个 KV 池（`iaxl/csrc/kv_xfer/dsa.cpp` 第 41–58 行的 `dsa_on_register()` 调 `dsa_gd_default_register(p.base, p.total_bytes)`）。跨进程导出再 `mmap` 62.93 GiB 没有先例。
- **修订方法**：第 10.8 节 Sub-step `3.1` 验收标准增补 1 项双进程单测：
  1. 进程 A 分配 1 块 67,573,907,456 字节的 PyTorch 显存，先用 CUDA IPC 共享给进程 B，再 pin、导出。
  2. 进程 B 跨进程 `mmap` 整块 62.93 GiB，用 block 号在 0 到 128,886 全范围随机的 8 KiB 搬运做 D2H 与 H2D，逐字节校验。
  3. 记录 pin 耗时、`mmap` 耗时、D2H 与 H2D 吞吐；测完驱动 2 项计数归零、`dmesg` 零错误。

**高风险 6：没有越界检查，也没有校验 worker 侧与 server 侧每层地址的对应关系**
- **问题**：Intel DSA 按裸地址读写。block 号越界或某层 BAR1 基址算错不会报错，只会悄悄写坏同一块 62.93 GiB 显存里别的层的 KV。第 10.5 节没有写越界检查；第 10.4 节第 2 部分第 3 步的 `RegisterDsaBarRequest` 不带每层字节数；第 10.9 节第 6 条承认逐层对应关系未证实。
- **证据【源代码】**：LMCache 10-30 版 `direct` 路径的 `execute_direct_copy_transfer()` 做了 3 项检查（`csrc/cuda/mp_mem_kernels.cu` 第 684、693、711 行）：block 号数量够用、对象区域不超过对象大小、`0 <= block_id < nb`。
- **修订方法**：
  1. 第 10.5 节增补“每次请求的检查”：C++ 在生成描述符之前做同样 3 项检查，任一项不符抛异常（按高风险 2 的失败处理执行，但不把 `dsa_active` 置为 False，只让本次请求失败）。
  2. 第 10.4 节第 2 部分第 3 步的 `RegisterDsaBarRequest` 增加字段 `layer_nbytes`（每层 tensor 的字节数，按注册顺序）。
  3. 第 10.4 节第 2 部分第 4 步增补“注册期校验”2 项：对每层检查 `layer_bar_offsets[i] + nb × block 步长 ≤ 对应显存块的映射长度`；对同一块显存里的任意 2 层，检查 worker 侧地址差（`layer_bar_offsets` 之差）等于 server 侧 `get_kernel_group_kv_pointer_list()` 给出的地址差。任一项不符就对同一个 worker 实例关闭 Intel DSA（释放映射、`RegisterDsaBarResponse.enabled=False`），回退 `kernel` 路径并打 WARNING 日志。
  4. `skip_first_n_tokens` 的处理照抄 LMCache 10-30 版 `run_direct_transfer()`（`lmcache/v1/multiprocess/object_group_transfer.py` 第 457 行起）：对每个 chunk 单独用 `cache_context.calculate_num_blocks()` 与 `recalculate_blocks_to_skip()`（第 237 行）算出跳过的 block 数。

**高风险 7：每一批层都回到 Python 发 frame，可能被 GIL 拖慢；frame 丢失时退化更重**
- **问题**：第 10.5 节第 2 部分让每批层做完 Intel DSA 就回 Python 调 `signal.mark_dsa_ready()` 发 1 条 frame。`b4` 每次 retrieve 往返 16 次，`b1` 往返 64 次，8 条亲和线程同时进行。
- **证据**：
  - 【源代码注释】插件作者在 `csrc/layerwise_ops.cu` 第 274–276 行写明：释放 GIL 的线程在别的线程执行 Python 时，最多要等 1 个切换间隔才能拿回 GIL；第 285–289 行说明所以才改成整个对象组只进 1 次 C++。`layerwise_transfer.py` 第 112–113 行同样提到每条 frame 一次 GIL 交接的代价。
  - 【实测】服务镜像里 `sys.getswitchinterval()` 是 0.005 秒。
  - 【不确定】实际损失多少毫秒没有数据。
- **第二个后果【源代码】**：frame 可能丢（`layerwise_transfer.py` 第 152 行）。原设计里 RPC 应答在入队后立刻返回，丢 frame 无妨；Intel DSA 模式下 RPC 应答要等全部层搬完才返回，丢 1 条 frame，vLLM worker 就要等整个 retrieve 结束（结果仍正确，逐层加载的好处消失）。
- **修订方法**：
  1. 第一版实现保持第 10.5 节第 2 部分原文做法（每批层回 Python 发 ZMQ frame）。
  2. 第 10.8 节 Sub-step `3.3` 验收标准增补 1 项：`LMCACHE_LAYERWISE_DEBUG` 打开时，`lmcache server` 日志输出每次 retrieve 的“批间 Python 间隔”（每批层从 C++ 返回到再次进入 C++ 的时间）的合计、最大值与批数；并发 1 与并发 16 各记录一组，交给用户判断是否启用备选实现。
  3. 备选实现（用户决定启用后才做）：第 10.4 节第 2 部分第 3 步“RPC 返回后关闭 `DsaFdChannelClient` 连接”修订为“连接保持到 `LayerwiseTransferContext.close()`”；1 个对象组的全部层批改为只进 1 次 C++，每批层完成后 C++ 直接在同一条 Unix socket 连接上 `send()` 进入 C++ 之前由 Python 预先编码好的 frame 字节；vLLM worker 侧新增 1 条读线程从同一条连接收 frame 并调用 `_Call.add(frame)`。`SOCK_SEQPACKET` 连接保序、不丢消息【记忆】，C++ 发送不需要 GIL。
  4. 第 10.9 节局限性增补 1 条：Intel DSA 模式下 ZMQ frame 丢失会让对应的 retrieve 退化成“等整个 retrieve 结束”。

**高风险 8：部署前提没写全**
- **事实【实测】**：宿主机 `/dev/dsa/wq*` 权限是 `crw------- root root`；服务镜像默认容器的有效权限位是 `CapEff=00000000a80425fb`，不含 `CAP_SYS_RAWIO`；阶段 2 用的 `iaxl.vllm` 容器是 `privileged=true`，没有走过非特权路径；基准脚本 `bench_layerwise_memcpy_tp8.sh` 第 195–204 行启动 `lmcache server` 容器与 `vllm serve` 容器时只传了 `--gpus`、`--network host`、`--ipc host`，没有传任何设备。
- **【记忆】**：Linux 的专用（`dedicated`）Intel DSA 队列同一时刻只允许 1 个进程打开，后来者得到 `EBUSY`；部分内核要求 `CAP_SYS_RAWIO` 才能映射 Intel DSA 队列入口。【不确定】本机内核 `6.8.0-136-generic` 加 Xeon 6767P 是否要求 `CAP_SYS_RAWIO`。
- **修订方法**：
  1. 第 10.4 节增补“部署前提”：`lmcache server` 容器与 `vllm serve` 容器都加 `--device /dev/gdrdrv_xproc`；`lmcache server` 容器测试期加 `--privileged`（同时解决 `/dev/dsa/wq*` 的设备权限与 `CAP_SYS_RAWIO`）。
  2. 第 10.2 节表格“硬件队列发现与 NUMA 绑定”一行增补：`DsaWqManager` 打开队列失败（例如 `EBUSY`）时换同一 NUMA 的下一条队列；同一 NUMA 的队列都失败时，对同一个 worker 实例回退 `kernel` 路径并打 WARNING 日志。
  3. 第 10.2 节同一行增补 CUDA 序号换算方法：`torch.cuda.get_device_properties(i)` 的 `pci_domain_id`、`pci_bus_id`、`pci_device_id` 拼出 PCIe 地址，再读 `/sys/bus/pci/devices/<PCIe 地址>/numa_node`【实测：服务镜像的 torch 2.14.0 带 `pci_bus_id` 属性】。
  4. 第 10.8 节 Sub-step `3.4` 增补提示：TP=8 测试会占满宿主机全部 8 条专用队列，测试期间同机别的用户的 KVShrink 打不开 Intel DSA 队列，开跑前需要用户确认。

#### 10.10.4 优化建议（不阻塞实施）
- **`mmap` 成功后立刻关 `export_fd`**：第 10.4 节第 2 部分第 4 步原文为了“更易诊断计数”把 `export_fd` 保留到 `munmap` 之后。【实测】服务镜像 `ulimit -n` 软上限是 1024。【源代码，第 8.2 节第 3 条】内核靠映射本身保持导出对象存活，`gdrdrv_export_release()` 要等 fd 关闭并且映射拆掉才触发，所以提前关 fd 不影响 `active_export_count`。
- **worker 侧的 `CU_POINTER_ATTRIBUTE_SYNC_MEMOPS` 在 Python 里设置**：【实测】服务镜像内 cuda-python 已有 `cuPointerSetAttribute`；`_dsa` 扩展可以完全不链接 CUDA。
- **`dsa_fd_channel.py` 直接复制最新 LMCache 的 `lmcache/v1/platform/fd_channel.py`（365 行）**：【源代码】线上协议与第 10.4 节相同（`AF_UNIX` + `SOCK_SEQPACKET`、16 字节 id、1 字节 ACK、断连时关闭未认领的 fd），只需把日志 import 改成 LMCache 10-30 版的 `lmcache.logging`；以后迁移到最新 LMCache 只换 import。socket 文件权限建议从 `0o666` 改为 `0o600`（2 个容器都以 root 运行）。
- **写明 pin 的起始地址必须先按 64 KiB 向下对齐**：【源代码】`gdrdrv-2.6-work/gdrdrv.c` 第 846 行记录 `mr->offset = addr & GPU_PAGE_OFFSET`，第 1407 行的导出命令拒绝 `mr->offset != 0`。C++ `worker_pin_export()` 传给 `GDRDRV_IOC_PIN_BUFFER` 的地址取 `storage_ptr` 向下对齐到 64 KiB，长度取对齐后的结束地址减对齐后的起始地址。
- **新逻辑尽量放新文件**：【实测】第 10.7 节要修改的 4 个插件文件（`worker_transfer.py`、`layerwise_transfer.py`、`cache_context.py`、`object_group_transfer.py`）在插件 11-01 版与最新插件之间全部有差异。Intel DSA 的函数放进新文件，已有文件只留调用钩子，迁移成本更低。
- **写明改过的插件如何进入 2 个容器**：【实测】服务镜像里的插件是非可编辑安装（`/usr/local/lib/python3.12/dist-packages/lmcache_layerwise/`，带编译好的 `_C.cpython-312-x86_64-linux-gnu.so`）；本地目录 `LMCache-Layerwise-1101` 没有编译好的 `_C` 扩展；镜像里 `nvcc` 不在 `PATH` 上。建议把镜像里现成的 `_C` 扩展文件复制进 `LMCache-Layerwise-dsa-work/lmcache_layerwise/`，只编译 `_dsa`，再把 `LMCache-Layerwise-dsa-work/lmcache_layerwise/` 只读挂载到 2 个容器的安装目录上。
- **Sub-step `4.1` 的基准脚本用 `numactl --interleave=all` 启动 `lmcache server`**：【源代码推断】LMCache 的 L1 内存由 1 条后台线程逐块锁定，物理页大概率集中在 1 个 NUMA 节点；交错分配让 8 张卡各有一半 L1 内存在本地 NUMA 节点。只改基准脚本，不改 LMCache。

#### 10.10.5 第 10.9 节 6 个疑点的结论

| 第 10.9 节的疑点 | 结论 | 依据 |
| --- | --- | --- |
| 第 1 条：预先等待 producer event 会不会拖慢排队的 retrieve，要不要异步轮询 | 不需要异步轮询；等待位置按高风险 3 的修订方法移进 `transfer_object_group()` 并复用 LMCache 已导入的 event | 【源代码】同一个 worker 实例的操作本来就在 1 条亲和线程和 1 条 GPU 流上先后排队（`affinity_pool.py` 第 4–5 行），阻塞亲和线程不改变顺序 |
| 第 2 条：retrieve 的 producer event 何时记录，会不会死锁 | 不会死锁 | 【源代码】`lmcache_mp_connector.py` 第 933–972 行：`start_load_kv()` 在当前步前向计算之前记录 producer event，当前步的计算不排在 producer event 之前 |
| 第 3 条：跨容器设备与权限 | 现有基准脚本缺设备和权限，按高风险 8 的修订方法补齐 | 【实测】`/dev/dsa/wq*` 仅 root 可读写；默认容器无 `CAP_SYS_RAWIO`；脚本未传设备 |
| 第 4 条：4 KiB H2D 在 8 卡并发加跨 NUMA 时的带宽 | 块大小写错：真实块是 8 KiB；8 卡并发带宽确实没测过 | 【实测】`lmcache_server.log` 第 89 行 `shape=(128887, 16, 1, 256)`、`bfloat16`，16×1×256×2 = 8,192 字节；第 9.6 节记录 `ranks=8` 被中止 |
| 第 5 条：插件 11-01 版到最新插件的迁移 | 可迁移；第 10.7 节要改的 4 个插件文件在 2 个版本间都有差异，新逻辑应放新文件 | 【实测】`diff -rq` 结果 |
| 第 6 条：worker 侧与 server 侧逐层指针是否一致 | 当前配置下一致，仍按高风险 6 加注册期校验；CUDA Graph 捕获期未核查 | 【源代码】`kv_format/specs/nl_x_nb_bs_nh_cs.py` 第 68–70 行：server 取 `layers[i].data_ptr()`，按注册序号一一对应；【源代码推断】归一化只调换维度、不改起始地址 |

表 10.10.5 逐列说明：`第 10.9 节的疑点` = 第 10.9 节各条的问题摘要；`结论` = 评审判断；`依据` = 支撑判断的代码位置或已保存日志。

#### 10.10.6 第 10.8 节 Confidence Level 的修订

| Sub-step 与目标 | 第 10.8 节给出的值（%） | 评审后的估计（%） | 调整的主要理由 |
| --- | --- | --- | --- |
| `3.1` C++ 扩展与双进程单测 | 90 | 85 | 要增加 62.93 GiB 单块测试、CUDA IPC 共享并存测试、解除映射后的排空验证、GIL 释放验证 |
| `3.2` 控制面注册与回收 | 85 | 75 | 关闭映射与搬运的互斥、容器权限、队列被占用的处理在第 10.1–10.9 节原文里都没有设计 |
| `3.3` 数据面与单卡端到端 | 75–80 | 65–70 | “frame 在搬完之后才发”从未在真实 vLLM 上跑过；原验收标准含 LMCache 10-30 版不存在的 `unfull_chunk` |
| `3.4` TP=2 与 TP=8 | 75 | 65–70 | 8 卡并发的跨进程 Intel DSA 从未测过（第 9.6 节的 `ranks=8` 被中止） |
| `4.1` 跑出完整数据 | 90 | 85–90 | 基本合理 |
| `4.1` TTFT 快于 `lmcache-layerwise-b4` | 75 | 并发 1–16 约 70；并发 32–48 约 55 | 高并发下总搬运量主导 TTFT |
| `4.1` TTFT 追平 `kvshrink-nozip-dsa` | 55–65 | 40–50 | L1 内存大概率集中在 1 个 NUMA 节点；ZMQ 与 Python 框架开销仍在 |
| `4.1` 并发 32 和 48 时 TTFT 快于 `lmcache-perchunk-kernel` | 第 10.8 节没有列 | 不超过 25 | 见表后说明 |

表 10.10.6 逐列说明：`Sub-step 与目标` = 第 10.8 节的步骤编号与验收目标；`第 10.8 节给出的值（%）` = 第 10.8 节原文数值；`评审后的估计（%）` = 评审给出的主观成功概率【主观估计】；`调整的主要理由` = 数值变化的原因。

表 10.10.6 最后一行的说明：
- 【实测，第 5 节】并发 32 时 `lmcache-perchunk-kernel` 平均 TTFT 是 1,421.96 ms，`kvshrink-nozip-dsa` 是 1,565.83 ms；并发 48 时分别是 1,994.80 ms 和 2,311.83 ms。现有的 `lmcache-perchunk-kernel` 在并发 32 和 48 已经比 `kvshrink-nozip-dsa` 快。
- 【实测，第 9.6 节】单卡单队列 Intel DSA 在 8 KiB 块上 H2D 是 35.12 GB/s、D2H 是 36.12 GB/s；`kernel` 路径前半段在 8M 上 H2D 是 54.77 GB/s、D2H 是 57.22 GB/s。
- 【实测推断】变种 2 与 `kvshrink-nozip-dsa` 用同一种搬运硬件（每张卡 1 条 Intel DSA 队列），所以变种 2 在并发 32 和 48 大概率仍慢于 `lmcache-perchunk-kernel`。薄弱点：`kvshrink-nozip-dsa` 与 LMCache 的调度和查缓存流程不同，不是严格上限。
- 修订方法：第 10.8 节 Sub-step `4.1` 的对比基线增加 `lmcache-perchunk-kernel`，TTFT 结论按并发 `1 / 8 / 16 / 32 / 48` 逐档给出，不合并成一句话。

#### 10.10.7 第 9.6 节与第 10 节里需要更正或补充的事实
- **真实 KV 布局【实测，`lmcache_server.log` 第 87–91 行】**：格式是 `NL_X_NB_BS_NH_CS`（每层 `[NB, BS, NH, CS]`），`shape=(128887, 16, 1, 256)`，`kv_size=1`，K 和 V 融合在最后一维。每个 block 是 8,192 字节，每个（chunk、层、block）只需 1 条描述符，不需要 K、V 各 1 条。32k token 的 1 次 retrieve 是 2,048 个 block × 64 层 = 131,072 条描述符、每张卡 1 GiB。第 10.8 节与第 10.9 节写的“4 KiB”都应读作 8 KiB。
- **8 KiB 的微基准数字【实测，第 9.6 节】**：H2D 在 8 KiB 是 35.12 GB/s，在 16 KiB 是 44.18 GB/s；D2H 在 8 KiB 是 36.12 GB/s，在 16 KiB 是 36.18 GB/s。只作记录，不改变第 9.6 节“当前不做相邻连续块合并”的决定。
- **第 9.6 节“在小块分页粒度（4K/8K）比跨进程 `cudaMemcpyAsync` 快 7–10 倍”有误导**：【原文，第 9.6 节】`kernel` 路径的单次拷贝大小是 128K（`b1`）、512K（`b4`）、8M（`perchunk`），从不发 4K 或 8K 的拷贝。公平对比是 Intel DSA 8 KiB（H2D 35.12 GB/s、D2H 36.12 GB/s）对 `kernel` 路径前半段 512K（H2D 46.87 GB/s、D2H 55.66 GB/s），再加 `kernel` 路径后半段 GPU kernel 的开销（第 9.6 节的微基准没有测后半段）。
- **第 9.6 节“零 GPU CE 占用”的范围**：【源代码】LMCache 基类每次请求仍会经 `downsample_and_stage_block_ids()`（`object_group_transfer.py` 第 160 行）把 block 号拷到 GPU，并在 GPU 流上记录 event；KV 数据本身不经过 GPU 拷贝引擎。
- **行号【实测】**：`uncovered = ...` 在插件 11-01 版 `layerwise_transfer.py` 第 408 行（第 10.6 节写 376）；`leaders[layer] < 0` 在 `worker_transfer.py` 第 176 行（第 10.6 节写 177）；`resolve_block_addressing` 在 `csrc/cuda/mp_mem_kernels.cu` 第 318 行起（第 10.5 节写 `mp_mem_kernels.cu` 第 270–330 行）。第 10.6 节第 2 条（`DSA_READY_LEADER = -2` 与 2 处 `< 0` 改 `== -1`）的做法本身保持有效。
- **第 10.5 节白名单里的 `NB_NL_TWO_BS_NH_HS`**：【源代码】插件 11-01 版 `layer_major_plan.py` 的 `layer_major_placement()`（第 62 行起，第 104–106 行）对跨层融合格式直接抛 `ValueError`，`NB_NL_TWO_BS_NH_HS` 不可能进入 Intel DSA 路径，应从白名单删去。
- **单头 HND 需要插件自带地址表**：【源代码】LMCache 10-30 版的 `resolve_block_addressing` 对全部 HND 格式返回 false，并且 `resolve_block_addressing` 是 `mp_mem_kernels.cu` 内部函数、插件调不到。第 10.5 节允许的“`nh == 1` 的单头 HND”需要在 `_dsa` 扩展里自己写地址表；`h8263-6000d` 上的 Qwen3-32B TP=8 用的是 NHD 格式，不受影响。

#### 10.10.8 按原文章节汇总的修订清单

| 原文章节 | 实施时的修订动作 | 对应的问题 |
| --- | --- | --- |
| 第 9.6 节 | “快 7–10 倍”与“零 GPU CE 占用”按第 10.10.7 节理解；真实块大小是 8 KiB | 事实更正 |
| 第 10.1 节 | 删去 `unfull_chunk` 与 `pending_fill` | 高风险 4 |
| 第 10.2 节 | “零锁”改为“worker 实例之间无共享锁、worker 实例内有 `dsa_lock`”；“100% 沿用”改为“不沿用 `abort()`，失败抛异常”；队列打开失败换下一条队列；写明 CUDA 序号到 PCIe 地址的换算 | 高风险 1、2、8 |
| 第 10.3 节 | 不改做法；全部接口以目录 `LMCache-pr5806-1030` 为准 | 评审范围 |
| 第 10.4 节 | `layerwise.register_dsa_bar` 改为亲和 RPC；`RegisterDsaBarRequest` 增加 `layer_nbytes`；增加注册期校验 2 项；`_close_dsa_backend()` 先拿 `dsa_lock`；增补部署前提；pin 地址先按 64 KiB 向下对齐；`mmap` 成功后立刻关 `export_fd`；删去 `unfull_chunk` 字样 | 高风险 1、4、6、8，优化建议 |
| 第 10.5 节 | 白名单删去 `NB_NL_TWO_BS_NH_HS`；增加每次请求的 3 项越界检查；增加失败处理；删去等待 `pending_fill` 的步骤；等待 producer event 放在第一次进入 C++ 之前；每次进入 C++ 前拿 `dsa_lock` | 高风险 1、2、3、4、6 |
| 第 10.6 节 | 第 1 条整条作废，换成重写 `hold_imported_event()` 加 `synchronize_event()`；第 2 条做法保留、行号按第 10.10.7 节更正；第 3 条保留 | 高风险 3、4 |
| 第 10.7 节 | `csrc/dsa_xproc_ops.cpp` 删去 `sync_ipc_event`；`_dsa` 扩展不链接 CUDA；`layerwise_transfer.py` 不重写 `store_with_chunk_mask()`；Intel DSA 新逻辑放新文件 | 高风险 3，优化建议 |
| 第 10.8 节 | Sub-step `3.1` 增补 62.93 GiB 单块加 CUDA IPC 并存测试、排空验证、GIL 释放验证；`3.2` 增补注销与搬运并发测试；`3.3` 删去 `unfull_chunk`、增补批间 Python 间隔统计；`3.4` 增补占满 8 条队列的提示；`4.1` 增加对比 `lmcache-perchunk-kernel`；Confidence Level 按第 10.10.6 节 | 高风险 1、2、3、4、5、7、8 |
| 第 10.9 节 | 6 个疑点的结论见第 10.10.5 节；“4 KiB”读作 8 KiB；增补 frame 丢失的退化说明 | 高风险 7，事实更正 |

表 10.10.8 逐列说明：`原文章节` = 第 9.6 节与第 10.1–10.9 节的章节号；`实施时的修订动作` = 写代码或写测试时相对原文要做的改变（原文本身不改动）；`对应的问题` = 修订动作来自第 10.10.3 节的哪个高风险问题、第 10.10.4 节的优化建议或第 10.10.7 节的事实更正。

#### 10.10.9 评审对照用到的文件

```text
/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/multiprocess/modules/lmcache_driven_transfer.py
/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/multiprocess/object_group_transfer.py
/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/multiprocess/affinity_pool.py
/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/multiprocess/ext_server_module.py
/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/platform/base/cache_context.py
/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/platform/base/event_ipc.py
/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/platform/devices/cuda/__init__.py
/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/v1/platform/devices/cuda/timeline_semaphore_event_ipc.py
/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/lmcache/integration/vllm/lmcache_mp_connector.py
/home/pese/qiuyu/lmcache-upstream/LMCache-pr5806-1030/csrc/cuda/mp_mem_kernels.cu
/home/pese/qiuyu/lmcache-upstream/LMCache/lmcache/v1/platform/fd_channel.py
/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-1101/csrc/layerwise_ops.cu
/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-1101/lmcache_layerwise/v1/multiprocess/modules/layerwise_transfer.py
/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-1101/lmcache_layerwise/v1/multiprocess/transfer_context/worker_transfer.py
/home/pese/qiuyu/lmcache-upstream/LMCache-Layerwise-1101/lmcache_layerwise/v1/multiprocess/layer_major_plan.py
/home/pese/qiuyu/lmcache-upstream/gdrdrv-2.6-work/gdrdrv.c
/home/pese/qiuyu/lmcache-upstream/layerwise-image/gdrcopy_ipc_probe/probe_gdr_xproc.py
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench_layerwise_memcpy_tp8.sh
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261127-025726-qwen3-32b-tp8-32k-b1/lmcache-layerwise-b1/lmcache_server.log
/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261127-025726-qwen3-32b-tp8-32k-b1/lmcache-layerwise-b1/vllm.log
/home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/csrc/include/iaxl_common.h
/home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/csrc/dsa_gd/dsa_memcpy.c
/home/pese/qiuyu/intel-accel-for-llm-1119/iaxl/csrc/kv_xfer/dsa.cpp
```

#### 10.10.10 用户拍板修订（2026-12-01）：PoC 阶段 Fail-Fast（直接 `abort()`，严禁静默回退）
- **决策依据【用户拍板】**：当前阶段目标是 PoC 验证与压出最佳 Intel DSA 性能，而非产品化容错；若发生故障时静默回退到 `kernel` 路径，会掩盖真实问题并迫使事后翻日志排查性能异常。
- **对第 10.1–10.10 节的覆盖规则（优先级高于第 10.10.3 节高风险 2 及各处回退条款）**：
  1. 当 `dsa_enable=False` 时，走原有 `LMCache-Layerwise` CUDA `kernel` 路径。
  2. 当 `dsa_enable=True` 时，**禁止任何静默回退到 `kernel` 路径**（除非用户显式设置了正数 `dsa_h2d_crossover_kb` / `dsa_d2h_crossover_kb` 阈值且按阈值命中该分流规则）：
     - C++ 扩展 `lmcache_layerwise._dsa` 遇到 Intel DSA 超时、子描述符失败（先打印 `status` / `result` / `bytes_completed` / `fault_addr`）、8 字节未对齐、单条长度超 `max_transfer_size`、3 项越界检查失败、`/dev/gdrdrv_xproc` 或 `ioctl` 失败、`mmap` 失败、`/dev/dsa/wq*` 打开或 `block_on_fault != 1` 失败，一律先打印完整诊断信息到 `stderr`，再直接调用 `std::abort()`。
     - Python 控制面与数据面（当 `dsa_enable=True`）遇到找不到同 NUMA 专用 WQ、设备缺失、注册期偏移/地址差校验失败、`dsa_backend` 未就绪、不支持的 KV 布局、`block_ids_host` 为空、GDS 对象混入等任何偏离既定 Intel DSA 路径的情况，一律先打印完整诊断日志并刷盘，再直接终止进程（调用 `os.abort()`，避免被 LMCache 基类 `except Exception` 吞掉后继续跑）。
     - 因超时直接 `abort()` 终止进程，第 10.10.3 节高风险 2 原本要求的“解除队列入口映射后排空验证”不再作为必需验收项。
  3. 第 10.10.3 节的其余 7 项高风险修订（高风险 1 每实例 `dsa_lock` 与亲和 RPC `register_dsa_bar`、高风险 3 重写 `hold_imported_event()` 替代 C++ `sync_ipc_event`、高风险 4 删去 `unfull_chunk`/`pending_fill`、高风险 5 62.93 GiB + CUDA IPC 共存单测、高风险 6 越界检查与注册期偏移校验、高风险 7 批间 Python 间隔统计、高风险 8 容器设备与权限）全部保留并落实。

### 10.11 Sub-step `3.1` 真实 GPU + Intel DSA 硬件验收记录（2026-12-01 实测，8/8 全部通过，宿主机已复原）
- **运行环境与配置【实测】**：
  - 宿主机 `h8263-6000d` 临时加载 `gdrdrv_xproc.ko`（动态主设备号 494，`/dev/gdrdrv_xproc`）与原版 `gdrdrv.ko`（主设备号 504，`/dev/gdrdrv`）并存；
  - 容器镜像 `qiuyu/vllm-openai-lmcache:v0.33.0-lmcache-f7a4efb-1030-layerwise-f00e7fc-1101-chunkfix`，只读挂载 `LMCache-Layerwise-dsa-work/lmcache_layerwise` 覆盖 `/usr/local/lib/python3.12/dist-packages/lmcache_layerwise`；
  - 使用空闲 GPU 6（NUMA 1）+ `wq12.0` 与空闲 GPU 7（NUMA 1）+ `wq14.0`，执行 `tests/run_substep_3_1_hw.sh`，总墙钟时间 18 秒。
- **全部 8 项实测结果【实测】**：
  - 纯 CPU 逻辑与 Fail-Fast 4 项：`test_format_whitelist`、`test_dry_run_qwen3_32b_layout`、`test_dry_run_multi_layout_and_padding`、`test_fail_fast_aborts`（4/4 `SIGABRT`）全部通过。
  - `test_gil_release_on_cuda_event_synchronize`：通过，`torch.cuda.Event.synchronize()` 等待 80 次 4096×4096 fp16 矩阵乘耗时 **79.42 ms**，期间后台 Python 计数线程跑完 **2,180,842** 次自增，实测证实等待期间释放 GIL（第 10.10.3 节高风险 3 不需要降级到轮询等待）。
  - `xproc_l2td_256mb`（GPU 6 + `wq12.0`，0.25 GiB，64 层，CUDA IPC 共存 + `h2d_skip_first_blocks=3`）：通过，`pin+export=0.29 ms`、`mmap=0.28 ms`，2,048 条 8 KiB 描述符 D2H **35.54 GB/s**、H2D（冷单次无预热未绑 NUMA）**16.75 GB/s**，逐字节一致且跳过块保持 `0x3C` 哨兵。
  - `xproc_62_93gb_cuda_ipc_coexist`（GPU 6 + `wq12.0`，62.93 GiB = 67,573,907,456 字节，64 层 × 128,887 块 × 8 KiB，与真实 Qwen3-32B TP=8 同规模且 CUDA IPC 共存，显式覆盖第 0 块与最后一块 `128886` 及首尾层 `0` 与 `63`，含 `h2d_skip_first_blocks=3`）：通过，`pin+export=25.06 ms`、`mmap=63.66 ms`，4,096 条 8 KiB 描述符 D2H **35.75 GB/s**、H2D（冷单次无预热未绑 NUMA）**17.29 GB/s**，逐字节一致。
  - `run_dual_gpu_concurrent`：单进程 `server` 内 2 条线程各持独立 `DsaQueueContext` 同时并发读写 GPU 6 + `wq12.0` 与 GPU 7 + `wq14.0` 各 10 轮 D2H 与 `b4` H2D，逐字节全通过。
- **清理与宿主机健康度【实测】**：
  - 卸载前 `/proc/driver/gdrdrv_xproc/params` 实测 `nv_get_pages_refcount: 0`、`active_export_count: 0`；
  - `gdrdrv_xproc` 已卸载、`/dev/gdrdrv_xproc` 已删除，`lsmod` 仅留原版 `gdrdrv`；
  - `dmesg` 增量 0 条错误/告警/Xid/AER/IOMMU 故障；GPU 6 与 GPU 7 显存占用与 BAR1 占用均归 `0 MiB`；
  - 归档目录：`/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261201-080501-substep-3-1-dsa-unit`。

### 10.12 Sub-step `3.2` 控制面实测验收记录（2026-12-01 实测，全部通过，宿主机已复原）
- **新增与改动文件（全部收敛在 `LMCache-Layerwise-dsa-work/`，数据面保持原路径未切走）【实测】**：
  - 新增 `lmcache_layerwise/v1/multiprocess/dsa_fd_channel.py`（基于最新 LMCache `fd_channel.py` 适配，`AF_UNIX` + `SOCK_SEQPACKET`、`0o600` 权限、断连自动关未认领 fd）、`dsa_wq_manager.py`（按 GPU PCIe `numa_node` 发现并分散分配同 NUMA 专用 WQ、`EBUSY` 顺延、耗尽直接 `os.abort()`）、`dsa_transfer.py`（`DsaConfig` 解析、`DsaBackend`、底层存储去重 pin+export、`cuPointerSetAttribute(SYNC_MEMOPS)`、注册期每层范围与地址差校验、亲和 RPC `register_dsa_bar` 服务端挂载、Fail-Fast `os.abort()`）；
  - 精简改动 `protocol.py`、`cache_context.py`（每实例 `dsa_lock`、`attach_dsa_backend`、`release_dsa_backend`、`close()` 互斥释放）、`layerwise_transfer.py`（`dsa_*` 配置解析、`DsaFdChannelServer`、`DsaWqManager`、亲和 RPC `layerwise.register_dsa_bar`）、`worker_transfer.py`（`register()` 末尾导出注册与 `close()` 释放）；
  - 同步更新 `tests/v1/multiprocess/modules/test_layerwise_transfer.py` 的 handler 断言，并新增 `tests/test_dsa_control_plane.py` 与 `tests/run_substep_3_2_hw.sh`。
- **实测结果汇总【实测】**：
  - **已有非 CUDA 插件回归测试（`dsa_enable=False`）**：`pytest` 运行全部非 CUDA 已有测试，**99 passed / 0 failed**，确认关闭开关时零回归。
  - **控制面纯 CPU 单元测试（6/6 通过）**：`test_dsa_config_parsing`、`test_dsa_fd_channel_roundtrip_and_unclaimed_cleanup`（验证 `0o600` 与断连未认领 fd 自动关闭）、`test_dsa_wq_manager_numa_spread_and_ebusy_failover`（验证同 NUMA 分散、`EBUSY` 跳过与跨 NUMA 拒绝触发 `SIGABRT`）、`test_pointer_delta_verification_fail_fast`（验证地址差篡改触发 `SIGABRT`）、`test_dsa_enable_false_untouched`、`test_dsa_lock_blocks_close_until_inflight_finishes`（验证 `close()` 确实在 `dsa_lock` 上阻塞等待 60.1 ms 直至在途搬运完成，且搬运线程随后看到 `dsa_closed=True` 安全退出）。
  - **真实双进程 `MPCacheServer` + `LayerwiseTransferContext` 硬件验收（6/6 场景通过，GPU 6/7 + NUMA 1 专用 WQ，服务镜像内只读挂载运行）**：
    1. `scenario_1_register_and_dsa_smoke`：64 层单块 `NL_X_NB_BS_NH_CS` KV 去重为 1 块导出、通过 64 层地址差校验、自动绑定 NUMA 1 的 `wq8.0`、通过 `cache_context.dsa_backend` 实测 Intel DSA 读回校验和一致。
    2. `scenario_2_reregister_idempotent`：同实例二次注册自动释放旧映射与旧 WQ 后重绑 `wq8.0`，驱动计数保持 `(1, 1)` 零泄漏；正常 `unregister` + `close` 后计数归 `(0, 0)`、`in_use_wqs=[]`。
    3. `scenario_3_concurrent_dsa_vs_unregister`：后台线程持 `dsa_lock` 连续执行 60 轮真实 Intel DSA 搬运期间并发调用 `unregister_kv_cache`，零崩溃、计数归 `(0, 0)`、`in_use_wqs=[]`。
    4. `scenario_4_reap_stale_instances`：僵死回收调用 `cache_context.close()` 后自动释放 BAR1（`active_export_count=0`）并归还 WQ，worker 关闭后计数归 `(0, 0)`。
    5. `scenario_5_worker_kill9_then_reap`：worker 注册后直接 `SIGKILL`（`-9`），server 侧 BAR1 经 `kref` 仍可读且校验和一致；随后 `reap_stale_instances` 清理后计数归 `(0, 0)`、`in_use_wqs=[]`。
    6. `scenario_6_dual_gpu_single_server`：单个 `MPCacheServer`（`--max-gpu-workers 2`）同时注册 GPU 6 与 GPU 7 两个独立 worker 进程，分别获得 `wq10.0` 与 `wq8.0` 两条独立 NUMA 1 队列；双卡注销后计数归 `(0, 0)`、`in_use_wqs=[]`，停服后 `/dev/shm` socket 文件自动删除。
- **宿主机复原与归档【实测】**：
  - 卸载前 `/proc/driver/gdrdrv_xproc/params` 实测 `nv_get_pages_refcount: 0`、`active_export_count: 0`；
  - `gdrdrv_xproc` 已卸载、`/dev/gdrdrv_xproc` 已删除，`lsmod` 仅留原版 `gdrdrv`；
  - `dmesg` 增量 0 条错误/告警/Xid/AER/IOMMU 故障；测完时 GPU 6 与 GPU 7 显存占用与 BAR1 占用均归 `0 MiB`；
  - 权威归档目录：`/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261201-083127-substep-3-2-dsa-control-plane`。

### 10.13 Sub-step `3.3` 数据面与单卡真实 vLLM 端到端验收记录（2026-12-01 实测，全部通过，宿主机已复原）
- **数据面改动摘要【实测；源代码】**：
  - `dsa_transfer.py` 新增 `build_dsa_object_group_plan()` 与 `execute_dsa_object_group_transfer()`：先通过 `cache_context.consume_pending_producer_event()` 调 LMCache 原生 `event_backend.synchronize_event()` 等待 producer event（不持 `dsa_lock`），随后在 `dsa_lock` 保护下执行整段无 GIL C++ Intel DSA `D2H`（`store`）或按 `batch_layers` 逐批推进的 `H2D`（`layerwise retrieve`，支持 `bar1_flush`），每批完成后在锁外调用 `signal.mark_dsa_ready()` 发 `DSA_READY_LEADER = -2` ZMQ frame，并记录 `inter-batch-python-gap` 统计。
  - `cache_context.py` 重写 `hold_imported_event()`、`transfer_object_group()` 保留 `block_ids_host` 并分流至 `execute_dsa_object_group_transfer()`；`layerwise_transfer.py` 新增 `_RetrieveSignal.mark_dsa_ready()` 并将未覆盖检查改为 `leaders[idx] == -1`；`worker_transfer.py` 将 `_leader_of()` 检查改为 `== -1` 并在 `_wait_for_layer()` 遇到 `DSA_READY_LEADER = -2` 时直接返回 `False` 跳过 GPU event 等待。
- **双进程真实 `MPCacheServer` 数据面硬件验收（`20261201-091023-substep-3-3-dsa-dataplane`，GPU 6 + `wq8.0`）【实测】**：
  - 原有非 CUDA 插件回归 **99 passed / 0 failed**；控制面纯 CPU **6/6 PASS**；`test_dsa_ready_leader_future_unit` **PASS**。
  - 64 层 `NL_X_NB_BS_NH_CS`（4 chunk、8 KiB 单块）：`store` 4,096 描述符 D2H 耗时 **0.85 ms**；第 1 轮 `retrieve`（16 批 `b4`、`bar1_flush=True`）耗时 **1.94 ms**，批间 Python 间隔合计 **0.161 ms**（最大 **0.040 ms**），worker `stream_waits = 0`，64 层 GPU `torch.equal` 逐字节全通过；第 2 轮 `retrieve`（`skip_first_n_tokens=48` 跳过前 3 块）耗时 **1.15 ms**，前 3 块保持 `0x3C` 哨兵、其余块逐字节全通过，退出后计数归 `(0, 0)`、模块干净卸载。
- **真实双容器 `vLLM` + `lmcache server` 单卡（TP=1）端到端冷热轮验收（`20261201-091201-e2e-dsa-Qwen2.5-7B-Instruct-tp1-b4-s33-tp1`）【实测】**：
  - **配置**：GPU 6（NUMA 1），`Qwen2.5-7B-Instruct`（28 层、`NL_X_NB_BS_NH_CS`、32 KiB/block、单块 KV 显存 48.90 GiB、`--no-enable-prefix-caching`、`batch_layers=4`、`dsa_enable=true`、`dsa_bar1_flush=true`），两个独立 Docker 容器（`qiuyu-lw-dsa-server-s33-tp1` 与 `qiuyu-lw-dsa-vllm-s33-tp1`）只读挂载 `LMCache-Layerwise-dsa-work/lmcache_layerwise`；运行 `client_check.py` 发送 3 篇约 9.6k–10.4k token 长文档（冷轮 → `POST /reset_prefix_cache` → 热轮）。
  - **Intel DSA 命中与搬运实测**：
    - 跨双容器一次完成 48.90 GiB BAR1 导出、`mmap` 与 28 层地址差校验，自动绑定 `wq8.0`（NUMA 1）；
    - 冷轮 6 次 D2H `store` 全部走 Intel DSA（32 chunk = 14,336 描述符 = 469.76 MB 耗时 **13.15–13.33 ms**，有效带宽 **35.72 GB/s**；`producer_event` 同步等待 GPU prefill `160.91–851.65 ms` 生效）；
    - 热轮外部前缀缓存 **100% 命中**（`29,184 / 29,184` token、114 chunk、3 次 `retrieve` 全走 Intel DSA）：`doc0`（37 chunk = 543.16 MB）H2D **18.33 ms**（29.63 GB/s），`doc1`（40 chunk = 587.20 MB）H2D **13.70 ms**（**42.86 GB/s**），`doc2`（37 chunk = 543.16 MB）H2D **12.62 ms**（**43.04 GB/s**）；
    - 批间 Python 间隔（6 次间隔）：合计 **0.074–0.114 ms**，单次最大 **0.029–0.061 ms**；
    - vLLM worker 侧 3 次热请求均为 `28 call(s), 0 stream wait(s)`、7 个 ZMQ frame 逐批到达（如 `4@2.9, 4@4.7, 4@6.5, 4@8.3, 4@10.1, 4@11.9, 4@13.7 ms`），零 `FATAL`、零 `SIGABRT`、零回退。
  - **输出质量与端到端延迟**：冷轮端到端耗时 `6.15 / 6.27 / 6.12 s`，热轮降至 `5.13 / 5.16 / 5.11 s`（消除全部约 1.0–1.1 s prefill 耗时）；3 篇输出均为连贯正常的英文技术文档（`doc0`/`doc1`/`doc2` 贪婪解码在前 `363 / 1,705 / 148` 字符完全一致，后续仅因冷轮 2 步 chunked prefill 与热轮单步 suffix prefill 的 FlashAttention 浮点归约顺序差异出现 `erroring` vs `and error` 等同义措辞变化；`doc2` 的 `rep_h=True` 经核查为正常引用的 `lmcache describe` 输出分隔线 `==================================================`，非乱码）。
  - **宿主机清理与工程踩坑修正**：卸载前 `nv_get_pages_refcount: 0`、`active_export_count: 0`；`gdrdrv_xproc` 干净卸载、`dmesg` 零告警、GPU 0 与 GPU 6 显存与 BAR1 占用均归 `0 MiB`。实测中发现 `lmcache server` 容器带 `--privileged` 时若不显式传 `-e CUDA_VISIBLE_DEVICES="${GPU}"`，会在宿主机 GPU 0 上建约 464 MiB 默认 CUDA 上下文；已给 `run_substep_3_3_e2e_vllm.sh` 补齐 `-e CUDA_VISIBLE_DEVICES="${GPU}"`。

### 10.14 Sub-step `3.4` 阶段 1（TP=2 `Qwen3-32B`）验收与横向性能对比记录（2026-12-02 实测）
- **运行环境与配置【实测】**：
  - 宿主机 `h8263-6000d` 重启复原并恢复全部性能与 Intel DSA 配置（`performance` 调频、`EPB=0`、`no_turbo=0`、`numa_balancing=0`、ELC `LOM`、C-state `POLL/C1`、8 颗 GPU 端口 ACS 关、8 条 Intel DSA 队列 `setup_dsa.sh 1`）。
  - `GPU=6,7`（NUMA 1，两张卡共用同一颗 PCIe Switch 上行链路 `PIX`），`TP=2`，`Qwen3-32B`（64 层，`NL_X_NB_BS_NH_CS`，每块 `16×4×256×2 = 32 KiB`，单卡 KV 显存池 `32.43 GiB`），`chunk_size=256`，`batch_layers=4`，`l1_size_gb=60`（未绑 NUMA），`max_model_len=18000`，`gpu_memory_utilization=0.8`，`--no-enable-prefix-caching`，`dsa_enable=true`，`dsa_bar1_flush=true`，`--max-gpu-workers 2`。
  - 结果归档目录：`/home/pese/qiuyu/lmcache-upstream/layerwise-image/results/20261202-023756-s34-tp2-dsa-qwen3-32b-b4`（`exit_code=0`）。
- **正确性、稳定性与清理验收【实测】**：
  - **BAR1 与 WQ 绑定**：2 张 GPU 分别一次导出并映射 `32.43 GiB`（64 层），自动绑定同 NUMA 1 的 `wq8.0` 与 `wq10.0`；运行期间宿主机空闲 GPU 0 显存占用始终为 `0 MiB`。
  - **`client_check.py`（3 篇 9.6k–10.3k token 文档，冷轮 → `reset_prefix_cache` → 热轮）**：热轮外部缓存 **100% 命中**（`29,184 / 29,184` token、228 chunk、6 次 `retrieve` 全走 Intel DSA）；冷轮端到端 `14.53 / 14.86 / 14.48 s`，热轮降至 `11.98 / 12.10 / 11.97 s`；`doc0`（1,613 字符）与 `doc2`（1,738 字符）冷热输出逐字符 100% 一致，`doc1` 前 455 字符完全一致、第 455 字符为同义语序差异（`atomically written` vs `written atomically`），3 篇均零乱码（`cold_garbled=[]`、`hit_garbled=[]`）。
  - **`lmcache bench engine` 命中与搬运细节（`long-doc-qa`，12 篇 10k 文档、30 GB KV、每档 24 条请求、`thinking=on`）**：
    - `inflight=1` 24/24 成功，正式请求外部缓存命中 `239,616 / 239,616` chunk token（100% 命中）；`inflight=4` 24/24 成功，热身+正式 36 次请求命中 `359,424 / 359,424` chunk token（100% 命中）；
    - 全程 `60` 次 D2H + `126` 次 H2D 全部走 Intel DSA，零 `FATAL`、零 `SIGABRT`、零回退，vLLM 侧 `126` 次 `layerwise-wait` 均为 `0 stream wait(s)`；
    - 单卡 39 chunk（`1,248 MiB = 1.309 GB`，39,936 条 32 KiB 描述符）H2D Intel DSA 中位耗时 **58.77 ms**（单卡 **22.27 GB/s**，双卡共享同一 PCIe Switch 上行合计 **44.54 GB/s**，已打满单条 PCIe Switch 上行带宽），15 次批间 Python 间隔合计中位仅 **0.180 ms**；D2H 单卡中位 **17.32 GB/s**（双卡合计 **34.64 GB/s**）。
  - **宿主机复原**：卸载前 `nv_get_pages_refcount: 0`、`active_export_count: 0`；`gdrdrv_xproc` 干净卸载；`dmesg` 增量 18 行仅含模块加载/卸载与 Docker 虚拟网卡事件，零错误/告警/Xid/AER/IOMMU 故障；GPU 0/6/7 显存与 BAR1 占用均归 `0 MiB`。
- **同条件 TP=2 `Qwen3-32B`（`long-doc-qa` 10k 文档、30 GB KV、60 GB L1/DDR 池、`chunk_size=256`、`thinking=on`）横向对比【实测】**：

| 方法配置 | GPU 与拓扑 | 并发数（在途请求数） | 成功/总请求数 | 平均 TTFT（ms） | P50 TTFT（ms） | P90 TTFT（ms） | 平均整请求延迟（ms） | 相对 `lmcache-layerwise-b4`（CUDA）平均 TTFT 差值 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `lmcache-layerwise-b4`（CUDA kernel） | GPU 0,1（NUMA 0，`PIX`） | 1 | 24/24 | 83.56 | 83.09 | 84.44 | 3,872 | 基准（0.00 ms） |
| **`lmcache-layerwise-dsa-b4`（本次实测）** | GPU 6,7（NUMA 1，`PIX`） | 1 | 24/24 | **88.23** | **88.17** | **88.58** | **3,878** | **+4.67 ms（+5.6%）** |
| `kvshrink-nozip-dsa-omp4`（无压缩 + DSA） | GPU 0,1（NUMA 0，`PIX`） | 1 | 24/24 | 91.91 | 91.98 | 92.79 | 3,874 | +8.35 ms（+10.0%） |
| `lmcache-perchunk`（CUDA kernel） | GPU 0,1（NUMA 0，`PIX`） | 1 | 24/24 | 119.87 | 119.82 | 120.27 | 3,918 | +36.31 ms（+43.5%） |
| `kvshrink-nozip-nodsa-omp4`（无压缩无 DSA） | GPU 0,1（NUMA 0，`PIX`） | 1 | 24/24 | 131.21 | 131.32 | 132.88 | 3,913 | +47.65 ms（+57.0%） |
| `kvshrink`（QAT 压缩 + DSA） | GPU 0,1（NUMA 0，`PIX`） | 1 | 24/24 | 133.84 | 133.75 | 135.13 | 3,920 | +50.28 ms（+60.2%） |
| `kvshrink-nozip-dsa-omp4`（无压缩 + DSA） | GPU 0,1（NUMA 0，`PIX`） | 4 | 24/24 | 189.78 | 185.50 | 229.87 | 4,426 | -60.88 ms（-24.3%） |
| `lmcache-layerwise-b4`（CUDA kernel） | GPU 0,1（NUMA 0，`PIX`） | 4 | 24/24 | 250.66 | 281.32 | 301.92 | 4,442 | 基准（0.00 ms） |
| **`lmcache-layerwise-dsa-b4`（本次实测）** | GPU 6,7（NUMA 1，`PIX`） | 4 | 24/24 | **277.47** | **313.26** | **338.38** | **4,488** | **+26.81 ms（+10.7%）** |
| `lmcache-perchunk`（CUDA kernel） | GPU 0,1（NUMA 0，`PIX`） | 4 | 24/24 | 319.23 | 324.87 | 352.37 | 4,500 | +68.57 ms（+27.4%） |
| `kvshrink`（QAT 压缩 + DSA） | GPU 0,1（NUMA 0，`PIX`） | 4 | 24/24 | 359.64 | 365.13 | 471.59 | 4,757 | +108.98 ms（+43.5%） |
| `kvshrink-nozip-nodsa-omp4`（无压缩无 DSA） | GPU 0,1（NUMA 0，`PIX`） | 4 | 24/24 | 360.28 | 366.77 | 474.09 | 4,753 | +109.62 ms（+43.7%） |

表 10.14 逐列说明：`方法配置` = 被测 KV 缓存方案与关键模式；`GPU 与拓扑` = 实际使用的宿主机 GPU 编号、所属 NUMA 节点与 `nvidia-smi topo -m` 实测互联类型（`PIX` 表示两张 GPU 共用同一颗 PCIe Switch 上行）；`并发数（在途请求数）` = `lmcache bench engine` 的 `--max-inflight` 参数；`成功/总请求数` = 正式压测窗口内成功完成请求数与总请求数；`平均 / P50 / P90 TTFT（ms）` = 首 token 延迟的算术平均、50 分位与 90 分位，单位毫秒；`平均整请求延迟（ms）` = 含 128 token 生成在内的整请求平均耗时，单位毫秒；`相对 lmcache-layerwise-b4（CUDA）平均 TTFT 差值` = 本行平均 TTFT 减去同并发下 `lmcache-layerwise-b4`（CUDA）平均 TTFT 的毫秒差与百分比。数据来源：`20261202-023756-s34-tp2-dsa-qwen3-32b-b4`、`20261126-034814-issue5729-qwen3-32b-tp2`、`20261126-055620-issue5729-qwen3-32b-tp2-kvshrink-nozip-dsa-omp4`、`20261126-060335-issue5729-qwen3-32b-tp2-kvshrink-nozip-nodsa-omp4`【实测】。

### 10.15 TP=8 双 NUMA 亲和性优化方案与实现（多 L1 池按 GPU rank 路由 + 亲和线程 CPU 绑核）
- **背景与问题【源代码；源代码推断】**：
  - `h8263-6000d` 是双路 Xeon（NUMA 0 挂 GPU 0–3 与 Intel DSA `wq0.0`–`wq6.0`，NUMA 1 挂 GPU 4–7 与 Intel DSA `wq8.0`–`wq14.0`）。
  - 当前 `lmcache server` 默认以单 L1 内存池（`--l1-size-gb 280`）启动，未传 `numa_mapping` 给 `LazyMemoryAllocator`（`l1_memory_manager.py` 第 65–70 行），且 `AffinityThreadPool` 工作线程未调用 `os.sched_setaffinity()` 绑定到对应 GPU 所属 NUMA 的 CPU 核。
  - 在 TP=8 跨双 NUMA 压测时，若 280 GB L1 内存被 Linux `first-touch` 策略集中分配在单一 NUMA 节点（例如 NUMA 0），则另一半 NUMA 节点（例如 GPU 4–7 + `wq8.0`–`wq14.0`）的所有 Intel DSA 搬运都要跨 UPI 访问远端 DDR，成为明显性能瓶颈；若用 `numactl --interleave=all`，虽然均摊但仍有 50% 流量跨 UPI。
- **已核实的零 `LMCache` 主仓改动可行性【源代码】**：
  - 核查目标镜像对应的 `LMCache-pr5806-1030` 源码确认：`server.py` 第 332 行与 `engine_context.py` 第 440 行的“仅限 1 个 L1”检查**只针对 `engine_driven` 共享内存模式**；在 `lmcache_driven` 模式下，`LMCache` 10-30 版**原生已支持多 L1 内存池（`--l1-manager`）、`StorageManager._l1_managers`、`WritePolicy` 注册表（`register_write_policy`，`write_policy.py` 第 54–78 行）、按 `ObjectKey.kv_rank`（即 GPU rank，`api.py` 第 268、298 行）分流写入、以及基于 `l1_owners` 的按池读取路由（`storage_manager.py` 第 148–157、304–318、1442–1445 行）**。
  - 同时 `LazyMemoryAllocator` 本身已实现 `device_ops.alloc_numa_ptr(self._final_size, numa_id)` 与 `free_numa_ptr`（`lazy_memory_allocator.py` 第 135–140、295–296 行）。
  - 唯一时序约束：`server.py` 第 357–368 行里 `MPCacheServerContext`（构造 `StorageManager` → `DramL1Manager` → `L1MemoryManager` → `LazyMemoryAllocator`）执行在 `_build_server_components` 导入 `--server-module` 之前。
- **已落地实现与单测验收（2026-12-02，严守 `LMCache` 主仓 0 行改动红线）【实测；源代码】**：
  1. **多 L1 原生路由 + 轻量启动入口包装（`numa_l1.py` + `numa_server.py`）**：通过 `register_write_policy("numa_by_rank", NumaByRankWritePolicy)` 按 `ObjectKey.kv_rank & 0xFF`（即 GPU `local_rank`）把 GPU 0–3 路由到 `tag="numa0"` 的 140 GB L1 池、GPU 4–7 路由到 `tag="numa1"` 的 140 GB L1 池；动态包装 `DramL1Manager.__init__` 与 `l1_memory_manager.create_memory_allocator` 传入对应 `NUMAMapping`（底层走 `device_ops.alloc_numa_ptr(size, numa_id)`，即 `mmap` + `mbind(MPOL_BIND, MPOL_MF_MOVE | MPOL_MF_STRICT)` + 本地 CPU `first_touch`），并把初始化线程与后台锁页线程绑定到目标 NUMA。
  2. **亲和线程同 NUMA CPU 绑核（`dsa_wq_manager.py` + `dsa_transfer.py`）**：新增 `dsa_pin_affinity_threads` 配置开关（默认 `False`），开启后在 `register_dsa_bar` 亲和 RPC 及 `execute_dsa_object_group_transfer()` 中通过 `os.sched_setaffinity(0, numa_cpus)` 把每条 GPU 亲和线程绑定到对应 GPU 所属 NUMA 的 CPU 核。
  3. **容器内实测验收（2026-12-02）**：`pytest test_dsa_numa_l1.py` 5/5 通过、`test_dsa_control_plane.py --mode cpu-only` 6/6 通过、插件非 CUDA 回归 99/99 通过；`CUDA_VISIBLE_DEVICES=2,6` 下实测 `/proc/self/numa_maps` 确认 `numa0` 池 `bind:0 N0=65536`（100% 落在 NUMA 0）、`numa1` 池 `bind:1 N1=65536`（100% 落在 NUMA 1），完整写→prefetch→读回→`memcheck` 全部通过。

### 10.16 Sub-step `3.4` 阶段 2 + `4.1`（TP=8 32k `Qwen3-32B`）首轮实测与横向性能对比（2026-12-02 实测）
- **运行环境与归档【实测】**：
  - 压测脚本：`LMCache-Layerwise-dsa-work/tests/run_tp8_dsa_bench.sh`，汇总脚本：`LMCache-Layerwise-dsa-work/tests/summarize_tp8_dsa_bench.py`。
  - 归档目录：`/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/20261202-034151-qwen3-32b-tp8-32k-dsa-numa`（运行时间 `2026-12-02 03:55:00` – `04:49:13 UTC`，4 组全部通过，`exit_code=0`）。
  - 公共参数严格对齐历史 TP=8 基线：`Qwen3-32B`、`TP=8`（GPU 0–7）、`--max-model-len 36000`、`--gpu-memory-utilization 0.9`、`--no-enable-prefix-caching`、`chunk_size=256`、`L1` 总容量 280 GB、`--max-gpu-workers 8`、`dsa_wqs=auto`、`dsa_bar1_flush=true`；压测负载 `lmcache bench engine --workload long-doc-qa --ldqa-document-length 32000 --kv-cache-volume 192 --tokens-per-gb-kvcache 4096 --seed 42`，5 档并发 `1:1 / 8:2 / 16:2 / 32:3 / 48:4`（对应正式请求数 `24 / 48 / 48 / 72 / 96` 条），`thinking=on`。
- **正确性、命中率与宿主机复原验收【实测】**：
  - `client_check.py`（3 篇 9.6k–10.3k token 长文档冷热校验）：`lmcache-layerwise-dsa-b4-unpinned` 与 `lmcache-layerwise-dsa-b4-numa` 热轮外部缓存均 **100% 命中**（`29,184 / 29,184` token），冷轮 `~7.62–7.72 s` 降至热轮 `~6.52–6.55 s`，3 篇均零乱码（`cold_garbled=[]`、`hit_garbled=[]`）。
  - 全部 4 组 × 5 档并发外部缓存命中 token 精准对齐历史基线（concurrency 1 为 `761,856 / 1,536,388`，concurrency 8/16/32/48 分别为 `2,304,000`、`2,304,000`、`3,072,000`、`3,840,000` token）；全部 4 组 vLLM `stream wait` 总次数均为 **0**，零 `FATAL`、零 `SIGABRT`、零回退。
  - 每组停容器后及最终卸载前 `nv_get_pages_refcount: 0`、`active_export_count: 0`；`gdrdrv_xproc` 干净卸载、`dmesg` 增量 70 行零错误/告警/Xid/AER/IOMMU 故障，8 张 GPU 显存与 BAR1 占用均归 `0 MiB`。
- **横向 TTFT 对比主表【实测】**：

*6000D，Qwen3-32B，TP8，32k输入，chunk 256，thinking=on

| concurrency（个） | 命中请求数（个） | `lmcache-perchunk-kernel` 平均 / P50（ms） | `lmcache-layerwise-b4` 平均 / P50（ms） | `lmcache-layerwise-b1` 平均 / P50（ms） | `kvshrink-nozip-dsa` 平均 / P50（ms） | `lmcache-layerwise-dsa-b4-unpinned` 平均 / P50（ms） | `lmcache-layerwise-dsa-b4-numa` 平均 / P50（ms） | `lmcache-layerwise-dsa-b1-unpinned` 平均 / P50（ms） | `lmcache-layerwise-dsa-b1-numa` 平均 / P50（ms） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 24 | 217.15 / 215.66 | 230.72 / 229.90（+6.3%） | 336.05 / 334.12（+54.8%） | 184.48 / 181.46（-15.0%） | 181.66 / 182.80（-16.3%） | 183.77 / 183.87（-15.4%） | **172.87 / 172.75（-20.4%）** | 177.52 / 177.51（-18.2%） |
| 8 | 48 | 578.92 / 550.41 | 642.65 / 707.47（+11.0%） | 1,199.81 / 1,507.19（+107.3%） | **469.41 / 443.90（-18.9%）** | 481.92 / 462.03（-16.8%） | 499.92 / 530.60（-13.6%） | 521.52 / 481.29（-9.9%） | 589.38 / 694.39（+1.8%） |
| 16 | 48 | 921.92 / 897.80 | 1,129.16 / 1,112.08（+22.5%） | 2,188.30 / 2,234.00（+137.4%） | **886.40 / 644.49（-3.9%）** | 930.51 / 749.74（+0.9%） | 1,124.79 / 1,376.25（+22.0%） | 1,097.05 / 1,123.13（+19.0%） | 1,173.94 / 1,294.06（+27.3%） |
| 32 | 72 | **1,421.96 / 1,078.71** | 2,034.00 / 2,736.17（+43.0%） | 4,168.50 / 5,920.00（+193.2%） | 1,565.83 / 1,049.66（+10.1%） | 1,887.94 / 1,973.66（+32.8%） | 2,025.68 / 2,032.96（+42.5%） | 1,977.74 / 2,117.46（+39.1%） | 2,524.24 / 2,434.50（+77.5%） |
| 48 | 96 | **1,994.80 / 1,436.67** | 2,784.26 / 2,785.06（+39.6%） | 6,816.56 / 7,103.44（+241.7%） | 2,311.83 / 1,589.53（+15.9%） | 3,122.21 / 3,414.16（+56.5%） | 3,477.35 / 3,638.41（+74.3%） | 3,237.38 / 3,214.73（+62.3%） | 3,311.39 / 3,141.14（+66.0%） |

表 10.16-1 逐列说明：`concurrency（个）` = `lmcache bench engine` 最大在途请求数；`命中请求数（个）` = 正式压测窗口内成功完成且外部缓存命中的请求总条数；其余各列 = 对应配置在同并发下的算术平均 TTFT / P50 中位数 TTFT（单位 ms），括号内百分比为相对同行 `lmcache-perchunk-kernel` 平均 TTFT 的差值比例，同行平均 TTFT 最快者加粗。

- **按 Intel DSA 队列拆解的 125-chunk（32k token，每卡 1.07 GB）H2D 中位耗时（每队列 360 次样本）【实测】**：

| Intel DSA 队列 | `lmcache-layerwise-dsa-b4-unpinned` DSA 中位（ms） | `lmcache-layerwise-dsa-b4-numa` DSA 中位（ms） | `lmcache-layerwise-dsa-b1-unpinned` DSA 中位（ms） | `lmcache-layerwise-dsa-b1-numa` DSA 中位（ms） |
| --- | --- | --- | --- | --- |
| `wq0.0`（NUMA 0） | 38.91 | 40.97 | 43.34 | 52.98 |
| `wq2.0`（NUMA 0） | 38.30 | 40.45 | 44.06 | 54.16 |
| `wq4.0`（NUMA 0） | 73.01 | 72.94 | 75.48 | 75.35 |
| `wq6.0`（NUMA 0） | 71.59 | 71.07 | 75.84 | 75.07 |
| `wq8.0`（NUMA 1） | 39.58 | 40.25 | 42.54 | 44.66 |
| `wq10.0`（NUMA 1） | 39.47 | 39.27 | 42.30 | 44.70 |
| `wq12.0`（NUMA 1） | 71.52 | 70.66 | 77.24 | 76.73 |
| `wq14.0`（NUMA 1） | 69.45 | 70.92 | 74.99 | 77.03 |

表 10.16-2 逐列说明：`Intel DSA 队列` = 物理 DSA 队列名及所属 NUMA 节点；右侧 4 列 = 对应配置下该队列搬运 125 chunk（32k token，每卡 1.07 GB）的纯 C++ Intel DSA H2D 中位耗时（单位 ms，样本数每队列 360 次）。

- **本轮脚本 2 处小疏漏记录（不影响压测结果有效性，待下一轮修正）【实测】**：
  1. `run_tp8_dsa_bench.sh` 第 583 行 `wait_for_gpus_free` 拼误为 `wait_for_fi`（每组内仍有 `gpus_free` 检查，实际运行未受影响）；
  2. `verify_numa_and_dsa` 中 `docker exec` 漏传 `-i`，导致 4 份 `numa_verify.txt` 为空（但 `lmcache_server.log` 已完整打印两块 140 GiB NUMA 池分配与 8 条亲和线程绑核日志）。

### 10.17 后续 2 项核心 TODO：排查 DSA “4 快 4 慢”队列原因 + 拆解 `*-numa` 变慢归因
1. **TODO 1（当前最高优先）：查明“4 快 4 慢”队列之谜（`wq0.0`/`wq2.0`/`wq8.0`/`wq10.0` 38–41 ms vs `wq4.0`/`wq6.0`/`wq12.0`/`wq14.0` 70–77 ms）**：
   - 先排除配置、宿主机 DSA 设置与代码问题：按 `intel-accel-for-llm-1119/README.md` 核对 DSA 配置，检查是否有其他实验改动了宿主机配置，并使用 `intel-accel-for-llm-1119/benchmark/tensor_xfer` 在 TP=1 / TP=4 / TP=8 下逐 rank 实测带宽，对照排查是配置/代码问题还是每颗 DSA 物理通路差异，再决定根治方案（如配置修正，或验证 4 颗快 DSA 各开 2 条 WQ 避开慢 DSA）。
2. **TODO 2：拆解 `*-numa` 比 `*-unpinned` 变慢的归因**：
   - 实测中 `b4-numa` 与 `b1-numa` 的批间 Python 间隔中位数均比 `unpinned` 明显增大（`b4`：`1.29 ms → 2.97 ms`；`b1`：`6.87 ms → 10.83 ms`）；
   - 将“多 L1 NUMA 内存池”与“亲和线程跨 Socket 绑核（`dsa_pin_affinity_threads=true`）”拆开对照（仅开多 L1 NUMA 池、关闭亲和线程绑核），同时修好脚本里 `docker exec -i` 与 `wait_for_gpus_free`，验证是否由亲和线程强行跨 Socket 争抢 Python GIL / `_FramePublisher._lock` 导致，并补充抓全运行时 `/proc/<pid>/numa_maps`。
