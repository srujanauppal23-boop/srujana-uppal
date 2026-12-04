
"""Capstone 1 (IoT Fleet): ReAct loop that finds and reports hardware faults."""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

try:
    from .ingest import ingest_domain_kb
    from .memory import EpisodicMemory
    from .tools import TOOL_REGISTRY
except ImportError:
    from ingest import ingest_domain_kb
    from memory import EpisodicMemory
    from tools import TOOL_REGISTRY


DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"


def _llm_decide(goal: str, trace: list[dict], precedents: list[dict]) -> dict:
    load_dotenv()
    key = os.environ.get("GROQ_API_KEY", "").strip()

    if not key or key == "gsk_replace_with_your_real_key":
        raise RuntimeError("Missing GROQ_API_KEY; use --mock-llm offline.")

    model = os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL

    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Output ONLY a single raw JSON object starting with '{' and ending with '}'. "
                    "Never write text outside JSON. "
                    'Schema: {"thought": "...", "tool": "list_dir|read_telemetry|query_specs|summarize_quarantine|write_report|FINAL_ANSWER", "args": {...}}. '
                    "Tools: list_dir(directory), read_telemetry(filepath), query_specs(query_text), summarize_quarantine(quarantine_dir), write_report(filepath, content), FINAL_ANSWER(). "
                    "Use relative workspace paths and keep report under 150 words."
                ),
            },
            {
                "role": "user",
                "content": json.dumps({
                    "goal": goal,
                    "precedents": precedents,
                    "trace": trace[-5:]
                })
            },
        ],
        "temperature": 0.1,
        "max_tokens": 550,
        "response_format": {"type": "json_object"},
    }

    if "qwen" in model.lower():
        payload["reasoning_effort"] = "none"

    resp = None

    for attempt in range(4):
        req_body = dict(payload)

        if attempt >= 1 and resp is not None and resp.status_code == 400:
            req_body["messages"] = payload["messages"] + [
                {
                    "role": "user",
                    "content": "Return ONLY a valid JSON object starting with '{'. No prose."
                }
            ]
            req_body["max_tokens"] = 700

        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json"
            },
            json=req_body,
            timeout=30,
        )

        if resp.status_code not in (400, 429) or attempt == 3:
            break

        wait_s = (
            min(float(resp.headers.get("Retry-After", 4 * (attempt + 1))), 25.0)
            if resp.status_code == 429 else 1.0
        )
        time.sleep(wait_s)

    resp.raise_for_status()

    raw = resp.json()["choices"][0]["message"]["content"].strip()
    start, end = raw.find("{"), raw.rfind("}")

    return json.loads(
        raw[start:end + 1] if start != -1 and end > start else raw
    )


def _mock_decide(
    step: int,
    trace: list[dict],
    precedents: list[dict],
    telemetry_rel: str
) -> dict:

    warm = bool(precedents)
    last_obs = trace[-1]["observation"] if trace else {}

    if warm:
        if step == 1:
            return {
                "thought": "Recall previous successful telemetry investigation.",
                "tool": "read_telemetry",
                "args": {"filepath": telemetry_rel}
            }

    else:
        if step == 1:
            return {
                "thought": "Try default telemetry filename.",
                "tool": "read_telemetry",
                "args": {"filepath": "missing_fleet.json"}
            }

        if step == 2 and not last_obs.get("ok"):
            return {
                "thought": "Recover from missing telemetry by listing data directory.",
                "tool": "list_dir",
                "args": {"directory": "data"}
            }

        if step == 3:
            entries = [
                e for e in last_obs.get("entries", [])
                if e.endswith(".json")
            ]

            target = (
                telemetry_rel
                if telemetry_rel != "data/fleet_telemetry.json"
                else f"data/{entries[0]}" if entries
                else telemetry_rel
            )

            return {
                "thought": f"Inspect discovered telemetry file {target}.",
                "tool": "read_telemetry",
                "args": {"filepath": target}
            }

    telemetry_step = next(
        (
            r["observation"]
            for r in reversed(trace)
            if r["tool"] == "read_telemetry"
            and r["observation"].get("ok")
        ),
        {}
    )

    records = telemetry_step.get("records", [])
    quarantined = telemetry_step.get("quarantined", [])

    if not any(r["tool"] == "query_specs" for r in trace):
        return {
            "thought": "Check MOSFET Vds, thermal, and brownout limits from domain specifications.",
            "tool": "query_specs",
            "args": {
                "query_text": "MOSFET max Vds, enclosure temperature, and supply bus brownout"
            }
        }

    spec_step = next(
        (r["observation"] for r in reversed(trace) if r["tool"] == "query_specs"),
        {}
    )
    spec_hits = spec_step.get("hits", []) if spec_step.get("ok") else []

    # Parse thresholds from retrieved specs; use documented safe fallbacks if RAG unavailable
    vds_max, vds_clamp, temp_max, bus_min = 100.0, 85.0, 85.0, 18.0
    sources, evidence = [], []
    for hit in spec_hits:
        text = hit.get("text", "")
        src = hit.get("source", "unknown")
        if src not in sources:
            sources.append(src)
        evidence.append(f"- {text} *(source: `{src}`)*")
        if m := re.search(r"max\s+Vds\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*V", text, re.I):
            vds_max = float(m.group(1))
        if m := re.search(r"ringing\s+below\s*([0-9]+(?:\.[0-9]+)?)\s*V", text, re.I):
            vds_clamp = float(m.group(1))
        if m := re.search(r"temperature\s+must\s+remain\s+below\s*([0-9]+(?:\.[0-9]+)?)\s*C", text, re.I):
            temp_max = float(m.group(1))
        if m := re.search(r"brownout\s+threshold:\s*([0-9]+(?:\.[0-9]+)?)\s*V", text, re.I):
            bus_min = float(m.group(1))

    rag_used = len(spec_hits) > 0
    rag_summary = (
        f"Retrieved {len(spec_hits)} rule(s) from {', '.join(sources)}"
        if rag_used
        else "RAG retrieval unavailable — used documented safe fallback thresholds (100V Vds, 85V clamp, 85C temp, 18V bus)"
    )

    fault_details = []

    for record in records:
        node_id = record["node_id"]
        issues = []

        vds = record.get("vds_peak_v", 0)
        temp = record.get("temp_c", 0)
        bus = record.get("bus_v", 24)

        if vds > vds_max:
            issues.append(f"CRITICAL overvoltage: {vds} V > {vds_max} V max Vds")
        elif vds > vds_clamp:
            issues.append(f"Voltage warning: {vds} V > {vds_clamp} V clamp")

        if temp >= temp_max:
            issues.append(f"Thermal warning: {temp} C >= {temp_max} C")

        if bus < bus_min:
            issues.append(f"Brownout warning: {bus} V < {bus_min} V")

        if issues:
            fault_details.append(
                f"- **{node_id}**: " + "; ".join(issues)
            )

    report = (
        "# IoT Fleet Fault Diagnosis Report\n\n"
        f"- **Valid Nodes Analyzed**: {len(records)}\n"
        f"- **Quarantined Corrupt Rows**: {len(quarantined)}\n"
        f"- **Specification Source**: {rag_summary}\n"
        f"- **Fault Nodes Detected**: {len(fault_details)}\n\n"
        "## Detailed Diagnosis\n\n"
        + ("\n".join(fault_details) if fault_details else "No faults detected.")
        + "\n\n## Specification Evidence\n\n"
        + ("\n".join(evidence) if evidence else "- None (RAG unavailable; fallback limits applied).")
        + "\n"
    )

    return {
        "thought": "Generate final IoT diagnostic Markdown report.",
        "tool": "write_report",
        "args": {
            "filepath": "out/iot_report.md",
            "content": report
        }
    }


def run_agent(
    goal: str,
    workdir: Path | None = None,
    db_dir: Path | None = None,
    telemetry_rel: str = "data/fleet_telemetry.json",
    max_steps: int = 10,
    mock_llm: bool = False,
) -> dict:

    workdir = Path(workdir or Path(__file__).resolve().parent)
    db_dir = Path(db_dir or workdir / "capstone_memory")

    ingest_domain_kb(workdir / "data", db_dir)

    mem = EpisodicMemory(db_dir)
    precedents = mem.recall(goal)

    trace: list[dict] = []

    for step in range(1, max_steps + 1):
        t0 = time.perf_counter()

        decision = (
            _mock_decide(step, trace, precedents, telemetry_rel)
            if mock_llm
            else _llm_decide(goal, trace, precedents)
        )

        tool = decision["tool"]
        args = decision.get("args", {})

        if tool == "FINAL_ANSWER":
            break

        fn = TOOL_REGISTRY.get(tool)

        if fn is None:
            obs = {
                "ok": False,
                "error": "UnknownTool"
            }
        else:
            try:
                obs = fn(workdir, **args)
            except Exception as exc:
                obs = {
                    "ok": False,
                    "error": type(exc).__name__,
                    "detail": str(exc)
                }

        status = "ok" if obs.get("ok") else "error"

        if status == "ok" and any(
            entry["status"] == "error" for entry in trace
        ):
            status = "recovered"

        trace.append({
            "step": step,
            "thought": decision.get("thought", ""),
            "tool": tool,
            "args": args,
            "status": status,
            "observation": obs,
            "elapsed_ms": round(
                (time.perf_counter() - t0) * 1000,
                2
            ),
        })

        if tool == "write_report" and obs.get("ok"):
            break

    trace_path = workdir / "trace.jsonl"

    trace_path.write_text(
        "\n".join(json.dumps(row) for row in trace) + "\n",
        encoding="utf-8"
    )

    lesson = (
        f"Inspect '{telemetry_rel}' directly in data/ before checking "
        "IRF540N thermal/Vds thresholds."
    )

    mem.store_aar(goal, lesson, len(trace))

    return {
        "goal": goal,
        "steps": len(trace),
        "recalled": len(precedents),
        "trace_path": str(trace_path)
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()

    ap.add_argument(
        "goal",
        nargs="?",
        default="Diagnose IoT fleet overvoltage and thermal anomalies."
    )
    ap.add_argument("--telemetry", default="data/fleet_telemetry.json")
    ap.add_argument("--mock-llm", action="store_true")

    args = ap.parse_args()

    print(json.dumps(
        run_agent(
            args.goal,
            telemetry_rel=args.telemetry,
            mock_llm=args.mock_llm
        ),
        indent=2
    ))
