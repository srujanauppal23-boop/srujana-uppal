## IoT Fleet Anomaly Diagnosis

**Critical Overvoltage (Vds > 100V):**
- NODE-02: 108.5V, 94.8°C
- NODE-07: 115.0V, 91.0°C
- NODE-11: 105.0V, 96.0°C
*Action: Immediate isolation. Exceeds IRF540N 100V max and 85V ringing limit.*

**Thermal Anomalies (Temp > 85°C):**
- NODE-06: 86.5°C (Overheating)
- NODE-02, 07, 11: Also exceed thermal limits due to overvoltage.

**Brownout (Bus < 18V):**
- NODE-04: 11.2V
- NODE-08: 10.5V
- NODE-12: 12.0V
*Action: Check power supply integrity and cabling.*