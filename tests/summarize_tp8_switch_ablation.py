#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Summarize TP=8 32k Dual-L1 + PCIe-Switch ablation benchmark against historical baselines."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import datetime
import os
import re
import statistics
import sys

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
TS_RE = re.compile(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3})\]")
DSA_H2D_RE = re.compile(
    r"layerwise-dsa\[group \d+\] H2D: (\d+) chunk\(s\), (\d+) batch\(es\), "
    r"(\d+) desc\(s\), sync=([0-9.]+) ms, dsa=([0-9.]+) ms, total=([0-9.]+) ms, "
    r"inter-batch-python-gap: count=(\d+) sum=([0-9.]+) ms max=([0-9.]+) ms "
    r"\(wq=(wq\d+\.\d+)"
)
DSA_D2H_RE = re.compile(
    r"layerwise-dsa\[group \d+\] D2H: (\d+) chunk\(s\), (\d+) desc\(s\), "
    r"sync=([0-9.]+) ms, dsa=([0-9.]+) ms, total=([0-9.]+) ms \(wq=(wq\d+\.\d+)\)"
)
WQ_ASSIGN_RE = re.compile(r"Assigned DSA WQ (wq\d+\.\d+) to (cuda:\d+)")
WAIT_RE = re.compile(
    r"layerwise-wait: (\d+) call\(s\), (\d+) stream wait\(s\), "
    r"(\d+) blocked for ([0-9.]+) ms, total ([0-9.]+) ms"
)
METRIC_QUERIES_RE = re.compile(
    r"^vllm:external_prefix_cache_queries_total\{[^}]*\}\s+([0-9.eE+-]+)"
)
METRIC_HITS_RE = re.compile(
    r"^vllm:external_prefix_cache_hits_total\{[^}]*\}\s+([0-9.eE+-]+)"
)

INFLIGHTS = [1, 8, 16, 32, 48]
WQ_ORDER = ["wq0.0", "wq2.0", "wq4.0", "wq6.0", "wq8.0", "wq10.0", "wq12.0", "wq14.0"]
BYTES_PER_CHUNK_TP8_QWEN3_32B = 64 * 2 * 1 * 128 * 2 * 256

HISTORICAL_BASELINES = [
    (
        "lmcache-perchunk-kernel",
        "/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/"
        "20261127-024024-qwen3-32b-tp8-32k-kernel-b1/lmcache-perchunk-kernel",
    ),
    (
        "kvshrink-nozip-dsa",
        "/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/"
        "20261126-093835-qwen3-32b-tp8-32k-layerwise-memcpy/kvshrink-nozip-dsa",
    ),
    (
        "lmcache-layerwise-dsa-b4-unpinned",
        "/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/"
        "20261202-034151-qwen3-32b-tp8-32k-dsa-numa/lmcache-layerwise-dsa-b4-unpinned",
    ),
    (
        "lmcache-layerwise-dsa-b4-numa",
        "/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/"
        "20261202-034151-qwen3-32b-tp8-32k-dsa-numa/lmcache-layerwise-dsa-b4-numa",
    ),
]

NEW_CONFIGS = [
    "lmcache-layerwise-dsa-b4-dual-l1-switch-balanced",
    "lmcache-layerwise-dsa-b4-dual-l1-switch-paired",
]


@dataclass(frozen=True)
class CsvStats:
    ok_count: int
    total_count: int
    mean_ms: float
    p50_ms: float
    p95_ms: float
    start_ts: float
    end_ts: float


@dataclass(frozen=True)
class DsaWindowStats:
    dsa_ms_list: list[float]
    bw_gbps_list: list[float]
    gap_ms_list: list[float]


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    index = (len(ordered) - 1) * pct / 100.0
    lower = int(index)
    upper = lower + 1
    if upper >= len(ordered):
        upper = len(ordered) - 1
    fraction = index - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def parse_log_epoch_utc(line: str) -> float | None:
    clean = ANSI_RE.sub("", line)
    match = TS_RE.search(clean)
    if match is None:
        return None
    dt = datetime.datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
    dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp() + int(match.group(2)) / 1000.0


def load_csv_stats(csv_path: str) -> CsvStats | None:
    if not os.path.isfile(csv_path):
        return None
    ttfts_ms: list[float] = []
    submit_times: list[float] = []
    finish_times: list[float] = []
    total_rows = 0
    with open(csv_path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            total_rows += 1
            if row.get("successful") == "True":
                ttfts_ms.append(float(row["ttft"]) * 1000.0)
                submit_times.append(float(row["submit_time"]))
                finish_times.append(float(row["finish_time"]))
    if not ttfts_ms:
        return CsvStats(0, total_rows, 0.0, 0.0, 0.0, 0.0, 0.0)
    mean_ttft = sum(ttfts_ms) / len(ttfts_ms)
    p50_ttft = percentile(ttfts_ms, 50.0)
    p95_ttft = percentile(ttfts_ms, 95.0)
    return CsvStats(
        ok_count=len(ttfts_ms),
        total_count=total_rows,
        mean_ms=mean_ttft,
        p50_ms=p50_ttft,
        p95_ms=p95_ttft,
        start_ts=min(submit_times),
        end_ts=max(finish_times),
    )


def load_metric_counters(metrics_path: str) -> tuple[float, float] | None:
    if not os.path.isfile(metrics_path):
        return None
    queries: float | None = None
    hits: float | None = None
    with open(metrics_path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            m_q = METRIC_QUERIES_RE.match(line)
            if m_q is not None:
                queries = float(m_q.group(1))
                continue
            m_h = METRIC_HITS_RE.match(line)
            if m_h is not None:
                hits = float(m_h.group(1))
    if queries is None or hits is None:
        return None
    return queries, hits


def parse_dsa_server_window(
    log_path: str, start_epoch: float, end_epoch: float
) -> DsaWindowStats:
    dsa_ms_list: list[float] = []
    bw_gbps_list: list[float] = []
    gap_ms_list: list[float] = []
    if not os.path.isfile(log_path):
        return DsaWindowStats(dsa_ms_list, bw_gbps_list, gap_ms_list)
    with open(log_path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if "layerwise-dsa[" not in line or " H2D:" not in line:
                continue
            ts = parse_log_epoch_utc(line)
            if ts is None or ts < start_epoch - 0.1 or ts > end_epoch + 0.5:
                continue
            clean = ANSI_RE.sub("", line)
            match = DSA_H2D_RE.search(clean)
            if match is None:
                continue
            chunks = int(match.group(1))
            dsa_ms = float(match.group(5))
            gap_sum_ms = float(match.group(8))
            dsa_ms_list.append(dsa_ms)
            gap_ms_list.append(gap_sum_ms)
            if dsa_ms > 0.0:
                bytes_total = chunks * BYTES_PER_CHUNK_TP8_QWEN3_32B
                bw_gbps_list.append((bytes_total / 1e9) / (dsa_ms / 1e3))
    return DsaWindowStats(dsa_ms_list, bw_gbps_list, gap_ms_list)


def parse_vllm_wait_window(
    log_path: str, start_epoch: float, end_epoch: float
) -> tuple[list[float], int]:
    blocked_ms_list: list[float] = []
    total_stream_waits = 0
    if not os.path.isfile(log_path):
        return blocked_ms_list, total_stream_waits
    with open(log_path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if "layerwise-wait:" not in line:
                continue
            ts = parse_log_epoch_utc(line)
            if ts is None or ts < start_epoch - 0.1 or ts > end_epoch + 0.5:
                continue
            clean = ANSI_RE.sub("", line)
            match = WAIT_RE.search(clean)
            if match is None:
                continue
            total_stream_waits += int(match.group(2))
            blocked_ms_list.append(float(match.group(4)))
    return blocked_ms_list, total_stream_waits


def parse_per_wq_summary(
    log_path: str,
) -> tuple[dict[str, str], dict[str, list[float]], dict[str, list[float]], dict[str, list[float]]]:
    wq_to_gpu: dict[str, str] = {}
    h2d_by_wq: dict[str, list[float]] = {}
    gap_by_wq: dict[str, list[float]] = {}
    d2h_by_wq: dict[str, list[float]] = {}
    for wq_name in WQ_ORDER:
        h2d_by_wq[wq_name] = []
        gap_by_wq[wq_name] = []
        d2h_by_wq[wq_name] = []
    if not os.path.isfile(log_path):
        return wq_to_gpu, h2d_by_wq, gap_by_wq, d2h_by_wq

    with open(log_path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            clean = ANSI_RE.sub("", line)
            m_assign = WQ_ASSIGN_RE.search(clean)
            if m_assign is not None:
                wq_to_gpu[m_assign.group(1)] = m_assign.group(2)
                continue
            if "layerwise-dsa[" not in clean:
                continue
            m_h2d = DSA_H2D_RE.search(clean)
            if m_h2d is not None:
                chunks = int(m_h2d.group(1))
                wq_name = m_h2d.group(10)
                if chunks >= 120 and wq_name in h2d_by_wq:
                    h2d_by_wq[wq_name].append(float(m_h2d.group(5)))
                    gap_by_wq[wq_name].append(float(m_h2d.group(8)))
                continue
            m_d2h = DSA_D2H_RE.search(clean)
            if m_d2h is not None:
                chunks = int(m_d2h.group(1))
                wq_name = m_d2h.group(6)
                if chunks >= 30 and wq_name in d2h_by_wq:
                    d2h_by_wq[wq_name].append(float(m_d2h.group(4)))
    return wq_to_gpu, h2d_by_wq, gap_by_wq, d2h_by_wq


def format_median(values: list[float]) -> str:
    if not values:
        return "无记录"
    return f"{statistics.median(values):.2f}"


def main() -> None:
    if len(sys.argv) < 2:
        sys.stderr.write("Usage: summarize_tp8_switch_ablation.py <result_dir>\n")
        sys.exit(2)
    result_dir = sys.argv[1]

    columns: list[tuple[str, str]] = []
    for name, path in HISTORICAL_BASELINES:
        if os.path.isdir(path):
            columns.append((name, path))
    present_new: list[tuple[str, str]] = []
    for name in NEW_CONFIGS:
        cell = os.path.join(result_dir, name)
        if os.path.isdir(cell):
            columns.append((name, cell))
            present_new.append((name, cell))

    stats_by_col: dict[str, dict[int, CsvStats | None]] = {}
    for name, cell in columns:
        per_inflight: dict[int, CsvStats | None] = {}
        for inflight in INFLIGHTS:
            csv_path = os.path.join(cell, f"inflight{inflight}", "bench_results.csv")
            per_inflight[inflight] = load_csv_stats(csv_path)
        stats_by_col[name] = per_inflight

    print("*6000D，Qwen3-32B，TP8，32k输入，chunk 256，thinking=on")
    print()

    headers = ["concurrency（个）", "命中请求数（个）"]
    for name, _ in columns:
        headers.append(f"`{name}` 平均 / P50（ms）")
    print("| " + " | ".join(headers) + " |")
    print("| " + " | ".join(["---"] * len(headers)) + " |")

    baseline_name = columns[0][0] if columns else ""
    for inflight in INFLIGHTS:
        base_stats = stats_by_col.get(baseline_name, {}).get(inflight)
        base_mean = (
            base_stats.mean_ms
            if base_stats is not None and base_stats.ok_count > 0
            else None
        )

        best_mean: float | None = None
        req_count_str = "缺失"
        for name, _ in columns:
            st = stats_by_col[name].get(inflight)
            if st is None or st.ok_count <= 0:
                continue
            if req_count_str == "缺失":
                if st.ok_count == st.total_count:
                    req_count_str = str(st.ok_count)
                else:
                    req_count_str = f"{st.ok_count}/{st.total_count}"
            if best_mean is None or st.mean_ms < best_mean:
                best_mean = st.mean_ms

        row = [str(inflight), req_count_str]
        for name, _ in columns:
            st = stats_by_col[name].get(inflight)
            if st is None or st.ok_count <= 0:
                row.append("缺失")
                continue
            cell_text = f"{st.mean_ms:,.2f} / {st.p50_ms:,.2f}"
            if name != baseline_name and base_mean is not None and base_mean > 0.0:
                pct = (st.mean_ms - base_mean) / base_mean * 100.0
                sign = "+" if pct >= 0.0 else ""
                cell_text = f"{cell_text}（{sign}{pct:.1f}%）"
            if best_mean is not None and abs(st.mean_ms - best_mean) < 1e-9:
                cell_text = f"**{cell_text}**"
            row.append(cell_text)
        print("| " + " | ".join(row) + " |")

    if not present_new:
        return

    print()
    print("### 本次两条配置服务端搬运与命中核查")
    print()
    detail_headers = [
        "配置",
        "concurrency（个）",
        "成功/总请求数（个）",
        "本档外部缓存命中 / 查询 token",
        "P95 TTFT（ms）",
        "DSA H2D 中位耗时（ms）",
        "估算单卡 H2D 带宽中位（GB/s）",
        "批间 Python 间隔合计中位（ms）",
        "vLLM 等层阻塞中位（ms）",
        "vLLM stream wait 总次数",
    ]
    print("| " + " | ".join(detail_headers) + " |")
    print("| " + " | ".join(["---"] * len(detail_headers)) + " |")

    for name, cell in present_new:
        server_log = os.path.join(cell, "lmcache_server.log")
        vllm_log = os.path.join(cell, "vllm.log")
        prev_metrics = load_metric_counters(
            os.path.join(cell, "metrics-before-bench.txt")
        )
        if prev_metrics is None:
            prev_queries = 0.0
            prev_hits = 0.0
        else:
            prev_queries, prev_hits = prev_metrics

        for inflight in INFLIGHTS:
            st = stats_by_col[name].get(inflight)
            cur_metrics = load_metric_counters(
                os.path.join(cell, f"metrics-after-inflight{inflight}.txt")
            )
            if cur_metrics is not None:
                delta_q = cur_metrics[0] - prev_queries
                delta_h = cur_metrics[1] - prev_hits
                hit_str = f"{int(round(delta_h)):,} / {int(round(delta_q)):,}"
                prev_queries, prev_hits = cur_metrics
            else:
                hit_str = "缺失"

            if st is None or st.ok_count <= 0:
                print(
                    f"| `{name}` | {inflight} | 缺失 | {hit_str} |  |  |  |  |  |  |"
                )
                continue

            dsa_win = parse_dsa_server_window(server_log, st.start_ts, st.end_ts)
            wait_vals, stream_waits = parse_vllm_wait_window(
                vllm_log, st.start_ts, st.end_ts
            )
            detail_row = [
                f"`{name}`",
                str(inflight),
                f"{st.ok_count}/{st.total_count}",
                hit_str,
                f"{st.p95_ms:,.2f}",
                format_median(dsa_win.dsa_ms_list),
                format_median(dsa_win.bw_gbps_list),
                format_median(dsa_win.gap_ms_list),
                format_median(wait_vals),
                str(stream_waits),
            ]
            print("| " + " | ".join(detail_row) + " |")

    print()
    print("### 逐 DSA 队列 H2D（32k）与 D2H（32-chunk）消融对比（Switch 1快1慢 vs KVShrink 顺序 2快/2慢）")
    print()
    wq_headers = [
        "配置",
        "Intel DSA 队列",
        "绑定 GPU",
        "32k H2D 样本数",
        "32k H2D 纯 DSA 中位（ms）",
        "32k H2D 批间 Python 间隔中位（ms）",
        "32-chunk D2H 样本数",
        "32-chunk D2H 纯 DSA 中位（ms）",
    ]
    print("| " + " | ".join(wq_headers) + " |")
    print("| " + " | ".join(["---"] * len(wq_headers)) + " |")
    for name, cell in present_new:
        server_log = os.path.join(cell, "lmcache_server.log")
        wq_to_gpu, h2d_by_wq, gap_by_wq, d2h_by_wq = parse_per_wq_summary(server_log)
        for wq_name in WQ_ORDER:
            row = [
                f"`{name}`",
                wq_name,
                wq_to_gpu.get(wq_name, "未知"),
                str(len(h2d_by_wq[wq_name])),
                format_median(h2d_by_wq[wq_name]),
                format_median(gap_by_wq[wq_name]),
                str(len(d2h_by_wq[wq_name])),
                format_median(d2h_by_wq[wq_name]),
            ]
            print("| " + " | ".join(row) + " |")


if __name__ == "__main__":
    main()
