"""Read-only HTTPX collector for OmniRoute API."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import httpx

from app.collectors.base import CollectionBatchResult, EndpointFetchResult
from app.collectors.normalizer import (
    normalize_analytics_payload,
    normalize_quota_payload,
    normalize_usage_history_payload,
)
from app.config import Settings, redact_secrets

logger = logging.getLogger(__name__)


class OmniRouteCollector:
    """Strictly read-only client that queries OmniRoute usage/quota endpoints."""

    QUOTA_ENDPOINTS = (
        "/api/usage/quota",
        "/api/usage/provider-limits",
        "/api/providers",
    )

    HISTORY_ENDPOINTS = (
        "/api/usage/history",
        "/api/usage/call-logs",
        "/api/usage/logs",
        "/api/usage/analytics",
    )

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None):
        self.settings = settings
        self._external_client = client
        self._session_cookies: dict[str, str] = {}

    def _build_headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.settings.omniroute_api_token:
            headers["Authorization"] = f"Bearer {self.settings.omniroute_api_token}"
        return headers

    def _sanitize_error(self, msg: str) -> str:
        return redact_secrets(msg, self.settings.secret_values())

    async def _maybe_login_dashboard(self, client: httpx.AsyncClient) -> bool:
        """Obtain a read-only session cookie if dashboard password is configured and Bearer failed."""
        if not self.settings.omniroute_dashboard_password:
            return False
        try:
            resp = await client.post(
                "/api/auth/login",
                json={"password": self.settings.omniroute_dashboard_password},
                timeout=self.settings.omniroute_timeout_seconds,
            )
            if resp.status_code in (200, 204):
                self._session_cookies = dict(resp.cookies)
                return bool(self._session_cookies)
        except Exception as exc:
            logger.warning("OmniRoute dashboard login failed: %s", self._sanitize_error(str(exc)))
        return False

    async def _fetch_get(self, client: httpx.AsyncClient, endpoint: str) -> EndpointFetchResult:
        start = time.monotonic()
        try:
            resp = await client.get(
                endpoint,
                headers=self._build_headers(),
                cookies=self._session_cookies or None,
                timeout=self.settings.omniroute_timeout_seconds,
            )
            if resp.status_code in (401, 403) and self.settings.omniroute_dashboard_password and not self._session_cookies:
                if await self._maybe_login_dashboard(client):
                    resp = await client.get(
                        endpoint,
                        headers=self._build_headers(),
                        cookies=self._session_cookies,
                        timeout=self.settings.omniroute_timeout_seconds,
                    )

            elapsed = round(time.monotonic() - start, 4)
            if resp.status_code == 200:
                try:
                    data = resp.json()
                    return EndpointFetchResult(
                        endpoint=endpoint,
                        status="success",
                        http_status=200,
                        execution_time=elapsed,
                        payload=data,
                    )
                except ValueError:
                    return EndpointFetchResult(
                        endpoint=endpoint,
                        status="error",
                        http_status=200,
                        execution_time=elapsed,
                        error_message="Invalid JSON response",
                    )

            if resp.status_code in (401, 403):
                return EndpointFetchResult(
                    endpoint=endpoint,
                    status="unauthorized",
                    http_status=resp.status_code,
                    execution_time=elapsed,
                    error_message=f"HTTP {resp.status_code}: Authentication required or insufficient management scope",
                )
            if resp.status_code == 404:
                return EndpointFetchResult(
                    endpoint=endpoint,
                    status="not_found",
                    http_status=404,
                    execution_time=elapsed,
                    error_message="Endpoint not available in this OmniRoute version",
                )
            return EndpointFetchResult(
                endpoint=endpoint,
                status="error",
                http_status=resp.status_code,
                execution_time=elapsed,
                error_message=f"HTTP {resp.status_code}",
            )
        except httpx.HTTPError as exc:
            elapsed = round(time.monotonic() - start, 4)
            return EndpointFetchResult(
                endpoint=endpoint,
                status="error",
                http_status=None,
                execution_time=elapsed,
                error_message=self._sanitize_error(f"{type(exc).__name__}: {exc}"),
            )

    async def collect(self, include_history: bool = True) -> CollectionBatchResult:
        """Perform a read-only collection pass against OmniRoute."""
        batch = CollectionBatchResult()
        now = datetime.now(timezone.utc)

        endpoints = list(self.QUOTA_ENDPOINTS)
        if include_history:
            endpoints.extend(self.HISTORY_ENDPOINTS)

        if self._external_client is not None:
            results = []
            for ep in endpoints:
                results.append(await self._fetch_get(self._external_client, ep))
        else:
            async with httpx.AsyncClient(base_url=self.settings.omniroute_base_url.rstrip("/")) as client:
                results = []
                for ep in endpoints:
                    results.append(await self._fetch_get(client, ep))

        for res in results:
            batch.endpoint_results.append(res)
            if res.status != "success" or res.payload is None:
                continue
            keys_info = (
                f"keys={list(res.payload.keys())[:8]}"
                if isinstance(res.payload, dict)
                else f"list_len={len(res.payload)}"
            )
            if res.endpoint in self.QUOTA_ENDPOINTS:
                parsed_q = normalize_quota_payload(res.payload, data_source=res.endpoint, captured_at=now)
                batch.quotas.extend(parsed_q)
                res.error_message = f"OK (quotas={len(parsed_q)}, {keys_info})"
            elif res.endpoint == "/api/usage/analytics":
                parsed_q = normalize_analytics_payload(res.payload, data_source=res.endpoint, captured_at=now)
                batch.quotas.extend(parsed_q)
                res.error_message = f"OK (analytics_accounts={len(parsed_q)}, {keys_info})"
            elif res.endpoint in self.HISTORY_ENDPOINTS:
                parsed_ev = normalize_usage_history_payload(res.payload)
                batch.usage_events.extend(parsed_ev)
                res.error_message = f"OK (events={len(parsed_ev)}, {keys_info})"

        return batch
