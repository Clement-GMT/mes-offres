"""Dessine l'icône de l'app (nécessite Pillow)."""
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

DOSSIER = Path(__file__).parent.parent / "MesOffres/Assets.xcassets/AppIcon.appiconset"
E = 2
image = Image.new("RGBA", (1024 * E, 1024 * E))
ombre = Image.new("RGBA", image.size)
ImageDraw.Draw(ombre).rounded_rectangle([c * E for c in (100, 112, 924, 936)], 186 * E, fill=(35, 33, 54, 90))
image.alpha_composite(ombre.filter(ImageFilter.GaussianBlur(14 * E)))
d = ImageDraw.Draw(image)


def carte(x, y, x2, y2, rayon, couleur):
    d.rounded_rectangle([c * E for c in (x, y, x2, y2)], rayon * E, fill=couleur)


carte(100, 100, 924, 924, 186, "#dbcaf1")
carte(290, 232, 734, 480, 56, "#b8ee56")
carte(256, 304, 768, 560, 60, "#f4a3a1")
carte(222, 376, 802, 640, 64, "#62cbd9")
carte(188, 448, 836, 812, 84, "#e8622a")
trait = 50 * E
points = [(436, 706), (588, 554)]
d.line([(x * E, y * E) for x, y in points], fill="white", width=trait)
d.line([(x * E, y * E) for x, y in ((452, 554), (588, 554), (588, 690))], fill="white", width=trait, joint="curve")
for x, y in (*points, (452, 554), (588, 690)):
    d.ellipse([x * E - trait / 2, y * E - trait / 2, x * E + trait / 2, y * E + trait / 2], fill="white")
images = []
for taille in (16, 32, 128, 256, 512):
    for echelle in (1, 2):
        nom = f"icone_{taille}@{echelle}x.png"
        image.resize((taille * echelle,) * 2, Image.LANCZOS).save(DOSSIER / nom)
        images.append({"idiom": "mac", "size": f"{taille}x{taille}", "scale": f"{echelle}x", "filename": nom})
(DOSSIER / "Contents.json").write_text(json.dumps({"images": images, "info": {"author": "xcode", "version": 1}}, indent=2) + "\n")
