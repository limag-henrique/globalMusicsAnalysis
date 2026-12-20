from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
from pypdf import PdfReader,PdfWriter
import pandas as pd
import re
here=Path(__file__).resolve().parent
pdf=PdfReader(here/'paper.pdf')
assert len(pdf.pages)==12
for page,term in zip(pdf.pages,['Abstract','Four judgments','815','Spain','93','2020','References','Dominican','Brazil','1,955','118','37,757']):
    assert term in page.extract_text(),term
for base,subset in [('europe',pdf.pages[:7]),('appendices',pdf.pages[7:])]:
    w=PdfWriter()
    for page in subset:
        w.add_page(page)
    w.write(str(here/(base+'.pdf')))
abstract=(here/'paper.tex').read_text('utf-8-sig').split(r'\sub{Abstract}')[1].split(r'\smallskip')[0].strip().replace(r'\%','%')
assert len(abstract.split())<=300
(here/'abstract.txt').write_text(abstract+'\n',encoding='utf8')
for k in range(1,4):
    df=pd.read_csv(here/f'blind-{k}.csv')
    assert df.code.nunique()==len(df)==160 and df.iloc[:,1:].isna().all().all()
    assert set(df.code)=={f'P{i:03d}' for i in range(1,161)}
files="""paper.tex paper.pdf europe.pdf appendices.pdf abstract.txt README.md
prepare.py figures.py package.py groups.csv leaders.csv comparacoes.csv uncertainty.csv names.csv
panel.csv concentration.csv europa.csv world.csv blind-1.csv blind-2.csv blind-3.csv
agreement.pdf markets.pdf hits.pdf profiles.pdf list0.pdf list1.pdf""".split()
with ZipFile(here/'materials.zip','w',ZIP_DEFLATED) as z:
    for name in files:
        z.write(here/name,name)
with ZipFile(here/'materials.zip') as z:
    assert z.testzip() is None and 'private-key.csv' not in z.namelist()
    assert z.read('paper.pdf')==(here/'paper.pdf').read_bytes()
print(len(files),'files checked,',len(abstract.split()),'words')

