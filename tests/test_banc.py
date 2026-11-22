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


class TestRapportCommitte(unittest.TestCase):
    def test_rapports_regeneres_a_l_identique(self):
        resultats = sorted((RACINE / "banc" / "resultats").glob("*.json"))
        self.assertTrue(resultats, "aucun résultat de banc committé")
        for r in resultats:
            donnees = json.loads(r.read_text(encoding="utf-8"))
            rapport = RACINE / "banc" / "rapports" / f"{donnees['jour']}.md"
            self.assertEqual(banc.rapport(donnees), rapport.read_text(encoding="utf-8"),
                             f"{rapport.name} ne correspond pas à {r.name}")
            self.assertEqual(donnees["empreinte_avant"], donnees["empreinte_apres"],
                             f"fiches/ modifié pendant le banc {r.name}")
            self.assertEqual(len(donnees["resultats"]), 2 * len(donnees["questions"]))
            self.assertRegex(rapport.read_text(encoding="utf-8"),
                             re.compile(r"## Conclusion : \*\*(garder|retirer)\*\*"))


if __name__ == "__main__":
    unittest.main()
