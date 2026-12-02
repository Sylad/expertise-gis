# Montée de version — MapLibre GL JS 5.24.1 → 6.19.0 : worker ESM, `.mjs` sous nginx, `map.transform` retiré, attributions filtrées

Fiche de montée de version, tirée de la montée faite le 2026-11-26 sur une application Angular 19
(globe MapLibre en projection sphère, couche WebGL personnalisée, popups, attributions) servie par
nginx:alpine. Rien de propre à l'application : chaque point vaut pour tout projet qui monte de
MapLibre 5 à 6. Natures de source entre crochets : [mesure du 2026-11-26] = joué pendant la
montée (compilation, tests, build, image nginx, navigateur avec GPU) ; [notes de travail] =
constaté et noté pendant la montée sans que la note dise comment ; [déduction] = ni lu ni joué.

| | |
|---|---|
| Bibliothèque | `maplibre-gl` (MapLibre GL JS) |
| Départ → arrivée | 5.24.1 → 6.19.0 (style-spec embarqué 26.11.0) |
| Motif | Faille **critique** GHSA-jrc7-96c5-q579 : contournement du filtre XSS `DOM.sanitize()`. Vulnérable ≤ 6.4.0, corrigée en **6.4.1**. Aucune version 5.x corrigée : la montée majeure est obligatoire. |
| Durée | Une demi-journée, dont la moitié en vérification dans un vrai navigateur (WebGL). |
| `npm audit --omit=dev` | avant : 1 critique, 4 hautes, 4 modérées (9) ; après : 0 critique, 4 hautes, 4 modérées (8) — les restes sont Angular, sans lien avec MapLibre. Toutes dépendances : 66 → 65 (critiques 6 → 5). |

## Symptôme
1. `tsc` : `Module '"maplibre-gl"' has no default export` ; au build,
   `maplibregl.Map is not a constructor`. [mesure du 2026-11-26]
2. Carte vide, aucune tuile ; en console, échec de chargement du worker `maplibre-gl-worker.mjs`
   (le fichier n'existe pas dans le build : constaté par son absence du dossier `dist`).
   [mesure du 2026-11-26]
3. Symptôme attendu, corrigé avant d'être vu en production : le worker est servi (200) en
   `application/octet-stream` et le navigateur refuse de lancer un script module de ce type.
   [déduction, tirée du `mime.types` de nginx]
4. `tsc` : `Property 'transform' does not exist on type 'Map'` ; à l'exécution, `undefined`.
   [mesure du 2026-11-26]
5. `tsc` refuse, dans `get/setPaintProperty` et `get/setLayoutProperty`, un nom de propriété
   `string` ou une valeur `unknown`. [mesure du 2026-11-26]
6. Test Vitest : `TypeError: Cannot redefine property: addProtocol` sur un `vi.spyOn` d'une
   fonction exportée du module. [mesure du 2026-11-26]
7. Une mention de source disparaît du bandeau d'attribution, sans erreur : un `style=`, un
   `data-*`, un `<svg>` ou un lien `javascript:` sont retirés en silence, sous-arbre compris.
   [notes de travail]

## Cause
1. La 6.x est distribuée en module ES sans `default`. [notes de travail]
2. En 6.x le worker est un **module ES séparé**, chargé à l'URL
   `new URL('maplibre-gl-worker.mjs', import.meta.url)`. Un empaqueteur (esbuild d'Angular, Vite
   en mode lib…) ne copie pas ce fichier et réécrit `import.meta.url`. [notes de travail]
3. Le `mime.types` fourni avec nginx (vérifié sur nginx:alpine 1.31.5) ne connaît pas l'extension
   `.mjs` ; un worker module exige un type JavaScript. [mesure du 2026-11-26]
4. L'objet interne `transform` (et donc `transform.isLocationOccluded`, utilisé pour savoir si un
   point est sur la face cachée du globe) n'est plus exposé en 6.0. [notes de travail]
5. Signatures resserrées sur les clés et valeurs du style-spec. [notes de travail]
6. Un espace de noms ESM est figé : on ne peut plus remplacer une de ses fonctions après coup.
   [notes de travail]
7. `DOM.sanitize` (le filtre corrigé par GHSA-jrc7-96c5-q579) ne filtre **que les attributions** :
   `AttributionControl`, son option `customAttribution` et le champ `attribution` des sources.
   Depuis la 6.11.1, c'est une **liste blanche** ; tout le reste est retiré. Balises :
   `a abbr b bdi bdo br cite code del div em i img ins kbd li mark ol p q s samp small span strong sub sup time u ul var wbr` ;
   attributs : `alt class datetime dir height href hreflang lang referrerpolicy rel role src target title translate type width`,
   plus `aria-*` ; protocoles d'URL : `http`, `https`, `mailto`. À l'inverse, **`Popup.setHTML` ne
   filtre rien**, en 5.24 comme en 6.19 : c'est un `innerHTML` direct. [notes de travail]

## Détection
1. Compilation TypeScript (`tsc -p tsconfig.app.json`). [mesure du 2026-11-26]
2. Uniquement dans un navigateur, sur le build de production (les tests unitaires ne créent pas
   de worker) ; avant cela, présence de `maplibre-gl-worker.mjs` à la racine du build.
   [mesure du 2026-11-26]
3. `curl -sI …/maplibre-gl-worker.mjs` → `Content-Type`, sur l'image nginx réelle, pas sur un
   serveur de dev (qui, lui, connaît `.mjs`). [notes de travail]
4. Compilation TypeScript. [mesure du 2026-11-26]
5. Compilation TypeScript. [mesure du 2026-11-26]
6. Suite de tests unitaires. [mesure du 2026-11-26]
7. Un test qui lit la liste blanche dans le paquet installé (constantes `ALLOWED_TAGS` /
   `ALLOWED_ATTRIBUTES` de `dist/maplibre-gl-dev.mjs`) et contrôle chaque fragment d'attribution
   du projet ; pour les popups, inventaire de la provenance des chaînes passées à `setHTML`.
   [notes de travail]
8. Méthode d'ensemble conseillée, dans cet ordre : `tsc` et tests unitaires (points 1, 4, 5, 6) ;
   build de production, puis présence du worker à la racine du build (point 2) ; type MIME et cache
   du `.mjs` sur l'image du serveur web réelle (point 3) ; dans un **vrai navigateur avec GPU** (le
   Chromium sans tête n'a souvent pas WebGL) : worker chargé et démarré, projection globe, face
   cachée (centre visible, antipode caché) avant et après rotation, une couche raster WMS, la
   couche WebGL personnalisée animée (deux images successives différentes), une popup au clic, la
   légende, aucune erreur en console, à largeur bureau et téléphone. La performance se mesure dans
   un navigateur réel avec écran, jamais en sans-tête. [mesure du 2026-11-26]
9. Non-régressions constatées, à ne pas chercher [mesure du 2026-11-26] :
   - **WebGL1 retiré** : sans effet si les shaders des couches personnalisées sont déjà en
     `#version 300 es` (WebGL 2). [mesure du 2026-11-26]
   - **Couches personnalisées** : `CustomLayerInterface.render(gl, { defaultProjectionData })` garde
     les mêmes champs (`mainMatrix`, `fallbackMatrix`, `tileMercatorCoords`, `clippingPlane`,
     `projectionTransition`) ; des particules de vent en WebGL sur le globe fonctionnent sans
     changement. [mesure du 2026-11-26]
   - **`getStyle().layers` n'inclut pas les couches `custom`**, en 5.24 comme en 6.x : ce n'est pas
     une régression. [notes de travail]
   - **Popups** : même DOM (bouton × créé dans `.maplibregl-popup-content`), même absence de
     filtrage. [notes de travail]
   - **Attributions** : sans effet si elles n'emploient que des balises et attributs de la liste
     blanche (point 7). [notes de travail]

## Geste
1. `import * as maplibregl from 'maplibre-gl'` (et `import type { … }` pour les types), dans le
   code et dans les tests. [mesure du 2026-11-26]
2. Copier `node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs` à la racine du build (Angular : un
   `assets` glob dans `angular.json`) et appeler, **avant** le premier `new Map`,
   `maplibregl.setWorkerUrl(new URL('maplibre-gl-worker.mjs?v=' + maplibregl.getVersion(), document.baseURI).href)`.
   Le `?v=` version force le rechargement à chaque montée. [mesure du 2026-11-26]
3. `location ~* \.mjs$ { types { text/javascript mjs; } add_header Cache-Control "no-cache"; try_files $uri =404; }`
   (adapter `try_files` à la politique de cache du site) et un test automatique du type et de
   l'en-tête de cache. [notes de travail]
4. Dériver l'occultation de l'API publique par **aller-retour** : `p = map.project(lngLat)` puis
   `q = map.unproject(p)` ; si `q` n'est pas fini ou si la corde 3D entre `lngLat` et `q` sur la
   sphère unité dépasse ~1e-4, le point est caché (MapLibre renvoie pour un point caché un point
   écran qui se déprojette ailleurs). Comparer des vecteurs 3D évite les faux positifs à
   l'antiméridien et au pôle. Vérifié contre le plan de coupe du globe de la 6.x
   (`clippingPlane · [sin λ cos φ, sin φ, cos λ cos φ, 1] < 0`) sur six vues dont inclinaison, cap
   et pôle : même verdict partout. Piège : mesurer pendant que la vue initiale est encore en
   Mercator donne de faux écarts ; attendre la projection globe et la vue voulue.
   [mesure du 2026-11-26]
5. Pour du code générique qui manipule des propriétés par nom, un cast local (`prop as never`) ;
   pour du code spécifique, typer avec les types du style-spec. [mesure du 2026-11-26]
6. `vi.mock('maplibre-gl', async (orig) => ({ ...(await orig()), addProtocol: vi.fn() }))`, puis
   `vi.mocked(maplibregl.addProtocol)` dans le test. [mesure du 2026-11-26]
7. N'employer dans les attributions que des balises, attributs et protocoles de la liste blanche,
   gardé par le test de la détection 7 ; échapper soi-même toute valeur venue des données passée à
   `Popup.setHTML`, montée ou pas. [notes de travail]

## Versions concernées
MapLibre GL JS 5.24.1 (vécu, départ) → MapLibre GL JS 6.19.0 (vécu, arrivée ; style-spec embarqué
26.11.0), sous Angular 19, servi par nginx:alpine 1.31.5. Faille GHSA-jrc7-96c5-q579 : vulnérable
≤ 6.4.0, corrigée en 6.4.1, aucune 5.x corrigée. Liste blanche des attributions : depuis 6.11.1.
Versions 6.0 à 6.18 : non vérifié.

## Source
- Vécu 2026-11-26 : montée MapLibre GL JS 5.24.1 → 6.19.0 d'une application Angular 19 (globe en
  projection sphère, couche WebGL personnalisée, popups, attributions) servie par nginx:alpine
  1.31.5, faite et livrée le jour même ; vérification dans un vrai navigateur avec GPU.
- Avis de sécurité GHSA-jrc7-96c5-q579 (motif de la montée) :
  https://github.com/advisories/GHSA-jrc7-96c5-q579

## Statut
prouvé — vécu sur 6.19.0 : compilation, tests, build et navigateur avec GPU joués pendant la
montée ; seul le symptôme 3 est déduit (sa cause, le `mime.types` sans `.mjs`, est vérifiée).
