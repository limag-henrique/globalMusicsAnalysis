from pathlib import Path
import pandas as pd
import json

o = Path(__file__).parent
m = pd.read_csv(o / "markets.csv")
t = pd.read_csv(o / "topics.csv")
l = pd.read_csv(o / "leaders.csv").query("rule=='days'")
rows = t.merge(
    l[["market", "year", "topic", "track_title", "artist", "days", "id", "score"]],
    how="left",
    on=["market", "year", "topic"],
)
rows = rows.merge(m[["market", "year", "name", "volume", "dates"]], on=["market", "year"])
topics = [
    [
        "both",
        "Afeto e desilusão",
        "As duas notas devem atingir 2. A coluna de reproduções considera apenas gravações classificadas.",
    ]
] + pd.read_csv(o / "rubrica.csv").values.tolist()
fields = "market name year continent topic positive rated ids share dates track_title artist days id volume score".split()
assert len(rows) == len(m) * 27
data = rows[fields].sort_values(["year", "market"]).to_json(orient="values", force_ascii=False)
html = """<!doctype html><html lang="pt-BR"><meta charset=utf-8><meta name="viewport" content="width=device-width,initial-scale=1"><title>Atlas das paradas</title>
<style>body{font:16px/1.5 system-ui;background:#faf9f5;color:#192f33;margin:4vw auto;padding:0 4vw;max-width:1220px}h1{font: bold clamp(30px,5vw,56px) Georgia;margin:.4em 0}header,th,a{color:#096058}p{max-width:80ch}section{display:flex;gap:16px;flex-wrap:wrap}label{display:grid;font-size:.9em}select,input{font:inherit;padding:9px;border:1px solid #90a7a5;border-radius:4px;background:white;max-width:88vw}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:14px}td,th{padding:11px;border-bottom:1px solid #ccd6d3;text-align:left}td:first-child{font-weight:600}tr:hover{background:#e8efec}#box{overflow:auto}th{background:#e6efeb}small{display:block}details{margin:20px 0}summary{cursor:pointer}</style>
<header>SPOTIFY &nbsp; / &nbsp; 67 MERCADOS &nbsp; / &nbsp; 2017–2022</header>
<h1>O que aparece nas paradas?</h1>
<p>Cada gravação conta uma vez por mercado e ano. A cobertura mostra quantas receberam notas. Uma mesma gravação pode entrar em vários temas.</p>
<section><label>Tema<select id="topic"></select></label><label>Ano<select id="year"></select></label><label>Região<select id="region"></select></label><label>País ou código<input id="search" type="search" placeholder="Brasil ou BR"></label></section>
<p id="note"></p><div id="box"><table><thead id="head"></thead><tbody id="body"></tbody></table></div>
<details><summary>Como interpretar as notas e as músicas</summary><p>0 indica ausência, 1 uma passagem incidental, 2 presença substancial e 3 tema central. O limiar é 2. A música exibida passou mais dias na parada entre as que atingiram o limiar. Em empates, mostramos o primeiro identificador em ordem alfabética. Ver cases.csv para todos os empates da dupla. Os links abrem a gravação no Spotify.</p><p>Somente 2022 termina em 13 de março. Há dias ausentes nos demais anos. O filtro exibe todos os mercados disponíveis em cada ano. Para comparar o mesmo grupo ao longo do tempo, consulte regions.csv. As notas automáticas podem conter erros.</p></details>
<script>
const data=__DATA__,topics=__TOPICS__,el=x=>document.getElementById(x),fmt=x=>(100*x).toFixed(1).replace('.',',')+'%',focusGroup='NL RO SE DE IT ES'.split(' '),names=new Intl.DisplayNames(['pt-BR'],{type:'region'});
for(const [id,label] of topics)el('topic').add(new Option(label,id));
for(let y=2017;y<=2022;y++)el('year').add(new Option(y===2022?'2022 (parcial)':y,y));
el('year').value=2021;
for(const [key,v] of Object.entries({all:'Todos',focusGroup:'Seis países em foco',Africa:'África',Americas:'Américas',Asia:'Ásia',Europe:'Europa',Oceania:'Oceania'}))el('region').add(new Option(v,key));
function render(){
 const t=el('topic').value,y=+el('year').value,r=el('region').value,s=el('search').value.trim().toLowerCase(),a=data.filter(x=>x[2]===y&&x[4]===t&&(r==='all'||x[3]===r||(r==='focusGroup'&&focusGroup.includes(x[0])))&&[x[0],x[1],names.of(x[0])].some(v=>v.toLowerCase().includes(s))).sort((a,b)=>b[8]-a[8]);
 el('note').textContent=a.length+' mercados. '+topics.find(x=>x[0]===t)[2];
 const h=el('head'),b=el('body');h.replaceChildren();b.replaceChildren();let tr=h.insertRow();
 for(const label of ['Mercado','Dias observados','Com o tema','Classificadas / total','Proporção',t==='both'?'Reproduções (%)':'Nota da faixa','Maior presença em dias','Dias na parada']){const th=document.createElement('th');th.textContent=label;tr.append(th)}
 for(const x of a){tr=b.insertRow();for(const v of [names.of(x[0])+' · '+x[0],x[9],x[5],x[6]+' / '+x[7],fmt(x[8]),t==='both'?fmt(x[14]):x[15]??'—'])tr.insertCell().textContent=v;
 const td=tr.insertCell();if(x[13]){const link=document.createElement('a');link.href='https://open.spotify.com/track/'+encodeURIComponent(x[13]);link.textContent=x[10];td.append(link);const art=document.createElement('small');art.textContent=x[11];td.append(art)}else td.textContent='—';tr.insertCell().textContent=x[12]??'—'}
}
document.querySelector('section').addEventListener('input',render);render()</script></html>"""
(o / "atlas.html").write_text(
    html.replace("__DATA__", data.replace("</", "<\\/")).replace("__TOPICS__", json.dumps(topics)),
    encoding="utf8",
)
blind = """<!doctype html><html lang=pt-BR><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Leitura independente</title>
<style>body{font:17px/1.45 system-ui;color:#173c39;background:#faf9f4;max-width:820px;margin:4vw auto;padding:0 5vw}h1{font: bold 2em Georgia}label{display:block;padding:12px 0;border-top:1px solid #ccd7ce}small{display:block}select,input,button,textarea{font:inherit;padding:8px;border:1px solid #668581;border-radius:5px;max-width:95%}select{float:right}textarea{width:100%}button{background:#085651;color:white;cursor:pointer}header{position:sticky;top:0;background:#e3efe8;padding:12px}@media(max-width:600px){select{float:none;display:block}}</style>
<h1>Leitura independente de letras</h1><p>Use uma cópia autorizada, identificada apenas por código. Trabalhe sem consultar o atlas ou as notas do modelo. Os campos ficam nesta aba até você fechá-la. A exportação exclui a letra.</p>
<form><label>Código anônimo da amostra <input id=sample required pattern="[A-Za-z0-9_-]+"></label><label>Código do avaliador <input id=reader required pattern="[A-Za-z0-9_-]+"></label>
<label>Texto para leitura local (opcional)<textarea rows=8></textarea></label>
<header>0 ausente · 1 incidental · 2 substancial · 3 central · ? incerto</header>
<section></section><label>Observações sem transcrever a letra <textarea id=notes rows=3></textarea></label>
<button>Baixar avaliação em JSON</button></form>
<script>const topics=__TOPICS__;for(const [code,name,note] of topics.slice(1)){const lab=document.createElement('label'),s=document.createElement('select');s.required=true;s.name=code;s.add(new Option('Escolha',''));for(const v of ['0','1','2','3','?'])s.add(new Option(v,v));lab.append(s,name);const d=document.createElement('small');d.textContent=note;lab.append(d);document.querySelector('section').append(lab)}
document.querySelector('form').onsubmit=e=>{e.preventDefault();const a=document.createElement('a'),id=x=>document.getElementById(x).value;const data={protocol:'vista-review-1',sample:id('sample'),reader:id('reader'),notes:id('notes'),ratings:Object.fromEntries(new FormData(e.target))};a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));a.download=data.sample+'-'+data.reader+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}</script></html>"""
(o / "leitura.html").write_text(blind.replace("__TOPICS__", json.dumps(topics)), encoding="utf8")


m = pd.read_csv(o / "markets.csv")
x = m.query("year==2021").copy()
x["name"] = x.apply(
    lambda a: {
        "TW": "Taiwan",
        "BO": "Bolivia",
        "KR": "South Korea",
        "RU": "Russia",
        "VN": "Vietnam",
    }.get(a.market, a["name"]),
    axis=1,
)
x = x.sort_values(["continent", "region", "name"])
with (o / "countries.tex").open("w", encoding="utf8") as f:
    for title, group in [
        ("Europe and Africa", ["Europe", "Africa"]),
        ("Americas, Asia and Oceania", ["Americas", "Asia", "Oceania"]),
    ]:
        f.write(
            r"""\newpage
\folio{Market tables \quad 2021}
\titleline{"""
            + title
            + r"""}
{\small An asterisk marks a market in the five-year panel. The first count gives recordings with both themes. The last two columns give their share of rated recordings and of rated chart streams. Days count dates observed.}
\begin{center}\small
\begin{tabular}{@{}lrrrrrr@{}}
\toprule
Market & Days & Both & Rated & Total & Rec. (\%) & Streams (\%)\\\midrule
"""
        )
        for region, b in x[x.continent.isin(group)].groupby("region", sort=False):
            f.write(r"\multicolumn{7}{@{}l}{\bfseries\color{ink} " + region + r"}\\" + "\n")
            for a in b.itertuples():
                f.write(
                    f"{a.name}{'*' if a.panel else ''} & {a.dates} & {a.hits} & {a.rated} & {a.ids} & {100 * a.rate:.2f} & {100 * a.volume:.2f}"
                    + r"\\"
                    + "\n"
                )
        f.write(r"\bottomrule\end{tabular}\end{center}" + "\n")
