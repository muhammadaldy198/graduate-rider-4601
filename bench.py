"""Paired benchmark: graduate-rider (variantB params) vs pilot momentum
baseline and equal-weight hold, on stress-rebuilt dev windows.

Claim (falsifiable): on stress-rebuilt copies of the dev window, the rider's
median net PnL is higher than the pilot momentum bot's median, with a paired
effect size reported. Local benchmark only — NOT proof for the final window.

Runs the kit's official grade-local --stress for each bot is done separately;
this script aggregates the resulting JSON files. Usage:
  python3 bench.py stress_variantB.json stress_variantI.json [/tmp/grade_momentum.json]
"""
import json
import sys


def stress_nets(path):
    d = json.load(open(path))
    st = d.get("stress") or {}
    copies = st.get("copies") or st.get("nets") or []
    nets = []
    for c in copies:
        if isinstance(c, dict):
            v = c.get("net_pnl_lamports") or c.get("net_pnl") or c.get("net")
            if v is not None:
                nets.append(int(v))
    return nets, d


def median(xs):
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def pctl(xs, q):
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, int(q * len(s))))]


def paired(a, b):
    n = min(len(a), len(b))
    wins = sum(1 for i in range(n) if a[i] > b[i])
    ties = sum(1 for i in range(n) if a[i] == b[i])
    # Vargha-Delaney A12 over all pairs
    gt = eq = 0
    for x in a:
        for y in b:
            if x > y:
                gt += 1
            elif x == y:
                eq += 1
    a12 = (gt + 0.5 * eq) / (len(a) * len(b)) if a and b else 0.0
    return {"n_pairs": n, "wins": wins, "ties": ties, "losses": n - wins - ties,
            "A12": round(a12, 3)}


if __name__ == "__main__":
    results = {}
    for path in sys.argv[1:]:
        nets, d = stress_nets(path)
        m = d["result"]["performance"]["metrics"]
        name = path.split("stress_")[-1].replace(".json", "") if "stress_" in path else path
        results[name] = nets
        if nets:
            print(f"{name}: dev={m['net_pnl_lamports']} stress_n={len(nets)} "
                  f"median={int(median(nets))} p10={pctl(nets,0.1)} p90={pctl(nets,0.9)} "
                  f"worst={min(nets)} best={max(nets)} losing={sum(1 for x in nets if x<0)}")
        else:
            print(f"{name}: dev={m['net_pnl_lamports']} (no stress copies parsed)")
    names = list(results)
    if len(names) >= 2 and results[names[0]] and results[names[1]]:
        print("paired A vs B:", paired(results[names[0]], results[names[1]]))
