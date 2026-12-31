---
name: verify-poc
description: Evidence Gate - validate raw differential response proof to prevent hallucinations.
arguments:
  - name: finding_id
    description: Unique finding ID or draft vulnerability description
    required: true
---

# /verify-poc Command

Validate Proof of Concept through the Evidence Gate.

## Execution Steps
1. Require reproducible CLI command (`curl`, script, packet).
2. Capture a baseline: the response to the same request without the payload.
3. Validate that the differential indicator (string reflection, status code, or error banner) is in the raw response and absent from the baseline.
4. Compute SHA-256 hash of `REQ + RESP + BASELINE`.
5. Register finding as `CONFIRMED`. If pattern fails, discard as hallucination.
