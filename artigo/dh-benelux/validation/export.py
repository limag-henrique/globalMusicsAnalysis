"""Render the oral proposal as anonymous plain text for the submission system."""

import re
from pathlib import Path

base = Path(__file__).resolve().parents[1]
src = base / "source"


def read(name):
    return (src / (name + ".tex")).read_text(encoding="utf8")


def plain(x):
    x = re.sub(r"\\panel\{[^}]+\}\{[^}]+\}", "", x)
    x = re.sub(r"\\includegraphics\[.*?\]\{.*?\}", "", x)
    x = re.sub(r"\\begin\{tabular\*\}[^\n]*\n", "", x)
    for command in ("tabstart", "tabfinish", "toprule", "midrule", "bottomrule", "end{tabular*}"):
        x = x.replace("\\" + command, "")
    x = re.sub(r"\\\\\n", "\n", x).replace(" & ", "  ")
    x = x.replace(r"\&", "&").replace(r"\%", "%").replace(r"\newpage", "")
    x = re.sub(r"\\mast\{([^}]+)\}\{([^}]+)\}", r"\1\n\2\n", x)
    x = re.sub(r"\\url\{([^}]+)\}", r"\1", x)
    x = re.sub(r"\\doi\{([^}]+)\}", r"https://doi.org/\1", x)
    x = re.sub(r"\\rec\{([^}]+)\}\{([^}]+)\}", r"\2 (\1)", x)
    for cmd in ["emph", "texttt", "entry", "topic", "desc", "sectiontop"]:
        x = re.sub(r"\\" + cmd + r"\{(.*)\}", r"\1", x)
    assert not any(c in x for c in "{}\\")
    return re.sub(r"\n{3,}", "\n\n", x).strip()


body = plain(read("proposal").split(r"\begin{document}")[1].split(r"\refs")[0])
refs = plain(read("references")).replace("\n", "\n\n")
credit = plain(read("proposal-credit"))
text = body + "\n\nReferences\n\n" + refs + "\n\n" + credit + "\n"
assert text.count("CRediT") == 1 and text.count("https://") == 13
(base / "proposal.txt").write_text(text, encoding="utf8")
print(
    "Words including title, subtitle, headings, format and disclosure",
    len(body.split()),
)
print(
    "Body without title lines",
    len("\n".join(body.splitlines()[2:]).split()),
    "total with references and credit",
    len(text.split()),
)
