// Animations de l'interface. Le script n'est installé qu'une fois : tout passe par
// des écouteurs sur le document, car Streamlit remplace les éléments à chaque action.
(() => {
    if (window.mesOffresAnime) return;
    window.mesOffresAnime = true;

    const racine = document.documentElement;
    const calme = matchMedia("(prefers-reduced-motion: reduce)");
    const borner = (n, max) => Math.max(-max, Math.min(max, n));

    /* ---------- Défilement de la pile d'offres ---------- */
    const SEUIL = 90;
    let cumul = 0, occupe = false, relache, secours;
    let inertie = false, creux = 0, dernier = 0, bascule = 0;

    const bouton = (sens) => document.querySelector(`.st-key-fiche_${sens > 0 ? "suivante" : "precedente"} button`);

    function reposer() {
        cumul = 0;
        document.querySelector(".paquet")?.style.setProperty("--tire", 0);
    }

    function liberer() {
        clearTimeout(secours);
        occupe = false;
        reposer();
    }

    function tourner(paquet, sens) {
        occupe = inertie = true;
        creux = Infinity;
        bascule = performance.now();
        racine.dataset.sens = sens;
        const carte = paquet.querySelector(".vedette");
        const suite = () => bouton(sens)?.click();
        secours = setTimeout(() => {
            carte?.getAnimations().forEach((a) => a.cancel());
            liberer();
        }, 2500);
        if (calme.matches || sens < 0 || !carte) return suite();
        carte.animate(
            [{}, { transform: "translateY(105%) rotate(-5deg)" }],
            { duration: 200, easing: "cubic-bezier(.5, 0, .9, .5)", fill: "forwards" },
        ).finished.then(suite, () => {});
    }

    document.addEventListener("wheel", (e) => {
        const paquet = e.target.closest?.(".paquet");
        if (!paquet || e.ctrlKey) return;
        const delta = (Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.deltaX) * (e.deltaMode ? 30 : 1);
        if (!delta) return;
        const sens = Math.sign(delta), force = Math.abs(delta), maintenant = performance.now();
        const possible = bouton(sens) && !bouton(sens).disabled;
        // Au bout de la pile, la page reprend son défilement normal.
        if (!possible && !occupe) return;
        e.preventDefault();

        // Un élan du trackpad ne tourne qu'une carte : on attend un nouveau geste.
        const pause = maintenant - dernier > 120;
        dernier = maintenant;
        if (inertie) {
            const relance = pause || force > creux + 10 || (force > 30 && maintenant - bascule > 650);
            creux = Math.min(creux, force);
            if (!relance || occupe) return;
            inertie = false;
        }
        if (occupe) return;

        if (Math.sign(cumul) !== sens) cumul = 0;
        cumul += delta;
        paquet.style.setProperty("--tire", borner(cumul / SEUIL, 1));
        clearTimeout(relache);
        if (Math.abs(cumul) >= SEUIL) tourner(paquet, sens);
        else relache = setTimeout(reposer, 160);
    }, { passive: false });

    /* ---------- Clics ---------- */
    const COULEURS = ["#e8622a", "#62cbd9", "#b8ee56", "#f4a3a1", "#c9aef0", "#232136"];

    function confettis(source) {
        const { left, top, width } = source.getBoundingClientRect();
        for (let i = 0; i < 26; i++) {
            const grain = document.createElement("i");
            const taille = 8 + Math.random() * 10;
            Object.assign(grain.style, {
                position: "fixed", zIndex: 999999, pointerEvents: "none",
                left: `${left + width * Math.random()}px`, top: `${top}px`,
                width: `${taille}px`, height: `${taille}px`,
                borderRadius: i % 3 ? "50%" : "30%", background: COULEURS[i % COULEURS.length],
            });
            document.body.append(grain);
            const x = (Math.random() - .5) * 320, y = -90 - Math.random() * 190, tour = (Math.random() - .5) * 540;
            grain.animate([
                { transform: "scale(.2)" },
                { transform: `translate(${x * .7}px, ${y}px) rotate(${tour * .6}deg)`, offset: .4, easing: "cubic-bezier(.4, 0, 1, .7)" },
                { transform: `translate(${x}px, ${y + 420}px) rotate(${tour}deg)`, opacity: 0 },
            ], { duration: 1100 + Math.random() * 500, easing: "cubic-bezier(.1, .8, .4, 1)" })
                .finished.finally(() => grain.remove());
        }
    }

    document.addEventListener("click", (e) => {
        const b = e.target.closest?.("button");
        if (!b) return;
        if (!occupe) racine.dataset.sens = b.closest('[class*="precedente"]') ? -1 : 1;
        if (calme.matches) return;
        if (b.closest('[class*="st-key-postule_"]')) confettis(b);
        if (b.closest('[class*="st-key-favori_"], [class*="st-key-fiche_favori_"]'))
            b.animate([{ scale: 1 }, { scale: 1.3, rotate: "-10deg" }, { scale: 1 }], { duration: 380, easing: "ease-out" });
    }, true);

    /* ---------- Chiffres qui défilent, et fin de rotation de la pile ---------- */
    const connus = {};
    let carteVue;

    function compter(el) {
        const texte = el.textContent, but = Number(texte.replace(/\D/g, ""));
        const nom = el.nextElementSibling?.textContent, depart = connus[nom] ?? 0;
        connus[nom] = but;
        if (calme.matches || depart === but) return;
        const debut = performance.now(), duree = 900;
        const pas = (t) => {
            const p = Math.min(1, Math.max(0, (t - debut) / duree));
            el.textContent = p < 1 ? Math.round(depart + (but - depart) * (1 - (1 - p) ** 4)) : texte;
            if (p < 1 && el.isConnected) requestAnimationFrame(pas);
        };
        requestAnimationFrame(pas);
    }

    function observer() {
        document.querySelectorAll(".stat dd:not([data-vu])").forEach((el) => {
            el.dataset.vu = "";
            compter(el);
        });
        const carte = document.querySelector(".vedette");
        if (carte !== carteVue) {
            carteVue = carte;
            if (occupe) liberer();
        }
    }
    new MutationObserver(observer).observe(document.body, { childList: true, subtree: true });
    observer();
    // Les stickers du titre ne surgissent qu'au démarrage.
    setTimeout(() => { racine.dataset.lance = ""; }, 1600);
})();
