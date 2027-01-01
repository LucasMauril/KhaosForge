import hashlib
import re
import time
from typing import Dict, Any, Optional

class EvidenceGate:
    """
    Validates findings to guarantee anti-hallucination.
    Findings are discarded unless differential proof is cryptographically sealed.
    """
    def __init__(self):
        self.findings: Dict[str, Dict[str, Any]] = {}

    def verify_finding(
        self,
        vuln_type: str,
        target: str,
        poc_command: str,
        raw_request: str,
        raw_response: str,
        baseline_response: str,
        differential_regex: str,
        severity: str = "MEDIUM"
    ) -> Optional[Dict[str, Any]]:
        """
        Confirms only if the pattern is in the attack response and absent from the
        baseline (the response to the same request without the payload).
        """
        fields = {
            "vuln_type": vuln_type, "target": target, "poc_command": poc_command, "raw_request": raw_request,
            "raw_response": raw_response, "baseline_response": baseline_response, "differential_regex": differential_regex
        }
        blank = [name for name, value in fields.items() if not value.strip()]
        if blank:
            raise ValueError(f"Evidence fields cannot be blank: {', '.join(blank)}")

        pattern = re.compile(differential_regex, re.IGNORECASE | re.DOTALL)
        if not pattern.search(raw_response) or pattern.search(baseline_response):
            return None  # Proof rejected: rejected as false positive or hallucination

        transcript = f"REQUEST:\n{raw_request}\n\nRESPONSE:\n{raw_response}\n\nBASELINE:\n{baseline_response}"
        proof_hash = hashlib.sha256(transcript.encode("utf-8")).hexdigest()
        finding_id = f"APEX-{proof_hash[:10].upper()}"

        record = {
            "id": finding_id,
            "type": vuln_type,
            "severity": severity.upper(),
            "target": target,
            "poc": poc_command,
            "proof_hash": proof_hash,
            "timestamp": time.time(),
            "raw_transcript": transcript,
            "status": "CONFIRMED"
        }
        self.findings[finding_id] = record
        return record

    def get_confirmed(self) -> Dict[str, Dict[str, Any]]:
        return self.findings
