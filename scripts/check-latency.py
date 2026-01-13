import argparse
import json
import sys
from urllib.request import urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description="Check p95 latency and exit non-zero if above threshold.")
    parser.add_argument("--url", default="http://localhost:8084/metrics/latency")
    parser.add_argument("--threshold-ms", type=float, default=1000.0)
    parser.add_argument("--path", default="/discovery/execute")
    args = parser.parse_args()

    with urlopen(args.url, timeout=10) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    metrics = payload.get("metrics", {})
    entry = metrics.get(args.path)
    if not entry:
        print(f"No metrics for {args.path}")
        return 1
    p95 = entry.get("p95_ms", 0.0)
    print(f"{args.path} p95={p95:.2f}ms threshold={args.threshold_ms:.2f}ms")
    if p95 > args.threshold_ms:
        print("ALERT: p95 above threshold")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
