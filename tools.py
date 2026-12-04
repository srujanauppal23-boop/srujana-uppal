
"""Capstone 1 (IoT Fleet): Four sandboxed tools that move corrupt rows to quarantine."""

from __future__ import annotations

import json
import math
from pathlib import Path
import chromadb


def _safe_path(workdir: Path, filepath: str) -> Path:
    root = workdir.resolve()
    target = (root / filepath).resolve()
    if target != root and root not in target.parents:
        raise PermissionError("Path outside workspace.")
    return target


def list_dir(workdir: Path, directory: str = ".") -> dict:
    try:
        target = _safe_path(workdir, directory)
        if not target.is_dir():
            return {
                "ok": False,
                "error": "FileNotFoundError",
                "detail": f"Missing directory '{directory}'."
            }

        return {
            "ok": True,
            "entries": sorted(
                p.name + ("/" if p.is_dir() else "")
                for p in target.iterdir()
            )
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": type(exc).__name__,
            "detail": str(exc)
        }


def read_telemetry(workdir: Path, filepath: str) -> dict:
    try:
        target = _safe_path(workdir, filepath)

        if not target.is_file():
            data_dir = _safe_path(workdir, "data")
            hints = (
                sorted(f"data/{p.name}" for p in data_dir.iterdir() if p.is_file())
                if data_dir.is_dir() else []
            )
            return {
                "ok": False,
                "error": "FileNotFoundError",
                "detail": f"Missing '{filepath}'.",
                "hints": hints
            }

        raw_text = target.read_text(encoding="utf-8")
        malformed_quarantine: list[dict] = []
        try:
            raw = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            # Recover any valid JSON objects from malformed text and quarantine the syntax error
            decoder = json.JSONDecoder()
            recovered: list = []
            idx = 0
            while idx < len(raw_text):
                brace = raw_text.find("{", idx)
                if brace == -1:
                    break
                try:
                    obj, end_idx = decoder.raw_decode(raw_text, brace)
                    recovered.append(obj)
                    idx = end_idx
                except json.JSONDecodeError:
                    idx = brace + 1
            malformed_quarantine.append({
                "index": -1,
                "reason": "malformed_json",
                "detail": str(exc),
            })
            raw = recovered

        if not isinstance(raw, list):
            quarantined = [{
                "index": -1,
                "reason": "schema_error",
                "detail": "Expected JSON list of telemetry records.",
            }]
            quarantine_dir = _safe_path(workdir, "quarantine")
            quarantine_dir.mkdir(parents=True, exist_ok=True)
            (quarantine_dir / f"{target.stem}_quarantine.json").write_text(
                json.dumps(quarantined, indent=2),
                encoding="utf-8",
            )
            return {
                "ok": True,
                "filepath": filepath,
                "records": [],
                "quarantined": quarantined,
            }

        valid = []
        quarantined = list(malformed_quarantine)

        for idx, row in enumerate(raw):
            if not isinstance(row, dict) or "node_id" not in row:
                quarantined.append({
                    "index": idx,
                    "reason": "malformed_row"
                })
                continue

            required = ("bus_v", "vds_peak_v", "temp_c")
            missing_fields = [k for k in required if k not in row]
            if missing_fields:
                quarantined.append({
                    "index": idx,
                    "node_id": row.get("node_id"),
                    "reason": f"missing_fields:{','.join(missing_fields)}"
                })
                continue

            vals = [row[k] for k in required]

            if any(
                isinstance(v, bool)
                or not isinstance(v, (int, float))
                or not math.isfinite(float(v))
                for v in vals
            ):
                quarantined.append({
                    "index": idx,
                    "node_id": row.get("node_id"),
                    "reason": "NaN_or_non_numeric"
                })
                continue

            valid.append(row)

        if quarantined:
            quarantine_dir = _safe_path(workdir, "quarantine")
            quarantine_dir.mkdir(parents=True, exist_ok=True)

            quarantine_file = quarantine_dir / f"{target.stem}_quarantine.json"

            quarantine_file.write_text(
                json.dumps(quarantined, indent=2),
                encoding="utf-8"
            )

        return {
            "ok": True,
            "filepath": filepath,
            "records": valid,
            "quarantined": quarantined
        }

    except Exception as exc:
        return {
            "ok": False,
            "error": type(exc).__name__,
            "detail": str(exc)
        }


def query_specs(workdir: Path, query_text: str, n_results: int = 5) -> dict:
    try:
        client = chromadb.PersistentClient(
            path=str(workdir / "capstone_memory")
        )
        col = client.get_or_create_collection("iot_specs")

        if col.count() == 0:
            return {
                "ok": False,
                "error": "EmptyKnowledgeBase",
                "detail": "No IoT specification rules indexed in 'iot_specs'.",
                "hits": [],
            }

        res = col.query(
            query_texts=[query_text],
            n_results=min(n_results, col.count()),
            include=["documents", "metadatas", "distances"],
        )

        docs = res["documents"][0] if res.get("documents") else []
        metas = res["metadatas"][0] if res.get("metadatas") else [{}] * len(docs)
        dists = res["distances"][0] if res.get("distances") else [0.0] * len(docs)

        return {
            "ok": True,
            "hits": [
                {
                    "text": d,
                    "source": (m or {}).get("source", "unknown"),
                    "distance": round(float(dist), 4),
                }
                for d, m, dist in zip(docs, metas, dists)
            ],
        }

    except Exception as exc:
        return {
            "ok": False,
            "error": type(exc).__name__,
            "detail": str(exc)
        }


def write_report(workdir: Path, filepath: str, content: str) -> dict:
    try:
        target = _safe_path(workdir, filepath)
        target.parent.mkdir(parents=True, exist_ok=True)

        target.write_text(content, encoding="utf-8")

        return {
            "ok": True,
            "filepath": filepath,
            "bytes_written": len(content.encode("utf-8"))
        }

    except Exception as exc:
        return {
            "ok": False,
            "error": type(exc).__name__,
            "detail": str(exc)
        }


def summarize_quarantine(workdir: Path, quarantine_dir: str = "quarantine") -> dict:
    """Custom tool: summarize all quarantined telemetry files and failure reasons."""
    try:
        q_dir = _safe_path(workdir, quarantine_dir)
        if not q_dir.is_dir():
            return {"ok": True, "files": [], "total_quarantined": 0, "reasons": {}}

        files = []
        reasons: dict[str, int] = {}
        total = 0
        for p in sorted(q_dir.glob("*_quarantine.json")):
            rows = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(rows, list):
                files.append({"file": p.name, "count": len(rows)})
                total += len(rows)
                for r in rows:
                    if isinstance(r, dict):
                        reason = str(r.get("reason", "unknown"))
                        reasons[reason] = reasons.get(reason, 0) + 1
        return {
            "ok": True,
            "files": files,
            "total_quarantined": total,
            "reasons": reasons,
        }
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "detail": str(exc)}


TOOL_REGISTRY = {
    "list_dir": list_dir,
    "read_telemetry": read_telemetry,
    "query_specs": query_specs,
    "write_report": write_report,
    "summarize_quarantine": summarize_quarantine,
}
