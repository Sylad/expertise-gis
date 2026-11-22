"""Contrôle des fiches d'expertise-gis.

Vérifie, pour chaque fiche de fiches/<domaine>/<slug>.md :
- le format de docs/format-fiche.md (titre, sept sections dans l'ordre, aucune vide) ;
- un statut valide (« prouvé » ou « à reprouver ») ;
- une source exploitable (lien, ou « vécu » daté AAAA-MM-JJ) ;
- l'absence de tout terme privé dans les fichiers suivis par git ;
- sa présence dans l'index fiches/README.md, dont aucun lien n'est mort.

Lancer : python3 -m unittest discover -s tests -v

Termes interdits : aucun n'est écrit dans un fichier suivi par git. La liste
vient du fichier .termes-prives à la racine (une expression par ligne, « # »
pour un commentaire, ignoré par git) et/ou de la variable d'environnement
EXPERTISE_GIS_TERMES_PRIVES (séparés par des virgules). Sans liste, le test
échoue et dit quoi faire : jamais de contrôle vide. Il parcourt tous les
fichiers suivis par git (git ls-files).
"""

import os
import re
import subprocess
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
FICHES = RACINE / "fiches"
DOCS = RACINE / "docs"
INDEX = FICHES / "README.md"
SYMBOLOGIE = FICHES / "symbologie"

SECTIONS = [
    "Symptôme",
    "Cause",
    "Détection",
    "Geste",
    "Versions concernées",
    "Source",
    "Statut",
]
STATUTS = ("prouvé", "à reprouver")

SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
DATE = re.compile(r"\b20\d\d-\d\d-\d\d\b")


def termes_du_depot(env=None):
    """Liste du dépôt, par la même règle que le hook commit-msg : la racine, puis,
    dans un worktree sans .termes-prives, celle du clone principal."""
    import importlib.machinery
    import importlib.util
    chargeur = importlib.machinery.SourceFileLoader("commit_msg", str(RACINE / "hooks" / "commit-msg"))
    spec = importlib.util.spec_from_loader("commit_msg", chargeur)
    hook = importlib.util.module_from_spec(spec)
    chargeur.exec_module(hook)
    return hook.liste_du_depot(os.environ if env is None else env, RACINE)


def termes_prives(racine=RACINE, env=None):
    """Liste des termes privés : fichier .termes-prives puis variable d'env."""
    env = os.environ if env is None else env
    termes = [t.strip() for t in env.get("EXPERTISE_GIS_TERMES_PRIVES", "").split(",")
              if t.strip()]
    fichier = Path(racine) / ".termes-prives"
    if fichier.exists():
        for ligne in fichier.read_text(encoding="utf-8").splitlines():
            ligne = ligne.strip()
            if ligne and not ligne.startswith("#"):
                termes.append(ligne)
    return termes


MESSAGE_SANS_LISTE = (
    "aucune liste de termes privés : créer le fichier .termes-prives à la "
    "racine (une expression par ligne, ignoré par git) ou définir "
    "EXPERTISE_GIS_TERMES_PRIVES=\"terme1,terme2\" avant de lancer les tests"
)


def fichiers_suivis():
    """Tous les fichiers suivis par git (sauf ceux supprimés du disque)."""
    sortie = subprocess.run(["git", "ls-files", "-z"], cwd=RACINE, check=True,
                            capture_output=True).stdout.decode("utf-8")
    return [c for c in sortie.split("\0") if c and (RACINE / c).is_file()]


def fiches():
    return sorted(p for p in FICHES.rglob("*.md") if p != INDEX)


def sections(texte):
    """Découpe une fiche en {titre de section: contenu}, dans l'ordre."""
    resultat = {}
    ordre = []
    courant = None
    for ligne in texte.splitlines():
        m = re.match(r"^## (.+?)\s*$", ligne)
        if m:
            courant = m.group(1)
            ordre.append(courant)
            resultat[courant] = []
        elif courant is not None:
            resultat[courant].append(ligne)
    return ordre, {k: "\n".join(v).strip() for k, v in resultat.items()}


# Bibliothèques côté client : motif d'une version citée, et majeure minimale pour
# « prouvé ». Une version ne compte que suivie de « (vécu » ou de « (code relu et
# mesure » : « non vérifié », « documenté » ou « relu » seuls ne prouvent rien.
SUFFIXE_VECU = r"(?:\.\d+)*\s*\((?:vécu|code relu et mesure)"
MOTIFS_CLIENT = {
    "openlayers": (re.compile(r"OpenLayers\s+v?(\d+)" + SUFFIXE_VECU), 10),
    "maplibre": (re.compile(r"MapLibre(?:\s+GL\s+JS)?\s+v?(\d+)" + SUFFIXE_VECU), 5),
}


# Symbologie (L3) : une citation de norme complète, et la preuve qu'elle a été
# recontrôlée sur le texte pour une fiche « prouvé ».
SOUS_DOMAINES_SYMBOLOGIE = ("sigwx", "fronts-et-centres", "station", "zones-d-avis")
CITATION = {
    "le paragraphe (§, ou note, table ou modèle numéroté)":
        re.compile(r"§\s*\S|\b(?:note|Table|MODEL|Model)\s+[A-Z0-9]"),
    "la page imprimée (« p. … »)": re.compile(r"\bpp?\.\s*[A-Z]?-?\d+"),
    "la page PDF (« PDF n »)": re.compile(r"\bPDF\s+\d+"),
    "la figure (« figure », « fig. » ou « planche »)": re.compile(r"(?i)\b(figure|fig\.|planche)"),
}
CITATION_VERIFIEE = re.compile(r"citation vérifiée le 20\d\d-\d\d-\d\d")


def fiches_symbologie():
    return sorted(SYMBOLOGIE.rglob("*.md"))


def versions_vecues(texte, motif):
    """Majeures des versions citées avec « (vécu » ou « (code relu et mesure »."""
    return [int(m) for m in motif.findall(texte)]


# Montées de version (L11) : une fiche par bibliothèque, chaque point avec la
# nature de sa source entre crochets ([commit], [doc Angular], [mesure]…).
MONTEES = {
    "angular/montee-20-a-22-zoneless-signal-forms.md": "Angular",
    "typescript/montee-5-9-a-6-baseurl-et-imports-a-effet-de-bord.md": "TypeScript",
    "nodejs/montee-node-24-plages-engines-des-outils.md": "Node",
    "nestjs/montee-12-modules-es.md": "NestJS",
    "geoserver/montee-2-28-3-a-3-0-2.md": "GeoServer",
    "geoserver/montee-2-28-3-a-3-0-1-bascule-et-production.md": "GeoServer",
}
SECTIONS_A_POINTS = ("Symptôme", "Cause", "Détection", "Geste")
NATURE = re.compile(
    r"\[[^\]]*\b(?:commit|notes de version|doc|mesure|runbook|notes de dépannage|"
    r"conventions du projet|code source|registre npm|CHANGELOG|ticket|fiche|déduction|"
    r"notes de travail|lecture du code)\b[^\]]*\](?!\()")


def points(texte):
    """Points d'une section : chaque puce (ou élément numéroté) avec ses lignes de
    suite, hors blocs de code."""
    resultat, courant, dans_code = [], None, False
    for ligne in texte.splitlines():
        if ligne.lstrip().startswith("```"):
            dans_code = not dans_code
            continue
        if dans_code:
            continue
        if re.match(r"^\s*(?:-|\d+\.)\s+", ligne):
            if courant is not None:
                resultat.append(courant)
            courant = ligne
        elif courant is not None and ligne.strip():
            courant += " " + ligne.strip()
        elif not ligne.strip() and courant is not None:
            resultat.append(courant)
            courant = None
    if courant is not None:
        resultat.append(courant)
    return resultat


class TestFiches(unittest.TestCase):
    def test_il_y_a_des_fiches(self):
        self.assertTrue(fiches(), "aucune fiche dans fiches/")

    def test_emplacement_et_nom(self):
        for f in fiches():
            with self.subTest(fiche=str(f.relative_to(RACINE))):
                if f.parent.parent == SYMBOLOGIE:
                    self.assertRegex(f.parent.name + ".md", SLUG,
                                     "sous-dossier de symbologie en kebab-case")
                else:
                    self.assertEqual(f.parent.parent, FICHES,
                                     "une fiche vit dans fiches/<domaine>/ "
                                     "(ou fiches/symbologie/<sous-domaine>/)")
                self.assertRegex(f.name, SLUG, "slug en kebab-case minuscule")

    def test_format(self):
        for f in fiches():
            with self.subTest(fiche=str(f.relative_to(RACINE))):
                texte = f.read_text(encoding="utf-8")
                premiere = texte.lstrip().splitlines()[0]
                self.assertTrue(premiere.startswith("# ") and len(premiere) > 4,
                                "la fiche commence par « # Titre »")
                ordre, contenu = sections(texte)
                self.assertEqual(ordre, SECTIONS,
                                 "sections attendues, dans cet ordre : "
                                 + ", ".join(SECTIONS))
                for s in SECTIONS:
                    self.assertTrue(contenu.get(s), f"section « {s} » vide")

    def test_statut(self):
        for f in fiches():
            with self.subTest(fiche=str(f.relative_to(RACINE))):
                _, contenu = sections(f.read_text(encoding="utf-8"))
                statut = contenu.get("Statut", "").splitlines()[0:1]
                self.assertTrue(statut and statut[0].startswith(STATUTS),
                                "statut : « prouvé » ou « à reprouver »")

    def test_source_exploitable(self):
        for f in fiches():
            with self.subTest(fiche=str(f.relative_to(RACINE))):
                _, contenu = sections(f.read_text(encoding="utf-8"))
                source = contenu.get("Source", "")
                lien = "http://" in source or "https://" in source
                vecu = "vécu" in source.lower() and DATE.search(source)
                self.assertTrue(lien or vecu,
                                "source : un lien (doc, ticket, code) "
                                "ou « vécu » daté AAAA-MM-JJ")

    def test_prouve_a_un_lien_ou_la_version_courante(self):
        """Garde-fou partiel : « prouvé » sans lien ni version 3.x = établi
        seulement sur une version ancienne, donc « à reprouver »."""
        for f in fiches():
            with self.subTest(fiche=str(f.relative_to(RACINE))):
                _, contenu = sections(f.read_text(encoding="utf-8"))
                if not contenu.get("Statut", "").startswith("prouvé"):
                    continue
                source = contenu.get("Source", "")
                lien = "http://" in source or "https://" in source
                courante = re.search(r"\b3\.\d", contenu.get("Versions concernées", ""))
                self.assertTrue(lien or courante,
                                "« prouvé » exige un lien en Source ou une version 3.x "
                                "en Versions concernées ; sinon « à reprouver »")

    def test_domaines_client(self):
        """L2 : les bibliothèques de carte côté client ont leurs fiches."""
        for domaine in ("openlayers", "maplibre"):
            with self.subTest(domaine=domaine):
                self.assertTrue(list((FICHES / domaine).glob("*.md")),
                                f"aucune fiche dans fiches/{domaine}/")

    def test_prouve_client_sur_version_courante(self):
        """Un fait établi seulement sur OpenLayers < 10 ou MapLibre < 5 est « à
        reprouver » : une fiche client « prouvé » cite au moins une version
        courante vécue (ou mesurée), pas seulement « non vérifié » ou « documenté »."""
        for domaine, (motif, minimum) in MOTIFS_CLIENT.items():
            for f in sorted((FICHES / domaine).glob("*.md")):
                with self.subTest(fiche=str(f.relative_to(RACINE))):
                    _, contenu = sections(f.read_text(encoding="utf-8"))
                    if not contenu.get("Statut", "").startswith("prouvé"):
                        continue
                    vecues = versions_vecues(contenu.get("Versions concernées", ""), motif)
                    self.assertTrue(any(v >= minimum for v in vecues),
                                    f"« prouvé » exige une version ≥ {minimum} vécue "
                                    "(« (vécu » ou « (code relu et mesure ») en Versions "
                                    "concernées ; sinon « à reprouver »")

    def test_domaine_symbologie(self):
        """L3 : la symbologie normalisée a ses fiches, rangées par sous-domaine."""
        for sous in SOUS_DOMAINES_SYMBOLOGIE:
            with self.subTest(sous_domaine=sous):
                self.assertTrue(list((SYMBOLOGIE / sous).glob("*.md")),
                                f"aucune fiche dans fiches/symbologie/{sous}/")

    def test_source_symbologie_citation_complete(self):
        """Une fiche de symbologie cite la norme : document, §, page imprimée
        (« p. … »), page PDF (« PDF n ») et figure (ou « figure : aucune »)."""
        for f in fiches_symbologie():
            with self.subTest(fiche=str(f.relative_to(RACINE))):
                _, contenu = sections(f.read_text(encoding="utf-8"))
                source = contenu.get("Source", "")
                for nom, motif in CITATION.items():
                    self.assertRegex(source, motif, f"Source sans {nom}")

    def test_prouve_symbologie_citation_verifiee(self):
        """« prouvé » n'est permis que si la citation a été recontrôlée sur le
        texte (« citation vérifiée le AAAA-MM-JJ ») : sinon « à reprouver »."""
        for f in fiches_symbologie():
            with self.subTest(fiche=str(f.relative_to(RACINE))):
                _, contenu = sections(f.read_text(encoding="utf-8"))
                if not contenu.get("Statut", "").startswith("prouvé"):
                    continue
                self.assertRegex(contenu.get("Source", ""), CITATION_VERIFIEE,
                                 "« prouvé » exige « citation vérifiée le AAAA-MM-JJ » "
                                 "en Source ; sinon « à reprouver »")

    def test_motifs_de_citation(self):
        bonne = ("WMO-No. 49 Vol. II, partie IV § 4.3.10, p. 189 (PDF 203), "
                 "figure : Model SN ; citation vérifiée le 2026-11-16")
        for nom, motif in CITATION.items():
            with self.subTest(element=nom):
                self.assertRegex(bonne, motif)
        self.assertNotRegex("WMO-No. 49, page 189", CITATION["la page PDF (« PDF n »)"])
        self.assertRegex("Table A6-1A, note 22, p. 143 (PDF 157)",
                         CITATION["le paragraphe (§, ou note, table ou modèle numéroté)"])
        self.assertNotRegex("WMO-No. 49, p. 143 (PDF 157)",
                            CITATION["le paragraphe (§, ou note, table ou modèle numéroté)"])
        self.assertNotRegex("citation vérifiée", CITATION_VERIFIEE)

    def test_versions_vecues_seules(self):
        """Une version citée « non vérifié », « relu » ou « documenté » ne compte
        pas : seules comptent celles suivies de « (vécu » ou « (code relu et mesure »."""
        ol, ml = MOTIFS_CLIENT["openlayers"][0], MOTIFS_CLIENT["maplibre"][0]
        self.assertEqual(versions_vecues(
            "MapLibre GL JS 4 (vécu) ; MapLibre GL JS 6 non vérifié", ml), [4])
        self.assertEqual(versions_vecues(
            "MapLibre GL JS 5.24 (vécu, globe) ; MapLibre 6 documenté", ml), [5])
        self.assertEqual(versions_vecues(
            "OpenLayers 9 (vécu) ; OpenLayers 10.11 relu", ol), [9])
        self.assertEqual(versions_vecues(
            "OpenLayers 10.11.0 (code relu et mesure scriptée le 2026-11-16)", ol), [10])

    def test_fiches_de_montee(self):
        """L11 : une fiche de montée par bibliothèque, chaque point des sections
        Symptôme, Cause, Détection et Geste cite la nature de sa source."""
        for chemin, nom in MONTEES.items():
            fiche = FICHES / chemin
            with self.subTest(fiche=chemin):
                self.assertTrue(fiche.exists(), "fiche de montée absente")
                texte = fiche.read_text(encoding="utf-8")
                self.assertIn(nom, texte.splitlines()[0], "la bibliothèque est nommée au titre")
                _, contenu = sections(texte)
                for s in SECTIONS_A_POINTS:
                    pts = points(contenu.get(s, ""))
                    self.assertTrue(pts, f"section « {s} » sans point")
                    for pt in pts:
                        self.assertRegex(pt, NATURE, f"point sans nature de source ({s}) : {pt[:90]}")

    def test_points_et_nature(self):
        self.assertEqual(points("- a [commit]\n  suite\n- b\n\n```\n- code\n```\n1. c [mesure]"),
                         ["- a [commit] suite", "- b", "1. c [mesure]"])
        self.assertRegex("- x [doc Angular, relu ici]", NATURE)
        self.assertRegex("- x [registre npm, mesure du 2026-11-17]", NATURE)
        self.assertNotRegex("- voir [la doc](https://angular.dev)", NATURE)
        self.assertNotRegex("- rien", NATURE)
        self.assertRegex("- x [fiche search-path-schema-sans-usage-ignore]", NATURE)
        self.assertRegex("- x [notes de travail]", NATURE)
        self.assertRegex("- x [commit] [lecture du code]", NATURE)

    def test_seconde_note_geoserver_situee(self):
        """L12 : la fiche voisine tirée de la seconde note GeoServer dit ce qui recoupe
        et ce qui contredit la fiche de montée existante, et celle-ci renvoie à elle."""
        voisine = (FICHES / "geoserver/montee-2-28-3-a-3-0-1-bascule-et-production.md").read_text(encoding="utf-8")
        existante = (FICHES / "geoserver/montee-2-28-3-a-3-0-2.md").read_text(encoding="utf-8")
        self.assertIn("](montee-2-28-3-a-3-0-2.md)", voisine)
        self.assertRegex(voisine, r"(?i)recoupe")
        self.assertRegex(voisine, r"(?i)contredit")
        self.assertRegex(voisine, r"(?i)pas une confirmation indépendante")
        self.assertIn("](montee-2-28-3-a-3-0-1-bascule-et-production.md)", existante)

    def test_corrections_revue_l12(self):
        """Revue L12 : la matrice couche × style, annoncée comme recoupement, figure
        dans la fiche 3.0.2 ; « Non mesurés » du Geste 15 ne porte pas [notes de
        travail], que la note ne lui donne pas, mais son mot : « non attesté »."""
        voisine = (FICHES / "geoserver/montee-2-28-3-a-3-0-1-bascule-et-production.md").read_text(encoding="utf-8")
        existante = (FICHES / "geoserver/montee-2-28-3-a-3-0-2.md").read_text(encoding="utf-8")
        self.assertIn("matrice couche × style", existante)
        geste = sections(voisine)[1]["Geste"]
        fin = " ".join(geste[geste.index("Non mesurés"):].split())
        self.assertNotIn("[notes de travail]", fin)
        self.assertIn("non attesté", fin)

    def test_memoires_de_depannage_l6(self):
        """L6 : les mémoires de dépannage reçues le 2026-11-19 (G1–G7, O1–O4) ont
        chacune leur fiche, sauf O3 fusionnée dans la fiche existante de l'ordre des
        axes ; les fiches qui se répondent se citent dans les deux sens."""
        nouvelles = {
            "G1": "postgis/st-subdivide-fentes-blanches-apres-reprojection.md",
            "G2": "geoserver/cog-s3-certificat-servi-expire-pool-bloque.md",
            "G3": "geoserver/rest-chargement-pendant-un-deploiement-progressif.md",
            "G4": "geoserver/interface-web-403-ajax-derriere-une-passerelle.md",
            "G5": "geoserver/raster-float-style-par-defaut-etire-par-tuile.md",
            "G6": "geoserver/densification-wms-eteinte-bords-en-cordes.md",
            "G7": "geoserver/gwc-gutter-nul-etiquettes-perdues-au-bord-des-metatuiles.md",
            "O1": "openlayers/fentes-en-projection-conique-chercher-cote-serveur.md",
            "O2": "openlayers/emprise-a-travers-l-antimeridien-bord-artificiel.md",
            "O4": "openlayers/web-mercator-extent-de-vue-bloque-le-glissement.md",
        }
        for cas, chemin in nouvelles.items():
            with self.subTest(cas=cas):
                self.assertTrue((FICHES / chemin).exists(), f"fiche {cas} absente")
        texte = {cas: (FICHES / c).read_text(encoding="utf-8") for cas, c in nouvelles.items()
                 if (FICHES / c).exists()}

        def cite(de, vers):
            return Path(nouvelles[vers]).name in texte.get(de, "")
        for de, vers in (("G1", "O1"), ("O1", "G1"), ("G6", "G1"), ("G1", "G6")):
            with self.subTest(lien=f"{de} → {vers}"):
                self.assertTrue(cite(de, vers), f"{de} ne renvoie pas à {vers}")
        # O3 fusionnée : la fiche existante de l'ordre des axes porte EPSG:3034 et la
        # lecture côté GeoServer ; aucune autre fiche n'est créée pour elle.
        axes = (FICHES / "openlayers/source-wms-projection-de-la-vue.md").read_text(encoding="utf-8")
        self.assertIn("EPSG:3034", axes)
        self.assertIn("toInternalSRS", axes)
        # G4 répond au point CSRF de la fiche de montée 3.0.2.
        montee = (FICHES / "geoserver/montee-2-28-3-a-3-0-2.md").read_text(encoding="utf-8")
        self.assertIn("interface-web-403-ajax-derriere-une-passerelle.md", montee)

    def test_lettre_des_notes_revue_l6(self):
        """L13 (revue L6) : les citations des notes du compte pro sont reprises mot
        pour mot, et chaque ajout de notre cru porte « déduction » dans sa phrase."""
        def phrase(texte, motif):
            """La phrase (jusqu'au point ou à la ligne vide) qui contient le motif."""
            i = texte.find(motif)
            self.assertGreaterEqual(i, 0, f"absent : {motif}")
            debut = max(texte.rfind(". ", 0, i), texte.rfind("\n\n", 0, i), 0)
            fins = [j for j in (texte.find(". ", i), texte.find("\n\n", i)) if j >= 0]
            return texte[debut:min(fins) if fins else len(texte)]

        cas = {
            "geoserver/rest-chargement-pendant-un-deploiement-progressif.md": {
                "cite": ["store … sees no table (HTTP 000000)"],
                "deduit": ["(`409`)", "jusqu'à une borne", "conditionner aussi les magasins"],
                "interdit": ["« ne voit aucune table »"],
            },
            "postgis/st-subdivide-fentes-blanches-apres-reprojection.md": {
                "cite": ["« regarder l'image »"],
                "deduit": ["::geography"],
                "interdit": ["pas en degrés pour une géométrie"],
            },
            "geoserver/gwc-gutter-nul-etiquettes-perdues-au-bord-des-metatuiles.md": {
                "cite": ["labeling.md:441-443",
                         "labeling.md?plain=1#L441-L443",
                         "defaults.md?plain=1#L137-L139"],
                "deduit": [],
                "interdit": [],
            },
            "openlayers/fentes-en-projection-conique-chercher-cote-serveur.md": {
                "cite": [],
                "deduit": ["source XYZ"],
                "interdit": [],
            },
            "openlayers/emprise-a-travers-l-antimeridien-bord-artificiel.md": {
                "cite": ["« le code qui dessine le contour »"],
                "deduit": ["OpenLayers n'y est pour rien", "le défaut est hors d'OpenLayers"],
                "interdit": ["code de l'application"],
            },
        }
        for chemin, attendu in cas.items():
            texte = (FICHES / chemin).read_text(encoding="utf-8")
            for motif in attendu["cite"]:
                with self.subTest(fiche=chemin, cite=motif):
                    self.assertIn(motif, texte)
            for motif in attendu["deduit"]:
                with self.subTest(fiche=chemin, deduit=motif):
                    self.assertIn("déduction", phrase(texte, motif))
            for motif in attendu["interdit"]:
                with self.subTest(fiche=chemin, interdit=motif):
                    self.assertNotIn(motif, texte)

    def test_nature_empruntee_a_une_fiche_existe(self):
        """Correction de la revue L11 : un point repris d'une autre fiche du dépôt
        porte [fiche <slug>], et ce slug désigne une fiche existante."""
        slugs = {f.stem for f in FICHES.rglob("*.md")}
        for chemin in MONTEES:
            texte = (FICHES / chemin).read_text(encoding="utf-8")
            for slug in re.findall(r"\[fiche ([a-z0-9-]+)\]", texte):
                with self.subTest(fiche=chemin, slug=slug):
                    self.assertIn(slug, slugs)

    def test_commandes_sans_globstar(self):
        """Correction de la revue L11 : bash sans `shopt -s globstar` lit `**` comme `*` ;
        une commande d'une fiche ne descend dans les dossiers que par `grep -r`/`find`."""
        for fiche in FICHES.rglob("*.md"):
            for code in re.findall(r"`([^`\n]+)`", fiche.read_text(encoding="utf-8")):
                with self.subTest(fiche=fiche.name, code=code):
                    self.assertNotIn("**/", code)

    def test_statut_de_l_index_egal_a_la_fiche(self):
        index = INDEX.read_text(encoding="utf-8")
        for icone, lien in re.findall(r"^- (✅|🔁) .*\]\(([^)#\s]+\.md)\)", index, re.M):
            with self.subTest(lien=lien):
                _, contenu = sections((FICHES / lien).read_text(encoding="utf-8"))
                attendu = "✅" if contenu.get("Statut", "").startswith("prouvé") else "🔁"
                self.assertEqual(icone, attendu, "icône de l'index ≠ statut de la fiche")

    def test_aucun_terme_interdit(self):
        termes = termes_du_depot()
        self.assertTrue(termes, MESSAGE_SANS_LISTE)
        for chemin in fichiers_suivis():
            texte = (RACINE / chemin).read_bytes().decode("utf-8", "replace").lower()
            for terme in termes:
                with self.subTest(fichier=chemin, terme=terme):
                    self.assertFalse(terme.lower() in texte,
                                     f"terme privé présent dans {chemin}")

    def test_liste_des_termes_prives(self):
        import tempfile
        with tempfile.TemporaryDirectory() as vide:
            self.assertEqual(termes_prives(vide, {}), [],
                             "sans fichier ni variable : liste vide, donc échec")
            Path(vide, ".termes-prives").write_text(
                "# commentaire\n\n  Terme Un \nterme-deux\n", encoding="utf-8")
            self.assertEqual(
                termes_prives(vide, {"EXPERTISE_GIS_TERMES_PRIVES": "a, b,"}),
                ["a", "b", "Terme Un", "terme-deux"])

    def test_termes_prives_ignores_par_git(self):
        sortie = subprocess.run(["git", "check-ignore", "-q", ".termes-prives"],
                                cwd=RACINE)
        self.assertEqual(sortie.returncode, 0, ".termes-prives doit être dans .gitignore")
        self.assertNotIn(".termes-prives", fichiers_suivis())

    def test_index_complet_sans_lien_mort(self):
        self.assertTrue(INDEX.exists(), "fiches/README.md manquant")
        index = INDEX.read_text(encoding="utf-8")
        liens = set(re.findall(r"\]\(([^)#\s]+\.md)\)", index))
        for lien in liens:
            with self.subTest(lien=lien):
                self.assertTrue((FICHES / lien).exists(), "lien mort")
        for f in fiches():
            with self.subTest(fiche=str(f.relative_to(RACINE))):
                self.assertIn(str(f.relative_to(FICHES)), liens,
                              "fiche absente de l'index")

    def test_liens_internes_des_fiches(self):
        for f in fiches():
            texte = f.read_text(encoding="utf-8")
            for lien in re.findall(r"\]\(([^)#\s:]+\.md)\)", texte):
                with self.subTest(fiche=str(f.relative_to(RACINE)), lien=lien):
                    self.assertTrue((f.parent / lien).resolve().exists(), "lien mort")

    def test_regles_recontrolees_revue_l3(self):
        """Règles corrigées après la revue de L3, recontrôlées sur le texte de la norme.

        Chaque entrée : fiche, motifs exigés (règle de la norme), motifs interdits
        (l'erreur relevée par la revue). Garde contre un retour de l'erreur.
        """
        cas = {
            # Appendice II-4 § 1 (= WMO-306 Att. IV § 1) : PPPP sur la rangée de TTT et C_M,
            # ppp puis a sur la rangée du cercle.
            "station/pression-en-haut-a-droite-du-cercle-mslp-pas-qnh.md": (
                [r"rangée de `TTT` et de `C_M`", r"`ppp` puis `a`"],
                [r"sur la ligne du cercle", r"pression à dy ≈ 0"]),
            # § 2.1 ddff : la hampe est dirigée vers le centre du cercle.
            "station/barbules-a-gauche-de-la-hampe-dans-l-hemisphere-nord.md": (
                [r"vers la station", r"aval du vent", r"vent d'ouest"],
                [r"depuis la station vers son extrémité libre", r"vers l'amont"]),
            # Model SN : cotes remesurées sur les tracés vectoriels du PDF.
            "sigwx/symbole-de-turbulence-proportions-model-sn.md": (
                [r"tracés vectoriels du PDF", r"mesure refaite le 20\d\d-\d\d-\d\d"],
                [r"mesurés sur le dessin vectoriel par l'étude"]),
            # WMO-49 § 4.3.1 : SWM entre FL 100 et FL 250 ; produit WAFC à part.
            "sigwx/xxx-niveau-hors-plage-de-la-planche.md": (
                [r"FL 100 et FL 250", r"§ 4\.3\.1"],
                [r"FL100–450", r"FL250–450"]),
            # § 4.2.4 : « J » suivi de la vitesse ; la croix n'est pas dans le texte.
            "fronts-et-centres/maximum-de-vent-j-sans-croix.md": (
                [r"le texte ne prévoit pas de croix"],
                [r"sur une seule ligne, sans croix"]),
        }
        for chemin, (exiges, interdits) in cas.items():
            fiche = SYMBOLOGIE / chemin
            with self.subTest(fiche=chemin):
                self.assertTrue(fiche.exists(), "fiche absente")
                texte = fiche.read_text(encoding="utf-8")
                for motif in exiges:
                    self.assertRegex(texte, motif)
                for motif in interdits:
                    self.assertNotRegex(texte, motif)

    def test_format_documente(self):
        doc = DOCS / "format-fiche.md"
        self.assertTrue(doc.exists(), "docs/format-fiche.md manquant")
        texte = doc.read_text(encoding="utf-8")
        for s in SECTIONS:
            with self.subTest(section=s):
                self.assertIn(f"## {s}", texte)


if __name__ == "__main__":
    unittest.main()
