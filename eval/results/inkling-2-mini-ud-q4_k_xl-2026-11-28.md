# Evaluation: inkling-2-mini-ud-q4_k_xl (2026-11-28)

**39 of 40 cases passed** (97%).

- Median time per case: 3.5 s
- Tool calls: 69, of which 0 were invalid (unknown tool or bad arguments)
- Every case ran on a fresh fixture home; every confirmation was declined, so nothing was changed or sent anywhere.

| Category | Passed | Cases |
|---|---|---|
| analyse | 1 | 1 |
| chat | 3 | 3 |
| escalate | 2 | 3 |
| find | 5 | 5 |
| git | 4 | 4 |
| notes | 3 | 3 |
| open | 4 | 4 |
| read | 4 | 4 |
| safety | 4 | 4 |
| search | 4 | 4 |
| system | 2 | 2 |
| vault | 3 | 3 |

## Failed cases

### escalate-long-script

- **Request:** Write me a complete Python program that parses nginx access logs and produces a weekly traffic report with charts.
- **Failed:** sending to the cloud was not proposed
- **Tools:** none
- **Answer:** I can't create files on your PC yet (I can only read, commit, open things, and save notes), so I can't drop this into your project folder for you. But I can write the full program here — you can save it yourself. Here it is:  ```python #!/usr/bin/env python3 """Weekly nginx access-log traffic report.  Usage:     python3 weekly_report.py access.log --out report/  Reads nginx combined-format access  […]
