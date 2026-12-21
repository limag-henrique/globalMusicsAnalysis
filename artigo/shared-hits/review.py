from pathlib import Path
import pymupdf
from PIL import Image
from tempfile import gettempdir

pages = []
for name in ["paper", "supplement"]:
    for page in pymupdf.open(name + ".pdf"):
        pix = page.get_pixmap(matrix=pymupdf.Matrix(0.43, 0.43))
        pages.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
        print(
            name,
            page.number,
            [
                (round(w[0]), round(w[2]), w[4])
                for w in page.get_text("words")
                if w[0] < 40 or w[2] > 557
            ][:3],
        )
sheet = Image.new("RGB", (4 * 260, 3 * 368), "#cccccc")
for i, im in enumerate(pages):
    sheet.paste(im, (260 * (i % 4), 368 * (i // 4)))
path = Path(gettempdir()) / "shared-hits-review.png"
sheet.save(path)
print(path)
