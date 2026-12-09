"""Enterprise WeCom (WXBizMsgCrypt) AES-256-CBC + SHA1 Callback Adapter (FIPS-197 Zero-Dep)."""
from __future__ import annotations

import base64
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import os
import re
import struct
from typing import TYPE_CHECKING, Any
import xml.etree.ElementTree as ET

from connectors_pack.protocol import AdapterPayloadError, AdapterVerificationError, ExternalAdapterPlugin
from core.schemas import BlackBoxTaskCard

if TYPE_CHECKING:
    from core.external_connectors import ConnectorBinding

# Standard FIPS-197 S-box and inverse S-box
_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_INV_SBOX = tuple(_SBOX.index(i) for i in range(256))
_RCON = (0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)
_XXE_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else ((a << 1) & 0xFF)


def _gf_mul(a: int, b: int) -> int:
    out = 0
    for _ in range(8):
        if b & 1:
            out ^= a
        a = _xtime(a)
        b >>= 1
    return out


_MUL2 = tuple(_xtime(i) for i in range(256))
_MUL3 = tuple(_xtime(i) ^ i for i in range(256))
_MUL9 = tuple(_gf_mul(i, 9) for i in range(256))
_MUL11 = tuple(_gf_mul(i, 11) for i in range(256))
_MUL13 = tuple(_gf_mul(i, 13) for i in range(256))
_MUL14 = tuple(_gf_mul(i, 14) for i in range(256))


def _expand_key_256(key: bytes) -> list[list[int]]:
    if len(key) != 32:
        raise ValueError("AES-256 requires a 32-byte key")
    words: list[list[int]] = [list(key[4 * i : 4 * i + 4]) for i in range(8)]
    for i in range(8, 60):
        temp = list(words[i - 1])
        if i % 8 == 0:
            temp = [_SBOX[temp[1]] ^ _RCON[i // 8], _SBOX[temp[2]], _SBOX[temp[3]], _SBOX[temp[0]]]
        elif i % 8 == 4:
            temp = [_SBOX[b] for b in temp]
        prev = words[i - 8]
        words.append([prev[j] ^ temp[j] for j in range(4)])
    return [words[4 * r] + words[4 * r + 1] + words[4 * r + 2] + words[4 * r + 3] for r in range(15)]


def _add_round_key(state: list[int], rkey: list[int]) -> None:
    for i in range(16):
        state[i] ^= rkey[i]


def aes256_encrypt_block(key: bytes, block: bytes) -> bytes:
    """Encrypt one 16-byte block using NIST FIPS-197 AES-256."""
    if len(block) != 16:
        raise ValueError("AES block must be exactly 16 bytes")
    rkeys = _expand_key_256(key)
    s = list(block)
    _add_round_key(s, rkeys[0])
    for rnd in range(1, 15):
        for i in range(16):
            s[i] = _SBOX[s[i]]
        # ShiftRows (column-major layout: row r, col c -> index 4*c + r)
        s[1], s[5], s[9], s[13] = s[5], s[9], s[13], s[1]
        s[2], s[6], s[10], s[14] = s[10], s[14], s[2], s[6]
        s[3], s[7], s[11], s[15] = s[15], s[3], s[7], s[11]
        if rnd < 14:
            for c in range(0, 16, 4):
                a0, a1, a2, a3 = s[c], s[c + 1], s[c + 2], s[c + 3]
                s[c] = _MUL2[a0] ^ _MUL3[a1] ^ a2 ^ a3
                s[c + 1] = a0 ^ _MUL2[a1] ^ _MUL3[a2] ^ a3
                s[c + 2] = a0 ^ a1 ^ _MUL2[a2] ^ _MUL3[a3]
                s[c + 3] = _MUL3[a0] ^ a1 ^ a2 ^ _MUL2[a3]
        _add_round_key(s, rkeys[rnd])
    return bytes(s)


def aes256_decrypt_block(key: bytes, block: bytes) -> bytes:
    """Decrypt one 16-byte block using NIST FIPS-197 AES-256."""
    if len(block) != 16:
        raise ValueError("AES block must be exactly 16 bytes")
    rkeys = _expand_key_256(key)
    s = list(block)
    _add_round_key(s, rkeys[14])
    for rnd in range(13, -1, -1):
        s[1], s[5], s[9], s[13] = s[13], s[1], s[5], s[9]
        s[2], s[6], s[10], s[14] = s[10], s[14], s[2], s[6]
        s[3], s[7], s[11], s[15] = s[7], s[11], s[15], s[3]
        for i in range(16):
            s[i] = _INV_SBOX[s[i]]
        _add_round_key(s, rkeys[rnd])
        if rnd > 0:
            for c in range(0, 16, 4):
                a0, a1, a2, a3 = s[c], s[c + 1], s[c + 2], s[c + 3]
                s[c] = _MUL14[a0] ^ _MUL11[a1] ^ _MUL13[a2] ^ _MUL9[a3]
                s[c + 1] = _MUL9[a0] ^ _MUL14[a1] ^ _MUL11[a2] ^ _MUL13[a3]
                s[c + 2] = _MUL13[a0] ^ _MUL9[a1] ^ _MUL14[a2] ^ _MUL11[a3]
                s[c + 3] = _MUL11[a0] ^ _MUL13[a1] ^ _MUL9[a2] ^ _MUL14[a3]
    return bytes(s)


def aes256_cbc_encrypt(key: bytes, iv: bytes, plaintext: bytes) -> bytes:
    """Encrypt 16-byte-aligned plaintext using AES-256-CBC."""
    if len(iv) != 16:
        raise ValueError("AES-CBC requires a 16-byte IV")
    if len(plaintext) % 16 != 0:
        raise ValueError("CBC plaintext must be 16-byte aligned")
    out = bytearray()
    prev = iv
    for pos in range(0, len(plaintext), 16):
        blk = bytes(plaintext[pos + i] ^ prev[i] for i in range(16))
        cipher = aes256_encrypt_block(key, blk)
        out.extend(cipher)
        prev = cipher
    return bytes(out)


def aes256_cbc_decrypt(key: bytes, iv: bytes, ciphertext: bytes) -> bytes:
    """Decrypt 16-byte-aligned ciphertext using AES-256-CBC."""
    if len(iv) != 16:
        raise ValueError("AES-CBC requires a 16-byte IV")
    if not ciphertext or len(ciphertext) % 16 != 0:
        raise AdapterVerificationError("INVALID_CIPHERTEXT_LENGTH", status_code=403)
    out = bytearray()
    prev = iv
    for pos in range(0, len(ciphertext), 16):
        cblk = ciphertext[pos : pos + 16]
        pblk = aes256_decrypt_block(key, cblk)
        out.extend(bytes(pblk[i] ^ prev[i] for i in range(16)))
        prev = cblk
    return bytes(out)


def _decode_wecom_aes_key(encoding_aes_key: str) -> bytes:
    cleaned = encoding_aes_key.strip()
    if len(cleaned) != 43:
        raise AdapterVerificationError("INVALID_ENCODING_AES_KEY", status_code=403)
    try:
        key = base64.b64decode(cleaned + "=", validate=True)
    except Exception as exc:
        raise AdapterVerificationError("INVALID_ENCODING_AES_KEY", status_code=403) from exc
    if len(key) != 32:
        raise AdapterVerificationError("INVALID_ENCODING_AES_KEY", status_code=403)
    return key


def _pkcs7_pad_32(data: bytes) -> bytes:
    pad = 32 - (len(data) % 32)
    return data + bytes([pad]) * pad


def _pkcs7_unpad_32(data: bytes) -> bytes:
    if not data or len(data) % 32 != 0:
        raise AdapterVerificationError("INVALID_PKCS7_PADDING", status_code=403)
    pad = data[-1]
    bad = 0 if 1 <= pad <= 32 else 1
    start = len(data) - (pad if 1 <= pad <= 32 else 1)
    for b in data[start:]:
        bad |= b ^ pad
    if bad != 0:
        raise AdapterVerificationError("INVALID_PKCS7_PADDING", status_code=403)
    return data[: len(data) - pad]


def compute_wecom_msg_signature(token: str, timestamp: str, nonce: str, encrypt_b64: str) -> str:
    """Compute official WXBizMsgCrypt SHA1(sort(token, timestamp, nonce, encrypt))."""
    items = sorted([token, timestamp, nonce, encrypt_b64])
    return hashlib.sha1("".join(items).encode("utf-8")).hexdigest()


def encrypt_wecom_message(
    plaintext: str,
    *,
    token: str,
    encoding_aes_key: str,
    corp_id: str,
    timestamp: str,
    nonce: str,
    random16: bytes | None = None,
) -> dict[str, str]:
    """Encrypt and sign an outbound/fixture message with WeCom WXBizMsgCrypt format."""
    aes_key = _decode_wecom_aes_key(encoding_aes_key)
    iv = aes_key[:16]
    rnd = random16 if random16 is not None else os.urandom(16)
    if len(rnd) != 16:
        raise ValueError("random16 must be 16 bytes")
    msg_bytes = plaintext.encode("utf-8")
    frame = rnd + struct.pack(">I", len(msg_bytes)) + msg_bytes + corp_id.encode("utf-8")
    cipher_bytes = aes256_cbc_encrypt(aes_key, iv, _pkcs7_pad_32(frame))
    encrypt_b64 = base64.b64encode(cipher_bytes).decode("ascii")
    sig = compute_wecom_msg_signature(token, timestamp, nonce, encrypt_b64)
    return {"encrypt": encrypt_b64, "msg_signature": sig, "timestamp": timestamp, "nonce": nonce}


def decrypt_wecom_message(
    *,
    msg_signature: str,
    timestamp: str,
    nonce: str,
    encrypt_b64: str,
    token: str,
    encoding_aes_key: str,
    corp_id: str,
) -> str:
    """Verify SHA1 signature, decrypt AES-256-CBC, validate PKCS#7(32B) and corp_id."""
    if not (msg_signature.strip() and timestamp.strip() and nonce.strip() and encrypt_b64.strip()):
        raise AdapterVerificationError("MISSING_SIGNATURE", status_code=401)
    expected_sig = compute_wecom_msg_signature(token, timestamp.strip(), nonce.strip(), encrypt_b64.strip())
    if not hmac.compare_digest(expected_sig, msg_signature.strip()):
        raise AdapterVerificationError("INVALID_SIGNATURE", status_code=403)
    aes_key = _decode_wecom_aes_key(encoding_aes_key)
    iv = aes_key[:16]
    try:
        cipher_bytes = base64.b64decode(encrypt_b64.strip(), validate=True)
    except Exception as exc:
        raise AdapterVerificationError("INVALID_ENCRYPT_BASE64", status_code=403) from exc
    padded = aes256_cbc_decrypt(aes_key, iv, cipher_bytes)
    frame = _pkcs7_unpad_32(padded)
    if len(frame) < 20:
        raise AdapterVerificationError("MALFORMED_WECOM_FRAME", status_code=403)
    msg_len = struct.unpack(">I", frame[16:20])[0]
    if 20 + msg_len > len(frame):
        raise AdapterVerificationError("MALFORMED_WECOM_LENGTH", status_code=403)
    msg_bytes = frame[20 : 20 + msg_len]
    recv_id = frame[20 + msg_len :].decode("utf-8", errors="strict")
    if not hmac.compare_digest(recv_id.encode("utf-8"), corp_id.encode("utf-8")):
        raise AdapterVerificationError("CORP_ID_MISMATCH", status_code=403)
    return msg_bytes.decode("utf-8", errors="strict")


def verify_wecom_url(
    *,
    msg_signature: str,
    timestamp: str,
    nonce: str,
    echostr: str,
    token: str,
    encoding_aes_key: str,
    corp_id: str,
) -> str:
    """Handle WeCom GET URL callback verification (decrypt echostr)."""
    return decrypt_wecom_message(
        msg_signature=msg_signature,
        timestamp=timestamp,
        nonce=nonce,
        encrypt_b64=echostr,
        token=token,
        encoding_aes_key=encoding_aes_key,
        corp_id=corp_id,
    )


def _extract_encrypt_field(raw_body: bytes) -> str:
    text = raw_body.decode("utf-8", errors="strict").strip()
    if not text:
        raise AdapterPayloadError("Empty WeCom callback body")
    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except ValueError as exc:
            raise AdapterPayloadError("Invalid WeCom JSON envelope") from exc
        if not isinstance(obj, dict):
            raise AdapterPayloadError("WeCom JSON envelope must be an object")
        return str(obj.get("Encrypt") or obj.get("encrypt") or "")
    if _XXE_RE.search(text):
        raise AdapterVerificationError("XXE_FORBIDDEN", status_code=403)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise AdapterPayloadError("Invalid WeCom XML envelope") from exc
    enc = root.findtext("Encrypt") or root.findtext("encrypt") or ""
    return enc.strip()


def _parse_decrypted_wecom_payload(decrypted_text: str) -> dict[str, Any]:
    body = decrypted_text.strip()
    if body.startswith("{"):
        try:
            data = json.loads(body)
        except ValueError as exc:
            raise AdapterPayloadError("Decrypted WeCom payload is invalid JSON") from exc
        if not isinstance(data, dict):
            raise AdapterPayloadError("Decrypted WeCom JSON payload must be an object")
    else:
        if _XXE_RE.search(body):
            raise AdapterVerificationError("XXE_FORBIDDEN", status_code=403)
        try:
            root = ET.fromstring(body)
        except ET.ParseError as exc:
            raise AdapterPayloadError("Decrypted WeCom payload is neither valid JSON nor XML") from exc
        data = {child.tag: (child.text or "").strip() for child in root}

    lowered = {str(k).strip().lower(): v for k, v in data.items()}
    card_id = str(lowered.get("card_id") or "").strip()
    ticket_id = str(lowered.get("ticket_id") or "").strip()
    actor_user_id = str(lowered.get("actor_user_id") or lowered.get("fromusername") or "").strip()
    idempotency_key = str(
        lowered.get("idempotency_key") or lowered.get("msgid") or f"WECOM_{card_id or 'EVT'}"
    ).strip()
    decision = str(lowered.get("decision") or "").strip().upper()
    comment = str(lowered.get("comment") or lowered.get("content") or "企微加密审批回传").strip()
    approved_amount_raw = lowered.get("approved_amount")
    submitted_output: dict[str, Any] = {}
    if decision in {"APPROVE", "REJECT"}:
        submitted_output = {"decision": decision, "comment": comment}
        if approved_amount_raw not in (None, ""):
            try:
                dec = Decimal(str(approved_amount_raw))
            except (InvalidOperation, ValueError) as exc:
                raise AdapterPayloadError("approved_amount must be valid decimal") from exc
            if not dec.is_finite():
                raise AdapterPayloadError("approved_amount must be finite")
            submitted_output["approved_amount"] = float(dec)
    return {
        "adapter_id": "wecom_aes_callback",
        "event_type": str(lowered.get("event_type") or lowered.get("msgtype") or "wecom_callback"),
        "card_id": card_id,
        "ticket_id": ticket_id,
        "actor_user_id": actor_user_id,
        "idempotency_key": idempotency_key,
        "submitted_output": submitted_output,
        "raw_fields": data,
    }


class WeComAESCallbackAdapter(ExternalAdapterPlugin):
    """Enterprise WeCom WXBizMsgCrypt AES-256-CBC callback adapter."""

    adapter_id = "wecom_aes_callback"
    display_name = "企业微信 AES 加密回调协议"
    connector_type = "WECOM_AES_CALLBACK"
    required_credentials = ("token", "encoding_aes_key", "corp_id")

    def build_outbound_payload(
        self,
        card: BlackBoxTaskCard,
        *,
        binding: "ConnectorBinding",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del binding, config
        return {
            "protocol": "wecom_interactive_task",
            "card_id": card.card_id,
            "ticket_id": card.ticket_id,
            "target_slot_id": card.target_slot_id,
            "card_kind": card.card_kind,
            "minimized_payload": dict(card.minimized_payload),
        }

    def verify_and_parse_inbound(
        self,
        *,
        headers: dict[str, str],
        query_params: dict[str, str],
        raw_body: bytes,
        credentials: dict[str, str],
    ) -> dict[str, Any]:
        token = str(credentials.get("token") or "").strip()
        aes_key = str(credentials.get("encoding_aes_key") or "").strip()
        corp_id = str(credentials.get("corp_id") or "").strip()
        if not (token and aes_key and corp_id):
            raise AdapterVerificationError("WECOM_CREDENTIALS_NOT_CONFIGURED", status_code=403)

        lower_hdr = {k.lower(): v for k, v in headers.items()}
        msg_sig = str(query_params.get("msg_signature") or lower_hdr.get("x-wecom-signature") or "").strip()
        ts = str(query_params.get("timestamp") or lower_hdr.get("x-wecom-timestamp") or "").strip()
        nonce = str(query_params.get("nonce") or lower_hdr.get("x-wecom-nonce") or "").strip()
        encrypt_b64 = _extract_encrypt_field(raw_body)
        if not encrypt_b64:
            raise AdapterPayloadError("Missing Encrypt element in WeCom callback")
        decrypted = decrypt_wecom_message(
            msg_signature=msg_sig,
            timestamp=ts,
            nonce=nonce,
            encrypt_b64=encrypt_b64,
            token=token,
            encoding_aes_key=aes_key,
            corp_id=corp_id,
        )
        return _parse_decrypted_wecom_payload(decrypted)
