"""Who a request is from, by the signed token that Cloudflare Access adds to each one that passed its sign-in.

The token is a JWT signed with RS256 by one of the team's keys, which Cloudflare publishes. The keys are remembered,
and fetched again for a key that isn't among them, at most once a minute. Neither a token nor who sent it is logged.
"""

import base64
import binascii
import json
import logging
import re
import threading
import time
import urllib.request
from collections.abc import Callable
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

HEADER = "cf-access-jwt-assertion"
CLOCKS_DIFFER_SECONDS = 30
FETCH_AGAIN_SECONDS = 60.0
TRY_AGAIN_SECONDS = 10.0  # While there are no keys at all.
FETCH_SECONDS = 5.0
MOST_BYTES = 1_000_000
TEAM = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?")

log = logging.getLogger(__name__)

Claims = dict[str, Any]


class Denied(Exception):
    """The token doesn't prove that its sender signed in."""


class SomeoneElse(Exception):
    """The sender signed in, but isn't the one person who may answer."""


class NoKeys(Exception):
    """Cloudflare's keys can't be had just now, so nobody can be checked."""


def fetcher(url: str) -> Callable[[], Any]:
    def fetch() -> Any:
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=FETCH_SECONDS) as answer:
            return json.loads(answer.read(MOST_BYTES))

    return fetch


def _bytes(part: str) -> bytes:
    try:
        return base64.b64decode(part + "=" * (-len(part) % 4), altchars="-_", validate=True)
    except (binascii.Error, ValueError):
        raise Denied("the token is malformed") from None


def _json(part: str) -> Claims:
    try:
        found = json.loads(_bytes(part))
    except (ValueError, RecursionError):
        raise Denied("the token is malformed") from None
    if not isinstance(found, dict):
        raise Denied("the token is malformed")
    return found


def _public_keys(document: Any) -> dict[str, rsa.RSAPublicKey]:
    if not isinstance(document, dict) or not isinstance(document.get("keys"), list):
        raise ValueError("it isn't a set of keys")
    keys = {}
    for key in document["keys"]:
        if not isinstance(key, dict) or key.get("kty") != "RSA" or not isinstance(key.get("kid"), str):
            continue
        try:
            e, n = (int.from_bytes(_bytes(key[name]), "big") for name in ("e", "n"))
            keys[key["kid"]] = rsa.RSAPublicNumbers(e, n).public_key()
        except (Denied, KeyError, TypeError, ValueError):
            continue
    return keys


class Access:
    """Lets through the one person with this email who signed in to this application."""

    def __init__(
        self, team: str, audience: str, email: str, fetch: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.time,
    ):  # fmt: skip
        self.issuer = f"https://{team}.cloudflareaccess.com"
        self.audience, self.email = audience, email.strip().casefold()
        self._fetch = fetch or fetcher(f"{self.issuer}/cdn-cgi/access/certs")
        self._clock = clock
        self._keys: dict[str, rsa.RSAPublicKey] = {}
        self._fetched = float("-inf")
        self._lock = threading.Lock()

    def check(self, tokens: list[str]) -> None:
        """Fails unless there is exactly one token and it proves who sent it."""
        if len(tokens) != 1:
            raise Denied("there is no token" if not tokens else "there is more than one token")
        email = self._claims(tokens[0]).get("email")
        if not isinstance(email, str) or email.strip().casefold() != self.email:
            raise SomeoneElse

    def _claims(self, token: str) -> Claims:
        parts = token.split(".")
        if len(parts) != 3:
            raise Denied("the token is malformed")
        head = _json(parts[0])
        if head.get("alg") != "RS256" or not isinstance(head.get("kid"), str):
            raise Denied("the token isn't signed with RS256")
        signed = f"{parts[0]}.{parts[1]}".encode("ascii", "replace")
        try:
            self._key(head["kid"]).verify(_bytes(parts[2]), signed, padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature:
            raise Denied("the signature is wrong") from None
        claims = _json(parts[1])
        if claims.get("iss") != self.issuer:
            raise Denied("the token is from another team")
        audience = claims.get("aud")
        if self.audience not in (audience if isinstance(audience, list) else [audience]):
            raise Denied("the token is for another application")
        now, ends, begins = self._clock(), claims.get("exp"), claims.get("nbf")
        if type(ends) not in (int, float) or not ends + CLOCKS_DIFFER_SECONDS > now:
            raise Denied("the token has expired")
        if begins is not None and (type(begins) not in (int, float) or not begins - CLOCKS_DIFFER_SECONDS <= now):
            raise Denied("the token isn't valid yet")
        return claims

    def _key(self, name: str) -> rsa.RSAPublicKey:
        with self._lock:
            if name not in self._keys:
                self._fetch_keys()
            if not self._keys:
                raise NoKeys
            if name not in self._keys:
                raise Denied("the token is signed with a key that Cloudflare doesn't have")
            return self._keys[name]

    def _fetch_keys(self) -> None:
        if time.monotonic() - self._fetched < (FETCH_AGAIN_SECONDS if self._keys else TRY_AGAIN_SECONDS):
            return
        try:
            self._keys = _public_keys(self._fetch()) or self._keys
        except (OSError, ValueError, RecursionError) as error:
            log.warning("can't fetch the keys of Cloudflare Access: %s", type(error).__name__)
        self._fetched = time.monotonic()
