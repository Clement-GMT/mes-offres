# Mes Offres

Une app Mac pour rassembler les offres d'emploi de plusieurs sites et suivre ses candidatures au même endroit.

- **Une seule liste** : ajoute les pages « recrutement » qui t'intéressent, l'app y cherche les nouvelles annonces.
- **Une fiche par offre** : fais défiler la pile, mets de côté, masque, note que tu as postulé.
- **Un suivi** : étape de la candidature, notes et date de relance.
- **Tes données restent chez toi** : pas de compte, tout est enregistré sur ton Mac.

## Installer

Il faut un Mac avec une puce Apple (M1 ou plus récent) et macOS 14 ou plus récent.

1. Télécharge `Mes-Offres.dmg` dans les [Releases](../../releases/latest).
2. Ouvre-le et glisse **Mes Offres** dans **Applications**.
3. Ouvre l'app. macOS affiche un avertissement, car l'app n'est pas validée par Apple.
4. Va dans **Réglages Système → Confidentialité et sécurité**, puis clique sur **Ouvrir quand même**.

Cette étape n'est à faire qu'une fois.

## Premiers pas

1. Clique sur **Ajouter ma première source** et colle l'adresse d'une page qui liste des offres.
2. Clique sur **Actualiser**.

Certains sites refusent la lecture automatique. Vérifie leurs conditions d'utilisation, et passe-les en
consultation manuelle si besoin.

La recherche de nouveaux sites (« Découvrir des sites ») est facultative. Elle demande une clé
[Brave Search](https://brave.com/search/api/) dans un fichier `.env`, à placer dans le dossier des données
(menu **Fichier → Ouvrir le dossier des données**) :

```
BRAVE_API_KEY=ta_clé
```

## Tes données

Elles sont dans `~/Library/Application Support/Mes Offres`. L'app se connecte seulement aux sites que tu
ajoutes, et à Brave Search si tu utilises « Découvrir des sites ».

## Compiler soi-même

Avec Xcode et [uv](https://docs.astral.sh/uv/) :

```bash
outils/preparer-moteur.sh   # télécharge Python, les bibliothèques et Chromium
outils/creer-dmg.sh         # crée dist/Mes-Offres.dmg
```

Le projet Xcode est décrit par `project.yml` (XcodeGen). L'interface est écrite avec Streamlit, dans `logiciel/`.

## Composants embarqués

Python, Streamlit, Playwright, Chromium et leurs dépendances gardent leurs licences respectives.
