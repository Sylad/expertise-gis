# Montée de version — MapLibre GL JS 5.24.1 → 6.19.0

> Fiche générique (format expertise-gis), tirée de la montée faite le 26-11-2026 sur une application Angular 19
> (globe MapLibre en projection sphère, couche WebGL personnalisée, popups, attributions) servie par nginx:alpine.
> Rien de propre à l'application : chaque point vaut pour tout projet qui monte de MapLibre 5 à 6.

| | |
|---|---|
| Bibliothèque | `maplibre-gl` (MapLibre GL JS) |
| Départ → arrivée | 5.24.1 → 6.19.0 (style-spec embarqué 26.11.0) |
| Motif | Faille **critique** GHSA-jrc7-96c5-q579 : contournement du filtre XSS `DOM.sanitize()`. Vulnérable ≤ 6.4.0, corrigée en **6.4.1**. Aucune version 5.x corrigée : la montée majeure est obligatoire. |
| Durée | Une demi-journée, dont la moitié en vérification dans un vrai navigateur (WebGL). |
| `npm audit --omit=dev` | avant : 1 critique, 4 hautes, 4 modérées (9) ; après : 0 critique, 4 hautes, 4 modérées (8) — les restes sont Angular, sans lien avec MapLibre. Toutes dépendances : 66 → 65 (critiques 6 → 5). |

## Ce que la faille touche vraiment

`DOM.sanitize` ne filtre **que les attributions** : `AttributionControl`, son option `customAttribution` et le champ
`attribution` des sources. **`Popup.setHTML` ne filtre rien**, en 5.24 comme en 6.19 : c'est un `innerHTML` direct.
Une application qui met des valeurs venues des données dans ses popups doit les échapper elle-même, montée ou pas.
Inventaire à faire avant la montée : d'où viennent les chaînes passées à `setHTML` et aux attributions.

Depuis la 6.11.1, le filtre des attributions est une **liste blanche** :

- balises : `a abbr b bdi bdo br cite code del div em i img ins kbd li mark ol p q s samp small span strong sub sup time u ul var wbr` ;
- attributs : `alt class datetime dir height href hreflang lang referrerpolicy rel role src target title translate type width`, plus `aria-*` ;
- protocoles d'URL : `http`, `https`, `mailto`.

Tout le reste est retiré **en silence**, sous-arbre compris : un `style=`, un `data-*`, un `<svg>` ou un lien
`javascript:` disparaissent du bandeau sans erreur. Une mention de source peut ainsi s'effacer.

## Régressions rencontrées

### 1. Plus d'export par défaut (paquet ESM seul)

- **Symptôme** : `tsc` : `Module '"maplibre-gl"' has no default export` ; au build, `maplibregl.Map is not a constructor`.
- **Cause** : la 6.x est distribuée en module ES sans `default`.
- **Détection** : compilation TypeScript (`tsc -p tsconfig.app.json`).
- **Correction** : `import * as maplibregl from 'maplibre-gl'` (et `import type { … }` pour les types), dans le code et dans les tests.

### 2. Worker introuvable une fois l'application empaquetée

- **Symptôme** : carte vide, aucune tuile ; en console, échec de chargement du worker `maplibre-gl-worker.mjs`
  (le fichier n'existe pas dans le build : constaté par son absence du dossier `dist`).
- **Cause** : en 6.x le worker est un **module ES séparé**, chargé à l'URL `new URL('maplibre-gl-worker.mjs', import.meta.url)`.
  Un empaqueteur (esbuild d'Angular, Vite en mode lib…) ne copie pas ce fichier et réécrit `import.meta.url`.
- **Détection** : uniquement dans un navigateur, sur le build de production (les tests unitaires ne créent pas de worker).
- **Correction** : copier `node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs` à la racine du build (Angular : un
  `assets` glob dans `angular.json`) et appeler, **avant** le premier `new Map`,
  `maplibregl.setWorkerUrl(new URL('maplibre-gl-worker.mjs?v=' + maplibregl.getVersion(), document.baseURI).href)`.
  Le `?v=` version force le rechargement à chaque montée.

### 3. `.mjs` servi en `application/octet-stream` par nginx

- **Symptôme attendu** (déduit du `mime.types`, corrigé avant d'être vu en production) : le worker est servi (200)
  en `application/octet-stream` et le navigateur refuse de lancer un script module de ce type.
- **Cause** : le `mime.types` fourni avec nginx (vérifié sur nginx:alpine 1.31.5) ne connaît pas l'extension `.mjs`.
  Un worker module exige un type JavaScript.
- **Détection** : `curl -sI …/maplibre-gl-worker.mjs` → `Content-Type`, sur l'image nginx réelle, pas sur un serveur de dev
  (qui, lui, connaît `.mjs`).
- **Correction** : `location ~* \.mjs$ { types { text/javascript mjs; } add_header Cache-Control "no-cache"; try_files $uri =404; }`
  (adapter `try_files` à la politique de cache du site) et un test automatique du type et de l'en-tête de cache.

### 4. `map.transform` retiré

- **Symptôme** : `tsc` : `Property 'transform' does not exist on type 'Map'` ; à l'exécution, `undefined`.
- **Cause** : l'objet interne `transform` (et donc `transform.isLocationOccluded`, utilisé pour savoir si un point est
  sur la face cachée du globe) n'est plus exposé en 6.0.
- **Détection** : compilation TypeScript.
- **Correction** : dériver l'occultation de l'API publique par **aller-retour** : `p = map.project(lngLat)` puis
  `q = map.unproject(p)` ; si `q` n'est pas fini ou si la corde 3D entre `lngLat` et `q` sur la sphère unité dépasse
  ~1e-4, le point est caché (MapLibre renvoie pour un point caché un point écran qui se déprojette ailleurs). Comparer
  des vecteurs 3D évite les faux positifs à l'antiméridien et au pôle. Vérifié contre le plan de coupe du globe de la
  6.x (`clippingPlane · [sin λ cos φ, sin φ, cos λ cos φ, 1] < 0`) sur six vues dont inclinaison, cap et pôle : même
  verdict partout. Piège : mesurer pendant que la vue initiale est encore en Mercator donne de faux écarts ; attendre
  la projection globe et la vue voulue.

### 5. `get/setPaintProperty` et `get/setLayoutProperty` typés plus strictement

- **Symptôme** : `tsc` refuse un nom de propriété `string` ou une valeur `unknown`.
- **Cause** : signatures resserrées sur les clés et valeurs du style-spec.
- **Détection** : compilation TypeScript.
- **Correction** : pour du code générique qui manipule des propriétés par nom, un cast local (`prop as never`) ; pour
  du code spécifique, typer avec les types du style-spec.

### 6. `vi.spyOn` impossible sur une fonction exportée du module

- **Symptôme** : test Vitest : `TypeError: Cannot redefine property: addProtocol`.
- **Cause** : un espace de noms ESM est figé ; on ne peut plus remplacer une de ses fonctions après coup.
- **Détection** : suite de tests unitaires.
- **Correction** : `vi.mock('maplibre-gl', async (orig) => ({ ...(await orig()), addProtocol: vi.fn() }))`, puis
  `vi.mocked(maplibregl.addProtocol)` dans le test.

## Non-régressions constatées (à ne pas chercher)

- **WebGL1 retiré** : sans effet si les shaders des couches personnalisées sont déjà en `#version 300 es` (WebGL 2).
- **Couches personnalisées** : `CustomLayerInterface.render(gl, { defaultProjectionData })` garde les mêmes champs
  (`mainMatrix`, `fallbackMatrix`, `tileMercatorCoords`, `clippingPlane`, `projectionTransition`) ; des particules
  de vent en WebGL sur le globe fonctionnent sans changement.
- **`getStyle().layers` n'inclut pas les couches `custom`**, en 5.24 comme en 6.x : ce n'est pas une régression.
- **Popups** : même DOM (bouton × créé dans `.maplibregl-popup-content`), même absence de filtrage.
- **Attributions** : sans effet si elles n'emploient que des balises et attributs de la liste blanche ; à vérifier
  par un test qui lit la liste dans le paquet installé (constantes `ALLOWED_TAGS` / `ALLOWED_ATTRIBUTES` de
  `dist/maplibre-gl-dev.mjs`) et contrôle chaque fragment d'attribution du projet.

## Méthode de vérification conseillée

1. `tsc` et tests unitaires (points 1, 4, 5, 6).
2. Build de production, puis présence du worker à la racine du build (point 2).
3. Type MIME et cache du `.mjs` sur l'image du serveur web réelle (point 3).
4. Dans un **vrai navigateur avec GPU** (le Chromium sans tête n'a souvent pas WebGL) : worker chargé et démarré,
   projection globe, face cachée (centre visible, antipode caché) avant et après rotation, une couche raster WMS,
   la couche WebGL personnalisée animée (deux images successives différentes), une popup au clic, la légende,
   aucune erreur en console, à largeur bureau et téléphone.
5. La performance se mesure dans un navigateur réel avec écran, jamais en sans-tête.
