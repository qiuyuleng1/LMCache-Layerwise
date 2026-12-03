#!/usr/bin/env python3
"""Cold-run vs LMCache-hit correctness check against one running vLLM server.

Stdlib only, so it runs on the host. Flow:
  phase "cold": send each long-document request once. vLLM computes the whole
      prompt; LMCache stores the KV / GDN state.
  reset vLLM's own GPU prefix cache (POST /reset_prefix_cache, LMCache kept).
  phase "hit": send the identical requests again. vLLM's own cache is empty,
      so any prefix reuse must come from LMCache.
Evidence saved per request (request body + full response) and per phase
(vLLM + LMCache Prometheus counter deltas). Outputs are compared byte for byte
and scanned for garbled characters.
"""

import argparse
from dataclasses import dataclass
import json
import os
import time
import urllib.request

VLLM_COUNTERS = [
    "vllm:prompt_tokens_total",
    "vllm:prefix_cache_queries_total",
    "vllm:prefix_cache_hits_total",
    "vllm:external_prefix_cache_queries_total",
    "vllm:external_prefix_cache_hits_total",
]

LMCACHE_COUNTERS = [
    "lmcache_mp_lookup_requested_tokens_total",
    "lmcache_mp_lookup_hit_tokens_total",
    "lmcache_mp_num_finished_stores_total",
    "lmcache_mp_num_finished_retrieves_total",
    "lmcache_mp_l1_read_chunks_total",
]

QUESTIONS = [
    "List every command-line flag that appears in the documentation above, "
    "and for each one explain in one sentence what it does.",
    "Summarize the documentation above section by section. For each section "
    "give its title and a two-sentence summary.",
    "Write a detailed FAQ (at least eight questions with answers) for a new "
    "user, based only on the documentation above.",
]


@dataclass
class RequestResult:
    phase: str
    document_index: int
    prompt_tokens: int
    completion_tokens: int
    latency_seconds: float
    text: str


def http_post_json(url: str, body: dict, timeout_seconds: float) -> dict:
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
        raw = response.read().decode("utf-8")
    if raw.strip() == "":
        return {}
    return json.loads(raw)


def http_get_text(url: str) -> str:
    with urllib.request.urlopen(url, timeout=30) as response:
        return response.read().decode("utf-8")


def read_counters(metrics_text: str, counter_names: list[str]) -> dict:
    """Sum every sample of each counter (all label sets) in Prometheus text."""
    totals = {}
    for name in counter_names:
        totals[name] = 0.0
    for line in metrics_text.splitlines():
        if line.startswith("#") or line.strip() == "":
            continue
        for name in counter_names:
            if line.startswith(name + "{") or line.startswith(name + " "):
                value_text = line.rsplit(" ", 1)[1]
                totals[name] += float(value_text)
    return totals


def snapshot(vllm_url: str, lmcache_metrics_url: str) -> dict:
    result = {"vllm": read_counters(http_get_text(vllm_url + "/metrics"), VLLM_COUNTERS)}
    if lmcache_metrics_url != "":
        lmcache_text = http_get_text(lmcache_metrics_url)
        result["lmcache"] = read_counters(lmcache_text, LMCACHE_COUNTERS)
    return result


def subtract_snapshots(after: dict, before: dict) -> dict:
    difference = {}
    for source in after:
        difference[source] = {}
        for name in after[source]:
            difference[source][name] = after[source][name] - before[source][name]
    return difference


def list_source_documents(docs_root: str) -> list[str]:
    """Sorted English .rst files under docs_root (translations excluded)."""
    paths = []
    for directory, subdirectories, filenames in os.walk(docs_root):
        if "locale" in directory.split(os.sep):
            continue
        for filename in filenames:
            if filename.endswith(".rst"):
                paths.append(os.path.join(directory, filename))
    paths.sort()
    return paths


def build_documents(
    docs_root: str, number_of_documents: int, characters_per_document: int
) -> list[str]:
    """Concatenate distinct doc files into documents of a fixed character budget.

    Each document uses its own files, so documents share no text and a cold
    request cannot hit another document's cache.
    """
    paths = list_source_documents(docs_root)
    documents = []
    path_index = 0
    for _ in range(number_of_documents):
        parts = []
        collected_characters = 0
        while collected_characters < characters_per_document:
            if path_index >= len(paths):
                raise ValueError("not enough doc files for the requested documents")
            with open(paths[path_index], encoding="utf-8") as handle:
                content = handle.read()
            path_index += 1
            parts.append(content)
            collected_characters += len(content)
        documents.append("".join(parts)[:characters_per_document])
    return documents


def make_request_body(model: str, document: str, question: str, max_tokens: int) -> dict:
    user_message = (
        "Read the following documentation carefully.\n\n<documentation>\n"
        + document
        + "\n</documentation>\n\n"
        + question
    )
    return {
        "model": model,
        "messages": [{"role": "user", "content": user_message}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "top_p": 1.0,
        "top_k": -1,
        "seed": 0,
        "chat_template_kwargs": {"enable_thinking": False},
    }


def find_garbled_characters(text: str) -> list[str]:
    """U+FFFD replacement chars and control chars other than tab/newline/CR."""
    findings = []
    for position in range(len(text)):
        character = text[position]
        if character == "\ufffd":
            findings.append(f"U+FFFD at {position}")
        elif ord(character) < 32 and character not in "\t\n\r":
            findings.append(f"control U+{ord(character):04X} at {position}")
    return findings


def first_difference(left: str, right: str) -> int:
    """Index of the first differing character, -1 if the strings are equal."""
    shorter_length = min(len(left), len(right))
    for position in range(shorter_length):
        if left[position] != right[position]:
            return position
    if len(left) == len(right):
        return -1
    return shorter_length


def send_and_save(
    vllm_url: str,
    body: dict,
    phase: str,
    document_index: int,
    output_dir: str,
) -> RequestResult:
    started = time.monotonic()
    response = http_post_json(vllm_url + "/v1/chat/completions", body, 1800)
    latency_seconds = time.monotonic() - started
    path = os.path.join(output_dir, f"{phase}_doc{document_index}.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"request": body, "response": response}, handle, ensure_ascii=False, indent=1)
    return RequestResult(
        phase=phase,
        document_index=document_index,
        prompt_tokens=response["usage"]["prompt_tokens"],
        completion_tokens=response["usage"]["completion_tokens"],
        latency_seconds=latency_seconds,
        text=response["choices"][0]["message"]["content"],
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vllm-url", required=True)
    parser.add_argument("--lmcache-metrics-url", default="")
    parser.add_argument("--model", required=True)
    parser.add_argument("--docs-root", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--number-of-documents", type=int, default=3)
    parser.add_argument("--characters-per-document", type=int, default=36000)
    parser.add_argument("--max-tokens", type=int, default=400)
    parser.add_argument("--store-wait-seconds", type=float, default=15.0)
    arguments = parser.parse_args()

    if arguments.number_of_documents > len(QUESTIONS):
        raise ValueError(f"at most {len(QUESTIONS)} documents are supported")
    os.makedirs(arguments.output_dir, exist_ok=True)

    documents = build_documents(
        arguments.docs_root,
        arguments.number_of_documents,
        arguments.characters_per_document,
    )
    bodies = []
    for document_index in range(len(documents)):
        bodies.append(
            make_request_body(
                arguments.model,
                documents[document_index],
                QUESTIONS[document_index],
                arguments.max_tokens,
            )
        )

    phase_deltas = {}
    results = []
    for phase in ["cold", "hit"]:
        if phase == "hit":
            # Only vLLM's GPU prefix cache is dropped; without reset_external
            # the LMCache server keeps everything stored during "cold".
            reset_response = http_post_json(
                arguments.vllm_url + "/reset_prefix_cache", {}, 60
            )
            print(f"[reset_prefix_cache] {reset_response}", flush=True)
            if reset_response.get("success") is not True:
                raise RuntimeError(f"reset_prefix_cache failed: {reset_response}")
        before = snapshot(arguments.vllm_url, arguments.lmcache_metrics_url)
        for document_index in range(len(bodies)):
            result = send_and_save(
                arguments.vllm_url,
                bodies[document_index],
                phase,
                document_index,
                arguments.output_dir,
            )
            results.append(result)
            print(
                f"[{phase}] doc{document_index} prompt_tokens={result.prompt_tokens} "
                f"completion_tokens={result.completion_tokens} "
                f"latency={result.latency_seconds:.2f}s",
                flush=True,
            )
        # LMCache stores are asynchronous; let them finish before the next
        # phase so the cold-phase counters include every store.
        time.sleep(arguments.store_wait_seconds)
        after = snapshot(arguments.vllm_url, arguments.lmcache_metrics_url)
        phase_deltas[phase] = subtract_snapshots(after, before)

    comparisons = []
    for document_index in range(len(bodies)):
        cold_result = None
        hit_result = None
        for result in results:
            if result.document_index != document_index:
                continue
            if result.phase == "cold":
                cold_result = result
            else:
                hit_result = result
        difference_position = first_difference(cold_result.text, hit_result.text)
        comparisons.append(
            {
                "document_index": document_index,
                "prompt_tokens": cold_result.prompt_tokens,
                "cold_latency_seconds": cold_result.latency_seconds,
                "hit_latency_seconds": hit_result.latency_seconds,
                "cold_completion_tokens": cold_result.completion_tokens,
                "hit_completion_tokens": hit_result.completion_tokens,
                "identical": difference_position == -1,
                "first_difference_char": difference_position,
                "common_prefix_chars": (
                    len(cold_result.text) if difference_position == -1 else difference_position
                ),
                "cold_garbled": find_garbled_characters(cold_result.text),
                "hit_garbled": find_garbled_characters(hit_result.text),
            }
        )

    summary = {"phase_counter_deltas": phase_deltas, "comparisons": comparisons}
    with open(os.path.join(arguments.output_dir, "summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=1)
    print(json.dumps(summary, indent=1), flush=True)


if __name__ == "__main__":
    main()
