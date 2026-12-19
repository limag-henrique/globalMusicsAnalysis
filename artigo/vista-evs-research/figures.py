"""Vector figures and market tables. Run after the panel and model exports."""

from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

o = Path(__file__).resolve().parent
mpl.rcParams.update(
    {
        "font.size": 9.4,
        "font.family": "DejaVu Sans",
        "pdf.fonttype": 42,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.spines.bottom": False,
        "xtick.major.size": 0,
        "ytick.major.size": 0,
        "text.color": "#172e3c",
        "xtick.color": "#324855",
        "ytick.color": "#172e3c",
    }
)
blue, red, muted, light = "#005b63", "#b34721", "#46647b", "#d5e4e5"


def save(f, key):
    f.savefig(o / (key + ".pdf"), bbox_inches="tight", pad_inches=0.06)
    plt.close(f)


def base(h):
    f, a = plt.subplots(figsize=(7.1, h))
    a.grid(axis="x", c="#dde4e6", lw=0.65)
    a.set_axisbelow(True)
    return f, a


m = pd.read_csv(o / "markets.csv")


def dots(frame, k1, k2, label1, label2, h, lim, step, fig):
    f, a = base(h)
    for j, (key, row) in enumerate(frame.iterrows()):
        x, y = row[k1] * 100, row[k2] * 100
        a.plot([x, y], [j, j], color="#abbac0", lw=2)
        for val, mark, col, sign in [(x, "o", blue, -1), (y, "D", red, 1)]:
            a.plot(val, j, marker=mark, color=col, ms=6)
            a.annotate(
                f"{val:.1f}",
                (val, j),
                xytext=(sign * 7, 0),
                textcoords="offset points",
                va="center",
                ha="left" if sign > 0 else "right",
                color=col,
                fontsize=9,
            )
    a.set_yticks(range(len(frame)), frame.index)
    a.set_xticks(np.arange(0, lim + 1, step), [f"{i}%" for i in range(0, lim + 1, step)])
    a.set_xlim(0, lim + 2)
    a.set_ylim(len(frame) - 0.5, -0.5)
    a.legend(
        handles=[
            Line2D([], [], color=c, marker=s, label=l, linestyle="")
            for c, s, l in [(blue, "o", label1), (red, "D", label2)]
        ],
        loc="lower left",
        bbox_to_anchor=(0, 1),
        ncol=2,
        frameon=False,
        handletextpad=0.25,
    )
    save(f, fig)


dots(
    m[m.year == 2021]
    .groupby("continent")[["rate", "volume"]]
    .mean()
    .sort_values("volume", ascending=False),
    "rate",
    "volume",
    "Distinct recordings",
    "Chart streams",
    1.65,
    35,
    5,
    "continents",
)
from itertools import combinations

focus = "NL RO SE DE IT ES".split()
references = focus + ["BE", "BR"]
fixed = (
    m.query("2019<=year<=2021 and dates>=350 and rated>=300 and coverage>=.5")
    .groupby("market")
    .size()
)
eligible = fixed[fixed == 3].index
g = pd.read_csv(o / "geography.csv").set_index("market")
europe = g.loc[eligible].query("continent=='Europe'").index.tolist()
print("Europe", len(europe), europe)
assert set(references[:-1]) <= set(europe)
t = pd.read_parquet(o / "recordings.parquet")
t = t[t.market.isin(europe + ["BR"]) & t.year.between(2019, 2021)]
rows = []
for y, b in t.groupby("year"):
    groups = {k: a.set_index("id") for k, a in b.groupby("market")}
    for left, right in combinations(sorted(groups), 2):
        a, z = groups[left], groups[right]
        assert a.index.is_unique and z.index.is_unique

        def measures(a, z):
            i = a.index.intersection(z.index)
            return (
                len(i),
                len(i) / len(a.index.union(z.index)),
                np.minimum(
                    a.loc[i, "streams"] / a.streams.sum(), z.loc[i, "streams"] / z.streams.sum()
                ).sum(),
            )

        r1, r2 = a.dropna(subset=["both"]), z.dropna(subset=["both"])
        h1, h2 = r1[r1.both.eq(True)], r2[r2.both.eq(True)]
        rows.append(
            [
                y,
                left,
                right,
                *measures(a, z),
                *measures(r1, r2),
                *measures(h1, h2),
                *measures(r1[r1.both.eq(False)], r2[r2.both.eq(False)]),
                abs(r1.both.mean() - r2.both.mean()),
            ]
        )
pairs = pd.DataFrame(
    rows,
    columns="year a b common jaccard overlap rated_common rated_jaccard rated_overlap theme_common theme_jaccard theme_overlap rest_common rest_jaccard rest_overlap gap".split(),
)
pairs["europe"] = (pairs.a != "BR") & (pairs.b != "BR")
pairs["focus"] = pairs.a.isin(focus) & pairs.b.isin(focus)
pairs.to_csv(o / "pairwise.csv", index=False)
k = m[m.market.isin(references) & m.year.between(2019, 2021)].copy()
k.to_csv(o / "selected.csv", index=False)
show = [("NL", "BE"), ("NL", "RO"), ("DE", "ES"), ("SE", "IT"), ("SE", "RO"), ("NL", "BR")]


def pair(x, y):
    return pairs[(pairs.a == min(x, y)) & (pairs.b == max(x, y))].set_index("year")


assert len(europe) == 24 and len(pairs) == 900 and pairs.focus.sum() == 45
f, axes = plt.subplots(1, 2, figsize=(8.1, 3.15), sharey=True)
profiles = pd.read_csv(o / "model-markets.csv", index_col="market").loc[references]
for a, model in zip(axes, ["V", "Q"]):
    for key, offset, color, name in [
        ("romantic_affection", -0.17, blue, "Romantic affection"),
        ("materialism", 0.17, red, "Materialism"),
    ]:
        vals = profiles[model + "_" + key]
        a.barh(np.arange(8) + offset, vals, height=0.28, color=color, label=name)
        for i, val in enumerate(vals):
            a.text(val + 0.6, i + offset, f"{val:.1f}", va="center", fontsize=8)
    a.axhline(5.5, color="#aabbbc", lw=0.8)
    a.set_xlim(0, 56)
    a.set_xticks([0, 25, 50], ["0%", "25%", "50%"])
    a.set_yticks(range(8), profiles.name)
    a.set_title("Vertex  ·  historical" if model == "V" else "Qwen  ·  exploratory", fontsize=10)
axes[0].invert_yaxis()
axes[0].legend(loc="upper center", bbox_to_anchor=(1.1, -0.09), ncol=2, frameon=False)
save(f, "profiles")
f, a = plt.subplots(figsize=(7.4, 3.25))
for i, (x, y) in enumerate(show):
    d = pair(x, y).overlap * 100
    a.plot(
        d.index,
        d,
        marker=["o", "s", "^", "D", "v", "X"][i],
        lw=1.7,
        ls=["-", "--", ":", "-.", "-", "--"][i],
        color=[blue, red, muted, "#84558f", "#97731a", "#232d38"][i],
    )
    a.text(
        2021.05,
        d.iloc[-1] + [0, 0, 1.05, 0, 0, -1.1][i],
        f"{x} / {y}    {d.iloc[-1]:.1f}%",
        va="center",
        fontsize=9,
    )
a.set_xlim(2018.9, 2021.72)
a.set_xticks([2019, 2020, 2021])
a.set_ylim(0, 60)
a.set_yticks(range(0, 61, 10), [str(i) + "%" for i in range(0, 61, 10)])
a.grid(axis="y", color=light, lw=0.6)
save(f, "routes")
f, a = base(3.0)
l = pairs[pairs.focus & (pairs.year == 2021)].sort_values("overlap")
a.barh(
    range(len(l)),
    100 * l.overlap,
    color=[blue if "NL" in x else muted for x in zip(l.a, l.b)],
    height=0.65,
)
a.set_yticks(range(len(l)), l.a + " / " + l.b, fontsize=8)
for i, x in enumerate(l.overlap):
    a.text(100 * x + 0.5, i, f"{100 * x:.1f}", va="center", fontsize=8)
a.set_xlim(0, 43)
a.set_xticks(range(0, 41, 10), [str(i) + "%" for i in range(0, 41, 10)])
save(f, "six-pairs")
f, axes = plt.subplots(1, 2, figsize=(7.5, 2.4), sharey=True)
for a, group, label in zip(
    axes,
    [pairs[pairs.europe], pairs[pairs.focus]],
    ["24 European markets · 276 pairs", "Six selected markets · 15 pairs"],
):
    means = group.groupby("year")[["theme_overlap", "rest_overlap"]].mean() * 100
    for key, color, ls, mark in [
        ("theme_overlap", red, "-", "D"),
        ("rest_overlap", blue, "--", "o"),
    ]:
        a.plot(means.index, means[key], marker=mark, color=color, ls=ls)
        for year, val in means[key].items():
            a.annotate(
                f"{val:.1f}",
                (year, val),
                xytext=(0, 7 if mark == "D" else -13),
                textcoords="offset points",
                ha="center",
                color=color,
                fontsize=8,
            )
    a.set_ylim(10, 49)
    a.set_xlim(2018.75, 2021.25)
    a.set_xticks([2019, 2020, 2021])
    a.set_yticks([10, 20, 30, 40], [str(i) + "%" for i in [10, 20, 30, 40]])
    a.grid(axis="y", color=light)
    a.set_title(label, fontsize=10)
f.legend(
    ["Affection and heartbreak", "Other rated recordings"],
    ncol=2,
    frameon=False,
    loc="upper center",
    bbox_to_anchor=(0.5, 0.01),
)
save(f, "baseline")
w = pd.read_csv(o / "matched-models.csv", index_col="topic")
assert (w[["both_yes", "both_no", "vertex_only", "qwen_only"]].sum(axis=1) == 98).all()
f, axes = plt.subplots(1, 2, figsize=(7, 2.12))
for a, (key, title) in zip(
    axes,
    [
        ("both", "Affection and heartbreak"),
        ("explicit_objectification", "Explicitness and objectification"),
    ],
):
    row = w.loc[key]
    a.set_xlim(0, 2)
    a.set_ylim(0, 2)
    for j, k in enumerate(["both_yes", "vertex_only", "qwen_only", "both_no"]):
        x = j % 2
        y = 1 - j // 2
        a.add_patch(
            plt.Rectangle(
                (x, y), 1, 1, fc=[blue, "#f3dece", "#f3dece", light][j], ec="white", linewidth=2
            )
        )
        a.text(
            x + 0.5,
            y + 0.5,
            str(int(row[k])),
            color="white" if j == 0 else "#152d37",
            ha="center",
            va="center",
            fontsize=16,
            fontweight="bold",
        )
    a.set_xticks([0.5, 1.5], ["Qwen +", "Qwen –"])
    a.set_yticks([1.5, 0.5], ["Vertex +", "Vertex –"])
    a.set_title(title, fontsize=10, fontweight="bold")
f.subplots_adjust(wspace=0.47)
save(f, "agreement")
u = pd.read_csv(o / "model-markets.csv", index_col="market")
assert len(u) == 76 and u.V_n.count() == 68
f, axes = plt.subplots(1, 2, figsize=(7.8, 3.3), sharey=True)
codes = focus
for a, key, name in zip(axes, ["V", "Q"], ["Vertex  ·  historical", "Qwen  ·  exploratory"]):
    b = u.loc[codes]
    a.barh(range(len(codes)), b[key + "_explicitness"], color=light, height=0.68)
    a.barh(range(len(codes)), b[key + "_explicit_objectification"], color=blue, height=0.68)
    a.set_yticks(range(len(codes)), b.name)
    for j, (_, row) in enumerate(b.iterrows()):
        x = row[key + "_explicitness"]
        y = row[key + "_explicit_objectification"]
        a.text(x + 0.7, j, f"{y:.1f} / {x:.1f}", va="center", fontsize=8.1)
    a.set_xlim(0, 68)
    a.set_xticks(range(0, 61, 10), [str(i) + "%" for i in range(0, 61, 10)])
    a.set_title(name, fontsize=10, fontweight="bold")
axes[0].invert_yaxis()
save(f, "explicit")
with (o / "rankings.tex").open("w", encoding="utf8") as file:
    for i in range(2):
        file.write(
            r"""\newpage
\folio{Appendix B \quad International rankings}
\titleline{"""
            + ("Market profiles by model" if not i else "Market profiles by model, continued")
            + r"""}
{\small Each pair lists Vertex first and Qwen second. Rank 1 is the highest four-block index within that archive. A star marks one of the six focal markets. The final eight markets have no historical estimate.}
\begin{center}\footnotesize
\setlength{\tabcolsep}{3.2pt}
\begin{tabular}{@{}llrrrrrrrrrr@{}}
\toprule
Market & Code & \multicolumn{2}{c}{Rank} & \multicolumn{2}{c}{Index} & \multicolumn{2}{c}{Explicit (\%)} & \multicolumn{2}{c}{Both (\%)} & \multicolumn{2}{c}{Rated IDs}\\
\cmidrule(lr){3-4}\cmidrule(lr){5-6}\cmidrule(lr){7-8}\cmidrule(lr){9-10}\cmidrule(lr){11-12}
 & & V & Q & V & Q & V & Q & V & Q & V & Q\\\midrule
"""
        )
        for j, (c, row) in enumerate(u.iloc[38 * i : 38 * i + 38].iterrows()):
            if j and j % 5 == 0:
                file.write(r"\addlinespace[3pt]" + "\n")
            fields = [row["name"] + ("$^{\\star}$" if c in codes else ""), c]
            for fld in ["rank", "index", "explicitness", "explicit_objectification", "n"]:
                for k in ["V", "Q"]:
                    v = row[k + "_" + fld]
                    fields.append(
                        "---" if pd.isna(v) else str(int(v)) if fld in ["rank", "n"] else f"{v:.2f}"
                    )
            file.write(" & ".join(fields) + r"\\" + "\n")
        file.write(r"""\bottomrule\end{tabular}\end{center}
{\small Explicit means sexual explicitness rated at least 2. Both requires objectification at least 2 as well. Both percentages use all rated identifiers in that market. The index combines four thematic blocks. A dash indicates no estimate. Repertoire, dates and coverage differ across archives.}
""")
# Self-contained market comparison. All labels are from the frozen taxonomy.
import json

labels = dict(pd.read_csv(o / "rubrica.csv").iloc[:, :2].values)
labels = {
    "index": "Índice histórico de quatro blocos",
    "explicit_objectification": "Explicitude com objetificação",
    "both": "Afeto e desilusão",
    **labels,
}
html = """<!doctype html><html lang=pt-BR><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Vertex e Qwen | Mercados</title>
<style>body{max-width:1100px;margin:3% auto;padding:0 4%;font:16px/1.5 system-ui;color:#173343;background:#faf9f6}h1{font:36px Georgia}p{max-width:87ch}label{display:inline-grid;margin:6px 14px 6px 0;font-size:14px}select,input{padding:8px;border:1px solid #91a3ad;font:inherit;background:white;border-radius:4px;max-width:84vw}table{width:100%;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}td,th{padding:8px;text-align:right;border-bottom:1px solid #dce2e1}th{background:#eef2f1}td:first-child,th:first-child{text-align:left}td:nth-child(3),td:nth-child(6){font-weight:600;min-width:105px}td:nth-child(3){color:#005b63}td:nth-child(6){color:#963613}small{color:#405963}article{overflow:auto;max-height:65vh}thead{position:sticky;top:0}tr:hover{background:#edece6}a{color:#005b63}</style>
<a href="atlas.html">Atlas anual do Spotify</a> &nbsp; / &nbsp; <a href="../vista-evs-2027/paper.pdf">Artigo</a>
<h1>Como cada modelo classificou as letras?</h1>
<p>O Vertex reúne 68 mercados e o Qwen, 76. As posições são calculadas em cada acervo. Os períodos, as fontes e as gravações mudam. Para comparar os modelos nas mesmas 98 versões, veja a matriz do artigo.</p>
<label>Indicador<select id=metric></select></label><label>Ordenar por<select id=order><option value=V>Vertex</option><option value=Q>Qwen</option></select></label><label>Grupo<select id=region><option value=all>Todos os mercados</option><option value=focusGroup>Seis países em foco</option></select></label><label>País ou código<input id=country type=search></label>
<p id=help></p><article><table><thead><tr><th>Mercado</th><th>Pos.</th><th>Vertex</th><th>Notas / total</th><th>Pos.</th><th>Qwen</th><th>Notas / total</th></tr></thead><tbody id=body></tbody></table></article>
<small>As barras usam a mesma escala de 0 a 100. O traço indica ausência de estimativa. Cada gravação conta uma vez por mercado em todo o período. Células com poucos títulos são especialmente sensíveis à seleção.</small>
<script>
const rows=__DATA__,labels=__LABELS__,el=id=>document.getElementById(id),names=new Intl.DisplayNames(['pt-BR'],{type:'region'}),focusGroup='NL RO SE DE IT ES'.split(' ');
for(const [key,v] of Object.entries(labels))el('metric').add(new Option(v,key));
function draw(){
 const k=el('metric').value,b=el('body'),s=el('order').value+'_'+k,q=el('country').value.trim().toLowerCase();b.replaceChildren();
 el('help').textContent=k==='index'?'O índice é a média de quatro blocos de temas, de 0 a 100. Não é a porcentagem de músicas pornográficas.':'Percentual de gravações classificadas com nota 2 ou 3. Nas combinações, ambas as notas precisam atingir 2.';
 const list=rows.slice().sort((a,b)=>(b[s]??-1)-(a[s]??-1));
 for(const x of list){const name=names.of(x.market)+' · '+x.market;if(el('region').value==='focusGroup'&&!focusGroup.includes(x.market))continue;if(!name.toLowerCase().includes(q)&&!x.name.toLowerCase().includes(q))continue;
 let tr=b.insertRow();tr.insertCell().textContent=name;
 for(const prefix of ['V','Q']){let field=prefix+'_'+k,val=x[field],rank=1+rows.filter(y=>y[field]>val).length;
 tr.insertCell().textContent=val===null?'—':rank;
 const cell=tr.insertCell();cell.textContent=val===null?'—':val.toFixed(2).replace('.',',')+(k==='index'?'':'%');
 if(val!==null)cell.style.background='linear-gradient(to right,'+(prefix==='V'?'#d5e9e6':'#f5dbca')+' '+val+'%, transparent '+val+'%)';
 tr.insertCell().textContent=val===null?'—':x[prefix+'_n']+' / '+x[prefix+'_all'];}
 }}
document.addEventListener('input',draw);draw()</script></html>"""
(o / "models.html").write_text(
    html.replace(
        "__DATA__", u.reset_index().to_json(orient="records", double_precision=15)
    ).replace("__LABELS__", json.dumps(labels)),
    encoding="utf8",
)
