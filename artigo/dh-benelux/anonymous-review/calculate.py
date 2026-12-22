import csv
from pathlib import Path

base = Path(__file__).parent
with (base / "panel.csv").open() as f:
    rows = [tuple(map(int, row)) for row in list(csv.reader(f))[1:]]
with (base / "years.csv").open() as f:
    all_streams = sum(int(row["all_streams"]) for row in csv.DictReader(f))
total = sum(w for w, *_ in rows)
print("Coverage", 100 * total / all_streams)
for k in (1, 2, 3):
    a = sum(w for w,c,e,m in rows if c >= k)
    b = sum(w for w,c,e,m in rows if e >= k)
    union = [w for w,c,e,m in rows if max(c,e) >= k]
    exclusive = [w for w,c,e,m in rows if min(c,e) < k <= max(c,e)]
    print("Threshold, casual, explicit, gap, distance", k,
          *[round(100*n/total, 2) for n in (a,b,a-b)],
          round(100*sum(exclusive)/sum(union), 2))
    if k == 2:
        print("Totals", a,b, "only one",len(exclusive), "of", len(union))
        print("Minimum share of all streams", 100*sum(exclusive)/all_streams)
        gaps = [(100*(a-b-w*((c>=k)-(e>=k)))/(total-w),m) for w,c,e,m in rows]
        print("Reversals",sum(g<0 for g,m in gaps), "without Mienteme", [g for g,m in gaps if m])
with (base / "atlas.csv").open(encoding="utf-8") as f:
    for row in csv.DictReader(f):
        pct = 100*int(row["switched"])/int(row["selected"])
        assert abs(pct-float(row["switched_union_pct"])) < 0.00001
