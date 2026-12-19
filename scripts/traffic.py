"""Send synthetic production traffic to the API, optionally drifted.

    python scripts/traffic.py --url http://<gateway-ip> --n 3000 --profile price_increase
"""

import argparse
import collections
import concurrent.futures as cf
import time

import httpx

from churn.data import generate
from churn.features import FEATURES

ap = argparse.ArgumentParser()
ap.add_argument("--url", required=True)
ap.add_argument("--n", type=int, default=1000)
ap.add_argument("--batch", type=int, default=1)
ap.add_argument("--profile", default="none")
ap.add_argument("--concurrency", type=int, default=8)
ap.add_argument("--seed", type=int, default=int(time.time()) % 100_000)
a = ap.parse_args()

rows = generate(a.n, seed=a.seed, profile=a.profile)[FEATURES].to_dict("records")
batches = [rows[i:i + a.batch] for i in range(0, len(rows), a.batch)]
seen, lat, errors = collections.Counter(), [], 0

with httpx.Client(base_url=a.url, timeout=10) as client:
    def send(batch):
        t = time.perf_counter()
        r = client.post("/predict", json={"instances": batch})
        return r, time.perf_counter() - t

    with cf.ThreadPoolExecutor(a.concurrency) as pool:
        for r, dt in pool.map(send, batches):
            lat.append(dt)
            if r.status_code == 200:
                body = r.json()
                seen[(body["role"], body["model_version"])] += 1
            else:
                errors += 1

lat.sort()
print(f"requests={len(batches)} errors={errors} "
      f"p50={lat[len(lat) // 2] * 1000:.1f}ms p95={lat[int(len(lat) * .95)] * 1000:.1f}ms")
for (role, version), n in sorted(seen.items()):
    print(f"  {role:7} v{version:>4}: {n:6d} ({n / len(batches):.1%})")
