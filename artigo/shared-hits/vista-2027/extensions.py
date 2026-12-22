"""Independent reconstruction and exploratory comparisons using the local chart archive."""
from pathlib import Path
import numpy as np
import pandas as pd

base = Path(__file__).resolve().parent
source = base.parent.parent / 'vista-evs-research'
markets = pd.read_csv(source/'europe-geo.csv').market
themes = ['misogyny','sexual_agency','reciprocity']
cols = ['explicitness','objectification'] + themes
d = pd.read_parquet(source/'recordings.parquet',columns=['market','year','id','streams']+cols)
d = d[d.market.isin(markets) & d.year.between(2019,2021)].dropna()
assert len(d)==98927 and d.id.nunique()==38579
assert d.groupby('id')[cols].nunique().max().max()==1
leaders = pd.read_csv(base.parent/'tables/leaders.csv')
assert len(leaders)==30 and leaders.id.nunique()==28
results, comparisons = [], []
for year,g in d.groupby('year'):
    x=g.pivot(index='id',columns='market',values='streams').fillna(0)
    play=x.to_numpy()
    totals=play.sum(1)
    reach=(play>0).sum(1)
    ratings=g.drop_duplicates('id').set_index('id').loc[x.index,cols]
    joint=ratings[['explicitness','objectification']].min(axis=1).values>=2
    def top(idx):
        return idx[np.argsort(-totals[idx],kind='stable')[:10]]
    def contribution(a):
        # Each ordered share is the lesser share in exactly (24 - rank) pairs.
        return np.sort(a/a.sum(0),axis=1) @ np.arange(23,-1,-1)
    hits=top(np.flatnonzero(joint))
    assert set(x.index[hits])==set(leaders.query('year==@year').id)
    c=contribution(play)
    results.append([year,c.sum()/276,c[joint].sum()/c.sum(),c[hits].sum()/c.sum()])
    if year!=2020:
        continue
    for k,theme in enumerate(themes):
        rng=np.random.default_rng(202700+k)
        flag=ratings[theme].values>=2
        pools=[(np.flatnonzero(reach==r),int(sum(flag & (reach==r)))) for r in np.unique(reach[flag])]
        def share(idx):
            a=play[idx]
            comp=contribution(a)
            return comp[np.argsort(-totals[idx],kind='stable')[:10]].sum()/comp.sum()
        observed=share(np.flatnonzero(flag))
        draws=[share(np.sort(np.concatenate([rng.choice(pool,n,replace=False) for pool,n in pools]))) for _ in range(5000)]
        comparisons.append([year,theme,sum(flag),observed,*np.quantile(draws,[.025,.5,.975])])
raw=pd.DataFrame(results,columns=['year','overlap','category','leaders']).set_index('year')
assert np.allclose(raw,pd.read_csv(base/'decomposition.csv',index_col=0).iloc[:,:3],atol=1e-10,rtol=0)
print(raw,raw.diff().leaders/raw.diff().category)
bench=pd.DataFrame(comparisons,columns='year theme n observed low median high'.split())
print(bench)
bench.to_csv(base/'other-themes.csv',index=False)
# The key stays with the custodian. Forms contain no text, titles or predictions.
folder=base/'reader-pilot'
folder.mkdir(exist_ok=True)
keys=leaders[['id']].drop_duplicates().sort_values('id').sample(frac=1,random_state=742).copy()
keys['code']=[f'L{i:02d}' for i in range(1,len(keys)+1)]
keys.to_csv(folder/'private-key.csv',index=False)
for k in (1,2):
    path=folder/f'blank-{k}.csv'
    if not path.exists():
        keys[['code']].sample(frac=1,random_state=k).reindex(columns=['code','language','complete','recognised','prior_exposure','explicitness','objectification','misogyny','agency','notes']).to_csv(path,index=False)


