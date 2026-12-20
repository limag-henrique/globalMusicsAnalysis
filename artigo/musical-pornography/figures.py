from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib as mpl
mpl.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
o=Path(__file__).resolve().parent
B,R,I,P='#21468B','#AE1C28','#142946','#E7EDF7'
mpl.rcParams.update({'pdf.fonttype':42,'font.size':10,'text.color':I})
def canvas(h,end):
    global f,ax
    f=plt.figure(figsize=(7.4,h))
    ax=f.add_axes([.01,.01,.98,.98],xlim=(0,100),ylim=(end,-.65))
    ax.axis('off')
def t(x,y,v,c=I,b=False,a='left',s=10):
    ax.text(x,y,v,ha=a,va='center',fontsize=s,color=c,weight='bold' if b else 'normal')
def bar(x,y,w,h,c):
    ax.add_patch(Rectangle((x,y-h/2),w,h,color=c,lw=0))
def save(name):
    f.savefig(o/(name+'.pdf'))
    plt.close(f)
def header(xs,labels):
    for x,v in zip(xs,labels.split('|')): t(x,0,v,B,True,s=9)
canvas(2.35,4.7)
header([0,31,43,73],'Gemini labels|IDs|Misogyny|Sexual agency')
groups=pd.read_csv(o/'groups.csv').query("region=='Europe'").sort_values('cell')
for i,(_,cell,n,m,a) in enumerate(groups.itertuples(index=False,name=None),1):
    label=['Neither','Explicitness only','Objectification only','Both'][cell]
    t(0,i,label,I,True);t(39,i,f'{n:,}',a='right')
    for x,v,c in [(43,m,R),(73,a,B)]:
        bar(x,i,17,.34,P);bar(x,i,17*v/n/.55,.34,c);t(x+26,i,f'{100*v/n:.1f}%',c,True,'right')
save('profiles')
p=pd.read_csv(o/'panel.csv')
canvas(6.1,25)
header([0,26,39,50,78,90],'Market|Rated|Cover||IDs|Plays')
for v in [0,10,20]: t(50+1.2*v,0,f'{v}%',B,True,'center',9)
for x in [50,62,74]: ax.plot([x,x],[.63,24.5],color=P,lw=1)
for i,z in p.iterrows():
    y=i+1
    t(0,y,z['name'],s=9.7);t(33,y,f'{z.n:,}',a='right');t(45,y,f'{z.coverage:.0f}%',a='right')
    x=50+1.2*z.t2;w=50+1.2*z.streams
    ax.plot([x,w],[y,y],lw=1.6,color=I)
    ax.scatter([x],[y],c=B,s=35,zorder=4);ax.scatter([w],[y],marker='D',c=R,s=21,zorder=5)
    t(85,y,f'{z.t2:.2f}%',B,True,'right',9);t(99.5,y,f'{z.streams:.2f}%',R,True,'right',9)
save('markets')
canvas(2.35,4.15)
header([0,12,52],'Year|Markets above parity   /   24|Top ten share of category streams')
for i,z in pd.read_csv(o/'concentration.csv').iterrows():
    y=i+1
    t(0,y,str(int(z.year)),I,True)
    for j,(v,c) in enumerate([(z.before,B),(z.after,R)]):
        bar(12,y-.16+.32*j,31,.21,P);bar(12,y-.16+.32*j,31*v/24,.21,c);t(44,y-.16+.32*j,str(int(v)),c,True,s=9)
    X=lambda v:52+.91*v
    bar(X(z.low),y,X(z.high)-X(z.low),.25,P)
    bar(X(z['median']),y,.35,.47,B)
    ax.scatter([X(z.observed)],[y],c=R,s=32,zorder=5)
    t(X(z.observed),y-.32,f'{z.observed:.2f}%',R,True,'center',9)
for v in range(0,51,10):t(X(v),3.66,f'{v}%',B,a='center',s=9)
save('hits')
canvas(2.45,7.5)
audit=pd.read_csv(o/'comparacoes.csv').query("pair=='V-Q' and topic=='dual'").iloc[0]
assert (audit.n,audit.exact,audit.both,audit.yes1,audit.yes2)==(98,94,1,1,5)
for k in range(int(audit.n)):
    x=1+3.3*(k%14);y=k//14+.45
    ax.scatter(x,y,c=B if k<93 else R,marker='s' if k<94 else 'o',s=67)
for y,n,label,c in [(1,93,'Both negative',B),(3.4,1,'Both positive',R),(5.8,4,'Qwen positive only',R)]:
    t(59,y,str(n),c,True,'right',21);t(63,y,label,c,True,s=12)
t(63,7,'Gemini alone flagged none.',s=9)
save('agreement')
w=pd.read_csv(o/'world.csv').sort_values('rank2').reset_index(drop=True)
names=pd.read_csv(o/'names.csv').set_index('market').name
for k in range(2):
    canvas(7.55,34.7)
    header([0,6,33,45,56,76,84,93],'No.|Market|Joint|Rated|Share|R1|R3|Index')
    for i,z in w.iloc[34*k:34*k+34].iterrows():
        y=i%34+1
        if y%2:bar(0,y,100,.98,'#F3F6FB')
        t(0,y,int(z.rank2),B,True,s=9)
        t(6,y,names[z.market],I,True,s=8.6)
        for x,v in [(39,z.dual),(52,z.rated),(80,z.rank1),(88,z.rank3)]: t(x,y,f'{int(v):,}',a='right',s=9)
        bar(55,y,.8*z.pct2,.45,R)
        t(74,y,f'{z.pct2:.2f}%',R,True,'right',8.6)
        t(99,y,f'{z.score:.2f}',B,False,'right',8.6)
    save(f'list{k}')
print(names.reindex(w.market).str.len().nlargest())
