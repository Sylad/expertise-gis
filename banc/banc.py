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

Passages : un banc se rejoue sans toucher aux questions (`--passage 2`) ; le rapport du
jour compare alors les passages (écart par bras, questions qui changent de verdict d'un
passage à l'autre) et ne dit « garder » que si chaque passage, pris seul, satisfait la
règle. Une question dont la source a changé entre deux passages se déclare
`--hors-bruit Q11="raison"` : sa bascule n'est pas comptée comme du bruit.

Usage :
  python3 banc/banc.py                        # banc complet, rapport du jour
  python3 banc/banc.py --passage 2 --hors-bruit Q11="fiche corrigée"   # second passage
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


# ---------------------------------------------------------------- passages

def fichier_resultats(jour, passage=1):
    """Résultats bruts d'un passage : `<jour>.json` pour le premier, `<jour>-passage-<n>.json` ensuite."""
    nom = f"{jour}.json" if passage == 1 else f"{jour}-passage-{passage}.json"
    return BANC / "resultats" / nom


def passages_du_jour(jour, dossier=None):
    """Tous les passages committés d'un jour, dans l'ordre."""
    dossier = Path(dossier) if dossier else BANC / "resultats"
    fichiers = [dossier / f"{jour}.json", *dossier.glob(f"{jour}-passage-*.json")]
    passages = [json.loads(f.read_text(encoding="utf-8")) for f in fichiers if f.is_file()]
    return sorted(passages, key=lambda d: d.get("passage", 1))


def verdicts(donnees):
    return {(r["id"], r["bras"]): r["verdict"] for r in donnees["resultats"]}


def hors_bruit(passages):
    """Questions exclues du bruit : leur fiche a changé entre deux passages (avec la raison)."""
    h = {}
    for d in passages:
        h.update(d.get("hors_bruit", {}))
    return h


def variance(passages):
    """Écarts entre le premier passage et chacun des suivants.

    Par bras : score de chaque passage et écart ; questions dont le verdict change
    d'un passage à l'autre (le bruit), les questions hors bruit à part ; gain B − A
    de chaque passage, avec et sans les questions hors bruit.
    """
    qs = passages[0]["questions"]
    exclues = hors_bruit(passages)
    gardees = [q for q in qs if q["id"] not in exclues]
    ref = verdicts(passages[0])
    sortie = {"hors_bruit": exclues, "passages": []}
    for d in passages:
        v = verdicts(d)
        s = scores(d["resultats"], qs)
        s_net = scores([r for r in d["resultats"] if r["id"] not in exclues], gardees)
        bascules = {b: [(q["id"], ref.get((q["id"], b)), v.get((q["id"], b)))
                        for q in qs if ref.get((q["id"], b)) != v.get((q["id"], b))]
                    for b in ("A", "B")}
        sortie["passages"].append({
            "passage": d.get("passage", 1), "scores": s, "decision": decision(s),
            "decision_hors_bruit": decision(s_net),
            "bruit": {b: [x for x in bascules[b] if x[0] not in exclues] for b in bascules},
            "hors_bruit": {b: [x for x in bascules[b] if x[0] in exclues] for b in bascules},
        })
    return sortie


def conclusion_des_passages(passages):
    """« garder » seulement si chaque passage, pris seul, satisfait la règle."""
    ds = [decision(scores(d["resultats"], d["questions"])) for d in passages]
    garder = all(x["conclusion"] == "garder" for x in ds)
    return {"conclusion": "garder" if garder else "retirer",
            "confirmee": len({x["conclusion"] for x in ds}) == 1, "decisions": ds}


# ---------------------------------------------------------------- rapport

def _nb(x):
    return f"{x:g}".replace(".", ",")


def _signe(x):
    return ("+" if x > 0 else "") + _nb(x)


def rapport(passages):
    """Rapport d'un jour, depuis un passage (dict) ou la liste des passages du jour."""
    if isinstance(passages, dict):
        passages = [passages]
    if len(passages) == 1:
        return _rapport_un_passage(passages[0])
    return _rapport_plusieurs_passages(passages)


def _entete(donnees, qs, nq, passages=1):
    plus = (f" {passages} passages du même banc, mêmes questions ; résultats bruts : "
            f"`banc/resultats/{donnees['jour']}.json` puis `…-passage-<n>.json`."
            if passages > 1 else "")
    return [f"# Banc des fiches — {donnees['jour']}", "",
            f"Lot L7. Modèle des bras : `{donnees['modele']}` ; juge : `{donnees['juge']}` "
            f"(aveugle : une réponse à la fois, sous un numéro tiré au hasard, sans le bras "
            f"ni la source). {len(qs)} questions : {nq['fiche']} tirées des fiches, "
            f"{nq['temoin']} témoins hors fiches. Rejouer : `python3 banc/banc.py`." + plus, ""]


NOMS = {"A": "A — sans le dépôt", "B": "B — avec les fiches"}


def _lecture(jour):
    lecture = LECTURES / f"{jour}.md"
    return ["", lecture.read_text(encoding="utf-8").rstrip()] if lecture.exists() else []


def _integrite(donnees, etiquette=""):
    return (f"Empreinte de fiches/{etiquette} avant : `{donnees['empreinte_avant']}`, après : "
            f"`{donnees['empreinte_apres']}` — "
            + ("identiques, aucune fiche modifiée." if donnees["empreinte_avant"]
               == donnees["empreinte_apres"] else "**DIFFÉRENTES**."))


def _rapport_un_passage(donnees):
    qs = donnees["questions"]
    res = donnees["resultats"]
    s = scores(res, qs)
    t = totaux(res)
    d = decision(s)
    ch = changements(res)
    nq = {c: sum(1 for q in qs if q["categorie"] == c) for c in ("fiche", "temoin")}
    l = _entete(donnees, qs, nq)
    l += [f"## Conclusion : **{d['conclusion']}** les fiches", "",
          f"Règle posée avant le banc : garder si B gagne au moins {_nb(SEUIL_GAIN)} points "
          f"sur les questions des fiches et ne perd pas plus de {_nb(PERTE_TEMOINS_MAX)} "
          f"point sur les témoins. Mesuré : gain {_nb(d['gain_fiches'])} point(s) sur les "
          f"fiches, écart {_nb(d['ecart_temoins'])} sur les témoins.", "",
          "## Scores (juste 1, partiel 0,5, faux 0)", "",
          "| Bras | Fiches (/" + str(nq["fiche"]) + ") | Témoins (/" + str(nq["temoin"])
          + ") | Total (/" + str(len(qs)) + ") |",
          "|---|---|---|---|"]
    for b in ("A", "B"):
        l.append(f"| {NOMS[b]} | {_nb(s[b]['fiche'])} | {_nb(s[b]['temoin'])} | "
                 f"{_nb(s[b]['total'])} |")
    l += ["", "## Temps et tokens (somme des questions)", ""] + _table_temps([(None, t)])
    l += _lecture(donnees["jour"])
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
    l += ["", "## Raisons du juge", ""] + _raisons(qs, par)
    l += ["", "## Intégrité", "", _integrite(donnees)]
    return "\n".join(l) + "\n"


def _table_temps(lignes):
    l = ["| Bras | Temps (s) | Tokens en entrée (cache compris) | Tokens en sortie | "
         "Coût estimé (USD, tarif API) | Refus d'outil | Erreurs | Réponses qui trahissent "
         "le bras |",
         "|---|---|---|---|---|---|---|---|"]
    for etiquette, t in lignes:
        for b in ("A", "B"):
            x = t[b]
            nom = NOMS[b] + (f" ({etiquette})" if etiquette else "")
            l.append(f"| {nom} | {x['duree_ms'] / 1000:.0f} | {x['tokens_entree']} | "
                     f"{x['tokens_sortie']} | {x['cout_usd']:.2f} | {x['refus_outils']} | "
                     f"{x['erreurs']} | {x['indices']} |")
    return l


def _raisons(qs, par, etiquette=""):
    l = []
    for q in qs:
        for bras in ("A", "B"):
            r = par.get((q["id"], bras))
            if r:
                l.append(f"- {q['id']} {bras}{etiquette} ({r['verdict']}) : "
                         + r["raison"].replace("\n", " "))
    return l


def _bascules(liste):
    return ", ".join(f"{i} ({a} → {b})" for i, a, b in liste) or "aucune"


def _rapport_plusieurs_passages(passages):
    p1 = passages[0]
    qs = p1["questions"]
    for d in passages[1:]:
        if [q["id"] for q in d["questions"]] != [q["id"] for q in qs]:
            raise ValueError(f"passage {d.get('passage')} : questions différentes du passage 1")
    nq = {c: sum(1 for q in qs if q["categorie"] == c) for c in ("fiche", "temoin")}
    c = conclusion_des_passages(passages)
    var = variance(passages)
    num = [d.get("passage", 1) for d in passages]
    l = _entete(p1, qs, nq, len(passages))
    etat = (f"confirmée par les {len(passages)} passages" if c["confirmee"]
            else "les passages divergent : " + ", ".join(
                f"passage {n} « {d['conclusion']} »" for n, d in zip(num, c["decisions"])))
    l += [f"## Conclusion : **{c['conclusion']}** les fiches ({etat})", "",
          f"Règle posée avant le banc : garder si B gagne au moins {_nb(SEUIL_GAIN)} points "
          f"sur les questions des fiches et ne perd pas plus de {_nb(PERTE_TEMOINS_MAX)} "
          f"point sur les témoins. Avec plusieurs passages, « garder » exige que chaque "
          f"passage, pris seul, satisfasse la règle (règle posée avant le passage 2). Mesuré :"]
    for n, d in zip(num, c["decisions"]):
        l.append(f"- passage {n} : gain {_nb(d['gain_fiches'])} point(s) sur les fiches, "
                 f"écart {_nb(d['ecart_temoins'])} sur les témoins → {d['conclusion']} ;")
    l[-1] = l[-1][:-2] + "."
    l += ["", "## Scores (juste 1, partiel 0,5, faux 0)", "",
          "| Bras | Passage | Fiches (/" + str(nq["fiche"]) + ") | Témoins (/"
          + str(nq["temoin"]) + ") | Total (/" + str(len(qs)) + ") |",
          "|---|---|---|---|---|"]
    for b in ("A", "B"):
        for p in var["passages"]:
            s = p["scores"][b]
            l.append(f"| {NOMS[b]} | {p['passage']} | {_nb(s['fiche'])} | "
                     f"{_nb(s['temoin'])} | {_nb(s['total'])} |")
    l += ["", "## Variance entre les passages", ""]
    exclues = var["hors_bruit"]
    if exclues:
        l.append("Hors bruit (la source a changé entre les passages, une bascule n'y est pas "
                 "du hasard) :")
        for i, raison in sorted(exclues.items()):
            l.append(f"- {i} : {raison}")
        l.append("")
    ref = var["passages"][0]
    l += ["| Mesure | " + " | ".join(f"Passage {n}" for n in num) + " | Écart (dernier − 1er) |",
          "|---|" + "---|" * (len(num) + 1)]

    def ligne(nom, valeurs):
        l.append(f"| {nom} | " + " | ".join(_nb(v) for v in valeurs)
                 + f" | {_signe(valeurs[-1] - valeurs[0])} |")
    for b in ("A", "B"):
        for cat, nomcat in (("fiche", "fiches"), ("temoin", "témoins"), ("total", "total")):
            ligne(f"Bras {b}, {nomcat}", [p["scores"][b][cat] for p in var["passages"]])
    ligne("Gain B − A sur les fiches", [p["decision"]["gain_fiches"] for p in var["passages"]])
    ligne("Écart B − A sur les témoins",
          [p["decision"]["ecart_temoins"] for p in var["passages"]])
    if exclues:
        ligne("Gain B − A sur les fiches, hors bruit exclu",
              [p["decision_hors_bruit"]["gain_fiches"] for p in var["passages"]])
    l.append("")
    for p in var["passages"][1:]:
        for b in ("A", "B"):
            n_bruit = len(p["bruit"][b])
            l.append(f"- Bras {b}, passage {ref['passage']} → {p['passage']} : "
                     f"{n_bruit} question(s) sur {len(qs) - len(exclues)} changent de verdict "
                     f"(bruit) : {_bascules(p['bruit'][b])}"
                     + (f" ; hors bruit : {_bascules(p['hors_bruit'][b])}" if exclues else "")
                     + ".")
    l += ["", "## Temps et tokens (somme des questions)", ""]
    l += _table_temps([(f"passage {d.get('passage', 1)}", totaux(d["resultats"]))
                       for d in passages])
    l += _lecture(p1["jour"])
    l += ["", "## Questions où les fiches changent le verdict", ""]
    for d in passages:
        ch = changements(d["resultats"])
        l.append(f"- passage {d.get('passage', 1)} : "
                 + (", ".join(f"{i} (A {v.get('A')} → B {v.get('B')})" for i, v in ch.items())
                    or "aucune") + ".")
    l += ["", "## Détail", "",
          "| Question | Catégorie | " + " | ".join(f"A p{n} | B p{n}" for n in num)
          + " | Source |",
          "|---|---|" + "---|---|" * len(num) + "---|"]
    vs = [verdicts(d) for d in passages]
    for q in qs:
        cellules = " | ".join(f"{v.get((q['id'], 'A'), '—')} | {v.get((q['id'], 'B'), '—')}"
                              for v in vs)
        l.append(f"| {q['id']} | {q['categorie']} | {cellules} | {q['source']} |")
    l += ["", "## Raisons du juge", ""]
    for d in passages:
        par = {(r["id"], r["bras"]): r for r in d["resultats"]}
        l += _raisons(qs, par, f" p{d.get('passage', 1)}")
    l += ["", "## Intégrité", ""]
    for d in passages:
        l.append("- " + _integrite(d, f" (passage {d.get('passage', 1)})"))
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
    p.add_argument("--passage", type=int, default=1, help="numéro du passage du jour")
    p.add_argument("--hors-bruit", action="append", default=[], metavar="ID=RAISON",
                   help="question dont la source a changé depuis le passage précédent")
    p.add_argument("--depuis", help="résultats json existants : rapport seul")
    a = p.parse_args(argv)

    if a.depuis:
        donnees = json.loads(Path(a.depuis).read_text(encoding="utf-8"))
        a.passage = donnees.get("passage", 1)
    else:
        sortie = fichier_resultats(a.jour, a.passage)
        if sortie.exists():
            raise SystemExit(f"{sortie.relative_to(RACINE)} existe déjà : choisir un autre "
                             "--passage")
        exclues = {}
        for x in a.hors_bruit:
            i, _, raison = x.partition("=")
            exclues[i.strip()] = raison.strip() or "source modifiée entre les passages"
        questions = charger_questions(ids=a.questions.split(",") if a.questions else None)
        debut = time.monotonic()
        res, avant, apres = jouer(questions, a.modele, a.juge, a.paralleles, a.graine)
        donnees = {"jour": a.jour, "modele": a.modele, "juge": a.juge,
                   "duree_banc_s": round(time.monotonic() - debut),
                   "empreinte_avant": avant, "empreinte_apres": apres,
                   "questions": questions, "resultats": res}
        if a.passage != 1:
            donnees = {"passage": a.passage, **donnees}
        if exclues:
            donnees["hors_bruit"] = exclues
        sortie.parent.mkdir(exist_ok=True)
        sortie.write_text(json.dumps(donnees, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
        print(f"résultats : {sortie.relative_to(RACINE)}")
    passages = passages_du_jour(donnees["jour"]) or [donnees]
    texte = rapport(passages)
    cible = BANC / "rapports" / f"{donnees['jour']}.md"
    cible.parent.mkdir(exist_ok=True)
    cible.write_text(texte, encoding="utf-8")
    print(f"rapport : {cible.relative_to(RACINE)}")
    d = decision(scores(donnees["resultats"], donnees["questions"]))
    print(f"passage {a.passage} : {d['conclusion']} (gain fiches {d['gain_fiches']:g}, "
          f"écart témoins {d['ecart_temoins']:g})")
    if len(passages) > 1:
        c = conclusion_des_passages(passages)
        print(f"conclusion des {len(passages)} passages : {c['conclusion']}"
              + ("" if c["confirmee"] else " (passages divergents)"))
    if donnees["empreinte_avant"] != donnees["empreinte_apres"]:
        print("ÉCHEC : fiches/ a changé pendant le banc", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
