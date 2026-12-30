import os
from pathlib import Path
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

load_dotenv(Path(os.environ.get("MES_OFFRES_DONNEES") or Path(__file__).parent) / ".env")
BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"

MOTIFS_DEFAUT = ["joinus", "carriere", "carrieres", "recrutement",
                 "recrute", "jobs", "careers", "rejoignez-nous"]

# Domaines à ne jamais proposer (agrégateurs, réseaux sociaux...)
DOMAINES_EXCLUS = [
    "indeed", "linkedin", "glassdoor", "hellowork", "pole-emploi",
    "francetravail", "monster", "facebook", "instagram", "youtube",
    "twitter", "wikipedia", "jobijoba", "cadremploi", "apec",
    "welcometothejungle", "jooble", "talent.com", "optioncarriere",
]


def cle_disponible():
    return bool(os.getenv("BRAVE_API_KEY"))


def rechercher(requete, nb=20):
    """Interroge Brave Search et renvoie une liste de résultats."""
    cle = os.getenv("BRAVE_API_KEY")
    if not cle:
        raise RuntimeError("Clé BRAVE_API_KEY introuvable dans le fichier .env")
    r = requests.get(
        BRAVE_URL,
        headers={"Accept": "application/json", "X-Subscription-Token": cle},
        params={"q": requete, "count": min(nb, 20), "country": "fr",
                "search_lang": "fr"},
        timeout=20,
    )
    if r.status_code == 429:
        raise RuntimeError("Quota Brave atteint, réessaie plus tard.")
    r.raise_for_status()
    return r.json().get("web", {}).get("results", [])


def construire_requetes(ville, motifs):
    """Une requête par motif, simple et robuste."""
    return [f"inurl:{m} {ville} offres emploi" for m in motifs]


def domaine_ok(url):
    d = urlparse(url).netloc.lower()
    return not any(x in d for x in DOMAINES_EXCLUS)


def nom_depuis_url(url):
    d = urlparse(url).netloc.lower().replace("www.", "")
    parties = [p for p in d.split(".") if p not in
               ("joinus", "carriere", "carrieres", "recrutement", "jobs",
                "careers", "recrute", "fr", "com", "org", "net", "eu")]
    return (parties[0] if parties else d).capitalize()


def decouvrir(ville, motifs, deja_suivis, progression=None):
    """Lance toutes les requêtes et renvoie des sites candidats dédoublonnés."""
    requetes = construire_requetes(ville, motifs)
    trouves, vus = [], set(deja_suivis)
    erreurs = []
    for i, req in enumerate(requetes):
        if progression:
            progression(i / len(requetes), f"Recherche : {req}")
        try:
            for res in rechercher(req):
                url = res.get("url", "")
                if not url or not domaine_ok(url):
                    continue
                domaine = urlparse(url).netloc.lower()
                if domaine in vus:
                    continue
                vus.add(domaine)
                trouves.append({
                    "nom": nom_depuis_url(url),
                    "url": url,
                    "domaine": domaine,
                    "titre": res.get("title", ""),
                    "extrait": res.get("description", ""),
                })
        except Exception as e:
            erreurs.append(f"{req} : {e}")
    return trouves, erreurs
