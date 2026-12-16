"""Detached Ed25519 signatures over the exact bytes of restreet-release.json."""
from pathlib import Path
import re


def public_key(root):
    try:
        text = (Path(root) / "release-key.pub").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        text = ""
    if not re.fullmatch("[0-9a-f]{64}", text):
        raise ValueError("This launcher has no release verification key")
    return bytes.fromhex(text)


def verify(root, body, signature):
    key = public_key(root)
    if not re.fullmatch(rb"[0-9a-f]{128}\n?", signature):
        raise ValueError("Malformed release signature")
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        raise ValueError("Install Python cryptography to verify release signatures") from None
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(bytes.fromhex(signature.decode("ascii")), body)
    except InvalidSignature:
        raise ValueError("Invalid release signature") from None


def sign(root, body, secret):
    """Only invoked by the release job. Verify against the pinned key before returning."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if not re.fullmatch("[0-9a-f]{64}", secret):
        raise ValueError("Missing or invalid RESTREET_SIGNING_SEED")
    signature = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(secret)).sign(body)
    encoded = signature.hex().encode("ascii") + b"\n"
    verify(root, body, encoded)
    return encoded
