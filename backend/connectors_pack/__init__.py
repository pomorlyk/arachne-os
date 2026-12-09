"""Built-in External Protocol Adapter Plugins Pack for Arachne-OS 2.0."""
from __future__ import annotations

from connectors_pack.einvoice_nuonuo_baiwang import EInvoiceNuonuoBaiwangAdapter
from connectors_pack.erp_kingdee_wdt import ERPKingdeeWDTAdapter
from connectors_pack.protocol import (
    AdapterPayloadError,
    AdapterPluginRegistry,
    AdapterVerificationError,
    ExternalAdapterPlugin,
)
from connectors_pack.wecom_aes_callback import (
    WeComAESCallbackAdapter,
    aes256_cbc_decrypt,
    aes256_cbc_encrypt,
    aes256_decrypt_block,
    aes256_encrypt_block,
    compute_wecom_msg_signature,
    decrypt_wecom_message,
    encrypt_wecom_message,
    verify_wecom_url,
)


def create_default_adapter_registry() -> AdapterPluginRegistry:
    registry = AdapterPluginRegistry()
    registry.register(WeComAESCallbackAdapter())
    registry.register(EInvoiceNuonuoBaiwangAdapter())
    registry.register(ERPKingdeeWDTAdapter())
    return registry


__all__ = [
    "AdapterPayloadError",
    "AdapterPluginRegistry",
    "AdapterVerificationError",
    "EInvoiceNuonuoBaiwangAdapter",
    "ERPKingdeeWDTAdapter",
    "ExternalAdapterPlugin",
    "WeComAESCallbackAdapter",
    "aes256_cbc_decrypt",
    "aes256_cbc_encrypt",
    "aes256_decrypt_block",
    "aes256_encrypt_block",
    "compute_wecom_msg_signature",
    "create_default_adapter_registry",
    "decrypt_wecom_message",
    "encrypt_wecom_message",
    "verify_wecom_url",
]
