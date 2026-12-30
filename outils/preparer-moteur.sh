#!/bin/bash
# Rassemble Python, les bibliothèques et le navigateur que l'app embarque (dossier « moteur »).
# Nécessite uv (https://docs.astral.sh/uv/). Pour réutiliser des fichiers déjà présents :
#   PAQUETS=/chemin/site-packages NAVIGATEUR=/chemin/chromium_headless_shell-XXXX outils/preparer-moteur.sh
set -euo pipefail
cd -- "$(dirname -- "$0")/.."

moteur="$PWD/moteur"
if [[ -e "$moteur" ]]; then
    echo "Le dossier $moteur existe déjà. Mets-le à la corbeille pour repartir de zéro." >&2
    exit 1
fi
mkdir -p "$moteur/navigateurs" "$moteur/python"

# Python, sans les parties inutiles à l'app
[[ -n "${PAQUETS:-}" ]] || uv python install 3.14
origine="$(uv python find --managed-python --no-project 3.14)"
origine="$(dirname -- "$(dirname -- "$(realpath "$origine")")")"
rsync -a --exclude __pycache__ --exclude /include --exclude /share --exclude '/lib/tcl*' --exclude '/lib/tk*' \
    --exclude '/lib/itcl*' --exclude '/lib/thread*' --exclude '/lib/libtcl*' --exclude /lib/pkgconfig --exclude '/lib/libpython*' \
    --exclude '/lib/python3.14/test' --exclude idlelib --exclude tkinter --exclude turtledemo --exclude ensurepip \
    --exclude '/lib/python3.14/config-*' --exclude '_tkinter*' --exclude 'site-packages/pip*' \
    --include /bin/python3.14 --exclude '/bin/*' "$origine/" "$moteur/python/"
python="$moteur/python/bin/python3.14"
bibliotheque="$moteur/python/lib/python3.14"

# Bibliothèques
paquets="${PAQUETS:-}"
if [[ -z "$paquets" ]]; then
    paquets="$(mktemp -d)"
    uv pip install --python "$python" --target "$paquets" -r logiciel/requirements.txt
fi
rsync -a --exclude __pycache__ --exclude .DS_Store --exclude '/pip*' --exclude /bin --exclude /pyarrow/include \
    --exclude /pyarrow/tests --exclude /pandas/tests --exclude /numpy/tests "$paquets/" "$bibliotheque/site-packages/"

# Navigateur utilisé pour lire les sites
if [[ -n "${NAVIGATEUR:-}" ]]; then
    cp -R "$NAVIGATEUR" "$moteur/navigateurs/"
else
    PLAYWRIGHT_BROWSERS_PATH="$moteur/navigateurs" "$python" -m playwright install --only-shell chromium
fi

# Les chemins de la machine de construction ne doivent pas se retrouver dans l'app.
{ grep -rlIF --include='*.py' --include='*.json' --include='*.cfg' "$HOME" "$bibliotheque" || true; } |
    while IFS= read -r fichier; do sed -i '' "s#$HOME#/opt#g" "$fichier"; done
"$python" -m compileall -q -j 0 --invalidation-mode unchecked-hash -s "$moteur" -p /moteur "$bibliotheque" || true
du -sh "$moteur"
