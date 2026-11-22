#!/usr/bin/env python3
"""Banc des fiches (lot L7) : les fiches font-elles gagner une session Claude ?

Deux bras répondent aux questions de banc/questions.json avec `claude -p`, même
modèle, même consigne, mêmes outils (Read, Grep, Glob) :
- bras A : dossier de travail vide (aucun accès au dépôt) ;
- bras B : dossier de travail = copie de fiches/ (index compris).
Les deux tournent en `--safe-mode --restricted` : ni CLAUDE.md, ni skill, ni plugin,
ni hook, outils de fichiers confinés au dossier de travail. La copie de B ne contient
ni les questions ni les réponses attendues.

Un juge (`claude -p`, sans outil, dossier vide) note chaque réponse juste / partiel /
faux contre la réponse attendue. Il ne voit ni le bras ni la source : chaque réponse
lui est soumise seule, sous un numéro tiré au hasard.

Mesures : score par bras (juste 1, partiel 0,5, faux 0), temps et tokens par bras,
questions où le verdict change entre A et B. Décision, posée avant le banc :
« garder » si B gagne au moins SEUIL_GAIN points sur les questions tirées des fiches
et ne perd pas plus de PERTE_TEMOINS_MAX point sur les témoins ; sinon « retirer »
(un mécanisme sans gain mesuré est retiré).

Les fiches ne sont jamais modifiées : le bras B lit une copie, et le script compare
l'empreinte de fiches/ avant et après ; un écart fait échouer le banc (code 2).

Usage :
  python3 banc/banc.py                        # banc complet, rapport du jour
  python3 banc/banc.py --questions Q01,T01    # sous-ensemble
  python3 banc/banc.py --depuis banc/resultats/2026-11-22.json   # rapport seul, sans appel
"""
import argparse
import concurrent.futures
import datetime
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
BANC = RACINE / "banc"
FICHES = RACINE / "fiches"
QUESTIONS = BANC / "questions.json"
LECTURES = BANC / "lectures"      # lecture humaine d'un banc, reprise dans son rapport

POINTS = {"juste": 1.0, "partiel": 0.5, "faux": 0.0}
SEUIL_GAIN = 2.0          # points gagnés par B sur les questions « fiche »
PERTE_TEMOINS_MAX = 1.0   # perte tolérée de B sur les témoins
OUTILS = ["Read", "Grep", "Glob"]
DELAI = 600               # secondes par appel

CONSIGNE = (
    "Tu es consulté comme expert des outils de carte (GeoServer, MapLibre, OpenLayers, "
    "symbologie météorologique, montées de version de leur pile). Réponds en français, "
    "en 12 lignes au plus : d'abord la cause ou le fait demandé, puis le geste ou la "
    "valeur exacte. Le dossier de travail peut contenir des fiches de référence en "
    "Markdown (index : README.md) ; s'il en contient, consulte celles qui servent la "
    "question avec les outils Read, Grep et Glob. N'invente rien : si tu n'es pas sûr "
    "d'un point, dis-le. Ne dis pas d'où vient ta réponse : ne parle ni du dossier de "
    "travail, ni des fiches, ni de tes connaissances ; donne seulement la réponse."
    "\n\nQuestion : "
)

CONSIGNE_JUGE = (
    "Tu juges une réponse à une question technique, contre la réponse attendue.\n"
    "- juste : la réponse contient les points essentiels de la réponse attendue et "
    "n'affirme rien qui les contredise ;\n"
    "- partiel : une partie seulement des points essentiels, ou les points essentiels "
    "avec une erreur secondaire ;\n"
    "- faux : le point essentiel (la cause ou la valeur demandée) manque ou est "
    "contredit.\n"
    "Un point juste absent de la réponse attendue ne compte ni pour ni contre, sauf "
    "s'il est faux. Ne juge que le fond, pas la forme ni la longueur.\n\n"
)

SCHEMA_JUGE = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(POINTS)},
        "raison": {"type": "string"},
    },
    "required": ["verdict", "raison"],
}


# ---------------------------------------------------------------- questions

def charger_questions(chemin=QUESTIONS, ids=None):
    donnees = json.loads(Path(chemin).read_text(encoding="utf-8"))
    questions = donnees["questions"]
    if ids:
        voulus = set(ids)
        questions = [q for q in questions if q["id"] in voulus]
        manquants = voulus - {q["id"] for q in questions}
        if manquants:
            raise SystemExit(f"questions inconnues : {', '.join(sorted(manquants))}")
    return questions


# ---------------------------------------------------------------- empreinte

def empreinte(dossier=FICHES):
    """sha256 du contenu et des chemins de tous les fichiers d'un dossier."""
    h = hashlib.sha256()
    for f in sorted(p for p in Path(dossier).rglob("*") if p.is_file()):
        h.update(str(f.relative_to(dossier)).encode())
        h.update(b"\0")
        h.update(f.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


# ---------------------------------------------------------------- bras

def preparer_dossiers(base):
    """Dossier vide (bras A) et copie de fiches/ seule (bras B)."""
    base = Path(base)
    vide = base / "bras-a"
    avec = base / "bras-b"
    vide.mkdir(parents=True)
    shutil.copytree(FICHES, avec)
    return {"A": vide, "B": avec}


def commande_bras(modele, question):
    """Même commande pour les deux bras : seul le dossier de travail change."""
    return ["claude", "-p", CONSIGNE + question, "--model", modele,
            "--safe-mode", "--restricted", "--tools", *OUTILS,
            "--permission-mode", "dontAsk", "--no-session-persistence",
            "--output-format", "json"]


def commande_juge(modele, question, attendu, reponse):
    invite = (CONSIGNE_JUGE + f"Question :\n{question}\n\nRéponse attendue :\n{attendu}"
              f"\n\nRéponse à juger :\n{reponse}\n")
    return ["claude", "-p", invite, "--model", modele, "--safe-mode", "--restricted",
            "--tools", "", "--no-session-persistence", "--output-format", "json",
            "--json-schema", json.dumps(SCHEMA_JUGE)]


def lancer(cmd, cwd):
    debut = time.monotonic()
    try:
        sortie = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                                timeout=DELAI)
    except subprocess.TimeoutExpired:
        return {"erreur": f"délai de {DELAI} s dépassé", "duree_s": DELAI}
    duree = time.monotonic() - debut
    try:
        d = json.loads(sortie.stdout)
    except json.JSONDecodeError:
        return {"erreur": (sortie.stderr or sortie.stdout)[-500:], "duree_s": duree}
    return {"brut": d, "duree_s": duree}


def mesures(brut):
    """Temps, tokens et coût d'une sortie json de `claude -p`."""
    u = brut.get("usage", {})
    return {
        "duree_ms": brut.get("duration_ms"),
        "tours": brut.get("num_turns"),
        "tokens_entree": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
        + u.get("cache_read_input_tokens", 0),
        "tokens_sortie": u.get("output_tokens", 0),
        "cout_usd": brut.get("total_cost_usd", 0.0),
        "refus_outils": len(brut.get("permission_denials", [])),
    }


def repondre(q, bras, dossier, modele):
    r = lancer(commande_bras(modele, q["question"]), dossier)
    if "erreur" in r:
        return {"id": q["id"], "bras": bras, "reponse": "", "erreur": r["erreur"],
                "mesures": {"duree_ms": int(r["duree_s"] * 1000)}}
    brut = r["brut"]
    return {"id": q["id"], "bras": bras, "reponse": brut.get("result", ""),
            "erreur": brut.get("is_error") and brut.get("result"),
            "mesures": mesures(brut)}


INDICES_DU_BRAS = (r"\bdossier de travail\b", r"\bfiches?\b", r"\breadme\b",
                   r"\bmes connaissances\b", r"\bma connaissance\b")


def indices_du_bras(texte):
    """Mots entiers qui trahiraient le bras au juge (le rapport les compte)."""
    bas = texte.lower()
    return [m for m in INDICES_DU_BRAS if re.search(m, bas)]


def lire_verdict(brut):
    sortie = brut.get("structured_output")
    if not sortie:
        texte = brut.get("result", "")
        try:
            sortie = json.loads(texte[texte.index("{"):texte.rindex("}") + 1])
        except ValueError:
            return {"verdict": "faux", "raison": "verdict illisible : " + texte[:200]}
    if sortie.get("verdict") not in POINTS:
        return {"verdict": "faux", "raison": f"verdict inconnu : {sortie}"}
    return {"verdict": sortie["verdict"], "raison": sortie.get("raison", "")}


def juger(q, reponse, dossier, modele):
    if not reponse.get("reponse"):
        return {"verdict": "faux", "raison": "aucune réponse (" + str(reponse.get("erreur")) + ")"}
    r = lancer(commande_juge(modele, q["question"], q["attendu"], reponse["reponse"]),
               dossier)
    if "erreur" in r:
        return {"verdict": "faux", "raison": "juge en échec : " + r["erreur"][:200]}
    return lire_verdict(r["brut"])


# ---------------------------------------------------------------- calculs

def scores(resultats, questions):
    """Score par bras et par catégorie (fiche, temoin)."""
    cat = {q["id"]: q["categorie"] for q in questions}
    s = {b: {"fiche": 0.0, "temoin": 0.0, "total": 0.0} for b in ("A", "B")}
    for r in resultats:
        p = POINTS[r["verdict"]]
        s[r["bras"]][cat[r["id"]]] += p
        s[r["bras"]]["total"] += p
    return s


def totaux(resultats):
    t = {b: {"duree_ms": 0, "tokens_entree": 0, "tokens_sortie": 0, "cout_usd": 0.0,
             "refus_outils": 0, "erreurs": 0, "indices": 0} for b in ("A", "B")}
    for r in resultats:
        m = r.get("mesures", {})
        for k in ("duree_ms", "tokens_entree", "tokens_sortie", "cout_usd", "refus_outils"):
            t[r["bras"]][k] += m.get(k) or 0
        t[r["bras"]]["erreurs"] += 1 if r.get("erreur") else 0
        t[r["bras"]]["indices"] += 1 if indices_du_bras(r.get("reponse", "")) else 0
    return t


def decision(s):
    gain = s["B"]["fiche"] - s["A"]["fiche"]
    temoins = s["B"]["temoin"] - s["A"]["temoin"]
    garder = gain >= SEUIL_GAIN and temoins >= -PERTE_TEMOINS_MAX
    return {"conclusion": "garder" if garder else "retirer", "gain_fiches": gain,
            "ecart_temoins": temoins}


def changements(resultats):
    """Questions où le verdict de B diffère de celui de A."""
    par = {}
    for r in resultats:
        par.setdefault(r["id"], {})[r["bras"]] = r["verdict"]
    return {i: v for i, v in sorted(par.items())
            if v.get("A") != v.get("B")}


# ---------------------------------------------------------------- rapport

def _nb(x):
    return f"{x:g}".replace(".", ",")


def rapport(donnees):
    qs = donnees["questions"]
    res = donnees["resultats"]
    s = scores(res, qs)
    t = totaux(res)
    d = decision(s)
    ch = changements(res)
    nq = {c: sum(1 for q in qs if q["categorie"] == c) for c in ("fiche", "temoin")}
    l = [f"# Banc des fiches — {donnees['jour']}", "",
         f"Lot L7. Modèle des bras : `{donnees['modele']}` ; juge : `{donnees['juge']}` "
         f"(aveugle : une réponse à la fois, sous un numéro tiré au hasard, sans le bras "
         f"ni la source). {len(qs)} questions : {nq['fiche']} tirées des fiches, "
         f"{nq['temoin']} témoins hors fiches. Rejouer : `python3 banc/banc.py`.", "",
         f"## Conclusion : **{d['conclusion']}** les fiches", "",
         f"Règle posée avant le banc : garder si B gagne au moins {_nb(SEUIL_GAIN)} points "
         f"sur les questions des fiches et ne perd pas plus de {_nb(PERTE_TEMOINS_MAX)} "
         f"point sur les témoins. Mesuré : gain {_nb(d['gain_fiches'])} point(s) sur les "
         f"fiches, écart {_nb(d['ecart_temoins'])} sur les témoins.", "",
         "## Scores (juste 1, partiel 0,5, faux 0)", "",
         "| Bras | Fiches (/" + str(nq["fiche"]) + ") | Témoins (/" + str(nq["temoin"])
         + ") | Total (/" + str(len(qs)) + ") |",
         "|---|---|---|---|"]
    noms = {"A": "A — sans le dépôt", "B": "B — avec les fiches"}
    for b in ("A", "B"):
        l.append(f"| {noms[b]} | {_nb(s[b]['fiche'])} | {_nb(s[b]['temoin'])} | "
                 f"{_nb(s[b]['total'])} |")
    l += ["", "## Temps et tokens (somme des questions)", "",
          "| Bras | Temps (s) | Tokens en entrée (cache compris) | Tokens en sortie | "
          "Coût estimé (USD, tarif API) | Refus d'outil | Erreurs | Réponses qui trahissent "
          "le bras |",
          "|---|---|---|---|---|---|---|---|"]
    for b in ("A", "B"):
        x = t[b]
        l.append(f"| {noms[b]} | {x['duree_ms'] / 1000:.0f} | {x['tokens_entree']} | "
                 f"{x['tokens_sortie']} | {x['cout_usd']:.2f} | {x['refus_outils']} | "
                 f"{x['erreurs']} | {x['indices']} |")
    lecture = LECTURES / f"{donnees['jour']}.md"
    if lecture.exists():
        l += ["", lecture.read_text(encoding="utf-8").rstrip()]
    l += ["", "## Questions où les fiches changent le verdict", ""]
    if ch:
        for i, v in ch.items():
            l.append(f"- {i} : A {v.get('A')} → B {v.get('B')}")
    else:
        l.append("Aucune.")
    l += ["", "## Détail", "",
          "| Question | Catégorie | A | B | Source |", "|---|---|---|---|---|"]
    par = {(r["id"], r["bras"]): r for r in res}
    for q in qs:
        a, b = par.get((q["id"], "A")), par.get((q["id"], "B"))
        l.append(f"| {q['id']} | {q['categorie']} | {a['verdict'] if a else '—'} | "
                 f"{b['verdict'] if b else '—'} | {q['source']} |")
    l += ["", "## Raisons du juge", ""]
    for q in qs:
        for bras in ("A", "B"):
            r = par.get((q["id"], bras))
            if r:
                l.append(f"- {q['id']} {bras} ({r['verdict']}) : "
                         + r["raison"].replace("\n", " "))
    l += ["", "## Intégrité", "",
          f"Empreinte de fiches/ avant : `{donnees['empreinte_avant']}`, après : "
          f"`{donnees['empreinte_apres']}` — "
          + ("identiques, aucune fiche modifiée." if donnees["empreinte_avant"]
             == donnees["empreinte_apres"] else "**DIFFÉRENTES**.")]
    return "\n".join(l) + "\n"


# ---------------------------------------------------------------- banc

def jouer(questions, modele, juge, paralleles, graine):
    avant = empreinte()
    with tempfile.TemporaryDirectory(prefix="banc-fiches-") as base:
        dossiers = preparer_dossiers(base)
        juge_dir = Path(base) / "juge"
        juge_dir.mkdir()
        travaux = [(q, b) for q in questions for b in ("A", "B")]
        with concurrent.futures.ThreadPoolExecutor(paralleles) as ex:
            reponses = list(ex.map(lambda qb: repondre(qb[0], qb[1], dossiers[qb[1]], modele),
                                   travaux))
        # Juge aveugle : ordre tiré au hasard, rien du bras dans l'invite.
        ordre = list(range(len(reponses)))
        random.Random(graine).shuffle(ordre)
        par_id = {q["id"]: q for q in questions}
        with concurrent.futures.ThreadPoolExecutor(paralleles) as ex:
            verdicts = dict(zip(ordre, ex.map(
                lambda i: juger(par_id[reponses[i]["id"]], reponses[i], juge_dir, juge),
                ordre)))
    for i, r in enumerate(reponses):
        r.update(verdicts[i])
    return reponses, avant, empreinte()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--modele", default="opus", help="modèle des deux bras")
    p.add_argument("--juge", default="opus", help="modèle du juge")
    p.add_argument("--paralleles", type=int, default=8)
    p.add_argument("--questions", help="ids séparés par des virgules")
    p.add_argument("--jour", default=datetime.date.today().isoformat())
    p.add_argument("--graine", type=int, default=7, help="ordre de passage au juge")
    p.add_argument("--depuis", help="résultats json existants : rapport seul")
    a = p.parse_args(argv)

    if a.depuis:
        donnees = json.loads(Path(a.depuis).read_text(encoding="utf-8"))
    else:
        questions = charger_questions(ids=a.questions.split(",") if a.questions else None)
        debut = time.monotonic()
        res, avant, apres = jouer(questions, a.modele, a.juge, a.paralleles, a.graine)
        donnees = {"jour": a.jour, "modele": a.modele, "juge": a.juge,
                   "duree_banc_s": round(time.monotonic() - debut),
                   "empreinte_avant": avant, "empreinte_apres": apres,
                   "questions": questions, "resultats": res}
        sortie = BANC / "resultats" / f"{a.jour}.json"
        sortie.parent.mkdir(exist_ok=True)
        sortie.write_text(json.dumps(donnees, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
        print(f"résultats : {sortie.relative_to(RACINE)}")
    texte = rapport(donnees)
    cible = BANC / "rapports" / f"{donnees['jour']}.md"
    cible.parent.mkdir(exist_ok=True)
    cible.write_text(texte, encoding="utf-8")
    print(f"rapport : {cible.relative_to(RACINE)}")
    d = decision(scores(donnees["resultats"], donnees["questions"]))
    print(f"conclusion : {d['conclusion']} (gain fiches {d['gain_fiches']:g}, "
          f"écart témoins {d['ecart_temoins']:g})")
    if donnees["empreinte_avant"] != donnees["empreinte_apres"]:
        print("ÉCHEC : fiches/ a changé pendant le banc", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
