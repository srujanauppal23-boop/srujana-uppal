"""Capstone 1 (IoT Fleet): Test missing file recovery, quarantine, and memory speedup."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from capstone_1_iot.agent import run_agent
from capstone_1_iot.ingest import ingest_domain_kb
from capstone_1_iot.tools import TOOL_REGISTRY, list_dir, query_specs, read_telemetry, summarize_quarantine


def test_iot_tools_handle_missing_and_corrupt(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "bad.json").write_text('[{"node_id": "N1", "bus_v": "NaN", "vds_peak_v": 50, "temp_c": 40}]', encoding="utf-8")
    miss = read_telemetry(tmp_path, "nope.json")
    assert miss["ok"] is False and miss["hints"] == ["data/bad.json"]

    res = read_telemetry(tmp_path, "data/bad.json")
    assert res["ok"] is True and len(res["quarantined"]) == 1 and len(res["records"]) == 0
    assert list_dir(tmp_path, "data")["ok"] is True


def test_iot_agent_self_heal_and_recall(tmp_path: Path):
    shutil.copytree(Path(__file__).resolve().parent / "data", tmp_path / "data")
    goal = "Diagnose IoT fleet overvoltage and thermal anomalies."
    r1 = run_agent(goal, workdir=tmp_path, mock_llm=True)
    trace1 = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(row["status"] == "error" for row in trace1)
    assert any(row["status"] == "recovered" for row in trace1)
    assert (tmp_path / "out" / "iot_report.md").exists()

    r2 = run_agent(goal, workdir=tmp_path, mock_llm=True)
    assert r2["recalled"] >= 1
    assert r2["steps"] < r1["steps"]


def test_rag_empty_kb_and_dynamic_spec_thresholds(tmp_path: Path):
    # 1. Empty KB must be reported clearly
    empty_res = query_specs(tmp_path, "MOSFET max Vds")
    assert empty_res["ok"] is False
    assert empty_res["error"] == "EmptyKnowledgeBase"

    # 2. Custom spec thresholds in KB must drive diagnosis (proving no hardcoded dependency)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "mosfet_limits.md").write_text(
        "# Custom Limits\n"
        "- MOSFET custom max Vds = 60 V; keep inductive ringing below 50 V via TVS clamp.\n"
        "- Continuous junction temperature must remain below 70 C in sealed IP65 enclosures.\n"
        "- Supply bus brownout threshold: 20.0 V minimum for 24 V industrial rail.\n",
        encoding="utf-8",
    )
    (data_dir / "fleet_telemetry.json").write_text(
        json.dumps([
            {"node_id": "N_CUSTOM", "bus_v": 19.5, "vds_peak_v": 65.0, "temp_c": 75.0},
            {"node_id": "N_MISSING", "bus_v": 24.0},
        ]),
        encoding="utf-8",
    )
    assert ingest_domain_kb(data_dir, tmp_path / "capstone_memory") >= 3

    run_agent("Diagnose IoT fleet overvoltage and thermal anomalies.", workdir=tmp_path, mock_llm=True)
    report = (tmp_path / "out" / "iot_report.md").read_text(encoding="utf-8")
    assert "N_CUSTOM" in report
    assert "60.0 V" in report
    assert "70.0 C" in report
    assert "20.0 V" in report
    assert "mosfet_limits.md" in report
    assert "Quarantined Corrupt Rows**: 1" in report


def test_malformed_json_quarantine_and_custom_tool(tmp_path: Path):
    assert "summarize_quarantine" in TOOL_REGISTRY
    assert len(TOOL_REGISTRY) >= 5

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    # Malformed JSON syntax (missing closing bracket, extra trailing garbage) with 1 valid object inside
    (data_dir / "broken.json").write_text(
        '[{"node_id": "N_OK", "bus_v": 24.0, "vds_peak_v": 40.0, "temp_c": 45.0}, {broken_json',
        encoding="utf-8",
    )
    res = read_telemetry(tmp_path, "data/broken.json")
    assert res["ok"] is True
    assert len(res["records"]) == 1
    assert res["records"][0]["node_id"] == "N_OK"
    assert any(q["reason"] == "malformed_json" for q in res["quarantined"])

    summary = summarize_quarantine(tmp_path)
    assert summary["ok"] is True
    assert summary["total_quarantined"] >= 1
    assert summary["reasons"]["malformed_json"] == 1
