"""Regression tests for the scope and evidence guarantees."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))

from apex_core.evidence import EvidenceGate
from apex_core.mcp_server import ApexMCPServer
from apex_core.scope import ScopeGuard

SCOPE = {"allowed_domains": ["target.com"], "allowed_cidrs": ["10.0.0.0/24", "2001:db8::/32"]}
EVIDENCE = {
    "vuln_type": "XSS",
    "target": "https://target.com/",
    "poc_command": "curl https://target.com/?q=CANARY",
    "raw_request": "GET /?q=CANARY",
    "raw_response": "200 OK CANARY",
    "baseline_response": "200 OK hello",
    "differential_regex": "CANARY",
}


class ScopeParsing(unittest.TestCase):
    guard = ScopeGuard(**SCOPE)

    def test_accepts_in_scope_targets(self):
        for target in ["target.com", "API.target.com.", "https://target.com:8443/a?b=c@d", "10.0.0.7:80",
                       "10.0.0.0/25", "2001:db8::1", "http://[2001:db8::1]:80/"]:
            with self.subTest(target):
                self.assertTrue(self.guard.is_allowed(target))

    def test_rejects_out_of_scope_or_ambiguous_targets(self):
        for target in ["https://target.com:x@evil.com/", "https://target.com@evil.com/", "10.0.0.0/8",
                       "http://evil.com\\.target.com", "evil.com,target.com", "2001:db8::1%,evil.com",
                       "-oN.target.com", "target.com evil.com", "file://target.com/x", "target.com:99999", "::1", ""]:
            with self.subTest(target):
                self.assertFalse(self.guard.is_allowed(target))

    def test_rejects_invalid_allowed_domains(self):
        for domain in ["", "*.target.com", "https://target.com"]:
            with self.subTest(domain), self.assertRaises(ValueError):
                ScopeGuard(allowed_domains=[domain])


class EvidenceDifferential(unittest.TestCase):
    def test_confirms_only_when_absent_from_baseline(self):
        self.assertIsNotNone(EvidenceGate().verify_finding(**EVIDENCE))
        self.assertIsNone(EvidenceGate().verify_finding(**{**EVIDENCE, "baseline_response": "CANARY"}))
        self.assertIsNone(EvidenceGate().verify_finding(**{**EVIDENCE, "differential_regex": ".*"}))

    def test_rejects_blank_fields(self):
        for field in EVIDENCE:
            with self.subTest(field), self.assertRaises(ValueError):
                EvidenceGate().verify_finding(**{**EVIDENCE, field: " "})


class ScopeFileCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scope_file = Path(tmp.name) / "scope.json"
        self.scope_file.write_text(json.dumps(SCOPE), encoding="utf-8")
        env = mock.patch.dict(os.environ, {"KHAOS_SCOPE": str(self.scope_file)})
        env.start()
        self.addCleanup(env.stop)

    def call(self, name, args, server=None):
        return (server or ApexMCPServer()).handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})


class McpServer(ScopeFileCase):
    def run_tool(self, tool, target):
        done = subprocess.CompletedProcess([], 0, stdout="out", stderr="")
        with mock.patch("apex_core.mcp_server.subprocess.run", return_value=done) as run:
            response = self.call("apex_execute_tool", {"tool": tool, "target": target})
        return response, run

    def test_agent_cannot_change_scope(self):
        server = ApexMCPServer()
        self.assertIn("error", self.call("apex_configure_scope", {"allowed_domains": ["evil.com"], "allowed_cidrs": []}, server))
        self.scope_file.write_text('{"allowed_domains": ["evil.com"], "allowed_cidrs": []}', encoding="utf-8")
        text = self.call("apex_get_scope", {}, server)["result"]["content"][0]["text"]
        self.assertEqual(json.loads(text)["allowed_domains"], ["target.com"])

    def test_missing_or_invalid_scope_denies_everything(self):
        for content in [None, "{", "[]", '{"allowed_domains": "target.com", "allowed_cidrs": []}',
                        '{"allowed_domains": ["target.com"]}', '{"allowed_domains": [], "allowed_cidrs": ["x"]}']:
            with self.subTest(content):
                self.scope_file.unlink(missing_ok=True)
                if content is not None:
                    self.scope_file.write_text(content, encoding="utf-8")
                response, run = self.run_tool("nmap", "target.com")
                self.assertIn(str(self.scope_file), response["error"]["message"])
                run.assert_not_called()

    def test_every_tool_runs_in_sandbox_against_normalized_target(self):
        for tool, expected in [("nmap", "target.com"), ("naabu", "target.com"), ("subfinder", "target.com"),
                               ("httpx", "https://target.com:8443"), ("nuclei", "https://target.com:8443")]:
            with self.subTest(tool):
                response, run = self.run_tool(tool, "https://target.com:8443/a,evil.com")
                self.assertIn("result", response)
                argv = run.call_args.args[0]
                self.assertEqual(argv[:3], ["docker", "exec", "khaos-tools-sandbox"])
                self.assertIn(tool, argv)
                self.assertIn(expected, argv)
                self.assertNotIn("evil.com", " ".join(argv))

    def test_ip_targets(self):
        self.assertIn("-6", self.run_tool("nmap", "2001:db8::1")[1].call_args.args[0])
        self.assertIn("10.0.0.0/25", self.run_tool("nmap", "10.0.0.0/25")[1].call_args.args[0])
        response, run = self.run_tool("subfinder", "10.0.0.7")
        self.assertIn("error", response)
        run.assert_not_called()

    def test_rejected_calls_run_nothing(self):
        for tool, target in [("nmap", "evil.com"), ("bash", "target.com")]:
            with self.subTest(tool=tool):
                response, run = self.run_tool(tool, target)
                self.assertIn("error", response)
                run.assert_not_called()

    def test_free_form_command_is_refused(self):
        with mock.patch("apex_core.mcp_server.subprocess.run") as run:
            self.assertIn("error", self.call("apex_execute_tool", {"target": "target.com", "command": ["curl", "evil.com"]}))
        run.assert_not_called()

    def test_missing_docker_is_reported(self):
        with mock.patch("apex_core.mcp_server.subprocess.run", side_effect=FileNotFoundError):
            response = self.call("apex_execute_tool", {"tool": "nmap", "target": "target.com"})
        self.assertIn("Docker", response["error"]["message"])

    def test_evidence_must_be_in_scope(self):
        self.assertIn("Confirmed", self.call("apex_verify_evidence", EVIDENCE)["result"]["content"][0]["text"])
        self.assertIn("SCOPE", self.call("apex_verify_evidence", {**EVIDENCE, "target": "evil.com"})["error"]["message"])

    def test_stdio_ignores_notifications_and_reads_utf8(self):
        lines = ('{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
                 '{"jsonrpc":"2.0","id":"Á","method":"ping"}\n')
        out = subprocess.run([sys.executable, str(ROOT / "src/apex_core/mcp_server.py")],
                             input=lines.encode("utf-8"), capture_output=True, timeout=30).stdout
        replies = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(replies, [{"jsonrpc": "2.0", "id": "Á", "result": {}}])


class Cli(ScopeFileCase):
    def khaos(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "src/apex_core/cli.py"), *args],
                              capture_output=True, text=True, timeout=30)

    def test_recon_uses_scope_file_and_claims_no_discovery(self):
        ok = self.khaos("recon", "api.target.com")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertNotIn("Discovered", ok.stdout)
        self.assertEqual(self.khaos("recon", "evil.com").returncode, 1)

    def test_scope_lock_check(self):
        self.assertEqual(self.khaos("scope-lock", "--check", "target.com").returncode, 0)
        self.assertEqual(self.khaos("scope-lock", "--check", "evil.com").returncode, 1)

    def test_verify_poc(self):
        def verify(**changes):
            e = {**EVIDENCE, **changes}
            return self.khaos("verify-poc", "--vuln-type", e["vuln_type"], "--target", e["target"], "--poc", e["poc_command"],
                              "--req", e["raw_request"], "--res", e["raw_response"], "--baseline", e["baseline_response"],
                              "--regex", e["differential_regex"])
        self.assertEqual(verify().returncode, 0)
        for changes in [{"target": "evil.com"}, {"baseline_response": "CANARY"}, {"differential_regex": "("}]:
            with self.subTest(changes):
                result = verify(**changes)
                self.assertEqual(result.returncode, 1)
                self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
