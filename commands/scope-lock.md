---
name: scope-lock
description: Show the authorized scope and check a target against it.
arguments:
  - name: target
    description: Domain, IP, CIDR, or URL to check
    required: false
---

# /scope-lock Command

Read the operator-owned scope file. Never create or edit it: only the operator defines the scope.

## Execution Steps
1. Call the MCP tool `apex_get_scope`, or run `khaos scope-lock --check $target`.
2. If the file is missing or the target is not covered, stop and ask the operator to edit `~/.khaos/scope.json` and restart the MCP server.
3. Terminate any subagent task that attempts to query out-of-scope targets.
