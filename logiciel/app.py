import hashlib
import json
import os
import re
import signal
import unicodedata
from base64 import b64encode
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from html import escape, unescape
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic, time
from urllib.parse import parse_qsl, urldefrag, urlencode, urljoin, urlparse

import requests
import streamlit as st
from bs4 import BeautifulSoup
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

import decouverte

st.set_page_config(page_title="Mes offres d’emploi", page_icon=":material/work_outline:", layout="wide")

APP_DIR = Path(__file__).parent
# L'app Mac range les données hors de son paquet, dans « Application Support ».
DATA_DIR = Path(os.environ.get("MES_OFFRES_DONNEES") or APP_DIR)
APP_MAC = "MES_OFFRES_DONNEES" in os.environ
SITES_FILE = DATA_DIR / "sites.json"
OFFRES_FILE = DATA_DIR / "offres.json"
FILTRES_FILE = DATA_DIR / "filtres.json"
STATUTS_FILE = DATA_DIR / "statuts.json"
SUIVI_FILE = DATA_DIR / "suivi.json"
REPRISES_FILE = DATA_DIR / "reprises_collecte.json"

# Mots qui indiquent qu'un lien est probablement une offre d'emploi
MOTS_OFFRE = ["annonce", "offre", "job", "emploi", "recrutement", "poste",
              "career", "carriere", "vacancy", "position"]
# Liens à ignorer (réseaux sociaux, légal...)
MOTS_IGNORES = ["cookie", "mentions", "confidentialite", "privacy", "linkedin.com",
                "facebook", "instagram", "twitter", "youtube"]

FILTRES_DEFAUT = {
    "exclure": ["aller au contenu", "nos métiers", "nos offres", "nos engagements",
                "accueil", "contact", "mentions légales", "cookies", "plan du site",
                "connexion", "newsletter", "à propos", "qui sommes-nous",
                "plus d'infos", "postuler", "pdf"],
    "exiger": [],
}


# ---------------- Données ----------------
def charger(fichier, defaut):
    if fichier.exists():
        return json.loads(fichier.read_text(encoding="utf-8"))
    return defaut


def sauver(fichier, data):
    temporaire = NamedTemporaryFile(mode="w", encoding="utf-8", dir=fichier.parent, delete=False)
    chemin = Path(temporaire.name)
    try:
        with temporaire:
            json.dump(data, temporaire, ensure_ascii=False, indent=2)
        chemin.replace(fichier)
    finally:
        chemin.unlink(missing_ok=True)


@st.cache_resource(show_spinner=False)
def verrou_donnees():
    return Lock()


# ---------------- Nettoyage et filtres ----------------
def nettoyer_titre(titre):
    """Retire les crochets et les titres écrits deux fois (ex: 'Titre Titre')."""
    t = titre.replace("[", "").replace("]", "")
    t = " ".join(t.split())
    moitie = len(t) // 2
    if len(t) > 10 and len(t) % 2 == 1 and t[:moitie].strip() == t[moitie + 1:].strip():
        return t[:moitie].strip()
    mots = t.split()
    n = len(mots)
    if n >= 4 and n % 2 == 0 and mots[: n // 2] == mots[n // 2:]:
        return " ".join(mots[: n // 2])
    return t


def garder_offre(titre, filtres):
    t = titre.lower()
    if len(t) < 6:
        return False
    if any(m.lower() in t for m in filtres.get("exclure", [])):
        return False
    exiger = [m.lower() for m in filtres.get("exiger", [])]
    if exiger and not any(m in t for m in exiger):
        return False
    return True


# ---------------- Scraping ----------------
DOMAINES_HELLOWORK = {"hellowork.com", "www.hellowork.com"}
DOMAINES_MOUSQUETAIRES = {"carrieres-mousquetaires.com", "www.carrieres-mousquetaires.com"}
DOMAINE_MAKESENSE = "jobs.makesense.org"
DELAI_SOURCE = 75
DELAI_PAGE_MS = 20000
INTERVALLE_HELLOWORK = 5
PAUSE_HELLOWORK = 30


class RepriseHelloWork(RuntimeError):
    def __init__(self, url, motif):
        self.url = url
        numero = dict(parse_qsl(urlparse(url).query)).get("p", "1")
        super().__init__(f"{motif} La prochaine actualisation reprendra à la page {numero}.")


def delai_retry_after(reponse):
    valeur = (reponse.header_value("retry-after") or "").strip()
    if valeur.isascii() and valeur.isdecimal():
        return int(valeur)
    try:
        return max(0, parsedate_to_datetime(valeur).timestamp() - time())
    except (ValueError, OverflowError, OSError):
        return PAUSE_HELLOWORK


class CadenceHelloWork:
    def __init__(self):
        self.verrou = Lock()
        self.prochaine_requete = 0.0

    def ouvrir(self, page, url, limite):
        motif = "Délai de collecte atteint pour HelloWork."
        for _ in range(2):
            maintenant = monotonic()
            attente = max(0, self.prochaine_requete - maintenant)
            restant_ms = int((limite - maintenant - attente) * 1000)
            if restant_ms <= 0:
                raise RepriseHelloWork(url, motif)
            if attente:
                page.wait_for_timeout(attente * 1000)
            self.prochaine_requete = monotonic() + INTERVALLE_HELLOWORK
            try:
                reponse = page.goto(url, wait_until="domcontentloaded", timeout=min(DELAI_PAGE_MS, restant_ms))
            except PlaywrightTimeoutError:
                raise RepriseHelloWork(url, "Une page HelloWork a mis trop de temps à répondre.") from None
            if not reponse or reponse.status != 429:
                return reponse
            motif = "HelloWork limite temporairement les requêtes (HTTP 429)."
            self.prochaine_requete = max(self.prochaine_requete, monotonic() + delai_retry_after(reponse))
        raise RepriseHelloWork(url, motif)


@st.cache_resource(show_spinner=False)
def cadence_hellowork():
    return CadenceHelloWork()


@st.cache_resource(show_spinner=False)
def verrou_collecte():
    return Lock()


def est_indeed(domaine):
    return bool(domaine and (domaine == "indeed.com" or domaine.endswith(".indeed.com")))


def liste_mousquetaires(adresse):
    return adresse.hostname in DOMAINES_MOUSQUETAIRES and (
        adresse.path.rstrip("/") == "/nos-offres" or adresse.path.startswith("/nos-offres/page/")
    )


def url_page_suivante(soupe, url):
    adresse = urlparse(url)
    if adresse.hostname in DOMAINES_HELLOWORK:
        boutons = 'button[form="searchForm"][name="p"]'
        courant = soupe.select_one(f'{boutons}[disabled][value]')
        if courant and courant["value"].isdecimal():
            numero = int(courant["value"]) + 1
            if soupe.select_one(f'{boutons}[value="{numero}"]:not([disabled], [aria-disabled="true"])'):
                params = [(cle, valeur) for cle, valeur in parse_qsl(adresse.query, keep_blank_values=True)
                          if cle != "p"]
                params.append(("p", str(numero)))
                return adresse._replace(query=urlencode(params)).geturl()

    if liste_mousquetaires(adresse):
        # Le lien rel=next de l'en-tête omet les filtres de la recherche.
        suivant = soupe.select_one("a.next.page-numbers[href]")
    elif adresse.hostname == DOMAINE_MAKESENSE:
        suivant = soupe.select_one('li.next > a[href*="items_page="]')
    else:
        suivant = soupe.select_one(
            '[href][rel~="next"], a[href][aria-label="Page suivante" i], a[href][aria-label="Next page" i]'
        )
    if suivant and suivant.get("aria-disabled") != "true":
        lien = urldefrag(urljoin(url, suivant["href"])).url
        destination = urlparse(lien)
        if (destination.scheme, destination.netloc) == (adresse.scheme, adresse.netloc):
            return lien
    return None


def parcourir_pages_makesense(url, limite):
    vues = set()
    with requests.Session() as session:
        while url and url not in vues:
            restant = limite - monotonic()
            if restant <= 0:
                raise RuntimeError(f"Délai de collecte de {DELAI_SOURCE} secondes atteint pour cette source.")
            vues.add(url)
            with session.get(url, timeout=min(DELAI_PAGE_MS / 1000, restant), stream=True) as reponse:
                if reponse.status_code >= 400:
                    raise RuntimeError(f"HTTP {reponse.status_code} sur {url}")
                adresse = urldefrag(reponse.url).url
                if adresse != url and adresse in vues:
                    break
                vues.add(adresse)
                contenu = bytearray()
                for bloc in reponse.iter_content(chunk_size=262144):
                    if monotonic() >= limite:
                        raise RuntimeError(f"Délai de collecte de {DELAI_SOURCE} secondes atteint pour cette source.")
                    contenu.extend(bloc)
            soupe = BeautifulSoup(bytes(contenu), "html.parser")
            url = url_page_suivante(soupe, adresse)
            yield soupe, adresse, url


def parcourir_pages(url, cadence=None):
    """Parcourt la liste avec le même navigateur, sans images, polices ni CSS."""
    limite = monotonic() + DELAI_SOURCE
    domaine = urlparse(url).hostname
    if domaine == DOMAINE_MAKESENSE:
        yield from parcourir_pages_makesense(urldefrag(url).url, limite)
        return
    indeed = est_indeed(domaine)
    with sync_playwright() as p, p.chromium.launch(headless=True, timeout=DELAI_PAGE_MS) as navigateur:
        page = navigateur.new_page()
        page.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in ("image", "font", "media", "stylesheet")
            else route.continue_(),
        )
        vues = set()
        url = urldefrag(url).url
        while url and url not in vues:
            if cadence is not None:
                reponse = cadence.ouvrir(page, url, limite)
            else:
                restant_ms = int((limite - monotonic()) * 1000)
                if restant_ms <= 0:
                    raise RuntimeError(f"Délai de collecte de {DELAI_SOURCE} secondes atteint pour cette source.")
                reponse = page.goto(url, wait_until="domcontentloaded", timeout=min(DELAI_PAGE_MS, restant_ms))
            if reponse and reponse.status >= 400:
                if indeed and reponse.status == 403:
                    raise RuntimeError("Accès refusé par Indeed (HTTP 403). Ouvre la recherche depuis « Mes sources ».")
                raise RuntimeError(f"HTTP {reponse.status} sur {url}")
            adresse = urldefrag(page.url).url
            if adresse in vues:
                break
            vues.update((url, adresse))
            page.wait_for_timeout(min(2000, max(0, (limite - monotonic()) * 1000)))
            soupe = BeautifulSoup(page.content(), "html.parser")
            url = url_page_suivante(soupe, adresse)
            yield soupe, adresse, url


def extraire_offres(site, debut=None, cadence=None):
    vus = set()
    for soupe, adresse, suivante in parcourir_pages(debut or site["url"], cadence):
        adresse_page = urlparse(adresse)
        hellowork = adresse_page.hostname in DOMAINES_HELLOWORK
        makesense = adresse_page.hostname == DOMAINE_MAKESENSE
        if makesense:
            selecteur = "a.job__link[href]"
        elif liste_mousquetaires(adresse_page):
            selecteur = "a.offers-card__link[href]"
        else:
            selecteur = "a[href]"
        for a in soupe.select(selecteur):
            lien = urldefrag(urljoin(adresse, a["href"])).url
            if lien in vus or lien == suivante or "prev" in a.get("rel", []):
                continue
            destination = urlparse(lien)
            if destination.netloc != adresse_page.netloc or lien.rstrip("/") == adresse.rstrip("/"):
                continue
            if hellowork and not destination.path.startswith("/fr-fr/emplois/"):
                continue
            lien_min = lien.lower()
            if any(m in lien_min for m in MOTS_IGNORES):
                continue
            if not any(m in lien_min for m in MOTS_OFFRE):
                continue
            element_titre = a.select_one(".job__title") if makesense else a
            titre = nettoyer_titre(element_titre.get_text(" ", strip=True)) if element_titre else ""
            if titre:
                vus.add(lien)
                yield {"titre": titre, "lien": lien, "entreprise": site["nom"]}


def actualiser(sites, progression=None):
    verrou = verrou_collecte()
    if not verrou.acquire(blocking=False):
        return None
    try:
        return collecter_offres(sites, progression)
    finally:
        verrou.release()


def collecter_offres(sites, progression):
    """Analyse les sites et fusionne avec les offres existantes."""
    erreurs, toutes = [], []
    liens_mousquetaires = {}
    reprises = charger(REPRISES_FILE, {})
    reprises_initiales = reprises.copy()
    cadence = cadence_hellowork()

    def traiter(site):
        offres = []
        url = site["url"]
        try:
            if urlparse(url).hostname in DOMAINES_HELLOWORK:
                with cadence.verrou:
                    offres.extend(extraire_offres(site, reprises.get(url), cadence))
            else:
                offres.extend(extraire_offres(site))
            return site, offres, None, None
        except RepriseHelloWork as e:
            return site, offres, str(e), e.url
        except (PlaywrightTimeoutError, requests.Timeout):
            return site, offres, "Le navigateur ou la page a mis trop de temps à répondre.", None
        except Exception as e:
            return site, offres, str(e), None

    with ThreadPoolExecutor(max_workers=4) as pool:
        taches = {pool.submit(traiter, site): site["nom"] for site in sites}
        for terminees, tache in enumerate(as_completed(taches), 1):
            if progression:
                progression(terminees, taches[tache])
        for tache in taches:
            site, offres, err, reprise = tache.result()
            if err:
                erreurs.append(f"{site['nom']} · {err}")
            if reprise:
                reprises[site["url"]] = reprise
            else:
                reprises.pop(site["url"], None)
            adresse = urlparse(site["url"])
            if not err and offres and liste_mousquetaires(adresse) and dict(parse_qsl(adresse.query)).get("localisation"):
                liens_mousquetaires.setdefault(site["nom"], set()).update(o["lien"] for o in offres)
            toutes.extend(offres)

    with verrou_donnees():
        anciennes = charger(OFFRES_FILE, [])
        vus = {o["lien"] for o in anciennes}
        aujourdhui = date.today().isoformat()
        ajoutees = 0
        for o in anciennes:
            o["nouveau"] = False
            liens = liens_mousquetaires.get(o["entreprise"])
            if liens and not o.get("manuelle") and urlparse(o["lien"]).hostname in DOMAINES_MOUSQUETAIRES:
                if o["lien"] in liens:
                    o["localisation_verifiee"] = True
                else:
                    o.setdefault("localisation_verifiee", False)
        for o in toutes:
            if o["lien"] not in vus:
                o.update(date_ajout=aujourdhui, nouveau=True)
                if o["lien"] in liens_mousquetaires.get(o["entreprise"], ()):
                    o["localisation_verifiee"] = True
                anciennes.append(o)
                vus.add(o["lien"])
                ajoutees += 1
        sauver(OFFRES_FILE, anciennes)
        if reprises != reprises_initiales:
            sauver(REPRISES_FILE, reprises)
    return ajoutees, erreurs


# ---------------- Suivi des offres ----------------
ETAPES = ("Envoyée", "En échange", "Entretien", "Offre reçue", "Sans suite")
VUES = ("À explorer", "À suivre", "Candidatures", "Toutes", "Masquées")
TAILLE_PAGE = 12


def definir_statut(lien, statut):
    with verrou_donnees():
        statuts = charger(STATUTS_FILE, {})
        if statut is None:
            statuts.pop(lien, None)
        else:
            statuts[lien] = statut
        sauver(STATUTS_FILE, statuts)


def modifier_suivi(lien, **champs):
    with verrou_donnees():
        suivis = charger(SUIVI_FILE, {})
        suivi = suivis.get(lien, {}) | champs
        suivi = {cle: valeur for cle, valeur in suivi.items() if valeur}
        if suivi:
            suivis[lien] = suivi
        else:
            suivis.pop(lien, None)
        sauver(SUIVI_FILE, suivis)


def date_offre(valeur):
    for lire in (datetime.fromisoformat, lambda texte: datetime.strptime(texte, "%d/%m/%Y")):
        try:
            return lire(valeur).date()
        except ValueError:
            pass
    return date.min


def normaliser(texte):
    return "".join(c for c in unicodedata.normalize("NFKD", texte.casefold())
                   if not unicodedata.combining(c))


def format_nombre(nombre):
    return f"{nombre:,}".replace(",", " ")


def lien_web(url):
    try:
        adresse = urlparse(url)
        return adresse.scheme in {"https", "http"} and bool(adresse.hostname)
    except ValueError:
        return False


def ajouter_offre_manuelle(titre, url):
    titre, url = titre.strip(), url.strip()
    if not titre or not lien_web(url):
        raise ValueError("Renseigne le titre et l’adresse de l’annonce.")

    adresse = urlparse(url)
    domaine = adresse.hostname
    lien = urldefrag(url).url
    entreprise = domaine.removeprefix("www.")
    if est_indeed(domaine):
        params = dict(parse_qsl(adresse.query))
        identifiant = params.get("jk") or params.get("vjk")
        if not identifiant:
            raise ValueError("Sur Indeed, ouvre une annonce puis copie son lien.")
        lien = f"https://{domaine}/viewjob?{urlencode({'jk': identifiant})}"
        entreprise = "Indeed"

    with verrou_donnees():
        offres = charger(OFFRES_FILE, [])
        if any(offre["lien"] == lien for offre in offres):
            return False
        offres.insert(0, {
            "titre": titre, "lien": lien, "entreprise": entreprise,
            "date_ajout": date.today().isoformat(), "nouveau": False, "manuelle": True,
        })
        sauver(OFFRES_FILE, offres)
    return True


def image_svg(contenu, cadre="0 0 24 24", classe=""):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{cadre}" fill="none">{contenu}</svg>'
    image = b64encode(svg.encode()).decode()
    return f'<img class="{classe}" src="data:image/svg+xml;base64,{image}" alt="" aria-hidden="true">'


# ---------------- Sources et préférences ----------------
def ajouter_source(nom, url):
    with verrou_donnees():
        sites = charger(SITES_FILE, [])
        if any(site["url"] == url for site in sites):
            return False
        sites.append({"nom": nom, "url": url})
        sauver(SITES_FILE, sites)
    return True


def retirer_source(site):
    with verrou_donnees():
        sites = charger(SITES_FILE, [])
        if site in sites:
            sites.remove(site)
            sauver(SITES_FILE, sites)


def changer_mode_source(url, automatique):
    with verrou_donnees():
        sites = charger(SITES_FILE, [])
        for site in sites:
            if site["url"] == url:
                site["automatique"] = automatique
                sauver(SITES_FILE, sites)
                break


def titre_panneau(titre, detail=""):
    detail = f"<p>{escape(detail)}</p>" if detail else ""
    st.html(f'<div class="panneau-titre"><h2>{escape(titre)}</h2>{detail}</div>')


def afficher_source(site):
    cle = identifiant_lien(site["url"])
    automatique = site.get("automatique", True)
    with st.container(key=f"source_{cle}", gap="small"):
        st.html(f"""
            <div class="offre-entete">
                {sigle_source(site["nom"])}
                <div class="source-nom">
                    <strong>{escape(site["nom"])}</strong>
                    <small>{escape(urlparse(site["url"]).hostname or "")}</small>
                </div>
            </div>
        """)
        with st.container(horizontal=True, vertical_alignment="center", gap="xsmall", wrap=False):
            st.toggle("Collecte auto", value=automatique, key=f"mode_{cle}_{automatique}",
                      on_change=changer_mode_source, args=(site["url"], not automatique))
            st.space("stretch")
            st.link_button("", site["url"], icon=":material/arrow_outward:", type="tertiary",
                           key=f"site_{cle}", help=f"Ouvrir {site['nom']}")
            with st.popover("", icon=":material/delete_outline:", type="tertiary", key=f"source_options_{cle}",
                            help=f"Retirer {site['nom']}"):
                st.button("Retirer la source", icon=":material/delete_outline:", key=f"retirer_{cle}",
                          on_click=retirer_source, args=(site,), width="stretch")


def formulaire_source():
    titre_panneau("Ajouter une source", "Colle l’adresse d’une page qui liste des offres.")
    with st.form("ajout_site", border=False):
        nom = st.text_input("Nom de la source")
        url = st.text_input("URL de la liste d’offres", placeholder="https://…")
        if st.form_submit_button("Ajouter le site", type="primary", width="stretch"):
            if not nom.strip() or not lien_web(url.strip()):
                st.error("Renseigne un nom et une adresse commençant par http:// ou https://.")
            elif ajouter_source(nom.strip(), url.strip()):
                st.toast("Source ajoutée", icon=":material/check:")
                st.rerun()
            else:
                st.info("Cette adresse figure déjà dans tes sources.")


def formulaire_decouverte(sites):
    titre_panneau("Découvrir des sites", "Cherche des pages de recrutement dans une ville.")
    if not decouverte.cle_disponible():
        st.info(f"Cette recherche nécessite une clé Brave Search : ajoute BRAVE_API_KEY=ta_clé dans {DATA_DIR / '.env'}, "
                "puis relance le logiciel.")
        return
    with st.form("decouverte", border=False):
        ville = st.text_input("Ville", placeholder="Angers, Lyon, Lille…").strip()
        motifs_txt = st.text_input("Mots-clés des URL", value=", ".join(decouverte.MOTIFS_DEFAUT))
        lancer = st.form_submit_button("Chercher des sites", width="stretch")
        if lancer and not ville:
            st.error("Indique une ville.")
        elif lancer:
            motifs = [m.strip() for m in motifs_txt.split(",") if m.strip()]
            deja = {urlparse(site["url"]).netloc.lower() for site in sites}
            barre = st.progress(0, text="Recherche en cours…")
            res, errs = decouverte.decouvrir(
                ville, motifs, deja, progression=lambda p, t: barre.progress(p, text=t),
            )
            barre.empty()
            st.session_state["candidats"] = res
            st.session_state["dec_erreurs"] = errs
    if "candidats" in st.session_state:
        candidats = st.session_state["candidats"]
        st.caption(f"{len(candidats)} résultat(s)")
        for erreur in st.session_state.get("dec_erreurs", []):
            st.caption(erreur)
        with st.container(height=280 if len(candidats) > 3 else "content"):
            for i, candidat in enumerate(candidats):
                st.link_button(candidat["nom"], candidat["url"], type="tertiary", key=f"lien_{i}")
                st.caption(candidat["titre"])
                if st.button("Ajouter cette source", key=f"ajouter_{i}"):
                    ajouter_source(candidat["nom"], candidat["url"])
                    candidats.pop(i)
                    st.rerun()


def formulaire_filtres(filtres):
    titre_panneau("Filtres permanents", "Appliqués à toutes les offres collectées.")
    with st.form("filtres_permanents", border=False):
        exclure = st.text_area("Titres à exclure", "\n".join(filtres["exclure"]), height=150,
                               help="Un mot ou une expression par ligne.")
        exiger = st.text_area("Le titre doit contenir au moins un de ces termes",
                              "\n".join(filtres["exiger"]), height=110,
                              help="Laisse vide pour accepter tous les titres.")
        if st.form_submit_button("Enregistrer les filtres", width="stretch"):
            sauver(FILTRES_FILE, {
                "exclure": [ligne.strip() for ligne in exclure.splitlines() if ligne.strip()],
                "exiger": [ligne.strip() for ligne in exiger.splitlines() if ligne.strip()],
            })
            st.toast("Filtres enregistrés", icon=":material/check:")
            st.rerun()


def page_sources(sites, filtres):
    with st.container(key="plateau_sources"):
        with st.container(key="panneau_sources"):
            automatiques = sum(site.get("automatique", True) for site in sites)
            with st.container(horizontal=True, vertical_alignment="center"):
                pluriel = "s" if len(sites) > 1 else ""
                titre_panneau("Mes sources", f"{len(sites)} site{pluriel} enregistré{pluriel}, dont {automatiques} en collecte automatique")
                recherche = st.text_input("Rechercher une source", placeholder="Rechercher une source",
                                          icon=":material/search:", label_visibility="collapsed", width=260)
            affiches = [site for site in sorted(sites, key=lambda s: s["nom"].casefold())
                        if normaliser(recherche) in normaliser(site["nom"])]
            if affiches:
                with st.container(key="grille_sources"):
                    for site in affiches:
                        afficher_source(site)
            else:
                st.html('<div class="etat-vide"><h3>Aucune source à afficher</h3>'
                        '<p>Ajoute un site ou change ta recherche.</p></div>')
        with st.container(key="reglages"):
            with st.container(key="panneau_ajout"):
                formulaire_source()
            with st.container(key="panneau_decouverte"):
                formulaire_decouverte(sites)
            with st.container(key="panneau_filtres_permanents"):
                formulaire_filtres(filtres)
            # Dans l'app Mac, quitter l'app arrête aussi le serveur.
            if not APP_MAC and st.button("Arrêter le logiciel", icon=":material/power_settings_new:", type="tertiary", width="stretch"):
                os.kill(os.getpid(), signal.SIGTERM)


# ---------------- Présentation des offres ----------------
CONTRATS = (
    ("CDI", r"\bcdi\b"), ("CDD", r"\bcdd\b"), ("Intérim", r"\binterim"),
    ("Alternance", r"\balternan|\bapprenti"), ("Étudiant", r"\betudiant"),
    ("Temps partiel", r"\btemps partiel"), ("Saisonnier", r"\bsaisonnier"),
)
SIGLES = re.compile(r"\b(?:h/f|f/h|h/f/x|cdi|cdd|caces|sav|rh|it|btp|bts|cap|pl|spl|vl|tp|ii|iii)\b", re.IGNORECASE)

HORODATAGE = re.compile(r"\s*\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}.*$")


def identifiant_lien(lien):
    return hashlib.sha256(lien.encode()).hexdigest()[:16]


def titre_lisible(titre):
    """Adoucit les titres en capitales et retire l'horodatage final, sans modifier les données."""
    titre = HORODATAGE.sub("", unescape(titre)) or titre
    lettres = [c for c in titre if c.isalpha()]
    if not lettres or sum(c.isupper() for c in lettres) / len(lettres) < .75:
        return titre
    return SIGLES.sub(lambda m: m.group().upper(), titre.capitalize())


def contrats(titre):
    texte = normaliser(titre)
    return [nom for nom, motif in CONTRATS if re.search(motif, texte)]


def sigle_source(source):
    couleur = int(identifiant_lien(source), 16) % 5
    return f'<span class="sigle sigle-{couleur}" aria-hidden="true">{escape(source[:2].upper())}</span>'


def date_ajout(offre):
    ajout = date_offre(offre.get("date_ajout", ""))
    return f"{ajout:%d/%m/%Y}" if ajout != date.min else ""


def trait(chemin, couleur="#fff", epaisseur=2):
    return image_svg(f'<path d="{chemin}" stroke="{couleur}" stroke-width="{epaisseur}" '
                     'stroke-linecap="round" stroke-linejoin="round"/>')


FLECHE = "M7 17 17 7M8 7h9v9"
LOUPE = "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM16 16l4 4"

LOGO = f'<div class="logo"><span>{trait(FLECHE, epaisseur=2.6)}</span>Mes offres</div>'

TITRE = f"""
<h1 class="titre" aria-label="Trouve ton prochain job"><span aria-hidden="true">Trouve ton<br>
pr<i class="sticker cyan">{trait(LOUPE, "#232136", 2.4)}</i>chain
j<i class="sticker orange">{trait(FLECHE, epaisseur=2.6)}</i>b</span></h1>
"""

INDICATEURS = ("Nouvelles offres", "À suivre", "Candidatures", "Relances à faire")


def afficher_entete(nombres):
    stats = "".join(
        f'<div class="stat{" alerte" if titre == INDICATEURS[3] and nombre else ""}">'
        f'<dd>{format_nombre(nombre)}</dd><dt>{titre}</dt></div>'
        for titre, nombre in zip(INDICATEURS, nombres)
    )
    st.html(f'<header class="entete">{TITRE}<dl class="stats" aria-label="Aperçu de la recherche">{stats}</dl></header>')


def pastilles(offre, statut, suivi, relance_due):
    badges = []
    if statut == "postule":
        badges.append(("etape", suivi.get("etape", ETAPES[0])))
        if suivi.get("relance"):
            echeance = date.fromisoformat(suivi["relance"]).strftime("%d/%m/%Y")
            badges.append(("echeance" if relance_due else "", f"Relance {echeance}"))
    elif statut == "masque":
        badges.append(("", "Masquée"))
    elif offre.get("localisation_verifiee") is False:
        badges.append(("", "Lieu non vérifié"))
    elif offre.get("nouveau"):
        badges.append(("nouvelle", "Nouvelle"))
    badges += [("", contrat) for contrat in contrats(offre["titre"])]
    return "".join(f'<span class="pastille {classe}">{escape(texte)}</span>' for classe, texte in badges)


def choisir_offre(lien, page=None):
    st.session_state["offre_active"] = lien
    if page:
        st.session_state["page_offres"] = page


def classer_offre(lien, statut, suivante, message):
    definir_statut(lien, statut)
    st.session_state["offre_active"] = suivante
    st.toast(message, icon=":material/check:")


def bouton_favori(lien, actif, cle, libelle=False):
    texte = ("Suivie" if actif else "Suivre") if libelle else ""
    st.button(texte, icon=":material/bookmark:" if actif else ":material/bookmark_border:", key=f"{cle}_{'favori_actif_' if actif else ''}{identifiant_lien(lien)}",
              on_click=modifier_suivi, args=(lien,), kwargs={"favori": not actif},
              width="stretch" if libelle else "content",
              help="Retirer des offres à suivre" if actif else "Mettre cette offre de côté")


def afficher_carte(offre, statut, suivi, relance_due):
    lien = offre["lien"]
    identifiant = identifiant_lien(lien)
    titre = titre_lisible(offre["titre"])
    ouvrir = ""
    if lien_web(lien):
        ouvrir = (f'<a class="rond" href="{escape(lien, quote=True)}" target="_blank" rel="noopener noreferrer" '
                  f'aria-label="Ouvrir l’annonce {escape(titre, quote=True)}">{trait(FLECHE)}</a>')
    with st.container(key=f"offre_{identifiant}", gap=None):
        st.html(f"""
            <article class="offre">
                <div class="offre-entete">{sigle_source(offre["entreprise"])}<span>{escape(offre["entreprise"])}</span></div>
                <h3>{escape(titre)}</h3>
                <div class="pastilles">{pastilles(offre, statut, suivi, relance_due)}</div>
                <div class="offre-pied"><span>{date_ajout(offre)}</span>{ouvrir}</div>
            </article>
        """)
        st.button(f"Voir la fiche : {titre}", key=f"choisir_{identifiant}", on_click=choisir_offre, args=(lien,))
        if statut == "a_traiter":
            bouton_favori(lien, suivi.get("favori", False), "favori")


def afficher_fiche(resultats, rang, statuts, suivis, relances):
    """Fiche complète de l’offre choisie, avec les suivantes empilées derrière."""
    offre = resultats[rang]
    lien = offre["lien"]
    identifiant = identifiant_lien(lien)
    statut, suivi = statuts.get(lien, "a_traiter"), suivis.get(lien, {})
    titre = titre_lisible(offre["titre"])
    total = len(resultats)
    voisine = resultats[rang + 1]["lien"] if rang + 1 < total else resultats[rang - 1]["lien"] if rang else None

    with st.container(key="fiche_navigation", horizontal=True, vertical_alignment="center", gap="xsmall", wrap=False):
        st.html(f'<p class="compte"><strong>Offre {format_nombre(rang + 1)}</strong> sur {format_nombre(total)}'
                '<small>Fais défiler la pile</small></p>')
        for sens, icone, aide, cible in (("precedente", "chevron_left", "Offre précédente", rang - 1),
                                         ("suivante", "chevron_right", "Offre suivante", rang + 1)):
            possible = 0 <= cible < total
            st.button("", icon=f":material/{icone}:", help=aide, key=f"fiche_{sens}", disabled=not possible,
                      on_click=choisir_offre,
                      args=(resultats[cible]["lien"], cible // TAILLE_PAGE + 1) if possible else ())

    pile = "".join(
        f'<div class="pile pile-{n}">{sigle_source(o["entreprise"])}{escape(o["entreprise"])}</div>'
        for n, o in reversed(list(enumerate(resultats[rang + 1:rang + 4], 1)))
    )
    ouvrir = ""
    if lien_web(lien):
        ouvrir = (f'<a class="goutte" href="{escape(lien, quote=True)}" target="_blank" rel="noopener noreferrer">'
                  f'<span>Voir l’annonce</span><i>{trait(FLECHE)}</i></a>')
    st.html(f"""
        <div class="paquet">
            <div aria-hidden="true">{pile}</div>
            <article class="vedette">
                <div class="offre-entete">{sigle_source(offre["entreprise"])}<span>{escape(offre["entreprise"])}</span></div>
                <h2>{escape(titre)}</h2>
                {ouvrir}
            </article>
        </div>
    """)

    etat = {"postule": suivi.get("etape", ETAPES[0]), "masque": "Masquée"}.get(
        statut, "À suivre" if suivi.get("favori") else "À explorer")
    lieu = {True: "Vérifié", False: "Non vérifié"}.get(offre.get("localisation_verifiee"), "Voir l’annonce")
    infos = (("Contrat", ", ".join(contrats(offre["titre"])) or "Non précisé"), ("Ajoutée le", date_ajout(offre) or "Inconnu"),
             ("Statut", etat), ("Lieu", lieu))
    st.html('<dl class="infos">' + "".join(
        f"<div><dt>{nom}</dt><dd>{escape(valeur)}</dd></div>" for nom, valeur in infos) + "</dl>")

    if statut == "a_traiter":
        st.button("J’ai postulé", icon=":material/check:", key=f"postule_{identifiant}", type="primary", width="stretch",
                  on_click=classer_offre, args=(lien, "postule", voisine, "Ajoutée à tes candidatures"))
        with st.container(horizontal=True, gap="xsmall", wrap=False):
            bouton_favori(lien, suivi.get("favori", False), "fiche", libelle=True)
            st.button("Masquer", icon=":material/visibility_off:", key=f"masquer_{identifiant}", width="stretch",
                      on_click=classer_offre, args=(lien, "masque", voisine, "Offre masquée"))
    else:
        st.button("Réafficher" if statut == "masque" else "Remettre à explorer", icon=":material/undo:",
                  key=f"retablir_{identifiant}", width="stretch",
                  on_click=classer_offre, args=(lien, None, voisine, "Offre remise à explorer"))
    if statut == "masque":
        return

    with st.form(f"suivi_{identifiant}", border=False):
        champs = {}
        if statut == "postule":
            champs["etape"] = st.selectbox("Étape de la candidature", ETAPES,
                                           index=ETAPES.index(suivi.get("etape", ETAPES[0])))
            relance = st.date_input(
                "Date de relance", value=date.fromisoformat(suivi["relance"]) if suivi.get("relance") else None,
                format="DD/MM/YYYY", help="Laisse ce champ vide si aucune relance n’est prévue.",
            )
            champs["relance"] = relance.isoformat() if relance else None
        champs["note"] = st.text_area(
            "Notes personnelles", value=suivi.get("note", ""), height=80,
            placeholder="Contact, lettre envoyée, points à préparer…",
        ).strip()
        if st.form_submit_button("Enregistrer le suivi" if statut == "postule" else "Enregistrer la note", width="stretch"):
            modifier_suivi(lien, **champs)
            st.toast("Suivi enregistré", icon=":material/check:")
            st.rerun()


def afficher_pagination(page, nb_pages, bas=False):
    suffixe = "_bas" if bas else ""
    with st.container(width="content", horizontal=True, vertical_alignment="center", gap="xsmall", wrap=False):
        st.button("Précédente" if bas else "", icon=":material/chevron_left:", help="Page précédente",
                  key=f"page_precedente{suffixe}", disabled=page == 1, on_click=st.session_state.update,
                  kwargs={"page_offres": page - 1, "revenir_aux_offres": bas})
        st.html(f'<span class="page-compte">{page} / {format_nombre(nb_pages)}</span>', width="content")
        st.button("Suivante" if bas else "", icon=":material/chevron_right:", help="Page suivante",
                  icon_position="right", key=f"page_suivante{suffixe}", disabled=page == nb_pages,
                  on_click=st.session_state.update, kwargs={"page_offres": page + 1, "revenir_aux_offres": bas})


# ---------------- Tableau de bord ----------------
ORDRES = ("Plus récentes", "Plus anciennes", "Titre de l’offre")
FILTRES_VIDES = {"recherche": "", "sources_choisies": [], "nouvelles": False, "relances_seules": False,
                 "ordre": ORDRES[0]}


def repartir_offres(offres, statuts, suivis, filtres):
    aujourdhui = date.today().isoformat()
    par_vue = {vue: [] for vue in VUES}
    relances = set()
    for offre in offres:
        lien = offre["lien"]
        statut = statuts.get(lien, "a_traiter")
        suivi = suivis.get(lien, {})
        if statut == "postule":
            par_vue["Candidatures"].append(offre)
            if suivi.get("relance") and suivi["relance"] <= aujourdhui and suivi.get("etape") != "Sans suite":
                relances.add(lien)
        elif statut == "masque":
            par_vue["Masquées"].append(offre)
        else:
            if suivi.get("favori"):
                par_vue["À suivre"].append(offre)
            if offre.get("manuelle") or garder_offre(offre["titre"], filtres):
                if offre.get("localisation_verifiee") is not False:
                    par_vue["À explorer"].append(offre)
            elif not suivi.get("favori"):
                continue
        par_vue["Toutes"].append(offre)
    return par_vue, relances


def barre_haut(sites_collectes):
    """Logo, menu et actions. Renvoie la vue choisie et la demande de collecte."""
    with st.container(key="barre_haut", horizontal=True, vertical_alignment="center"):
        st.html(LOGO, width="content")
        vue = st.segmented_control("Menu", (*VUES, "Sources"), required=True,
                                   label_visibility="collapsed", key="vue_offres")
        with st.container(key="actions_haut", width="content", horizontal=True, gap="xsmall", wrap=False):
            with st.popover("Ajouter", icon=":material/add:", help="Ajouter une annonce à la main"):
                with st.form("ajout_annonce", clear_on_submit=True, border=False):
                    titre = st.text_input("Titre de l’annonce")
                    url = st.text_input("Lien de l’annonce", placeholder="https://…")
                    if st.form_submit_button("Enregistrer l’annonce", type="primary", width="stretch"):
                        try:
                            ajoutee = ajouter_offre_manuelle(titre, url)
                        except ValueError as erreur:
                            st.error(str(erreur))
                        else:
                            if ajoutee:
                                st.session_state["aller_a_explorer"] = True
                                st.toast("Annonce ajoutée à À explorer", icon=":material/check:")
                                st.rerun()
                            st.info("Cette annonce est déjà enregistrée.")
            lancer = st.button("Actualiser", icon=":material/refresh:", type="primary", key="actualiser",
                               disabled=not sites_collectes, help="Chercher de nouvelles offres sur tes sources")
    return vue, lancer


def collecte(sites_collectes, lancer):
    if lancer:
        total_sites = len(sites_collectes)
        barre = st.progress(0.0, text=f"Collecte en cours · 0/{total_sites} sources traitées")

        def afficher_progression(terminees, nom):
            barre.progress(terminees / total_sites, text=f"{terminees}/{total_sites} sources traitées · {nom}")

        bilan = actualiser(sites_collectes, progression=afficher_progression)
        if bilan is None:
            barre.empty()
            st.info("Une actualisation est déjà en cours dans un autre onglet.")
        else:
            st.session_state["bilan_collecte"] = bilan
            st.session_state["page_offres"] = 1
            st.rerun()

    if "bilan_collecte" in st.session_state:
        ajoutees, erreurs = st.session_state.pop("bilan_collecte")
        st.toast(f"Collecte terminée · {ajoutees} nouvelle(s) offre(s)", icon=":material/refresh:")
        if erreurs:
            with st.expander(f"Collecte partielle · {len(erreurs)} source(s) à vérifier",
                             icon=":material/info:", expanded=True):
                for erreur in erreurs:
                    st.text(erreur)


def panneau_filtres(offres, vue):
    with st.container(key="filtres_titre", horizontal=True, vertical_alignment="center", wrap=False):
        titre_panneau("Filtrer")
        actifs = any(st.session_state[cle] != vide for cle, vide in FILTRES_VIDES.items())
        st.button("Effacer", type="tertiary", key="effacer_filtres", disabled=not actifs,
                  on_click=st.session_state.update, kwargs=FILTRES_VIDES)
    st.text_input("Rechercher", placeholder="Métier, mot-clé…", icon=":material/search:", type="search",
                  label_visibility="collapsed", key="recherche")
    st.toggle("Nouvelles seulement", key="nouvelles")
    if vue == "Candidatures":
        st.toggle("Relances à faire", key="relances_seules")
    st.selectbox("Trier par", ORDRES, key="ordre")
    sources = [nom for nom, _ in Counter(o["entreprise"] for o in offres).most_common()]
    st.pills("Sources", sources, selection_mode="multi", key="sources_choisies")


def filtrer_offres(offres, vue, relances):
    etat = st.session_state
    relances_seules = vue == "Candidatures" and etat["relances_seules"]
    mots = normaliser(etat["recherche"]).split()
    resultats = []
    for offre in offres:
        if etat["sources_choisies"] and offre["entreprise"] not in etat["sources_choisies"]:
            continue
        if etat["nouvelles"] and not offre.get("nouveau"):
            continue
        if relances_seules and offre["lien"] not in relances:
            continue
        if mots:
            texte = normaliser(f"{offre['titre']} {offre['entreprise']}")
            if not all(mot in texte for mot in mots):
                continue
        resultats.append(offre)

    if etat["ordre"] == ORDRES[2]:
        resultats.sort(key=lambda o: normaliser(o["titre"]))
    else:
        resultats.sort(key=lambda o: date_offre(o.get("date_ajout", "")), reverse=etat["ordre"] == ORDRES[0])
    if vue == "Candidatures":
        resultats.sort(key=lambda o: o["lien"] not in relances)

    signature = (vue, etat["recherche"], tuple(etat["sources_choisies"]), etat["nouvelles"], etat["ordre"], relances_seules)
    if etat.get("recherche_active") != signature:
        etat.update(recherche_active=signature, page_offres=1, offre_active=None)
    return resultats


MESSAGES_VIDES = {
    "À explorer": "Actualise les offres pour rechercher de nouvelles annonces.",
    "À suivre": "Clique sur le marque-page d’une offre pour la retrouver ici.",
    "Candidatures": "Clique sur « J’ai postulé » dans la fiche d’une offre pour commencer son suivi.",
    "Masquées": "Les offres que tu masques apparaissent ici.",
    "Toutes": "Ajoute une source, puis actualise les offres.",
}


def bienvenue():
    with st.container(key="bienvenue", horizontal_alignment="center"):
        st.html("""<div class="accueil"><h2>Ta recherche commence ici</h2>
            <p>Ajoute la page « offres » d’un site de recrutement ou d’une entreprise.
            Le logiciel ira y chercher les nouvelles annonces et les rangera dans cette case.</p></div>""")
        st.button("Ajouter ma première source", icon=":material/add:", type="primary",
                  on_click=st.session_state.update, kwargs={"vue_offres": "Sources"})


def page_offres(vue, offres, par_vue, relances, statuts, suivis):
    with st.container(key="plateau"):
        with st.container(key="panneau_filtres"):
            panneau_filtres(offres, vue)
        resultats = filtrer_offres(par_vue[vue], vue, relances)
        total = len(resultats)

        if not total:
            filtre = any(st.session_state[cle] != vide for cle, vide in FILTRES_VIDES.items() if cle != "ordre")
            detail = "Essaie d’autres mots-clés ou efface les filtres." if filtre else MESSAGES_VIDES[vue]
            with st.container(key="liste_vide"):
                st.html(f'<div class="etat-vide"><h3>Aucune offre à afficher</h3><p>{escape(detail)}</p></div>')
            return

        nb_pages = (total + TAILLE_PAGE - 1) // TAILLE_PAGE
        page = min(st.session_state["page_offres"], nb_pages)
        debut = (page - 1) * TAILLE_PAGE
        fin = min(debut + TAILLE_PAGE, total)
        active = st.session_state.get("offre_active")
        rang = next((i for i in range(debut, fin) if resultats[i]["lien"] == active), debut)

        with st.container(key="liste"):
            with st.container(key="resultats_meta", horizontal=True, vertical_alignment="center",
                              horizontal_alignment="distribute"):
                st.html(f'<div class="panneau-titre"><h2>{vue}</h2><p>{format_nombre(total)} offre{"s" if total > 1 else ""}'
                        f', de {format_nombre(debut + 1)} à {format_nombre(fin)}</p></div>', width="content")
                if nb_pages > 1:
                    afficher_pagination(page, nb_pages)

            if st.session_state.pop("revenir_aux_offres", False):
                st.html(f"""<script>
                    // Page {page}
                    requestAnimationFrame(() => {{
                        document.querySelector('.st-key-resultats_meta')?.scrollIntoView({{block: 'start'}});
                    }});
                </script>""", unsafe_allow_javascript=True)

            with st.container(key="grille"):
                for i in range(debut, fin):
                    lien = resultats[i]["lien"]
                    afficher_carte(resultats[i], statuts.get(lien, "a_traiter"), suivis.get(lien, {}),
                                   lien in relances)
            # Une règle ciblée change les couleurs sans recréer la carte : la transition reste fluide.
            st.html(f"""<style>.st-key-offre_{identifiant_lien(resultats[rang]["lien"])} {{
                --carte: var(--encre); --carte-survol: var(--encre); --carte-texte: #fff; --carte-doux: #cfcadf;
                --carte-pastille: #3d3957; --carte-rond: var(--orange);
            }}</style>""")

            if nb_pages > 1:
                with st.container(key="resultats_meta_bas", horizontal=True, horizontal_alignment="center"):
                    afficher_pagination(page, nb_pages, bas=True)

        with st.container(key="fiche"):
            afficher_fiche(resultats, rang, statuts, suivis, relances)


def main():
    st.html(APP_DIR / "interface.css")
    sites = charger(SITES_FILE, [])
    filtres = charger(FILTRES_FILE, FILTRES_DEFAUT)
    offres = charger(OFFRES_FILE, [])
    statuts = charger(STATUTS_FILE, {})
    suivis = charger(SUIVI_FILE, {})

    # Réaffecter les valeurs conserve les filtres quand la page Sources est affichée.
    for cle, vide in FILTRES_VIDES.items():
        st.session_state[cle] = st.session_state.get(cle, vide)
    st.session_state.setdefault("vue_offres", VUES[0])
    if st.session_state.pop("aller_a_explorer", False):
        st.session_state.update(vue_offres=VUES[0], page_offres=1, offre_active=None)

    par_vue, relances = repartir_offres(offres, statuts, suivis, filtres)
    sites_collectes = [site for site in sites if site.get("automatique", True)]
    vue, lancer = barre_haut(sites_collectes)
    afficher_entete((
        sum(bool(o.get("nouveau")) for o in par_vue["À explorer"]),
        len(par_vue["À suivre"]), len(par_vue["Candidatures"]), len(relances),
    ))
    collecte(sites_collectes, lancer)
    if vue == "Sources":
        page_sources(sites, filtres)
    elif not sites and not offres:
        bienvenue()
    else:
        page_offres(vue, offres, par_vue, relances, statuts, suivis)
    st.html(f"<script>{(APP_DIR / 'interface.js').read_text(encoding='utf-8')}</script>", unsafe_allow_javascript=True)


main()
