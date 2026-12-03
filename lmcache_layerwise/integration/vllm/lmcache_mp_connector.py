# SPDX-License-Identifier: Apache-2.0
"""vLLM connector for the layer-wise KV retrieve.

Select it with::

    --kv-transfer-config '{
      "kv_connector": "LMCacheLayerwiseMPConnector",
      "kv_connector_module_path":
        "lmcache_layerwise.integration.vllm.lmcache_mp_connector",
      "kv_role": "kv_both"
    }'

Everything else is LMCache's ``LMCacheMPConnector``.
"""

# Standard
from typing import TYPE_CHECKING, Any
import os

# Third Party
from vllm.distributed.kv_transfer.kv_connector.v1.base import (
    KVConnectorMetadata,
    KVConnectorRole,
)

# First Party
from lmcache.integration.vllm.lmcache_mp_connector import LMCacheMPConnector
from lmcache.integration.vllm.lmcache_mp_metadata import (
    LMCacheMPConnectorMetadata,
    LMCacheMPRequestMetadata,
)
from lmcache.logging import init_logger

# First Party
from lmcache_layerwise.integration.vllm.vllm_multi_process_adapter import (
    LMCacheLayerwiseMPWorkerAdapter,
)

if TYPE_CHECKING:
    # Third Party
    from vllm.config import VllmConfig
    from vllm.forward_context import ForwardContext
    from vllm.v1.core.kv_cache_manager import KVCacheBlocks
    from vllm.v1.core.sched.output import SchedulerOutput
    from vllm.v1.kv_cache_interface import KVCacheConfig
    from vllm.v1.outputs import KVConnectorOutput
    from vllm.v1.request import Request

logger = init_logger(__name__)

_EXTRA_CONFIG_ASYNC_LOAD_THRESHOLD = "lmcache.layerwise.async_load_threshold"
_ENV_ASYNC_LOAD_THRESHOLD = "LMCACHE_LAYERWISE_ASYNC_LOAD_THRESHOLD"
_DEFAULT_ASYNC_LOAD_THRESHOLD = 3


def parse_async_load_threshold(vllm_config: "VllmConfig") -> int:
    raw: Any = None
    kv_transfer_config = vllm_config.kv_transfer_config
    if kv_transfer_config is not None:
        raw = kv_transfer_config.get_from_extra_config(
            _EXTRA_CONFIG_ASYNC_LOAD_THRESHOLD, None
        )
    if raw is None:
        env_raw = os.environ.get(_ENV_ASYNC_LOAD_THRESHOLD)
        if env_raw is not None and env_raw.strip():
            raw = env_raw.strip()
    if raw is None:
        return _DEFAULT_ASYNC_LOAD_THRESHOLD
    if isinstance(raw, bool):
        raise ValueError(
            f"{_EXTRA_CONFIG_ASYNC_LOAD_THRESHOLD} must be an integer >= -1, "
            f"got bool {raw!r}"
        )
    if isinstance(raw, int):
        threshold = raw
    elif isinstance(raw, str):
        try:
            threshold = int(raw.strip())
        except ValueError as exc:
            raise ValueError(
                f"{_EXTRA_CONFIG_ASYNC_LOAD_THRESHOLD} must be an integer >= -1, "
                f"got {raw!r}"
            ) from exc
    else:
        raise ValueError(
            f"{_EXTRA_CONFIG_ASYNC_LOAD_THRESHOLD} must be an integer >= -1, "
            f"got {raw!r}"
        )
    if threshold < -1:
        raise ValueError(
            f"{_EXTRA_CONFIG_ASYNC_LOAD_THRESHOLD} must be >= -1, got {threshold}"
        )
    return threshold


class LMCacheLayerwiseMPConnectorMetadata(LMCacheMPConnectorMetadata):
    """Connector metadata carrying per-request async retrieve flags."""

    def __init__(
        self,
        requests: list[LMCacheMPRequestMetadata],
        need_flush_before_forward: bool,
        async_retrieve_req_ids: set[str],
    ) -> None:
        super().__init__()
        self.requests = list(requests)
        self.need_flush_before_forward = need_flush_before_forward
        self.async_retrieve_req_ids = set(async_retrieve_req_ids)


class LMCacheLayerwiseMPConnector(LMCacheMPConnector):
    """LMCache MP connector that loads KV cache layer by layer."""

    _async_load_threshold: int = _DEFAULT_ASYNC_LOAD_THRESHOLD

    def __init__(
        self,
        vllm_config: "VllmConfig",
        role: KVConnectorRole,
        kv_cache_config: "KVCacheConfig | None" = None,
    ) -> None:
        super().__init__(vllm_config, role, kv_cache_config)
        self._async_load_threshold = parse_async_load_threshold(vllm_config)
        self._pending_async_req_ids: set[str] = set()
        self._inflight_async_req_ids: set[str] = set()
        if role == KVConnectorRole.SCHEDULER:
            logger.info(
                "LMCacheLayerwiseMPConnector initialized with "
                "async_load_threshold=%d",
                self._async_load_threshold,
            )

    def _pending_async_set(self) -> set[str]:
        pending = self.__dict__.get("_pending_async_req_ids")
        if pending is None:
            pending = set()
            self._pending_async_req_ids = pending
        return pending

    def _inflight_async_set(self) -> set[str]:
        inflight = self.__dict__.get("_inflight_async_req_ids")
        if inflight is None:
            inflight = set()
            self._inflight_async_req_ids = inflight
        return inflight

    def _should_load_async(self) -> bool:
        threshold = self._async_load_threshold
        if threshold < 0:
            return False
        if threshold == 0:
            return True
        if len(self._inflight_async_set()) > 0:
            return True
        trackers = self.__dict__.get("request_trackers")
        if trackers is None:
            return False
        return len(trackers) > threshold

    def create_lmcache_mp_worker_adapter(
        self, **adapter_kwargs: Any
    ) -> LMCacheLayerwiseMPWorkerAdapter:
        """Build the layer-wise worker adapter."""
        return LMCacheLayerwiseMPWorkerAdapter(**adapter_kwargs)

    def get_num_new_matched_tokens(
        self, request: "Request", num_computed_tokens: int
    ) -> tuple[int | None, bool]:
        """Report hits as synchronous at low concurrency and asynchronous at
        high concurrency."""
        num_tokens, load_async = super().get_num_new_matched_tokens(
            request, num_computed_tokens
        )
        if num_tokens is None or not load_async or num_tokens == 0:
            if request is not None:
                self._pending_async_set().discard(request.request_id)
            return num_tokens, load_async

        use_async = self._should_load_async()
        if request is not None:
            pending = self._pending_async_set()
            if use_async:
                pending.add(request.request_id)
            else:
                pending.discard(request.request_id)
        return num_tokens, use_async

    def update_state_after_alloc(
        self, request: "Request", blocks: "KVCacheBlocks", num_external_tokens: int
    ) -> None:
        super().update_state_after_alloc(request, blocks, num_external_tokens)
        if num_external_tokens == 0:
            self._pending_async_set().discard(request.request_id)

    def build_connector_meta(
        self, scheduler_output: "SchedulerOutput"
    ) -> KVConnectorMetadata:
        base_meta = super().build_connector_meta(scheduler_output)
        assert isinstance(base_meta, LMCacheMPConnectorMetadata)

        pending = self._pending_async_set()
        inflight = self._inflight_async_set()
        for scheduled_req_id in scheduler_output.num_scheduled_tokens:
            inflight.discard(scheduled_req_id)

        async_retrieve_req_ids: set[str] = set()
        for req_meta in base_meta.requests:
            if req_meta.direction != "RETRIEVE":
                continue
            if req_meta.request_id in pending:
                pending.discard(req_meta.request_id)
                async_retrieve_req_ids.add(req_meta.request_id)
                inflight.add(req_meta.request_id)

        if async_retrieve_req_ids:
            scheduler_output.has_sync_kv_loads = True

        return LMCacheLayerwiseMPConnectorMetadata(
            requests=base_meta.requests,
            need_flush_before_forward=base_meta.need_flush_before_forward,
            async_retrieve_req_ids=async_retrieve_req_ids,
        )

    def update_connector_output(self, connector_output: "KVConnectorOutput") -> None:
        super().update_connector_output(connector_output)
        inflight = self._inflight_async_set()
        if connector_output.finished_recving:
            for req_id in connector_output.finished_recving:
                inflight.discard(req_id)
        if connector_output.failed_recving:
            for req_id in connector_output.failed_recving:
                inflight.discard(req_id)

    def request_finished(
        self,
        request: "Request",
        block_ids: list[int],
    ) -> tuple[bool, dict[str, Any] | None]:
        self._pending_async_set().discard(request.request_id)
        self._inflight_async_set().discard(request.request_id)
        return super().request_finished(request, block_ids)

    def start_load_kv(self, forward_context: "ForwardContext", **kwargs: Any) -> None:
        metadata = self._get_connector_metadata()
        assert isinstance(metadata, LMCacheMPConnectorMetadata)

        async_req_ids: set[str] = set()
        if isinstance(metadata, LMCacheLayerwiseMPConnectorMetadata):
            async_req_ids = metadata.async_retrieve_req_ids

        sync_request_ids: list[str] = []
        sync_ops: list[Any] = []
        sync_cache_salts: list[str] = []
        sync_request_configs: list[dict[str, Any] | None] = []

        async_request_ids: list[str] = []
        async_ops: list[Any] = []
        async_cache_salts: list[str] = []
        async_request_configs: list[dict[str, Any] | None] = []

        for meta in metadata.requests:
            if meta.direction != "RETRIEVE":
                continue
            if meta.request_id in async_req_ids:
                async_request_ids.append(meta.request_id)
                async_ops.append(meta.op)
                async_cache_salts.append(meta.cache_salt)
                async_request_configs.append(meta.request_configs)
            else:
                sync_request_ids.append(meta.request_id)
                sync_ops.append(meta.op)
                sync_cache_salts.append(meta.cache_salt)
                sync_request_configs.append(meta.request_configs)

        if not sync_request_ids and not async_request_ids:
            return

        event = self.worker_adapter.create_recorded_event()
        adapter = self.worker_adapter
        assert isinstance(adapter, LMCacheLayerwiseMPWorkerAdapter)

        if sync_request_ids:
            adapter.batched_submit_retrieve_requests(
                sync_request_ids,
                sync_ops,
                event,
                cache_salts=sync_cache_salts,
                request_configs_list=sync_request_configs,
            )
        if async_request_ids:
            adapter.batched_submit_async_retrieve_requests(
                async_request_ids,
                async_ops,
                event,
                cache_salts=async_cache_salts,
                request_configs_list=async_request_configs,
            )

    def wait_for_layer_load(self, layer_name: str) -> None:
        """Make the current stream wait for ``layer_name``'s KV."""
        adapter = self.worker_adapter
        assert isinstance(adapter, LMCacheLayerwiseMPWorkerAdapter)
        adapter.wait_for_layer_load(layer_name)
