"""Standard External Adapter Plugin Protocol & Sanitized Registry for Arachne-OS 2.0."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from core.schemas import BlackBoxTaskCard

if TYPE_CHECKING:
    from core.external_connectors import ConnectorBinding


class AdapterVerificationError(PermissionError):
    """Raised when inbound vendor signature, timestamp, cipher, or corp identity fails."""

    def __init__(self, reason: str, *, status_code: int = 403, detail: str = "") -> None:
        self.reason = reason
        self.status_code = status_code
        super().__init__(detail or reason)


class AdapterPayloadError(ValueError):
    """Raised when an authenticated inbound vendor payload violates business/format schema."""

    def __init__(self, errors: list[str] | str) -> None:
        self.errors = [errors] if isinstance(errors, str) else list(errors)
        super().__init__("; ".join(self.errors))


class ExternalAdapterPlugin(ABC):
    """Pluggable enterprise protocol adapter (WeCom AES, E-Invoice, ERP/WMS)."""

    adapter_id: str
    display_name: str
    connector_type: str
    required_credentials: tuple[str, ...]

    @abstractmethod
    def build_outbound_payload(
        self,
        card: BlackBoxTaskCard,
        *,
        binding: "ConnectorBinding",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build a minimized outbound payload tailored for the target external protocol."""
        ...

    @abstractmethod
    def verify_and_parse_inbound(
        self,
        *,
        headers: dict[str, str],
        query_params: dict[str, str],
        raw_body: bytes,
        credentials: dict[str, str],
    ) -> dict[str, Any]:
        """Verify vendor authenticity and normalize inbound payload without secret leakage."""
        ...


class AdapterPluginRegistry:
    """In-memory registry for built-in and hot-pluggable external protocol adapters."""

    def __init__(self) -> None:
        self._plugins: dict[str, ExternalAdapterPlugin] = {}
        self._by_connector_type: dict[str, ExternalAdapterPlugin] = {}

    def register(self, plugin: ExternalAdapterPlugin) -> None:
        self._plugins[plugin.adapter_id] = plugin
        self._by_connector_type[plugin.connector_type] = plugin

    def get(self, adapter_id: str) -> ExternalAdapterPlugin:
        key = adapter_id.strip()
        if key in self._plugins:
            return self._plugins[key]
        upper = key.upper()
        if upper in self._by_connector_type:
            return self._by_connector_type[upper]
        raise KeyError(f"Unknown adapter plugin: {adapter_id}")

    def find_by_connector_type(self, connector_type: str) -> ExternalAdapterPlugin | None:
        return self._by_connector_type.get(connector_type.strip().upper())

    def list_public_metadata(self, configured_credentials: dict[str, dict[str, str]] | None = None) -> list[dict[str, Any]]:
        creds_map = configured_credentials or {}
        items: list[dict[str, Any]] = []
        for aid, plugin in self._plugins.items():
            creds = creds_map.get(aid, {})
            configured = all(bool(str(creds.get(k, "")).strip()) for k in plugin.required_credentials)
            items.append({
                "adapter_id": plugin.adapter_id,
                "display_name": plugin.display_name,
                "connector_type": plugin.connector_type,
                "required_credentials": list(plugin.required_credentials),
                "configured": configured,
            })
        return items
