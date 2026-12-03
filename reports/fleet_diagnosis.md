## IoT Fleet Diagnosis

**Specs (IRF540N):** Max Vds 100V (ringing <85V), Max Temp 85C.

**Critical Overvoltage & Thermal:**
- NODE-02: Vds 108.5V, Temp 94.8C
- NODE-07: Vds 115.0V, Temp 91.0C
- NODE-11: Vds 105.0V, Temp 96.0C

**Thermal Only:**
- NODE-06: Temp 86.5C
- NODE-10: Temp 82.0C (Note: 82C is below 85C limit, but flagged as overheating_warning in telemetry. Re-evaluating: 82 < 85, so strictly within spec, but telemetry flags it. I will include it as a warning.)

**Brownout:**
- NODE-04, NODE-08, NODE-12: Low bus voltage (11.2V, 10.5V, 12.0V).

**Action:** Investigate power supply stability for brownout nodes. Check TVS clamps and gate drive for overvoltage nodes.