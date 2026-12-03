#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import csv
from datetime import datetime
import json
import os
import re
import statistics
import sys


CONFIG_ORDER = [
    ("groupA-single-unpinned", "单L1池(280G)", "false"),
    ("groupB-dual-unpinned", "双NUMA L1池(140G×2)", "false"),
    ("groupC-single-pinned", "单L1池(280G)", "true"),
    ("groupD-dual-pinned", "双NUMA L1池(140G×2)", "true"),
]
INFLIGHTS = [1, 16, 48]

RE_TS = re.compile(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3})\]")
RE_H2D = re.compile(
    r"layerwise-dsa\[group 0\] H2D: (\d+) chunk\(s\), (\d+) batch\(es\), (\d+) desc\(s\), "
    r"sync=([\d.]+) ms, dsa=([\d.]+) ms, total=([\d.]+) ms, "
    r"inter-batch-python-gap: count=(\d+) sum=([\d.]+) ms max=([\d.]+) ms \(wq=(wq\d+\.\d+)"
)
RE_RET = re.compile(r"Retrieved (\d+) tokens in ([\d.]+) seconds")
RE_PREF = re.compile(
    r"Prefetch request completed .*?(\d+)/(\d+) retained keys .*? in ([\d.]+) ms"
)
IOD0_WQS = {"wq0.0", "wq2.0", "wq8.0", "wq10.0"}


def parse_ts(match: re.Match[str]) -> float:
    dt = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
    return dt.timestamp() + int(match.group(2)) / 1000.0


def median_or_nan(values: list[float]) -> float:
    if not values:
        return float("nan")
    return statistics.median(values)


def mean_or_nan(values: list[float]) -> float:
    if not values:
        return float("nan")
    return statistics.mean(values)


def p95_or_nan(values: list[float]) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    idx = int(len(ordered) * 0.95)
    if idx >= len(ordered):
        idx = len(ordered) - 1
    return ordered[idx]


def fmt_ms(value: float) -> str:
    if value != value:
        return "N/A"
    return f"{value:,.2f}"


def load_cell_metrics(cell_dir: str) -> dict[int, dict[str, float]]:
    windows: dict[int, tuple[float, float]] = {}
    out: dict[int, dict[str, float]] = {}

    for inf in INFLIGHTS:
        csv_path = os.path.join(cell_dir, f"inflight{inf}", "bench_results.csv")
        summary_path = os.path.join(cell_dir, f"inflight{inf}", "bench_summary.json")
        if not os.path.isfile(csv_path):
            continue
        rows = []
        with open(csv_path, "r", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                rows.append(row)
        if not rows:
            continue
        rows.sort(key=lambda r: float(r["submit_time"]))
        submit_times = []
        finish_times = []
        ttfts = []
        for row in rows:
            submit_times.append(float(row["submit_time"]))
            finish_times.append(float(row["finish_time"]))
            ttfts.append(float(row["ttft"]) * 1000.0)
        windows[inf] = (min(submit_times), max(finish_times))
        w1 = ttfts[:inf]
        later = ttfts[inf:]

        mean_ttft = mean_or_nan(ttfts)
        p50_ttft = median_or_nan(ttfts)
        p95_ttft = p95_or_nan(ttfts)
        if os.path.isfile(summary_path):
            with open(summary_path, "r", encoding="utf-8") as handle:
                js = json.load(handle)
            if "mean_ttft_ms" in js:
                mean_ttft = float(js["mean_ttft_ms"])
            if "p50_ttft_ms" in js:
                p50_ttft = float(js["p50_ttft_ms"])
            if "p95_ttft_ms" in js:
                p95_ttft = float(js["p95_ttft_ms"])

        out[inf] = {
            "n_req": float(len(rows)),
            "mean_ttft": mean_ttft,
            "p50_ttft": p50_ttft,
            "p95_ttft": p95_ttft,
            "w1_mean": mean_or_nan(w1),
            "later_mean": mean_or_nan(later),
            "wall_s": max(finish_times) - min(submit_times),
            "pref_med": float("nan"),
            "pref_p95": float("nan"),
            "iod0_dsa_med": float("nan"),
            "iod1_dsa_med": float("nan"),
            "gap_med": float("nan"),
            "gap_mean": float("nan"),
            "gap_p95": float("nan"),
            "ret_minus_h2d_med": float("nan"),
        }

    srv_log = os.path.join(cell_dir, "lmcache_server.log")
    if not os.path.isfile(srv_log) or not windows:
        return out

    with open(srv_log, "r", encoding="utf-8", errors="replace") as handle:
        lines = handle.readlines()

    pref_by_inf: dict[int, list[float]] = {}
    iod0_by_inf: dict[int, list[float]] = {}
    iod1_by_inf: dict[int, list[float]] = {}
    gap_by_inf: dict[int, list[float]] = {}
    diff_by_inf: dict[int, list[float]] = {}
    for inf in INFLIGHTS:
        pref_by_inf[inf] = []
        iod0_by_inf[inf] = []
        iod1_by_inf[inf] = []
        gap_by_inf[inf] = []
        diff_by_inf[inf] = []

    for idx in range(len(lines)):
        line = lines[idx]
        tm = RE_TS.search(line)
        if tm is None:
            continue
        ts = parse_ts(tm)
        matched_inf = None
        for inf, (t0, t1) in windows.items():
            if t0 - 2.0 <= ts <= t1 + 2.0:
                matched_inf = inf
                break
        if matched_inf is None:
            continue

        pm = RE_PREF.search(line)
        if pm is not None and int(pm.group(1)) >= 120:
            pref_by_inf[matched_inf].append(float(pm.group(3)))
            continue

        hm = RE_H2D.search(line)
        if hm is not None and int(hm.group(1)) >= 120:
            dsa_ms = float(hm.group(5))
            tot_ms = float(hm.group(6))
            gap_ms = float(hm.group(8))
            wq_name = hm.group(10)
            if wq_name in IOD0_WQS:
                iod0_by_inf[matched_inf].append(dsa_ms)
            else:
                iod1_by_inf[matched_inf].append(dsa_ms)
            gap_by_inf[matched_inf].append(gap_ms)

            end_j = idx + 4
            if end_j > len(lines):
                end_j = len(lines)
            for j in range(idx + 1, end_j):
                rm = RE_RET.search(lines[j])
                if rm is not None and int(rm.group(1)) >= 30000:
                    diff = float(rm.group(2)) * 1000.0 - tot_ms
                    if -5.0 <= diff <= 200.0:
                        diff_by_inf[matched_inf].append(diff)
                    break

    for inf in out:
        out[inf]["pref_med"] = median_or_nan(pref_by_inf[inf])
        out[inf]["pref_p95"] = p95_or_nan(pref_by_inf[inf])
        out[inf]["iod0_dsa_med"] = median_or_nan(iod0_by_inf[inf])
        out[inf]["iod1_dsa_med"] = median_or_nan(iod1_by_inf[inf])
        out[inf]["gap_med"] = median_or_nan(gap_by_inf[inf])
        out[inf]["gap_mean"] = mean_or_nan(gap_by_inf[inf])
        out[inf]["gap_p95"] = p95_or_nan(gap_by_inf[inf])
        out[inf]["ret_minus_h2d_med"] = median_or_nan(diff_by_inf[inf])

    return out


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(f"Usage: {sys.argv[0]} <result_dir>")
    result_dir = sys.argv[1]

    all_metrics: dict[str, dict[int, dict[str, float]]] = {}
    for cfg, _, _ in CONFIG_ORDER:
        all_metrics[cfg] = load_cell_metrics(os.path.join(result_dir, cfg))

    print("*6000D，Qwen3-32B，TP8，32k输入，chunk 256，batch_layers=4，固定 DSA_WQS，thinking=on\n")
    header = "| concurrency（个） | 命中请求数（个） |"
    sep = "| --- | --- |"
    for cfg, _, _ in CONFIG_ORDER:
        header += f" `{cfg}` 平均 / P50（ms） |"
        sep += " --- |"
    print(header)
    print(sep)

    base_cfg = CONFIG_ORDER[0][0]
    for inf in INFLIGHTS:
        n_req = "N/A"
        if inf in all_metrics[base_cfg]:
            n_req = str(int(all_metrics[base_cfg][inf]["n_req"]))
        row = f"| {inf} | {n_req} |"
        base_mean = all_metrics[base_cfg].get(inf, {}).get("mean_ttft", float("nan"))
        for idx in range(len(CONFIG_ORDER)):
            cfg = CONFIG_ORDER[idx][0]
            m = all_metrics[cfg].get(inf)
            if m is None:
                row += " N/A |"
                continue
            cell = f"{fmt_ms(m['mean_ttft'])} / {fmt_ms(m['p50_ttft'])}"
            if idx > 0 and base_mean == base_mean and base_mean > 0:
                pct = (m["mean_ttft"] - base_mean) / base_mean * 100.0
                cell += f"（{pct:+.1f}%）"
            row += f" {cell} |"
        print(row)

    print("\n### 服务端逐组件拆解（2×2 单变量消融）\n")
    print(
        "| 实验组 | L1 池 | 线程绑核 | concurrency（个） | wave1 均 TTFT（ms） | later 均 TTFT（ms） | "
        "Prefetch 中位/P95（ms） | IOD0 DSA 中位（ms） | IOD1 DSA 中位（ms） | "
        "批间 Python gap 中位/均值/P95（ms） | Retrieved-H2D 中位（ms） | 墙钟（s） |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for cfg, l1_desc, pin_desc in CONFIG_ORDER:
        for inf in INFLIGHTS:
            m = all_metrics[cfg].get(inf)
            if m is None:
                continue
            print(
                f"| `{cfg}` | {l1_desc} | `{pin_desc}` | {inf} | "
                f"{fmt_ms(m['w1_mean'])} | {fmt_ms(m['later_mean'])} | "
                f"{fmt_ms(m['pref_med'])} / {fmt_ms(m['pref_p95'])} | "
                f"{fmt_ms(m['iod0_dsa_med'])} | {fmt_ms(m['iod1_dsa_med'])} | "
                f"{fmt_ms(m['gap_med'])} / {fmt_ms(m['gap_mean'])} / {fmt_ms(m['gap_p95'])} | "
                f"{fmt_ms(m['ret_minus_h2d_med'])} | {m['wall_s']:.1f} |"
            )

    print("\n### 现场 `/proc/<pid>/numa_maps` 与 DSA 队列核验摘要\n")
    for cfg, _, _ in CONFIG_ORDER:
        vpath = os.path.join(result_dir, cfg, "numa_verify.txt")
        print(f"#### `{cfg}`")
        if os.path.isfile(vpath):
            with open(vpath, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read().strip()
            print("```text")
            print(text if text else "(empty)")
            print("```")
        else:
            print("(missing numa_verify.txt)")


if __name__ == "__main__":
    main()
