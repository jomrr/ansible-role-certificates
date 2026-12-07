"""Resolve a consumer's certificate paths once and retain their service ownership."""

import os.path
import re
from collections.abc import Callable
from typing import Any

from ansible.errors import AnsibleFilterError

SUFFIXES = {
    "certificate": ".crt",
    "chain": "-chain.pem",
    "fullchain": "-fullchain.pem",
    "private_key": ".key",
    "bundle": "-bundle.pem",
}


def _artifacts(
    name: str,
    entry: dict[str, Any],
    directories: dict[str, str],
    defaults: dict[str, str],
) -> dict[str, dict[str, Any]]:
    files = {}
    for kind, artifact in entry.items():
        if kind not in SUFFIXES:
            continue
        if not os.path.isabs(artifact["src"]):
            raise AnsibleFilterError(
                f"{name}: {kind} source must be absolute: {artifact['src']}"
            )
        access = "private" if kind in ("private_key", "bundle") else "public"
        spec = {"owner": defaults["owner"], "group": defaults["group"], **artifact}
        if "acl" not in artifact:
            spec.setdefault("mode", defaults[access])
        spec["src"] = os.path.normpath(artifact["src"])
        spec["path"] = os.path.join(directories[access], name + SUFFIXES[kind])
        files[kind] = spec
    return files


def _links(
    name: str, declared: list[dict[str, str]], files: dict[str, dict[str, Any]]
) -> list[dict[str, str]]:
    links = []
    for link in declared:
        path, kind = link["path"], link["artifact"]
        if not os.path.isabs(path) or kind not in files:
            raise AnsibleFilterError(
                f"{name}: link {path} needs an absolute path and a declared {kind} artifact."
            )
        links.append({"path": path, "src": files[kind]["path"]})
    return links


class FilterModule:
    """Controller filters for the certificates role."""

    @staticmethod
    def layout(
        entries: list[dict[str, Any]],
        directories: dict[str, str],
        defaults: dict[str, str],
    ) -> dict[str, Any]:
        """Build file and link batches without reading or retaining any PEM contents."""
        layout: dict[str, Any] = {
            "files": [],
            "links": [],
            "sources": {},
            "destinations": {},
            "handlers": {},
        }
        destinations = layout["destinations"]
        for entry in entries:
            name = str(entry["name"])
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
                raise AnsibleFilterError(
                    f"Invalid certificate filename stem: {name!r}."
                )
            files = _artifacts(name, entry, directories, defaults)
            links = _links(name, entry.get("links", []), files)
            for item in [*files.values(), *links]:
                path = os.path.normpath(item["path"])
                if path in destinations:
                    raise AnsibleFilterError(
                        f"{name}: destination {path} is already declared by {destinations[path]}."
                    )
                destinations[path] = name
            layout["sources"][name] = {
                kind: file["src"] for kind, file in files.items()
            }
            layout["handlers"][name] = entry["notify"]
            layout["files"].extend(files.values())
            layout["links"].append({"name": name, "links": links})
        return layout

    @staticmethod
    def file_contents(
        files: list[dict[str, Any]], content: dict[str, str]
    ) -> list[dict[str, Any]]:
        """Replace each source path with the exact base64 bytes verified on the controller."""
        result = []
        for spec in files:
            attributes = spec.copy()
            attributes["content"] = content[attributes.pop("src")]
            result.append(attributes)
        return result

    @classmethod
    def filters(cls) -> dict[str, Callable[..., Any]]:
        """Register certificate layout filters."""
        return {
            "certificates_layout": cls.layout,
            "certificates_file_contents": cls.file_contents,
        }
