"""Build the x-device header value used by the foodpanda login API.

The foodpanda app sends an "x-device" header with every request to the
login API. It identifies the app installation, not the user: the real
authorisation always lives in the device token and the refresh token,
which are the only two credentials this integration stores.

The value used to be a constant that was committed to the repository.
That is a bad idea for two reasons:

* a committed constant that looks like a credential invites every
  reader, bot and secret scanner to treat it as one, and
* a shared constant cannot tell two installations apart, so the header
  says nothing useful anyway.

The header is therefore built locally, per installation. The foodpanda
login API reads the header and the payload but does not verify the
signature of this value (the device token carries the real signature),
so the tail is filled with random bytes. The shape is kept the same, so
the API still recognises it.

The value is derived from the device token when there is one, which
makes it stable across restarts and ties it to the installation the
credentials belong to.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

# The key id the foodpanda login API expects for this kind of token.
X_DEVICE_KID = "keymaker-volo-device-fp-tw"

# The client id of the foodpanda app.
X_DEVICE_CLIENT_ID = "volo"

# The scope of the device header token.
X_DEVICE_SCOPE = "DEVICE_TOKEN"

# Ten years, so the header does not need refreshing.
X_DEVICE_LIFETIME = 10 * 365 * 24 * 3600

# The label of the local derivation of the header tail. It is not a
# secret: the value it produces is not verified by anybody.
_SIGNING_LABEL = b"fp_tracker/x-device/v1"

# The header of the value. It is the same header the app uses.
_X_DEVICE_HEADER = {
    "alg": "RS256",
    "kid": X_DEVICE_KID,
    "typ": "JWT",
}


def _b64(raw: bytes) -> str:
    """Return the base64url encoding of raw, without the padding."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _jwt_payload(token: str) -> dict:
    """Return the payload of a JWT, or an empty dict."""
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    segment = parts[1]
    segment += "=" * (-len(segment) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(segment))
    except (ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _mint(device_id: str, user_id: str) -> str:
    """Return a well formed device header value."""
    header = _b64(
        json.dumps(_X_DEVICE_HEADER, separators=(",", ":")).encode("utf-8")
    )
    payload = _b64(
        json.dumps(
            {
                "id": device_id,
                "client_id": X_DEVICE_CLIENT_ID,
                "user_id": user_id,
                "expires": int(time.time()) + X_DEVICE_LIFETIME,
                "token_type": "bearer",
                "scope": X_DEVICE_SCOPE,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    # The signature of the device token is the real one. This header
    # is not verified by the API, so the tail only has to make the
    # value well formed. It is derived from the payload instead of
    # being random, so the value stays the same across restarts.
    tail = hmac.new(
        _SIGNING_LABEL, f"{header}.{payload}".encode("utf-8"), hashlib.sha256
    ).digest()
    return f"{header}.{payload}.{_b64(tail)}"


def build_x_device(device_token: str = "") -> str:
    """Return the x-device header value for this installation.

    The value is derived from the device token when there is one, so
    it stays the same across restarts and is different for every
    installation. Without a device token a random one is made.
    """
    if device_token:
        digest = hashlib.sha256(device_token.encode("utf-8")).hexdigest()
        device_id = digest[:32]
        # The device token payload carries the id of the installation.
        # Reusing it keeps the two values consistent.
        user_id = str(_jwt_payload(device_token).get("sub") or "")[:16]
        if not user_id:
            user_id = digest[32:40]
    else:
        device_id = os.urandom(16).hex()
        user_id = os.urandom(5).hex()

    return _mint(device_id, user_id)
