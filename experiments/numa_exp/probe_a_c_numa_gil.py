#!/usr/bin/env python3
"""Probe A (LazyMemoryAllocator numa_maps/smaps) and Probe C (8-thread GIL + FramePublisher lock pinning)."""

from __future__ import annotations

import os
import statistics
import threading
import time

import torch

from lmcache.v1.memory_allocators.lazy_memory_allocator import LazyMemoryAllocator
from lmcache.v1.system_detection import NUMAMapping
from lmcache_layerwise.v1.multiprocess import protocol
from lmcache_layerwise.v1.multiprocess.dsa_wq_manager import (
    pin_current_thread_to_numa,
)
from lmcache_layerwise.v1.multiprocess.modules.layerwise_transfer import (
    _FramePublisher,
)


def inspect_vma(addr: int) -> tuple[str, dict[str, str]]:
    numa_line = "<not found>"
    with open("/proc/self/numa_maps", "r") as f:
        for line in f:
            vma_start = int(line.split()[0], 16)
            if vma_start == addr:
                numa_line = line.strip()
                break

    smaps_info: dict[str, str] = {}
    with open("/proc/self/smaps", "r") as f:
        in_vma = False
        for line in f:
            if "-" in line.split()[0] and len(line.split()) >= 5:
                start_hex = line.split()[0].split("-")[0]
                in_vma = int(start_hex, 16) == addr
                if in_vma:
                    smaps_info["header"] = line.strip()
                continue
            if in_vma:
                for key in ("Size:", "Rss:", "Pss:", "AnonHugePages:", "ShmemPmdMapped:", "VmFlags:"):
                    if line.startswith(key):
                        smaps_info[key[:-1]] = line.split(":", 1)[1].strip()
    return numa_line, smaps_info


def run_probe_a() -> None:
    print("=== PROBE A: LazyMemoryAllocator numa_maps & smaps (4 GiB pools, init=1 GiB) ===")
    init_bytes = 1 << 30
    final_bytes = 4 << 30

    cases: list[tuple[str, NUMAMapping | None]] = [
        ("unpinned (numa_mapping=None)", None),
        ("numa0 (MPOL_BIND node 0)", NUMAMapping(gpu_to_numa_mapping={0: 0})),
        ("numa1 (MPOL_BIND node 1)", NUMAMapping(gpu_to_numa_mapping={0: 1})),
    ]

    for label, mapping in cases:
        t0 = time.monotonic()
        alloc = LazyMemoryAllocator(
            init_size=init_bytes,
            final_size=final_bytes,
            numa_mapping=mapping,
            mlock=False,
        )
        alloc._expand_thread.join(timeout=60)
        elapsed = time.monotonic() - t0
        base_ptr = alloc.get_underlying_buffer().data_ptr()
        # Find containing VMA start in /proc/self/maps
        vma_start = base_ptr
        with open("/proc/self/maps", "r") as f:
            for line in f:
                span = line.split()[0]
                lo_s, hi_s = span.split("-")
                lo = int(lo_s, 16)
                hi = int(hi_s, 16)
                if lo <= base_ptr < hi:
                    vma_start = lo
                    break
        numa_line, smaps_info = inspect_vma(vma_start)
        print(f"\n[{label}] alloc+expand={elapsed:.2f}s base={base_ptr:#x} vma={vma_start:#x}")
        print(f"  numa_maps: {numa_line}")
        for k in ("Size", "Rss", "AnonHugePages", "VmFlags"):
            print(f"  smaps.{k}: {smaps_info.get(k, '<missing>')}")
        alloc.close()


def run_probe_c() -> None:
    print("\n=== PROBE C: 8-thread inter-batch-python-gap (GIL + _FramePublisher._lock) ===")
    # Simulate 8 AffinityThreadPool threads each doing 60 requests of 16 batches (b4) or 64 batches (b1).
    # Between batches, simulate C++ work releasing the GIL via time.sleep (or C busy-wait with GIL released).
    # Actually use ctypes nanosleep or C-level release? time.sleep releases GIL, or even better:
    # use torch.empty/CPU work or a C spin-loop via ctypes? Let's test BOTH time.sleep (idle CPU)
    # and a C busy-poll (exact match to Intel DSA user-mode completion polling which keeps CPU 100% busy
    # with GIL released!).
    import ctypes
    libc = ctypes.CDLL("libc.so.6")
    # Also compile a tiny 5-line C busy-wait helper in memory? Even simpler:
    # measure with a real C busy-wait loop (clock_gettime spin) via ctypes or gcc -shared!
    c_src = """
#include <time.h>
void spin_us(long us) {
    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    long target_ns = us * 1000L;
    while (1) {
        clock_gettime(CLOCK_MONOTONIC, &t1);
        long dt = (t1.tv_sec - t0.tv_sec) * 1000000000L + (t1.tv_nsec - t0.tv_nsec);
        if (dt >= target_ns) break;
    }
}
"""
    so_path = "/results/libspin.so"
    c_path = "/results/spin.c"
    with open(c_path, "w") as f:
        f.write(c_src)
    rc = os.system(f"gcc -O2 -shared -fPIC {c_path} -o {so_path}")
    assert rc == 0, "gcc failed"
    libspin = ctypes.CDLL(so_path)
    libspin.spin_us.argtypes = [ctypes.c_long]
    libspin.spin_us.restype = None

    orig_affinity = set(os.sched_getaffinity(0))

    for batch_layers, n_batches, spin_us_iod0, spin_us_iod1 in [
        ("b4 (16 batches)", 16, 2500, 4500),
        ("b1 (64 batches)", 64, 625, 1125),
    ]:
        for mode in ["unpinned", "pinned_4N0_4N1", "pinned_all_N0"]:
            pub = _FramePublisher("127.0.0.1", 0)
            barrier = threading.Barrier(8)
            results: list[list[float]] = [[] for _ in range(8)]
            max_gaps: list[list[float]] = [[] for _ in range(8)]

            def worker(idx: int) -> None:
                if mode == "pinned_4N0_4N1":
                    target_numa = 0 if idx < 4 else 1
                    pin_current_thread_to_numa(target_numa, allowed_cpus=orig_affinity)
                elif mode == "pinned_all_N0":
                    pin_current_thread_to_numa(0, allowed_cpus=orig_affinity)
                else:
                    os.sched_setaffinity(0, orig_affinity)

                spin = spin_us_iod0 if (idx % 2 == 0) else spin_us_iod1
                instance_id = 1000 + idx
                layers_list = [
                    list(range(b * (64 // n_batches), (b + 1) * (64 // n_batches)))
                    for b in range(n_batches)
                ]
                barrier.wait()

                n_reqs = 40
                for req_i in range(n_reqs):
                    gap_sum = 0.0
                    gap_max = 0.0
                    t_prev = 0.0
                    req_key = f"req-{req_i}"
                    for b in range(n_batches):
                        t_before = time.monotonic()
                        if b > 0:
                            g = t_before - t_prev
                            gap_sum += g
                            if g > gap_max:
                                gap_max = g
                        # Simulate C++ DSA execution with GIL released (ctypes CDLL releases GIL!)
                        libspin.spin_us(spin)
                        t_after = time.monotonic()
                        t_prev = t_after
                        frame = protocol.Frame(
                            call_id=req_i,
                            leader=protocol.DSA_READY_LEADER,
                            layers=layers_list[b],
                        )
                        pub.publish(instance_id, frame)
                    results[idx].append(gap_sum * 1000.0)
                    max_gaps[idx].append(gap_max * 1000.0)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            pub.close()

            all_sums = sorted(v for r in results for v in r)
            all_maxs = sorted(v for r in max_gaps for v in r)
            p95_s = all_sums[int(len(all_sums) * 0.95)]
            p95_m = all_maxs[int(len(all_maxs) * 0.95)]
            print(
                f"  {batch_layers:<16} {mode:<15} | "
                f"gap_sum: med={statistics.median(all_sums):5.2f} mean={statistics.mean(all_sums):5.2f} p95={p95_s:5.2f} ms | "
                f"gap_max: med={statistics.median(all_maxs):5.2f} p95={p95_m:5.2f} ms"
            )


if __name__ == "__main__":
    run_probe_a()
    run_probe_c()
