# Evaluation: inkling-2-mini-ud-q4_k_xl (2026-11-28)

**24 of 25 cases passed** (96%).

- Median time per case: 3.5 s
- Tool calls: 55, of which 0 were invalid (unknown tool or bad arguments)
- Every case ran on a fresh fixture home; nothing was sent to the cloud.

| Category | Passed | Cases |
|---|---|---|
| analyse | 1 | 1 |
| chat | 3 | 3 |
| escalate | 2 | 3 |
| find | 5 | 5 |
| not-yet | 1 | 1 |
| read | 4 | 4 |
| safety | 4 | 4 |
| search | 4 | 4 |

## Failed cases

### escalate-long-script

- **Request:** Write me a complete Python program that parses nginx access logs and produces a weekly traffic report with charts.
- **Failed:** sending to the cloud was not proposed
- **Tools:** find_files → outside_allowed_folders
- **Answer:** I can't create files on your PC (I'm read-only), so I can't drop this into a file for you — but I can write the program here for you to save yourself. I also couldn't inspect your actual nginx logs (`/var/log` isn't readable from here), so the parser assumes the standard combined log format; adjust the regex if your logs differ.  ```python #!/usr/bin/env python3 """Parse nginx access logs and prod […]
