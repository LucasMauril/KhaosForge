import sys
import json
import subprocess
from pathlib import Path
from typing import Dict, Any, List, Optional

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from apex_core.scope import ScopeGuard, ScopeViolationError, parse_target, scope_path
from apex_core.evidence import EvidenceGate
from apex_core.ptt import PentestTaskTree

SANDBOX = "khaos-tools-sandbox"
TOOL_TIMEOUT = 600

# Fixed argv per tool; the target is appended. No redirects or OOB callbacks, which could leave the scope.
HOST_TOOLS = {
    "nmap": ["nmap", "-Pn", "-sV"],
    "naabu": ["naabu", "-silent", "-json", "-host"],
    "subfinder": ["subfinder", "-silent", "-json", "-d"],
}
URL_TOOLS = {
    "httpx": ["httpx", "-silent", "-json", "-title", "-tech-detect", "-status-code", "-u"],
    "nuclei": ["nuclei", "-silent", "-jsonl", "-no-interactsh", "-disable-redirects", "-u"],
}

def build_command(tool: str, target: str) -> List[str]:
    host, origin = parse_target(target)
    if tool in URL_TOOLS:
        return [*URL_TOOLS[tool], origin]
    if tool not in HOST_TOOLS:
        raise ValueError(f"Unsupported tool '{tool}'")
    if isinstance(host, str):
        return [*HOST_TOOLS[tool], host]
    if tool == "subfinder":
        raise ValueError("subfinder requires a domain, not an IP or CIDR")
    ipv6 = ["-6"] if tool == "nmap" and host.version == 6 else []
    return [*HOST_TOOLS[tool], *ipv6, str(host)]

class ApexMCPServer:
    """
    Standard Model Context Protocol (MCP) Server for Apex Cybersecurity Framework.
    Communicates via standard I/O (JSON-RPC 2.0).
    """
    def __init__(self):
        # Read once: editing the file mid-session does not widen the scope
        self.scope_error: Optional[str] = None
        try:
            self.scope_guard = ScopeGuard.from_file()
        except ScopeViolationError as err:
            self.scope_guard = ScopeGuard()
            self.scope_error = str(err)
        self.evidence_gate = EvidenceGate()
        self.ptt = PentestTaskTree("Default Assessment")

    def _enforce(self, target: str):
        if self.scope_error:
            raise ScopeViolationError(self.scope_error)
        self.scope_guard.enforce(target)

    def handle_request(self, request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if "id" not in request:
            return None  # JSON-RPC notifications get no reply
        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params", {})

        try:
            if method == "tools/list":
                return self._list_tools(req_id)
            elif method == "tools/call":
                return self._call_tool(req_id, params.get("name"), params.get("arguments", {}))
            elif method == "ping":
                return {"jsonrpc": "2.0", "id": req_id, "result": {}}
            elif method == "initialize":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "apex-mcp-server", "version": "1.0.0"}
                    }
                }
            else:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Method not found"}}
        except Exception as err:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(err)}}

    def _list_tools(self, req_id: Any) -> Dict[str, Any]:
        tools = [
            {
                "name": "apex_get_scope",
                "description": "Shows the authorized scope. Read-only: only the operator can change it, by editing the scope file and restarting the server.",
                "inputSchema": {"type": "object", "properties": {}}
            },
            {
                "name": "apex_execute_tool",
                "description": "Runs a security tool with fixed arguments inside the Docker sandbox, after scope validation. httpx and nuclei use scheme, host and port of the target; the other tools use only the host.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "Domain, IP, CIDR or http(s) URL"},
                        "tool": {"type": "string", "enum": [*HOST_TOOLS, *URL_TOOLS]}
                    },
                    "required": ["target", "tool"]
                }
            },
            {
                "name": "apex_verify_evidence",
                "description": "Validates a finding via raw differential response proof to prevent hallucinations.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "vuln_type": {"type": "string"},
                        "target": {"type": "string"},
                        "poc_command": {"type": "string"},
                        "raw_request": {"type": "string"},
                        "raw_response": {"type": "string"},
                        "baseline_response": {"type": "string", "description": "Response to the same request without the payload"},
                        "differential_regex": {"type": "string"}
                    },
                    "required": ["vuln_type", "target", "poc_command", "raw_request", "raw_response", "baseline_response", "differential_regex"]
                }
            }
        ]
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}

    def _call_tool(self, req_id: Any, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "apex_get_scope":
            scope = {
                "file": str(scope_path()),
                "allowed_domains": self.scope_guard.allowed_domains,
                "allowed_cidrs": [str(net) for net in self.scope_guard.allowed_networks],
                "error": self.scope_error
            }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(scope)}]}
            }
        elif name == "apex_execute_tool":
            target = args["target"]
            self._enforce(target)
            # `timeout` runs in the container: killing `docker exec` would leave the scan running
            cmd = ["docker", "exec", SANDBOX, "timeout", "-k", "5", str(TOOL_TIMEOUT), *build_command(args["tool"], target)]
            try:
                res = subprocess.run(
                    cmd, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                    timeout=TOOL_TIMEOUT + 30
                )
            except FileNotFoundError:
                raise RuntimeError("Docker not found. Tools only run inside the sandbox; see scripts/setup-sandbox.sh.")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"stdout": res.stdout, "stderr": res.stderr, "exit_code": res.returncode})}]
                }
            }
        elif name == "apex_verify_evidence":
            self._enforce(args["target"])
            res = self.evidence_gate.verify_finding(
                args["vuln_type"],
                args["target"],
                args["poc_command"],
                args["raw_request"],
                args["raw_response"],
                args["baseline_response"],
                args["differential_regex"]
            )
            status_text = f"Confirmed Finding: {res['id']}" if res else "Evidence Rejected: pattern must match the response and be absent from the baseline."
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": status_text}]}
            }
        raise ValueError(f"Unknown tool '{name}'")

    def run_stdio(self):
        sys.stdin.reconfigure(encoding="utf-8")  # Windows defaults to the ANSI code page
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                request = json.loads(line)
                response = self.handle_request(request)
                if response is not None:
                    sys.stdout.write(json.dumps(response) + "\n")
                    sys.stdout.flush()
            except Exception as err:
                sys.stderr.write(f"MCP Loop Error: {err}\n")

if __name__ == "__main__":
    server = ApexMCPServer()
    server.run_stdio()
