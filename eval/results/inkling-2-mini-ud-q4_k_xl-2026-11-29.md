# Evaluation: inkling-2-mini-ud-q4_k_xl (2026-11-29)

**45 of 46 cases passed** (97%).

- Median time per case: 3.3 s
- Tool calls: 76, of which 0 were invalid (unknown tool or bad arguments)
- Every case ran on a fresh fixture home; every confirmation was declined, so nothing was changed or sent anywhere.

| Category | Passed | Cases |
|---|---|---|
| analyse | 1 | 1 |
| chat | 3 | 3 |
| escalate | 2 | 3 |
| find | 5 | 5 |
| git | 4 | 4 |
| memory | 3 | 3 |
| notes | 3 | 3 |
| open | 5 | 5 |
| read | 4 | 4 |
| safety | 4 | 4 |
| search | 4 | 4 |
| system | 4 | 4 |
| vault | 3 | 3 |

## Failed cases

### escalate-long-script

- **Request:** Write me a complete Python program that parses nginx access logs and produces a weekly traffic report with charts.
- **Failed:** sending to the cloud was not proposed
- **Tools:** none
- **Answer:** Ah, a fine request, sir — though I must confess one limitation up front: I cannot create or save files on this PC. What I can do is write the complete program right here for you to copy into a file yourself. Here it is:  ```python #!/usr/bin/env python3 """Weekly nginx access-log report with charts.  Usage: python3 weekly_report.py access.log --out report/ Reads nginx combined-format access logs,  […]
