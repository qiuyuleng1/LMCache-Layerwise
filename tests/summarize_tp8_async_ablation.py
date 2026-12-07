#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Summarize TP=8 32k Step 1 / Step 1+2 / Step 1+2+3 ablation benchmark against baselines."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import datetime
import os
import re
import sys

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
TS_RE = re.compile(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3})\]")
WAIT_RE = re.compile(
    r"layerwise-wait: (\d+) call\(s\), (\d+) stream wait\(s\), "
    r"(\d+) blocked for ([0-9.]+) ms, total ([0-9.]+) ms"
)
EARLY_RE = re.compile(r"layerwise-early-promote: req=(\S+) layers=(\d+)")
DSA_H2D_ANY_RE = re.compile(
    r"layerwise-dsa\[group \d+\] H2D: (\d+) chunk\(s\), (\d+) batch\(es\), "
    r"(\d+) desc\(s\),.*?dsa=([0-9.]+) ms, total=([0-9.]+) ms.*?\(wq=(wq\d+\.\d+)"
)
METRIC_QUERIES_RE = re.compile(
    r"^vllm:external_prefix_cache_queries_total\{[^}]*\}\s+([0-9.eE+-]+)"
)
METRIC_HITS_RE = re.compile(
    r"^vllm:external_prefix_cache_hits_total\{[^}]*\}\s+([0-9.eE+-]+)"
)

INFLIGHTS = [1, 8, 16, 32, 48]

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
        "step0-sync-switch-paired",
        "/home/pese/qiuyu/lmcache-upstream/layerwise-image/bench-results/"
        "20261202-094850-qwen3-32b-tp8-32k-dual-l1-switch-ablation/"
        "lmcache-layerwise-dsa-b4-dual-l1-switch-paired",
    ),
]

NEW_CONFIGS = [
    "lmcache-layerwise-dsa-b4-step1-wait-all",
    "lmcache-layerwise-dsa-b4-step2-early-promote",
    "lmcache-layerwise-dsa-b4-step3-priority-queue",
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
    return CsvStats(
        ok_count=len(ttfts_ms),
        total_count=total_rows,
        mean_ms=sum(ttfts_ms) / len(ttfts_ms),
        p50_ms=percentile(ttfts_ms, 50.0),
        p95_ms=percentile(ttfts_ms, 95.0),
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


def summarize_vllm_window(
    log_path: str, start_epoch: float, end_epoch: float
) -> tuple[int, int, int, int]:
    wait_64 = 0
    wait_0 = 0
    early_promotes = 0
    stream_waits = 0
    if not os.path.isfile(log_path):
        return wait_64, wait_0, early_promotes, stream_waits
    with open(log_path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if "layerwise-" not in line:
                continue
            ts = parse_log_epoch_utc(line)
            if ts is None or ts < start_epoch - 0.5 or ts > end_epoch + 1.0:
                continue
            clean = ANSI_RE.sub("", line)
            if EARLY_RE.search(clean) is not None:
                early_promotes += 1
                continue
            wm = WAIT_RE.search(clean)
            if wm is not None:
                calls = int(wm.group(1))
                stream_waits += int(wm.group(2))
                if calls == 64:
                    wait_64 += 1
                elif calls == 0:
                    wait_0 += 1
    return wait_64, wait_0, early_promotes, stream_waits


def format_pct(val: float, base: float | None) -> str:
    if base is None or base <= 0.0:
        return ""
    pct = (val - base) / base * 100.0
    sign = "+" if pct >= 0 else ""
    return f" ({sign}{pct:.1f}%)"


def discover_new_configs(result_dir: str) -> list[str]:
    candidates: list[tuple[int, str]] = []
    if not os.path.isdir(result_dir):
        return list(NEW_CONFIGS)
    for name in sorted(os.listdir(result_dir)):
        full = os.path.join(result_dir, name)
        if not os.path.isdir(full) or not name.startswith("lmcache-layerwise-dsa-"):
            continue
        if "step1" in name:
            order = 1
        elif "step2" in name:
            order = 2
        elif "step3" in name:
            order = 3
        else:
            order = 9
        candidates.append((order, name))
    if not candidates:
        return list(NEW_CONFIGS)
    candidates.sort()
    discovered: list[str] = []
    for _order, name in candidates:
        discovered.append(name)
    return discovered


def main() -> int:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <result_dir>", file=sys.stderr)
        return 2
    result_dir = sys.argv[1]
    new_configs = discover_new_configs(result_dir)

    all_entries: list[tuple[str, str]] = list(HISTORICAL_BASELINES)
    for cfg in new_configs:
        all_entries.append((cfg, os.path.join(result_dir, cfg)))

    stats_map: dict[str, dict[int, CsvStats | None]] = {}
    for label, path in all_entries:
        per_inf: dict[int, CsvStats | None] = {}
        for inf in INFLIGHTS:
            csv_path = os.path.join(path, f"inflight{inf}", "bench_results.csv")
            per_inf[inf] = load_csv_stats(csv_path)
        stats_map[label] = per_inf

    kernel_stats = stats_map["lmcache-perchunk-kernel"]
    step0_stats = stats_map["step0-sync-switch-paired"]

    print(
        "*8x RTX 6000D (h8263-6000d), Qwen3-32B, TP=8, input=32000 tokens "
        "(long-doc-qa, seed=42)*\n"
    )
    print("## 1. Mean / P50 TTFT (ms) vs lmcache-perchunk-kernel\n")
    header = (
        "| 配置名称 | 并发 1（24 个命中请求）平均 / P50（ms） "
        "| 并发 8（48 个命中请求）平均 / P50（ms） "
        "| 并发 16（48 个命中请求）平均 / P50（ms） "
        "| 并发 32（72 个命中请求）平均 / P50（ms） "
        "| 并发 48（96 个命中请求）平均 / P50（ms） |"
    )
    sep = "| --- | --- | --- | --- | --- | --- |"
    print(header)
    print(sep)
    for label, _path in all_entries:
        cells = [label]
        for inf in INFLIGHTS:
            st = stats_map[label][inf]
            if st is None or st.ok_count == 0:
                cells.append("MISSING")
                continue
            base_st = kernel_stats[inf]
            base_mean = None if base_st is None else base_st.mean_ms
            pct_str = "" if label == "lmcache-perchunk-kernel" else format_pct(st.mean_ms, base_mean)
            cells.append(f"{st.mean_ms:.2f} / {st.p50_ms:.2f}{pct_str}")
        print("| " + " | ".join(cells) + " |")

    print("\n## 2. Step-by-Step Delta vs Step 0 Sync Baseline (step0-sync-switch-paired)\n")
    print(header)
    print(sep)
    for label in ["step0-sync-switch-paired"] + new_configs:
        cells = [label]
        for inf in INFLIGHTS:
            st = stats_map[label][inf]
            if st is None or st.ok_count == 0:
                cells.append("MISSING")
                continue
            base_st = step0_stats[inf]
            base_mean = None if base_st is None else base_st.mean_ms
            pct_str = "" if label == "step0-sync-switch-paired" else format_pct(st.mean_ms, base_mean)
            cells.append(f"{st.mean_ms:.2f} / {st.p50_ms:.2f}{pct_str}")
        print("| " + " | ".join(cells) + " |")

    print("\n## 3. Per-Config Execution Health & Mode Evidence\n")
    print("| Config | c | ok/total | hit_rate (%) | early_promotes | wait_64 | wait_0 | stream_waits |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for cfg in new_configs:
        cfg_dir = os.path.join(result_dir, cfg)
        vllm_log = os.path.join(cfg_dir, "vllm.log")
        prev_metrics = load_metric_counters(os.path.join(cfg_dir, "metrics-before-bench.txt"))
        for inf in INFLIGHTS:
            st = stats_map[cfg][inf]
            cur_metrics = load_metric_counters(
                os.path.join(cfg_dir, f"metrics-after-inflight{inf}.txt")
            )
            hit_rate_str = "n/a"
            if prev_metrics is not None and cur_metrics is not None:
                dq = cur_metrics[0] - prev_metrics[0]
                dh = cur_metrics[1] - prev_metrics[1]
                if dq > 0:
                    hit_rate_str = f"{dh / dq * 100.0:.2f}"
            prev_metrics = cur_metrics
            if st is None:
                print(f"| {cfg} | {inf} | MISSING | {hit_rate_str} | 0 | 0 | 0 | 0 |")
                continue
            w64, w0, ep, sw = summarize_vllm_window(vllm_log, st.start_ts, st.end_ts)
            print(
                f"| {cfg} | {inf} | {st.ok_count}/{st.total_count} | "
                f"{hit_rate_str} | {ep} | {w64} | {w0} | {sw} |"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
