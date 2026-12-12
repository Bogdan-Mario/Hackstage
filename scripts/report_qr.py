"""Make the QR code for the problem-report page: print it, or put it on a screen at the venue.

usage: python scripts/report_qr.py https://<your-public-address> [out=report_qr.svg]
The code points at <address>/report. Anyone who scans it can send a report; the page is rate limited and asks for no personal data.
"""
import sys

import segno

base = sys.argv[1].rstrip("/")
out = sys.argv[2] if len(sys.argv) > 2 else "report_qr.svg"
segno.make(base + "/report", error="m").save(out, scale=10, border=4)
print(f"wrote {out} -> {base}/report")
