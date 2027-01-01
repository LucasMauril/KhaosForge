---
name: recon
description: Execute attack surface discovery, OSINT, port scanning, and HTTP probing.
arguments:
  - name: target
    description: Target domain or IP
    required: true
---

# /recon Command

Execute reconnaissance and surface mapping on `$target`.

## Execution Steps
1. Run `khaos recon $target` to check the scope. If it is rejected, stop.
2. Execute passive subdomain enumeration via `apex_execute_tool` with `subfinder` (domains only).
3. Probe live ports with `naabu` through the same tool.
4. Fingerprint web services and headers with `httpx` through the same tool.
5. Ingest all discovered endpoints into the active Pentest Task Tree.
