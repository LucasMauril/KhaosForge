#!/usr/bin/env python3
"""
Apex Powers CLI - Autonomous Cybersecurity & Red Team Command Interface
Author: Lucas Mauril
"""
import sys
import argparse
import re
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from apex_core.scope import ScopeGuard, ScopeViolationError, scope_path
from apex_core.evidence import EvidenceGate

def cmd_scope_lock(args):
    guard = ScopeGuard.from_file()
    print(f"[+] Scope file: {scope_path()}")
    print(f"[+] Domains: {', '.join(guard.allowed_domains) or '-'}")
    print(f"[+] CIDRs: {', '.join(map(str, guard.allowed_networks)) or '-'}")
    if args.check:
        guard.enforce(args.check)
        print(f"[+] PASS: '{args.check}' is within authorized scope.")

def cmd_recon(args):
    ScopeGuard.from_file().enforce(args.target)
    print(f"[+] Target '{args.target}' is within authorized scope. No scan was run.")
    print("[*] Next: run subfinder, naabu and httpx through the MCP tool 'apex_execute_tool'.")

def cmd_verify_poc(args):
    ScopeGuard.from_file().enforce(args.target)
    gate = EvidenceGate()
    print(f"[*] Validating PoC for vulnerability type: {args.vuln_type}")
    res = gate.verify_finding(
        vuln_type=args.vuln_type,
        target=args.target,
        poc_command=args.poc,
        raw_request=args.req,
        raw_response=args.res,
        baseline_response=args.baseline,
        differential_regex=args.regex,
        severity=args.severity
    )
    if res:
        print(f"[+] PROOF VALIDATED: {res['id']} (Hash: {res['proof_hash'][:12]})")
        print(f"[+] Status: CONFIRMED - Cryptographically sealed.")
    else:
        print("[-] PROOF REJECTED: Pattern must match the response and be absent from the baseline.")
        sys.exit(1)

def main():
    parser = argparse.ArgumentParser(
        prog="khaos",
        description="Khaos Forge: Autonomous Cybersecurity & Red Team Engine (by Lucas Mauril)"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # scope-lock
    p_scope = subparsers.add_parser("scope-lock", help="Show the authorized scope or check a target against it")
    p_scope.add_argument("--check", help="Verify single target against scope")
    p_scope.set_defaults(func=cmd_scope_lock)

    # recon
    p_recon = subparsers.add_parser("recon", help="Check that a target is authorized for recon")
    p_recon.add_argument("target", help="Target domain or IP")
    p_recon.set_defaults(func=cmd_recon)

    # verify-poc
    p_poc = subparsers.add_parser("verify-poc", help="Evidence Gate PoC differential verification")
    p_poc.add_argument("--vuln-type", required=True, help="Vulnerability type (e.g., SQLi, XSS, SSRF)")
    p_poc.add_argument("--target", required=True, help="Target URL or host")
    p_poc.add_argument("--poc", required=True, help="Reproducible PoC command")
    p_poc.add_argument("--req", required=True, help="Raw request")
    p_poc.add_argument("--res", required=True, help="Raw response")
    p_poc.add_argument("--baseline", required=True, help="Response to the same request without the payload")
    p_poc.add_argument("--regex", required=True, help="Differential pattern expected")
    p_poc.add_argument("--severity", default="MEDIUM", help="Severity rating")
    p_poc.set_defaults(func=cmd_verify_poc)

    args = parser.parse_args()
    try:
        args.func(args)
    except (ScopeViolationError, ValueError, re.error) as err:
        print(f"[-] REJECT: {err}")
        sys.exit(1)

if __name__ == "__main__":
    main()
