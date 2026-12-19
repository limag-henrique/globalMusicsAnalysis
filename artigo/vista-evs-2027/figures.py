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
g = pd.read_csv(o / "geography.csv").query("panel")
t = pd.read_parquet(o / "recordings.parquet").merge(g, on="market")
t = t[(t.year <= 2021) & t.both.eq(True)]
n = t[t.region == "Northern Europe"].copy()
for key, z in [
    ("other_europe", t.query('continent=="Europe" and region!="Northern Europe"')),
    ("beyond_europe", t.query('continent!="Europe"')),
]:
    n[key] = n.set_index(["year", "id"]).index.isin(z.set_index(["year", "id"]).index)
n["route"] = np.select(
    [n.other_europe & n.beyond_europe, n.other_europe, n.beyond_europe],
    ["both", "other_europe", "beyond_europe"],
    default="north_only",
)
p = n.groupby(["market", "year", "route"]).streams.sum().unstack(fill_value=0)
r = p.div(p.sum(axis=1), axis=0)
assert np.allclose(r.sum(axis=1), 1)
r.to_csv(o / "circulation.csv")
avg = r.groupby("year").mean()
print(avg.to_string())
names = g.set_index("market").name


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
# Compare with the rest of the rated repertoire on the same panel.
rated = pd.read_parquet(o / "recordings.parquet").merge(g, on="market")
rated = rated[rated.both.notna() & (rated.year <= 2021)]
north = rated[rated.region == "Northern Europe"].copy()
north["across"] = True
for peer in [
    rated.query("continent=='Europe' and region!='Northern Europe'"),
    rated.query("continent!='Europe'"),
]:
    north["across"] &= north.set_index(["year", "id"]).index.isin(
        peer.set_index(["year", "id"]).index
    )
cross = north.groupby(["market", "year", "both", "across"]).streams.sum().unstack(fill_value=0)
comp = (cross[True] / cross.sum(axis=1)).unstack().rename(columns={True: "theme", False: "rest"})
assert np.allclose(comp.theme, r.both)
comp.to_csv(o / "benchmark.csv")
annual = comp.groupby("year").mean()
strict = m[(m.year <= 2021) & (m.region == "Northern Europe")].groupby("market").dates.min()
restricted = (
    comp.loc[comp.index.get_level_values(0).isin(strict[strict >= 350].index)]
    .groupby("year")
    .mean()
)
print(annual, restricted)
bycountry = comp.xs(2021, level="year").sort_values("theme", ascending=False)
assert (bycountry.theme > bycountry.rest).all()
bycountry.index = names.loc[bycountry.index].values
dots(
    bycountry,
    "rest",
    "theme",
    "Other rated recordings",
    "Affection and heartbreak",
    3.0,
    100,
    20,
    "northern",
)
f, ax = plt.subplots(1, 2, figsize=(7.6, 2.45), sharey=True)
for i, (a, data, title) in enumerate(
    zip(
        ax,
        [annual, restricted],
        ["All ten Northern markets", "Seven with at least 350 days each year"],
    )
):
    for key, color, mark, style in [("theme", red, "D", "-"), ("rest", blue, "o", "--")]:
        a.plot(data.index, 100 * data[key], color=color, marker=mark, ls=style, lw=1.8, ms=5)
        for year in [2017, 2021]:
            val = data.loc[year, key] * 100
            a.annotate(
                f"{val:.1f}",
                (year, val),
                xytext=(0, 7 if key == "theme" else -13),
                textcoords="offset points",
                ha="center",
                color=color,
                fontsize=8.6,
            )
    a.set_ylim(40, 90)
    a.set_xlim(2016.65, 2021.35)
    a.set_yticks(range(40, 91, 10), [str(v) + "%" for v in range(40, 91, 10)])
    a.grid(axis="y", lw=0.6, color="#e3e8e9")
    a.set_axisbelow(True)
    a.set_xticks(data.index)
    a.set_title(title, fontsize=9, fontweight="bold")
f.legend(
    ["Affection and heartbreak", "Other rated recordings"],
    ncol=2,
    frameon=False,
    loc="upper center",
    bbox_to_anchor=(0.5, 0.01),
)
save(f, "baseline")
f, a = base(1.65)
bottom = np.zeros(len(avg))
for key, c, label in [
    ("both", blue, "Both destinations"),
    ("other_europe", muted, "Other Europe only"),
    ("beyond_europe", red, "Beyond Europe only"),
    ("north_only", light, "North only"),
]:
    vals = avg[key] * 100
    a.barh(avg.index, vals, left=bottom, color=c, label=label, height=0.69)
    if key in ["both", "north_only"]:
        for y, x, left in zip(avg.index, vals, bottom):
            a.text(
                left + x / 2,
                y,
                f"{x:.1f}%",
                ha="center",
                va="center",
                color="white" if key == "both" else blue,
                fontsize=9,
            )
    bottom += vals.to_numpy()
a.set_xlim(0, 100)
a.invert_yaxis()
a.set_xticks([])
a.set_yticks(avg.index)
a.legend(
    ncol=4,
    loc="lower center",
    bbox_to_anchor=(0.5, 1),
    frameon=False,
    fontsize=8.3,
    handlelength=1,
    columnspacing=1,
)
save(f, "routes")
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
codes = (
    u.loc[g[g.region == "Northern Europe"].market]
    .sort_values("V_explicitness", ascending=False)
    .index
)
for a, key, name in zip(axes, ["V", "Q"], ["Vertex  ·  historical", "Qwen  ·  exploratory"]):
    b = u.loc[codes]
    a.barh(range(10), b[key + "_explicitness"], color=light, height=0.68)
    a.barh(range(10), b[key + "_explicit_objectification"], color=blue, height=0.68)
    a.set_yticks(range(10), b.name)
    for j, (_, row) in enumerate(b.iterrows()):
        x = row[key + "_explicitness"]
        y = row[key + "_explicit_objectification"]
        a.text(x + 0.35, j, f"{x:.1f}", va="center", fontsize=8.5)
        a.text(y / 2, j, f"{y:.1f}", va="center", ha="center", fontsize=8.2, color="white")
    a.set_xlim(0, 22)
    a.set_xticks(range(0, 21, 5), [str(i) + "%" for i in range(0, 21, 5)])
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
{\small Each pair lists Vertex first and Qwen second. Rank 1 is the highest four-block index within that archive. A star marks Northern Europe. The final eight markets have no historical estimate.}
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
<a href="atlas.html">Atlas anual do Spotify</a> &nbsp; / &nbsp; <a href="paper.pdf">Artigo</a>
<h1>Como cada modelo classificou as letras?</h1>
<p>O Vertex reúne 68 mercados e o Qwen, 76. As posições são calculadas em cada acervo. Os períodos, as fontes e as gravações mudam. Para comparar os modelos nas mesmas 98 versões, veja a matriz do artigo.</p>
<label>Indicador<select id=metric></select></label><label>Ordenar por<select id=order><option value=V>Vertex</option><option value=Q>Qwen</option></select></label><label>Grupo<select id=region><option value=all>Todos os mercados</option><option value=north>Norte da Europa</option></select></label><label>País ou código<input id=country type=search></label>
<p id=help></p><article><table><thead><tr><th>Mercado</th><th>Pos.</th><th>Vertex</th><th>Notas / total</th><th>Pos.</th><th>Qwen</th><th>Notas / total</th></tr></thead><tbody id=body></tbody></table></article>
<small>As barras usam a mesma escala de 0 a 100. O traço indica ausência de estimativa. Cada gravação conta uma vez por mercado em todo o período. Células com poucos títulos são especialmente sensíveis à seleção.</small>
<script>
const rows=__DATA__,labels=__LABELS__,el=id=>document.getElementById(id),names=new Intl.DisplayNames(['pt-BR'],{type:'region'}),north='DK EE FI GB IE IS LT LV NO SE'.split(' ');
for(const [key,v] of Object.entries(labels))el('metric').add(new Option(v,key));
function draw(){
 const k=el('metric').value,b=el('body'),s=el('order').value+'_'+k,q=el('country').value.trim().toLowerCase();b.replaceChildren();
 el('help').textContent=k==='index'?'O índice é a média de quatro blocos de temas, de 0 a 100. Não é a porcentagem de músicas pornográficas.':'Percentual de gravações classificadas com nota 2 ou 3. Nas combinações, ambas as notas precisam atingir 2.';
 const list=rows.slice().sort((a,b)=>(b[s]??-1)-(a[s]??-1));
 for(const x of list){const name=names.of(x.market)+' · '+x.market;if(el('region').value==='north'&&!north.includes(x.market))continue;if(!name.toLowerCase().includes(q)&&!x.name.toLowerCase().includes(q))continue;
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
