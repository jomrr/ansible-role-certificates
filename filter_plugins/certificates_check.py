"""Check a host's slurped TLS artifacts and return only certificate-scoped diagnostics."""

import warnings
from base64 import b64decode
from collections.abc import Callable
from typing import Any

from ansible.errors import AnsibleError, AnsibleFilterError
from ansible.utils.display import Display
from jinja2 import Environment, pass_environment


def _info(env: Environment, plugin: str, pem: str | bytes) -> dict[str, Any]:
    result = env.call_filter(f"community.crypto.{plugin}", pem)
    if not isinstance(result, dict):
        raise AnsibleFilterError("Invalid PEM data")
    return result


def _bundle_matches(env: Environment, pem: bytes, leaf: dict[str, Any]) -> bool:
    blocks = env.call_filter("community.crypto.split_pem", pem)
    if not isinstance(blocks, list):
        return False
    keys = [
        block for block in blocks if block.splitlines()[0].endswith("PRIVATE KEY-----")
    ]
    cert = next(
        (block for block in blocks if block.startswith("-----BEGIN CERTIFICATE-----")),
        None,
    )
    return (
        cert is not None
        and len(keys) == 1
        and _info(env, "x509_certificate_info", cert)["fingerprints"]["sha256"]
        == leaf["fingerprints"]["sha256"]
        and _info(env, "openssl_privatekey_info", keys[0])["public_key"]
        == leaf["public_key"]
    )


def _check_certificate(
    env: Environment, sources: dict[str, str], content: dict[str, str]
) -> str:
    """Check only the first public certificate in each artifact and the declared keys."""
    public = {}
    kind = "certificate"
    try:
        for kind in ("certificate", "chain", "fullchain"):
            if kind in sources:
                public[kind] = _info(
                    env, "x509_certificate_info", b64decode(content[sources[kind]])
                )
                if not public[kind]["public_key"]:
                    return f"Missing public key in {kind}"
        leaf = public["certificate"]
        if (
            "fullchain" in public
            and public["fullchain"]["fingerprints"]["sha256"]
            != leaf["fingerprints"]["sha256"]
        ):
            return "Fullchain does not start with the certificate"
        if "private_key" in sources:
            kind = "private_key"
            key = _info(
                env, "openssl_privatekey_info", b64decode(content[sources[kind]])
            )
            if key["public_key"] != leaf["public_key"]:
                return "Certificate and private key do not match"
        if "bundle" in sources:
            kind = "bundle"
            if not _bundle_matches(env, b64decode(content[sources[kind]]), leaf):
                return "Bundle certificate or private key does not match"
    except (AnsibleError, ValueError):
        # Parser diagnostics may contain input bytes. Only forward public identifiers.
        return f"Cannot parse {kind}"
    return ""


class FilterModule:
    """Controller filters for the certificates role."""

    @staticmethod
    @pass_environment
    def check(
        env: Environment, sources: dict[str, dict[str, str]], content: dict[str, str]
    ) -> list[str]:
        """Identify rejected candidates without including their contents in task results."""
        errors = []
        with warnings.catch_warnings(record=True) as notices:
            for name, artifacts in sources.items():
                error = _check_certificate(env, artifacts, content)
                if error:
                    errors.append(f"{error} for {name}.")
        for notice in notices:
            Display().warning(f"{notice.category.__name__}: {notice.message}")
        return errors

    @classmethod
    def filters(cls) -> dict[str, Callable[..., Any]]:
        """Register PEM validation filters."""
        return {"certificates_check": cls.check}
