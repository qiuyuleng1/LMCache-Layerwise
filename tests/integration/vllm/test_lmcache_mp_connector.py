# SPDX-License-Identifier: Apache-2.0
"""The layer-wise connector's overrides."""

# Standard
from types import SimpleNamespace
from unittest.mock import MagicMock
import pickle

# Third Party
import pytest

pytest.importorskip("vllm", reason="Requires vLLM")

# First Party
from lmcache.integration.vllm.lmcache_mp_connector import (  # noqa: E402
    LMCacheMPConnector,
)
from lmcache.integration.vllm.lmcache_mp_metadata import (  # noqa: E402
    LMCacheMPConnectorMetadata,
    LMCacheMPRequestMetadata,
)
from lmcache_layerwise.integration.vllm.lmcache_mp_connector import (  # noqa: E402
    LMCacheLayerwiseMPConnector,
    LMCacheLayerwiseMPConnectorMetadata,
    parse_async_load_threshold,
)
from lmcache_layerwise.integration.vllm.vllm_multi_process_adapter import (  # noqa: E402
    LMCacheLayerwiseMPWorkerAdapter,
)


def test_the_connector_uses_the_layerwise_adapter(monkeypatch):
    # First Party
    from lmcache_layerwise.integration.vllm import (
        lmcache_mp_connector as connector_mod,
    )

    built = MagicMock()
    monkeypatch.setattr(connector_mod, "LMCacheLayerwiseMPWorkerAdapter", built)
    connector = LMCacheLayerwiseMPConnector.__new__(LMCacheLayerwiseMPConnector)
    adapter = connector.create_lmcache_mp_worker_adapter(server_url="u", x=1)
    built.assert_called_once_with(server_url="u", x=1)
    assert adapter is built.return_value


@pytest.mark.parametrize(
    "base,expected", [((None, True), (None, True)), ((32, True), (32, False))]
)
def test_hits_load_synchronously(monkeypatch, base, expected):
    monkeypatch.setattr(
        LMCacheMPConnector, "get_num_new_matched_tokens", lambda self, r, n: base
    )
    connector = LMCacheLayerwiseMPConnector.__new__(LMCacheLayerwiseMPConnector)
    assert connector.get_num_new_matched_tokens(None, 0) == expected


def test_parse_async_load_threshold(monkeypatch):
    monkeypatch.delenv("LMCACHE_LAYERWISE_ASYNC_LOAD_THRESHOLD", raising=False)

    def make_cfg(value):
        return SimpleNamespace(
            kv_transfer_config=SimpleNamespace(
                get_from_extra_config=lambda key, default=None: (
                    value if value is not None else default
                )
            )
        )

    assert parse_async_load_threshold(make_cfg(None)) == 3
    assert parse_async_load_threshold(make_cfg(-1)) == -1
    assert parse_async_load_threshold(make_cfg(0)) == 0
    assert parse_async_load_threshold(make_cfg("6")) == 6

    monkeypatch.setenv("LMCACHE_LAYERWISE_ASYNC_LOAD_THRESHOLD", "5")
    assert parse_async_load_threshold(make_cfg(None)) == 5
    assert parse_async_load_threshold(make_cfg(2)) == 2

    for bad in (True, False, -2, "-3", "abc", 1.5):
        with pytest.raises(ValueError):
            parse_async_load_threshold(make_cfg(bad))


def test_dynamic_async_load_threshold_and_metadata_flow(monkeypatch):
    monkeypatch.setattr(
        LMCacheMPConnector,
        "get_num_new_matched_tokens",
        lambda self, req, n: (256, True),
    )

    connector = LMCacheLayerwiseMPConnector.__new__(LMCacheLayerwiseMPConnector)
    connector._async_load_threshold = 2
    connector.request_trackers = {"r1": object(), "r2": object()}
    connector._pending_async_req_ids = set()
    connector._inflight_async_req_ids = set()

    assert connector.get_num_new_matched_tokens(SimpleNamespace(request_id="r1"), 0) == (
        256,
        False,
    )
    assert "r1" not in connector._pending_async_req_ids

    connector.request_trackers["r3"] = object()
    assert connector.get_num_new_matched_tokens(SimpleNamespace(request_id="r3"), 0) == (
        256,
        True,
    )
    assert "r3" in connector._pending_async_req_ids

    base_meta = LMCacheMPConnectorMetadata()
    base_meta.add_request_metadata(
        LMCacheMPRequestMetadata(request_id="r1", direction="RETRIEVE", op=object())
    )
    base_meta.add_request_metadata(
        LMCacheMPRequestMetadata(request_id="r3", direction="RETRIEVE", op=object())
    )
    monkeypatch.setattr(
        LMCacheMPConnector, "build_connector_meta", lambda self, out: base_meta
    )

    sched_out = SimpleNamespace(num_scheduled_tokens={"r1": 16}, has_sync_kv_loads=False)
    meta = connector.build_connector_meta(sched_out)
    assert isinstance(meta, LMCacheLayerwiseMPConnectorMetadata)
    assert meta.async_retrieve_req_ids == {"r3"}
    assert sched_out.has_sync_kv_loads is True
    assert connector._pending_async_req_ids == set()
    assert connector._inflight_async_req_ids == {"r3"}

    connector.request_trackers = {"r4": object()}
    assert connector.get_num_new_matched_tokens(SimpleNamespace(request_id="r4"), 0) == (
        256,
        True,
    )

    monkeypatch.setattr(
        LMCacheMPConnector, "update_connector_output", lambda self, out: None
    )
    connector.update_connector_output(
        SimpleNamespace(finished_recving={"r3"}, failed_recving=set())
    )
    assert connector._inflight_async_req_ids == set()
    assert connector.get_num_new_matched_tokens(SimpleNamespace(request_id="r4"), 0) == (
        256,
        False,
    )


def test_metadata_pickle_and_start_load_kv_splits_sync_and_async():
    meta = LMCacheLayerwiseMPConnectorMetadata(
        requests=[
            LMCacheMPRequestMetadata(request_id="sync-1", direction="RETRIEVE", op="op-s"),
            LMCacheMPRequestMetadata(request_id="async-1", direction="RETRIEVE", op="op-a"),
            LMCacheMPRequestMetadata(request_id="store-1", direction="STORE", op="op-w"),
        ],
        need_flush_before_forward=False,
        async_retrieve_req_ids={"async-1"},
    )
    restored = pickle.loads(pickle.dumps(meta))
    assert restored.async_retrieve_req_ids == {"async-1"}

    calls: list[tuple[str, list[str]]] = []
    adapter = LMCacheLayerwiseMPWorkerAdapter.__new__(LMCacheLayerwiseMPWorkerAdapter)
    adapter.create_recorded_event = lambda: "ev"
    adapter.batched_submit_retrieve_requests = (
        lambda req_ids, ops, ev, **kw: calls.append(("sync", list(req_ids)))
    )
    adapter.batched_submit_async_retrieve_requests = (
        lambda req_ids, ops, ev, **kw: calls.append(("async", list(req_ids)))
    )

    connector = LMCacheLayerwiseMPConnector.__new__(LMCacheLayerwiseMPConnector)
    connector.worker_adapter = adapter
    connector._connector_metadata = restored
    connector.start_load_kv(None)
    assert calls == [("sync", ["sync-1"]), ("async", ["async-1"])]


def test_layer_waits_reach_the_adapter():
    adapter = LMCacheLayerwiseMPWorkerAdapter.__new__(LMCacheLayerwiseMPWorkerAdapter)
    seen = []
    adapter.wait_for_layer_load = seen.append
    connector = LMCacheLayerwiseMPConnector.__new__(LMCacheLayerwiseMPConnector)
    connector.worker_adapter = adapter
    connector.wait_for_layer_load("model.layers.0.attn")
    assert seen == ["model.layers.0.attn"]
