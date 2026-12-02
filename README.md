# expertise-gis

Savoir générique et prouvé sur les outils de carte (GeoServer, GeoTools, PostGIS, OpenLayers, MapLibre, symbologie OACI/OMM), sur les montées de version de leur pile (Angular, TypeScript, Node, NestJS, GeoServer) et sur la mécanique des écrans avec carte, partagé par des sessions Claude.

Une fiche par piège : symptôme, cause, détection, geste, version, source. Rien de propre à un projet, un client ou un employeur.

Depuis le 2026-11-22 (L15), seules restent les fiches de **faits vécus** et de **versions** ; les résumés de documentation ou de norme publique ont été retirés, faute de gain mesuré au banc. Le tri, fiche par fiche, est dans [`docs/tri-2026-11-22.md`](docs/tri-2026-11-22.md).

## Contenu

- `fiches/<domaine>/<slug>.md` — les fiches (`geoserver`, `postgis`, `sld`, `openlayers`, `maplibre`, `angular`, `typescript`, `nodejs`, `nestjs`, `tanstack-router`…, et `symbologie/<sous-domaine>/` pour la symbologie OACI/OMM), indexées par symptôme dans [`fiches/README.md`](fiches/README.md).
- `ecrans-carte/` — la mécanique des écrans avec carte : les 13 invariants (`invariants.md`), les règles d'interface utilisable sur carte et leurs contrôles (`interface.md`), des gabarits de tests légende = rendu, mesure des boîtes et contraste, sans dépendance, à copier dans un projet (`gabarits/`).
- `skills/fiches-gis/` — le skill du plugin Claude Code : trouve la fiche d'un symptôme
  (`scripts/fiches.py chercher …`) et écrit le bloc `references:` à copier dans le
  `cadence.yaml` d'un projet (`scripts/fiches.py references --domaines …`).
- `.claude-plugin/` — le dépôt est à la fois une marketplace et un plugin Claude Code.
- `docs/format-fiche.md` — le format d'une fiche et les règles du dépôt public.
- `tests/test_fiches.py` — vérifie chaque fiche (sections, statut, source, liens, index) et l'absence de termes privés dans tous les fichiers suivis.
- `tests/test_plugin.py` — vérifie les manifestes du plugin, le skill, la recherche par symptôme et le bloc `references:`, lu par le code de `cadence run` (`aiguiller`) et de `cadence ref` (`referencesDir`) de la copie en service (`~/.local/share/cadence/service`, sinon `CADENCE_RACINE` ou un dépôt voisin) quand Node est présent.
- `hooks/commit-msg` et `hooks/installer.sh` — refusent un message de commit qui contient un terme privé ; `tests/test_messages_de_commit.py` le prouve sur un vrai `git commit` et relit tout l'historique.
- `banc/` — le banc qui dit si les fiches font gagner : 20 questions à réponse connue
  (`questions.json`, 15 tirées des fiches, 5 témoins hors fiches), deux bras `claude -p`
  (même modèle, même consigne ; A sans le dépôt, B avec une copie de `fiches/`), un juge
  aveugle, et le rapport daté (`rapports/`, résultats bruts dans `resultats/`, lecture
  humaine dans `lectures/`). Rejouer : `python3 banc/banc.py` (≈ 2 min 30) ; second passage
  du même jour, pour mesurer le bruit : `--passage 2` (une question dont la fiche a changé entre
  les passages : `--hors-bruit Q11="raison"`), le rapport du jour compare alors les passages ;
  rapport seul : `python3 banc/banc.py --depuis banc/resultats/<jour>.json`. Vérifié par
  `tests/test_banc.py`.
- `tests/test_ecrans_carte.py` — vérifie les 13 invariants et les règles sourcées d'`ecrans-carte/`, et fait tourner les gabarits (Python, et JavaScript par `node --test` si Node est présent).

```bash
python3 -m unittest discover -s tests -v
```

## Installer le plugin (tout compte Claude Code)

Le dépôt est public : un compte perso comme un compte pro l'installent de la même façon,
dans Claude Code :

```text
/plugin marketplace add Sylad/expertise-gis
/plugin install expertise-gis@expertise-gis
```

ou en ligne de commande : `claude plugin marketplace add Sylad/expertise-gis` puis
`claude plugin install expertise-gis@expertise-gis`. Mise à jour :
`claude plugin marketplace update expertise-gis` puis `claude plugin update expertise-gis@expertise-gis`
(une nouvelle version demande d'augmenter `version` dans `.claude-plugin/plugin.json` et
`marketplace.json`). Le skill `fiches-gis` se déclenche sur un symptôme de carte, ou à la demande :

```bash
python3 <dossier du skill>/scripts/fiches.py chercher capabilities lentes
python3 <dossier du skill>/scripts/fiches.py references --domaines geoserver,sld,ecrans-carte
```

Le bloc `references:` a la forme unique de cadence, lue par `cadence run` et `cadence ref` :
`references: { dir, run: [{ mots: [...], docs: [...] }] }` ; un mot de `run` dans une demande
fait lire les `docs`. `dir` (dossier de `cadence ref`) n'est écrit qu'avec `--dir <dossier>`.
Ce sont des fichiers locaux (cadence écarte sans erreur une URL ou un fichier absent), pris
dans le clone de la place de marché, `~/.claude/plugins/marketplaces/expertise-gis/` : sans
numéro de version, il survit aux mises à jour du plugin. `--racine <dossier>` vise un autre
clone ; le script sort avec le code 3 si un doc manque sur la machine.

Termes privés (projets, machines, noms de société…) : aucun n'est écrit dans un fichier suivi par git. Le test les lit dans un fichier `.termes-prives` à la racine (une expression par ligne, ignoré par git) ou dans `EXPERTISE_GIS_TERMES_PRIVES="a,b"`. Sans liste, il échoue en disant quoi faire.

Les messages de commit sont publiés eux aussi : une fois par clone, `sh hooks/installer.sh` pose un hook `commit-msg` qui refuse un message contenant un de ces termes (un worktree sans `.termes-prives` lit celui du clone principal ; sans liste, le commit est refusé). Deux commits de plan déjà publiés portent un nom d'hôte : laissés tels quels (décision du 2026-11-19, pas de réécriture de l'historique), seules exceptions admises par le test.
