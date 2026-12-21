"""Dev-time compiler for read-only AgentX contract bundles.

This tool is NOT imported at runtime. It is the only place that parses YAML
contract sources and converts them into validated JSON snapshots that the
stdlib-only Explorer bridge can load without pyyaml.

Honesty rules:
- File-backed bundles can never claim ``LIVE`` provenance.
- ``verification`` (including ``NOT_RUN``) is copied verbatim and never upgraded.
- Source hashes are recorded for traceability.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(REPO_ROOT), str(REPO_ROOT / "src")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from playground.contract_bridge import (  # noqa: E402
    BUNDLE_KIND,
    BUNDLE_VERSION,
    MAX_BUNDLE_BYTES,
    READ_ONLY_PROVENANCE,
    has_cyrillic,
    read_file_bounded,
    validate_bundle,
)

from sobol_agentx.schema import validate_document  # noqa: E402


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_sha256(document: Any) -> str:
    encoded = json.dumps(
        document, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return _sha256_bytes(encoded)


def _errors(document: Any, schema: str) -> str:
    envelope = validate_document(document, schema)
    return "; ".join(
        f"{item.field_path or '/'}: {item.message}" for item in envelope.errors
    )


def compile_bundle(
    contract_path: str | Path,
    *,
    capability_index_path: str | Path | None = None,
    provenance: str | None = None,
) -> dict[str, Any]:
    source_path = Path(contract_path)
    raw_contract = read_file_bounded(
        source_path, MAX_BUNDLE_BYTES, label="Contract source"
    )
    try:
        source_text = raw_contract.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("Contract source must be valid UTF-8") from None
    try:
        source_contract = yaml.safe_load(source_text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        line = getattr(mark, "line", None)
        column = getattr(mark, "column", None)
        if isinstance(line, int) and isinstance(column, int):
            raise ValueError(
                "Contract source must be valid YAML "
                f"(line {line + 1}, column {column + 1})"
            ) from None
        raise ValueError("Contract source must be valid YAML") from None
    except Exception:
        # Constructor errors (ValueError/TypeError/OverflowError) can embed raw
        # source scalars in str(exc); never echo them back to callers.
        raise ValueError(
            "invalid YAML document: scalar construction error"
        ) from None
    if not isinstance(source_contract, dict):
        raise ValueError("Contract source must be a YAML mapping")
    original_provenance = source_contract.get("provenance")
    if provenance is None:
        if original_provenance in READ_ONLY_PROVENANCE:
            resolved_provenance = original_provenance
        elif original_provenance in {
            "DEGRADED_UNKNOWN",
            "PACKAGE_REHEARSAL",
            "RECORDED_REPLAY",
        }:
            raise ValueError(
                f"Contract source provenance {original_provenance!r} cannot be "
                "rewritten silently; pass --provenance explicitly"
            )
        else:
            resolved_provenance = "CONTRACT_SNAPSHOT"
    else:
        resolved_provenance = provenance
    if resolved_provenance == "LIVE":
        raise ValueError("File-backed contract bundles cannot claim provenance LIVE")
    if resolved_provenance not in READ_ONLY_PROVENANCE:
        raise ValueError(
            "Provenance must be one of " + ", ".join(sorted(READ_ONLY_PROVENANCE))
        )

    compiled_contract = json.loads(json.dumps(source_contract))
    compiled_contract["provenance"] = resolved_provenance
    # Honesty: verification status/evidence are never touched or upgraded here.
    contract_errors = _errors(compiled_contract, "agentx-contract.v2")
    if contract_errors:
        raise ValueError(f"Compiled contract failed schema validation: {contract_errors}")

    source_metadata: dict[str, Any] = {
        "contract_name": source_path.name,
        "contract_sha256": _canonical_sha256(compiled_contract),
        "original_provenance": original_provenance,
    }
    capability_index: dict[str, Any] | None = None
    if capability_index_path is not None:
        index_path = Path(capability_index_path)
        raw_index = read_file_bounded(
            index_path, MAX_BUNDLE_BYTES, label="Capability index"
        )
        try:
            loaded_index = json.loads(raw_index.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Capability index must be valid UTF-8 JSON: {exc}") from None
        index_errors = _errors(loaded_index, "capability-index")
        if index_errors:
            raise ValueError(f"Capability index failed schema validation: {index_errors}")
        capability_index = loaded_index
        source_metadata["capability_index_name"] = index_path.name
        source_metadata["capability_index_sha256"] = _sha256_bytes(raw_index)

    bundle: dict[str, Any] = {
        "bundle_version": BUNDLE_VERSION,
        "kind": BUNDLE_KIND,
        "provenance": resolved_provenance,
        "source_sha256": _sha256_bytes(raw_contract),
        "source": source_metadata,
        "contract": compiled_contract,
    }
    if capability_index is not None:
        bundle["capability_index"] = capability_index
    validate_bundle(bundle)
    return bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", help="Path to AgentX v2 YAML contract")
    parser.add_argument("--capability-index", default=None)
    parser.add_argument("--output", "-o", required=True)
    parser.add_argument(
        "--provenance",
        default=None,
        choices=sorted(READ_ONLY_PROVENANCE),
        help="Honest read-only provenance (defaults to source read-only value or CONTRACT_SNAPSHOT)",
    )
    parser.add_argument(
        "--require-english", action="store_true", help="Reject bundles containing Cyrillic text"
    )
    args = parser.parse_args(argv)
    try:
        bundle = compile_bundle(
            args.contract,
            capability_index_path=args.capability_index,
            provenance=args.provenance,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.require_english and has_cyrillic(json.dumps(bundle, ensure_ascii=False)):
        print("error: bundle contains Cyrillic text", file=sys.stderr)
        return 1
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{output.name}.", suffix=".tmp", dir=str(output.parent)
    )
    handle = None
    try:
        handle = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, output)
    except BaseException:
        if handle is None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    print(
        json.dumps(
            {
                "output": str(output),
                "provenance": bundle["provenance"],
                "source_sha256": bundle["source_sha256"],
                "verification_status": bundle["contract"].get("verification", {}).get("status"),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
