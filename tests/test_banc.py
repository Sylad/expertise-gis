"""Banc des fiches (L7) : questions, isolement des bras, juge aveugle, calculs.

Aucun appel à `claude` : la mécanique est vérifiée sur ses commandes et sur des
résultats fabriqués ; le rapport committé doit se régénérer à l'identique depuis
les résultats committés.
"""
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
BANC_PY = RACINE / "banc" / "banc.py"


def charger_banc():
    spec = importlib.util.spec_from_file_location("banc", BANC_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


banc = charger_banc()


class TestQuestions(unittest.TestCase):
    def setUp(self):
        self.questions = banc.charger_questions()

    def test_vingt_questions_ids_uniques(self):
        ids = [q["id"] for q in self.questions]
        self.assertEqual(len(ids), 20)
        self.assertEqual(len(set(ids)), 20)

    def test_champs_remplis(self):
        for q in self.questions:
            for champ in ("question", "attendu", "source", "categorie", "domaine"):
                self.assertTrue(q.get(champ, "").strip(), f"{q['id']} : {champ} vide")
            self.assertIn(q["categorie"], ("fiche", "temoin"), q["id"])

    def test_fiches_et_temoins(self):
        fiches = [q for q in self.questions if q["categorie"] == "fiche"]
        temoins = [q for q in self.questions if q["categorie"] == "temoin"]
        self.assertGreaterEqual(len(temoins), 3)
        for q in fiches:
            self.assertTrue((RACINE / q["source"]).is_file(), f"{q['id']} : {q['source']}")
        for q in temoins:
            self.assertTrue(q["source"].startswith("https://"), q["id"])

    def test_domaines_couverts(self):
        domaines = {q["domaine"] for q in self.questions}
        for d in ("geoserver", "maplibre", "openlayers", "montee-de-version"):
            self.assertIn(d, domaines)

    def test_la_question_ne_cite_pas_sa_fiche(self):
        for q in self.questions:
            if q["categorie"] == "fiche":
                slug = Path(q["source"]).stem
                self.assertNotIn(slug, q["question"], q["id"])
                self.assertNotRegex(q["question"].lower(), r"\bfiches?\b", q["id"])


class TestBras(unittest.TestCase):
    def test_meme_commande_pour_les_deux_bras(self):
        cmd = banc.commande_bras("opus", "Q ?")
        # Aucun chemin ni bras dans la commande : seul le dossier de travail change.
        self.assertNotIn("bras", " ".join(cmd).lower())
        for option in ("--safe-mode", "--restricted", "--no-session-persistence"):
            self.assertIn(option, cmd)
        i = cmd.index("--tools")
        self.assertEqual(cmd[i + 1:i + 4], ["Read", "Grep", "Glob"])
        self.assertEqual(cmd[cmd.index("--model") + 1], "opus")
        self.assertTrue(cmd[2].endswith("Q ?"))

    def test_dossiers_isoles(self):
        with tempfile.TemporaryDirectory() as base:
            d = banc.preparer_dossiers(base)
            self.assertEqual(list(d["A"].iterdir()), [])
            self.assertTrue((d["B"] / "README.md").is_file())
            # La copie de B ne contient ni les questions ni les réponses attendues.
            self.assertFalse(list(d["B"].rglob("questions.json")))
            attendu = banc.charger_questions()[0]["attendu"]
            for f in d["B"].rglob("*.md"):
                self.assertNotIn(attendu, f.read_text(encoding="utf-8"))

    def test_juge_aveugle_et_sans_outil(self):
        q = banc.charger_questions()[0]
        cmd = banc.commande_juge("opus", q["question"], q["attendu"], "réponse")
        invite = cmd[2]
        self.assertNotIn(q["source"], invite)
        self.assertNotRegex(invite.lower(), r"\bbras\b")
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertIn("--json-schema", cmd)

    def test_indices_du_bras_par_mot_entier(self):
        self.assertEqual(banc.indices_du_bras("l'erreur s'affiche dans l'image"), [])
        self.assertTrue(banc.indices_du_bras("d'après la fiche, …"))
        self.assertTrue(banc.indices_du_bras("Le dossier de travail est vide"))


class TestCalculs(unittest.TestCase):
    QS = [{"id": "Q1", "categorie": "fiche"}, {"id": "Q2", "categorie": "fiche"},
          {"id": "Q3", "categorie": "fiche"}, {"id": "T1", "categorie": "temoin"}]

    def res(self, a, b):
        sortie = []
        for (i, va), vb in zip(a, b):
            sortie.append({"id": i, "bras": "A", "verdict": va, "raison": ""})
            sortie.append({"id": i, "bras": "B", "verdict": vb, "raison": ""})
        return sortie

    def test_scores_et_garder(self):
        r = self.res([("Q1", "faux"), ("Q2", "partiel"), ("Q3", "juste"), ("T1", "juste")],
                     ["juste", "juste", "juste", "partiel"])
        s = banc.scores(r, self.QS)
        self.assertEqual(s["A"]["fiche"], 1.5)
        self.assertEqual(s["B"]["fiche"], 3.0)
        d = banc.decision({"A": {"fiche": 1.5, "temoin": 1}, "B": {"fiche": 3.5, "temoin": 0.5}})
        self.assertEqual(d["conclusion"], "garder")
        self.assertEqual(banc.changements(r),
                         {"Q1": {"A": "faux", "B": "juste"}, "Q2": {"A": "partiel", "B": "juste"},
                          "T1": {"A": "juste", "B": "partiel"}})

    def test_retirer_sans_gain_ou_si_les_temoins_chutent(self):
        sans_gain = {"A": {"fiche": 10, "temoin": 5}, "B": {"fiche": 11.5, "temoin": 5}}
        self.assertEqual(banc.decision(sans_gain)["conclusion"], "retirer")
        chute = {"A": {"fiche": 10, "temoin": 5}, "B": {"fiche": 14, "temoin": 3.5}}
        self.assertEqual(banc.decision(chute)["conclusion"], "retirer")

    def test_verdict_illisible_compte_faux(self):
        self.assertEqual(banc.lire_verdict({"result": "pas de json"})["verdict"], "faux")
        self.assertEqual(banc.lire_verdict({"structured_output": {"verdict": "juste",
                                                                   "raison": "ok"}})["verdict"],
                         "juste")

    def test_empreinte_change_avec_un_fichier(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "a.md")
            f.write_text("x", encoding="utf-8")
            avant = banc.empreinte(d)
            self.assertEqual(avant, banc.empreinte(d))
            f.write_text("y", encoding="utf-8")
            self.assertNotEqual(avant, banc.empreinte(d))


def passage(n, verdicts, hors_bruit=None, qs=None):
    """Passage fabriqué : verdicts = {id: (A, B)}."""
    qs = qs or TestCalculs.QS
    d = {"passage": n, "jour": "2000-01-01", "modele": "m", "juge": "j",
         "empreinte_avant": "x", "empreinte_apres": "x",
         "questions": [dict(q, question="?", source="s") for q in qs],
         "resultats": [{"id": i, "bras": b, "verdict": v, "raison": "", "mesures": {}}
                       for i, (va, vb) in verdicts.items() for b, v in (("A", va), ("B", vb))]}
    if hors_bruit:
        d["hors_bruit"] = hors_bruit
    return d


class TestPassages(unittest.TestCase):
    P1 = {"Q1": ("faux", "juste"), "Q2": ("partiel", "juste"), "Q3": ("faux", "juste"),
          "T1": ("juste", "juste")}

    def test_nom_des_fichiers_de_passage(self):
        self.assertEqual(banc.fichier_resultats("2026-11-22").name, "2026-11-22.json")
        self.assertEqual(banc.fichier_resultats("2026-11-22", 2).name,
                         "2026-11-22-passage-2.json")

    def test_passages_du_jour_dans_l_ordre(self):
        with tempfile.TemporaryDirectory() as d:
            for n, nom in ((2, "2000-01-01-passage-2.json"), (1, "2000-01-01.json"),
                           (3, "2000-01-01-passage-3.json")):
                Path(d, nom).write_text(json.dumps(passage(n, self.P1)), encoding="utf-8")
            Path(d, "2000-01-02.json").write_text(json.dumps(passage(1, self.P1)),
                                                  encoding="utf-8")
            self.assertEqual([x["passage"] for x in banc.passages_du_jour("2000-01-01", d)],
                             [1, 2, 3])

    def test_garder_confirme_seulement_si_chaque_passage_passe_le_seuil(self):
        p1 = passage(1, self.P1)                                   # gain 2,5 : garder
        p2 = passage(2, dict(self.P1, Q1=("juste", "juste")))      # gain 1,5 : retirer
        c = banc.conclusion_des_passages([p1, p2])
        self.assertEqual(c["conclusion"], "retirer")
        self.assertFalse(c["confirmee"])
        c = banc.conclusion_des_passages([p1, passage(2, self.P1)])
        self.assertEqual(c["conclusion"], "garder")
        self.assertTrue(c["confirmee"])

    def test_variance_compte_le_bruit_par_bras_hors_questions_modifiees(self):
        p1 = passage(1, self.P1)
        p2 = passage(2, dict(self.P1, Q1=("juste", "juste"), Q3=("juste", "juste")),
                     hors_bruit={"Q3": "fiche corrigée"})
        v = banc.variance([p1, p2])
        self.assertEqual(v["hors_bruit"], {"Q3": "fiche corrigée"})
        second = v["passages"][1]
        self.assertEqual(second["bruit"], {"A": [("Q1", "faux", "juste")], "B": []})
        self.assertEqual(second["hors_bruit"], {"A": [("Q3", "faux", "juste")], "B": []})
        self.assertEqual(second["decision"]["gain_fiches"], 0.5)
        # Sans Q3 : gain 1,5 au passage 1 (Q1 + Q2), 0,5 au passage 2 (Q2).
        self.assertEqual(v["passages"][0]["decision_hors_bruit"]["gain_fiches"], 1.5)
        self.assertEqual(second["decision_hors_bruit"]["gain_fiches"], 0.5)

    def test_rapport_de_deux_passages(self):
        p1 = passage(1, self.P1)
        p2 = passage(2, dict(self.P1, Q1=("juste", "juste")), hors_bruit={"Q2": "raison"})
        texte = banc.rapport([p1, p2])
        self.assertRegex(texte, r"## Conclusion : \*\*retirer\*\* les fiches \(les passages "
                                r"divergent : passage 1 « garder », passage 2 « retirer »\)")
        self.assertIn("## Variance entre les passages", texte)
        self.assertIn("| Gain B − A sur les fiches | 2,5 | 1,5 | -1 |", texte)
        self.assertIn("- Q2 : raison", texte)
        self.assertIn("Bras A, passage 1 → 2 : 1 question(s) sur 3 changent de verdict "
                      "(bruit) : Q1 (faux → juste)", texte)
        self.assertIn("| Q1 | fiche | faux | juste | juste | juste | s |", texte)

    def test_questions_differentes_refusees(self):
        p2 = passage(2, {"Q1": ("juste", "juste")}, qs=TestCalculs.QS[:1])
        with self.assertRaises(ValueError):
            banc.rapport([passage(1, self.P1), p2])

    def test_un_passage_rend_le_rapport_d_un_passage(self):
        p1 = passage(1, self.P1)
        self.assertEqual(banc.rapport([p1]), banc.rapport(p1))
        self.assertNotIn("Variance", banc.rapport(p1))


class TestRapportCommitte(unittest.TestCase):
    def test_rapports_regeneres_a_l_identique(self):
        resultats = sorted((RACINE / "banc" / "resultats").glob("*.json"))
        self.assertTrue(resultats, "aucun résultat de banc committé")
        jours = set()
        for r in resultats:
            donnees = json.loads(r.read_text(encoding="utf-8"))
            self.assertEqual(r, banc.fichier_resultats(donnees["jour"],
                                                       donnees.get("passage", 1)))
            self.assertEqual(donnees["empreinte_avant"], donnees["empreinte_apres"],
                             f"fiches/ modifié pendant le banc {r.name}")
            self.assertEqual(len(donnees["resultats"]), 2 * len(donnees["questions"]))
            jours.add(donnees["jour"])
        for jour in sorted(jours):
            rapport = RACINE / "banc" / "rapports" / f"{jour}.md"
            self.assertEqual(banc.rapport(banc.passages_du_jour(jour)),
                             rapport.read_text(encoding="utf-8"),
                             f"{rapport.name} ne correspond pas aux résultats du {jour}")
            self.assertRegex(rapport.read_text(encoding="utf-8"),
                             re.compile(r"## Conclusion : \*\*(garder|retirer)\*\*"))


if __name__ == "__main__":
    unittest.main()
