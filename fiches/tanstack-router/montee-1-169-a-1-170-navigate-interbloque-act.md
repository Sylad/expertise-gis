# TanStack Router 1.169 → 1.170 : `await router.navigate()` dans `act` interbloque les tests (délai de 5 s, échecs en cascade)

Fiche de montée de version. Bibliothèque : TanStack Router (`@tanstack/react-router`), de 1.169
à 1.170+, montée par un `npm update` pendant la montée Node 20 → 24 d'un front React 18 + Vite 6
+ Vitest 4 (voir [montee-node-20-a-24-npm-update-edgesout](../nodejs/montee-node-20-a-24-npm-update-edgesout.md)).
Natures de source entre crochets : [mesure du 2026-11-29] = joué pendant la montée ;
[lecture du code] = code des deux versions lu pendant la montée ; [notes de travail] = noté
pendant la montée sans que la note dise comment.

## Symptôme
1. Après `npm update` (TanStack Router 1.169 → 1.170+), un test Vitest qui fait
   `await act(async () => { await router.navigate(...) })` dépasse son délai de 5 s ; les tests
   suivants du fichier ne trouvent plus le contenu rendu (échecs en cascade).
   [mesure du 2026-11-29]

## Cause
1. Depuis 1.170, `router.navigate()` ne se résout qu'une fois la nouvelle page rendue (accusé du
   Transitioner) ; `act` retient ce rendu jusqu'à la sortie de son bloc : interblocage. Dans le
   navigateur, aucun effet. [mesure du 2026-11-29] [lecture du code des deux versions]

## Détection
1. La CI le voit ; une porte locale jouée sur des `node_modules` non réinstallés depuis le
   nouveau verrou ne le voit pas (`npm ci` avant les tests). [notes de travail]

## Geste
1. Lancer la navigation dans `act`, attendre sa promesse hors de `act`
   (`let p; await act(async () => { p = router.navigate(...) }); await p;`) ; assertions
   inchangées. [notes de travail]

## Versions concernées
TanStack Router 1.169 (sans le défaut) → 1.170+ (vécu), sous React 18 et Vitest 4. Versions
suivantes : non vérifié.

## Source
- Vécu 2026-11-29 : `npm update` d'un front React 18 + Vite 6 + Vitest 4 pendant une montée
  Node 20 → 24 ; code de TanStack Router lu dans les deux versions.
- Code source de TanStack Router : https://github.com/TanStack/router

## Statut
prouvé
