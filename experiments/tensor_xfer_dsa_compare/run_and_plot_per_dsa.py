#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
import os
import re
import subprocess
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

REPO_ROOT = "/home/pese/qiuyu/intel-accel-for-llm-1119"
DEFAULT_FRAG_SIZES = "1K,4K,8K,16K,32K,64K,128K,256K,512K,1M,2M"

TP1_LINE_RE = re.compile(
    r"^(H2D|D2H)\s+(\d+)K\s+IAXL DSA\s+([0-9.]+)\s+([0-9.]+)\s+(PASS|FAIL)\s*$"
)
TP8_LINE_RE = re.compile(
    r"^(H2D|D2H)\s+(\d+)K\s+IAXL DSA\s+([0-9.]+)\s+([0-9.]+)\s+(PASS|FAIL)\s+\[([0-9.\s]+)\]\s*$"
)
RANK_WQ_RE = re.compile(r"Bound rank (\d+): IAXL_DSA_WQS=(\S+)")
RANK_GPU_RE = re.compile(r"Bound rank (\d+) to GPU (\d+)")


@dataclass(frozen=True)
class DsaDeviceMeta:
    wq_name: str
    dsa_name: str
    pci_bdf: str
    socket_id: int
    io_die_id: int
    tp1_gpu_id: int
    color: str
    marker: str


DSA_DEVICES = [
    DsaDeviceMeta("wq0.0", "dsa0", "00:01.0", 0, 0, 0, "#1f77b4", "o"),
    DsaDeviceMeta("wq2.0", "dsa2", "05:01.0", 0, 0, 0, "#4ea3d1", "s"),
    DsaDeviceMeta("wq4.0", "dsa4", "0a:01.0", 0, 1, 0, "#d62728", "^"),
    DsaDeviceMeta("wq6.0", "dsa6", "0f:01.0", 0, 1, 0, "#ff7f0e", "v"),
    DsaDeviceMeta("wq8.0", "dsa8", "80:01.0", 1, 0, 4, "#2ca02c", "D"),
    DsaDeviceMeta("wq10.0", "dsa10", "85:01.0", 1, 0, 4, "#17becf", "p"),
    DsaDeviceMeta("wq12.0", "dsa12", "8a:01.0", 1, 1, 4, "#c51b8a", "X"),
    DsaDeviceMeta("wq14.0", "dsa14", "8f:01.0", 1, 1, 4, "#8c564b", "P"),
]


def meta_by_wq_map() -> dict[str, DsaDeviceMeta]:
    mapping: dict[str, DsaDeviceMeta] = {}
    for meta in DSA_DEVICES:
        mapping[meta.wq_name] = meta
    return mapping


def parse_size_label(token: str) -> int:
    text = token.strip().upper()
    if text.endswith("B"):
        text = text[:-1]
    multiplier = 1
    if text.endswith("K"):
        multiplier = 1024
        text = text[:-1]
    elif text.endswith("M"):
        multiplier = 1024 * 1024
        text = text[:-1]
    size_bytes = int(float(text) * multiplier)
    if size_bytes <= 0:
        raise ValueError(f"Invalid fragment size: {token}")
    return size_bytes


def parse_size_list(spec: str) -> list[int]:
    sizes: list[int] = []
    for part in spec.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        sizes.append(parse_size_label(cleaned))
    if not sizes:
        raise ValueError(f"Empty fragment sizes: {spec}")
    return sizes


def format_size_bytes(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes // (1024 * 1024)}M"
    if size_bytes >= 1024:
        return f"{size_bytes // 1024}K"
    return f"{size_bytes}B"


def run_tp1_all_dsas(
    frag_sizes_spec: str,
    expected_sizes: list[int],
    output_dir: str,
) -> dict[str, dict[str, dict[int, float]]]:
    data: dict[str, dict[str, dict[int, float]]] = {"H2D": {}, "D2H": {}}
    raw_log_path = os.path.join(output_dir, "tp1_raw.log")
    csv_path = os.path.join(output_dir, "tp1_per_dsa.csv")

    csv_rows: list[list[str]] = []
    with open(raw_log_path, "w", encoding="utf-8") as log_handle:
        for meta in DSA_DEVICES:
            env = dict(os.environ)
            env["PYTHONPATH"] = REPO_ROOT
            env["CUDA_VISIBLE_DEVICES"] = str(meta.tp1_gpu_id)
            env["IAXL_DSA_GD_ENABLE"] = "1"
            env["IAXL_DSA_H2D_CROSSOVER_KB"] = "0"
            env["IAXL_DSA_D2H_CROSSOVER_KB"] = "0"
            env["IAXL_DSA_WQS"] = meta.wq_name

            cmd = [
                "numactl",
                f"--cpunodebind={meta.socket_id}",
                f"--membind={meta.socket_id}",
                "python3",
                os.path.join(REPO_ROOT, "benchmark/tensor_xfer/tensor_xfer_benchmark.py"),
                "--methods",
                "iaxl",
                "--frag-sizes",
                frag_sizes_spec,
                "--plot",
                "",
            ]
            header = (
                f"=== TP=1 {meta.dsa_name} ({meta.wq_name}, PCI {meta.pci_bdf}, "
                f"S{meta.socket_id} IO Die {meta.io_die_id}) -> GPU {meta.tp1_gpu_id} ==="
            )
            print(header, flush=True)
            log_handle.write(header + "\n")

            proc = subprocess.run(
                cmd,
                cwd=REPO_ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                check=False,
            )
            log_handle.write(proc.stdout)
            log_handle.write("\n")
            log_handle.flush()
            if proc.returncode != 0:
                raise RuntimeError(
                    f"TP=1 benchmark failed for {meta.wq_name} (rc={proc.returncode})"
                )

            data["H2D"][meta.wq_name] = {}
            data["D2H"][meta.wq_name] = {}
            for line in proc.stdout.splitlines():
                match = TP1_LINE_RE.match(line.strip())
                if match is None:
                    continue
                direction = match.group(1)
                frag_bytes = int(match.group(2)) * 1024
                elapsed_ms = float(match.group(3))
                gbps = float(match.group(4))
                status = match.group(5)
                if status != "PASS":
                    raise RuntimeError(
                        f"Validation FAIL in TP=1 {meta.wq_name} {direction} {frag_bytes}"
                    )
                data[direction][meta.wq_name][frag_bytes] = gbps
                csv_rows.append(
                    [
                        meta.dsa_name,
                        meta.wq_name,
                        meta.pci_bdf,
                        str(meta.socket_id),
                        str(meta.io_die_id),
                        str(meta.tp1_gpu_id),
                        direction,
                        str(frag_bytes),
                        f"{elapsed_ms:.3f}",
                        f"{gbps:.2f}",
                    ]
                )

            for direction in ("H2D", "D2H"):
                got_count = len(data[direction][meta.wq_name])
                if got_count != len(expected_sizes):
                    raise RuntimeError(
                        f"TP=1 {meta.wq_name} {direction}: expected "
                        f"{len(expected_sizes)} points, got {got_count}"
                    )

    with open(csv_path, "w", newline="", encoding="utf-8") as csv_handle:
        writer = csv.writer(csv_handle)
        writer.writerow(
            [
                "dsa_name",
                "wq_name",
                "pci_bdf",
                "socket_id",
                "io_die_id",
                "gpu_id",
                "direction",
                "frag_bytes",
                "ms",
                "gbps",
            ]
        )
        for row in csv_rows:
            writer.writerow(row)

    return data


def run_tp8_all_ranks(
    frag_sizes_spec: str,
    expected_sizes: list[int],
    output_dir: str,
) -> tuple[dict[str, dict[int, dict[int, float]]], dict[int, str], dict[int, int]]:
    data: dict[str, dict[int, dict[int, float]]] = {"H2D": {}, "D2H": {}}
    for rank in range(8):
        data["H2D"][rank] = {}
        data["D2H"][rank] = {}

    raw_log_path = os.path.join(output_dir, "tp8_raw.log")
    csv_path = os.path.join(output_dir, "tp8_per_rank_dsa.csv")

    env = dict(os.environ)
    env["PYTHONPATH"] = REPO_ROOT
    cmd = [
        "bash",
        os.path.join(REPO_ROOT, "benchmark/tensor_xfer/tensor_xfer_benchmark.sh"),
        "--ranks",
        "8",
        "--methods",
        "iaxl",
        "--frag-sizes",
        frag_sizes_spec,
        "--plot",
        "",
    ]
    print("=== TP=8 concurrent tensor_xfer_benchmark.sh --ranks 8 ===", flush=True)
    proc = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    with open(raw_log_path, "w", encoding="utf-8") as log_handle:
        log_handle.write(proc.stdout)
    if proc.returncode != 0:
        raise RuntimeError(f"TP=8 benchmark failed (rc={proc.returncode})")

    rank_to_wq: dict[int, str] = {}
    rank_to_gpu: dict[int, int] = {}
    for line in proc.stdout.splitlines():
        m_wq = RANK_WQ_RE.search(line)
        if m_wq is not None:
            rank_to_wq[int(m_wq.group(1))] = m_wq.group(2)
        m_gpu = RANK_GPU_RE.search(line)
        if m_gpu is not None:
            rank_to_gpu[int(m_gpu.group(1))] = int(m_gpu.group(2))
        m_res = TP8_LINE_RE.match(line.strip())
        if m_res is None:
            continue
        direction = m_res.group(1)
        frag_bytes = int(m_res.group(2)) * 1024
        status = m_res.group(5)
        if status != "PASS":
            raise RuntimeError(
                f"Validation FAIL in TP=8 {direction} {frag_bytes}"
            )
        rank_values_text = m_res.group(6).split()
        if len(rank_values_text) != 8:
            raise RuntimeError(
                f"Expected 8 rank values in TP=8 line, got {len(rank_values_text)}: {line}"
            )
        for rank in range(8):
            data[direction][rank][frag_bytes] = float(rank_values_text[rank])

    if len(rank_to_wq) != 8 or len(rank_to_gpu) != 8:
        raise RuntimeError(
            f"Failed to parse rank mappings: rank_to_wq={rank_to_wq}, rank_to_gpu={rank_to_gpu}"
        )
    for direction in ("H2D", "D2H"):
        for rank in range(8):
            if len(data[direction][rank]) != len(expected_sizes):
                raise RuntimeError(
                    f"TP=8 {direction} rank {rank}: expected {len(expected_sizes)} points, "
                    f"got {len(data[direction][rank])}"
                )

    meta_by_wq = meta_by_wq_map()
    with open(csv_path, "w", newline="", encoding="utf-8") as csv_handle:
        writer = csv.writer(csv_handle)
        writer.writerow(
            [
                "rank",
                "gpu_id",
                "dsa_name",
                "wq_name",
                "pci_bdf",
                "socket_id",
                "io_die_id",
                "direction",
                "frag_bytes",
                "gbps",
            ]
        )
        for direction in ("H2D", "D2H"):
            for frag_bytes in expected_sizes:
                for rank in range(8):
                    wq_name = rank_to_wq[rank]
                    meta = meta_by_wq[wq_name]
                    writer.writerow(
                        [
                            str(rank),
                            str(rank_to_gpu[rank]),
                            meta.dsa_name,
                            wq_name,
                            meta.pci_bdf,
                            str(meta.socket_id),
                            str(meta.io_die_id),
                            direction,
                            str(frag_bytes),
                            f"{data[direction][rank][frag_bytes]:.2f}",
                        ]
                    )

    return data, rank_to_wq, rank_to_gpu


def plot_tp1_per_dsa(
    data: dict[str, dict[str, dict[int, float]]],
    frag_sizes: list[int],
    output_path: str,
) -> None:
    figure, axes = plt.subplots(2, 1, figsize=(11.5, 9.2), sharex=False)
    xtick_labels: list[str] = []
    for size_bytes in frag_sizes:
        xtick_labels.append(format_size_bytes(size_bytes))

    for axis_idx, direction in enumerate(("H2D", "D2H")):
        axis = axes[axis_idx]
        for meta in DSA_DEVICES:
            y_vals: list[float] = []
            for size_bytes in frag_sizes:
                y_vals.append(data[direction][meta.wq_name][size_bytes])
            line_style = "-" if meta.io_die_id == 0 else "--"
            line_width = 2.0 if meta.io_die_id == 0 else 2.2
            label = (
                f"{meta.dsa_name} ({meta.wq_name}, S{meta.socket_id} "
                f"IO Die {meta.io_die_id}, GPU{meta.tp1_gpu_id})"
            )
            axis.plot(
                frag_sizes,
                y_vals,
                linestyle=line_style,
                linewidth=line_width,
                marker=meta.marker,
                markersize=5.5,
                color=meta.color,
                label=label,
            )

        axis.axvspan(4096, 65536, color="gold", alpha=0.14, label="KV <= 64K")
        axis.set_xscale("log", base=2)
        axis.set_xticks(frag_sizes)
        axis.set_xticklabels(xtick_labels, rotation=45)
        axis.set_xlabel("Fragment size (bytes)")
        axis.set_ylabel("Bandwidth (GB/s)")
        axis.set_ylim(bottom=0, top=52 if direction == "H2D" else 46)
        axis.grid(True, which="both", linestyle=":", alpha=0.55)

        if direction == "H2D":
            axis.set_title(
                "H2D (Host DDR -> GPU BAR1): IO Die 0 DSAs (solid) vs IO Die 1 DSAs (dashed)",
                fontsize=11.5,
                fontweight="bold",
            )
            if 8192 in frag_sizes:
                die0_8k: list[float] = []
                die1_8k: list[float] = []
                for meta in DSA_DEVICES:
                    val = data["H2D"][meta.wq_name][8192]
                    if meta.io_die_id == 0:
                        die0_8k.append(val)
                    else:
                        die1_8k.append(val)
                axis.annotate(
                    f"8K IO Die 0 (same die as GPUs):\n{min(die0_8k):.1f} - {max(die0_8k):.1f} GB/s",
                    xy=(8192, max(die0_8k)),
                    xytext=(1150, 41.0),
                    fontsize=9,
                    bbox={"boxstyle": "round,pad=0.32", "fc": "#eef6fc", "ec": "#1f77b4"},
                    arrowprops={"arrowstyle": "->", "color": "#1f77b4", "lw": 1.3},
                )
                axis.annotate(
                    f"8K IO Die 1 (cross IO Die):\n{min(die1_8k):.1f} - {max(die1_8k):.1f} GB/s",
                    xy=(8192, min(die1_8k)),
                    xytext=(48000, 19.5),
                    fontsize=9,
                    bbox={"boxstyle": "round,pad=0.32", "fc": "#fdeeee", "ec": "#d62728"},
                    arrowprops={"arrowstyle": "->", "color": "#d62728", "lw": 1.3},
                )
        else:
            axis.set_title(
                "D2H (GPU BAR1 -> Host DDR): all 8 DSAs perform nearly identically",
                fontsize=11.5,
                fontweight="bold",
            )

        axis.legend(fontsize=8.0, ncol=2, loc="lower right", framealpha=0.94)

    figure.suptitle(
        "h8263-6000d (2x Xeon 6767P, RTX 6000D) — TP=1 Per-DSA Bandwidth (IAXL tensor_xfer_benchmark.py)\n"
        "All 8 GPUs sit on IO Die 0 (buses 35/45, b5/c5); dsa4/6/12/14 sit on IO Die 1",
        fontsize=12.5,
        fontweight="bold",
    )
    figure.tight_layout(rect=(0, 0, 1, 0.94))
    figure.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(figure)
    print(f"Saved TP=1 plot: {output_path}", flush=True)


def plot_tp8_per_rank_dsa(
    data: dict[str, dict[int, dict[int, float]]],
    rank_to_wq: dict[int, str],
    rank_to_gpu: dict[int, int],
    frag_sizes: list[int],
    output_path: str,
) -> None:
    meta_by_wq = meta_by_wq_map()
    figure, axes = plt.subplots(2, 1, figsize=(11.5, 9.2), sharex=False)
    xtick_labels: list[str] = []
    for size_bytes in frag_sizes:
        xtick_labels.append(format_size_bytes(size_bytes))

    for axis_idx, direction in enumerate(("H2D", "D2H")):
        axis = axes[axis_idx]
        for rank in range(8):
            wq_name = rank_to_wq[rank]
            gpu_id = rank_to_gpu[rank]
            meta = meta_by_wq[wq_name]
            y_vals: list[float] = []
            for size_bytes in frag_sizes:
                y_vals.append(data[direction][rank][size_bytes])
            line_style = "-" if meta.io_die_id == 0 else "--"
            line_width = 2.0 if meta.io_die_id == 0 else 2.2
            label = (
                f"rank{rank}: GPU{gpu_id} + {meta.dsa_name} ({wq_name}, "
                f"S{meta.socket_id} IO Die {meta.io_die_id})"
            )
            axis.plot(
                frag_sizes,
                y_vals,
                linestyle=line_style,
                linewidth=line_width,
                marker=meta.marker,
                markersize=5.5,
                color=meta.color,
                label=label,
            )

        axis.axvspan(4096, 65536, color="gold", alpha=0.14, label="KV <= 64K")
        axis.set_xscale("log", base=2)
        axis.set_xticks(frag_sizes)
        axis.set_xticklabels(xtick_labels, rotation=45)
        axis.set_xlabel("Fragment size (bytes)")
        axis.set_ylabel("Per-rank Bandwidth (GB/s)")
        axis.set_ylim(bottom=0, top=29 if direction == "H2D" else 25)
        axis.grid(True, which="both", linestyle=":", alpha=0.55)

        if direction == "H2D":
            axis.set_title(
                "H2D Concurrent (8 Ranks): IO Die 1 DSAs drop at <= 8K; all 8 hit ~22 GB/s PCIe Switch 2:1 cap at >= 16K",
                fontsize=11.0,
                fontweight="bold",
            )
            if 8192 in frag_sizes:
                die0_8k: list[float] = []
                die1_8k: list[float] = []
                for rank in range(8):
                    meta = meta_by_wq[rank_to_wq[rank]]
                    val = data["H2D"][rank][8192]
                    if meta.io_die_id == 0:
                        die0_8k.append(val)
                    else:
                        die1_8k.append(val)
                axis.annotate(
                    f"8K IO Die 0 ranks (0,1,4,5):\n{min(die0_8k):.2f} - {max(die0_8k):.2f} GB/s",
                    xy=(8192, max(die0_8k)),
                    xytext=(1150, 23.2),
                    fontsize=9,
                    bbox={"boxstyle": "round,pad=0.32", "fc": "#eef6fc", "ec": "#1f77b4"},
                    arrowprops={"arrowstyle": "->", "color": "#1f77b4", "lw": 1.3},
                )
                axis.annotate(
                    f"8K IO Die 1 ranks (2,3,6,7):\n{min(die1_8k):.2f} - {max(die1_8k):.2f} GB/s",
                    xy=(8192, min(die1_8k)),
                    xytext=(36000, 14.2),
                    fontsize=9,
                    bbox={"boxstyle": "round,pad=0.32", "fc": "#fdeeee", "ec": "#d62728"},
                    arrowprops={"arrowstyle": "->", "color": "#d62728", "lw": 1.3},
                )
        else:
            axis.set_title(
                "D2H Concurrent (8 Ranks): all 8 DSAs perform uniformly (~20-21 GB/s, PCIe Switch 2:1 limited)",
                fontsize=11.0,
                fontweight="bold",
            )

        axis.legend(fontsize=7.8, ncol=2, loc="lower right", framealpha=0.94)

    figure.suptitle(
        "h8263-6000d (2x Xeon 6767P, 8x RTX 6000D) — TP=8 Concurrent Per-Rank/DSA Bandwidth (IAXL tensor_xfer_benchmark.sh --ranks 8)\n"
        "Solid = IO Die 0 (dsa0/2/8/10), Dashed = IO Die 1 (dsa4/6/12/14)",
        fontsize=12.0,
        fontweight="bold",
    )
    figure.tight_layout(rect=(0, 0, 1, 0.94))
    figure.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(figure)
    print(f"Saved TP=8 plot: {output_path}", flush=True)


def load_tp1_csv(csv_path: str) -> dict[str, dict[str, dict[int, float]]]:
    data: dict[str, dict[str, dict[int, float]]] = {"H2D": {}, "D2H": {}}
    with open(csv_path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            direction = row["direction"]
            wq_name = row["wq_name"]
            frag_bytes = int(row["frag_bytes"])
            gbps = float(row["gbps"])
            if wq_name not in data[direction]:
                data[direction][wq_name] = {}
            data[direction][wq_name][frag_bytes] = gbps
    return data


def load_tp8_csv(
    csv_path: str,
) -> tuple[dict[str, dict[int, dict[int, float]]], dict[int, str], dict[int, int]]:
    data: dict[str, dict[int, dict[int, float]]] = {"H2D": {}, "D2H": {}}
    rank_to_wq: dict[int, str] = {}
    rank_to_gpu: dict[int, int] = {}
    with open(csv_path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            direction = row["direction"]
            rank = int(row["rank"])
            frag_bytes = int(row["frag_bytes"])
            gbps = float(row["gbps"])
            rank_to_wq[rank] = row["wq_name"]
            rank_to_gpu[rank] = int(row["gpu_id"])
            if rank not in data[direction]:
                data[direction][rank] = {}
            data[direction][rank][frag_bytes] = gbps
    return data, rank_to_wq, rank_to_gpu


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run unmodified IAXL tensor_xfer benchmarks and plot per-DSA curves."
    )
    parser.add_argument(
        "--output-dir",
        default=os.path.dirname(os.path.abspath(__file__)),
    )
    parser.add_argument("--frag-sizes", default=DEFAULT_FRAG_SIZES)
    parser.add_argument("--plot-only", action="store_true")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    frag_sizes = parse_size_list(args.frag_sizes)

    if args.plot_only:
        tp1_data = load_tp1_csv(os.path.join(args.output_dir, "tp1_per_dsa.csv"))
        tp8_data, rank_to_wq, rank_to_gpu = load_tp8_csv(
            os.path.join(args.output_dir, "tp8_per_rank_dsa.csv")
        )
    else:
        tp1_data = run_tp1_all_dsas(args.frag_sizes, frag_sizes, args.output_dir)
        tp8_data, rank_to_wq, rank_to_gpu = run_tp8_all_ranks(
            args.frag_sizes, frag_sizes, args.output_dir
        )

    plot_tp1_per_dsa(
        tp1_data,
        frag_sizes,
        os.path.join(args.output_dir, "tensor_xfer_tp1_per_dsa.png"),
    )
    plot_tp8_per_rank_dsa(
        tp8_data,
        rank_to_wq,
        rank_to_gpu,
        frag_sizes,
        os.path.join(args.output_dir, "tensor_xfer_tp8_per_rank_dsa.png"),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
