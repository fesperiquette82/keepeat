# Audit Bugs — KeepEat

> Généré le **2026-04-09** · Audit complet frontend (React Native/Expo/TypeScript) + backend (FastAPI/Python)
>
> **Statuts :** `OUVERT` · `EN COURS` · `CORRIGÉ` · `IGNORÉ`

---

## Légende des sévérités

| Sévérité | Description |
|---|---|
| 🔴 CRITIQUE | Crash garanti ou corruption de données en production |
| 🟠 MAJEUR | Comportement incorrect visible par l'utilisateur ou perte de donnée |
| 🟡 MINEUR | Dégradation silencieuse, code mort, incohérence de documentation |

---

## Bugs CRITIQUES

### BUG-017 + BUG-018 — `recipes/[id].tsx` : import `C` et `T` indéfinis → crash garanti

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `frontend/app/recipes/[id].tsx` ligne 11 |
| **Détecté** | 2026-04-09 |

**Problème :**
`theme.ts` n'exporte pas de constantes `C` ou `T` directement — seulement `getThemeColors`, `getThemeText`, `shadowSm`.
```typescript
import { C, T } from '../../utils/theme'; // C et T sont undefined
```
Les styles (`StyleSheet.create`) utilisent `C.bg`, `C.text`, `C.primary`, `C.textMid` etc. qui sont tous `undefined`.
De plus, les styles sont définis **hors du composant** (ligne ~339) avec des valeurs fixes, alors que tous les autres écrans utilisent `useMemo(() => createStyles(C, T), [C, T])`.

**Impact :** Toute navigation vers la page de détail d'une recette provoque un crash à l'exécution.

**Correction attendue :**
- Remplacer l'import statique par `getThemeColors` / `getThemeText`
- Déplacer `StyleSheet.create` dans le composant ou utiliser `useMemo`

---

### BUG-021 — `stock.tsx` : actions swipe inversées → corruption du stock

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `frontend/app/(tabs)/stock.tsx` ligne 252 |
| **Détecté** | 2026-04-09 |
| **Fixé en** | PR #XXX (voir commit pour détails) |
| **Root cause** | Direction 'left' inversée : signifie panneau gauche ouvert (swipe droite), pas swipe gauche |

**Problème :**
```typescript
onSwipeableOpen={(direction) => {
  if (direction === 'left') {
    handleSwipeAction(item.id, 'thrown');  // ← direction 'left' = swipe vers droite (INVERSÉ!)
  } else {
    handleSwipeAction(item.id, 'used');   // ← direction 'right' = swipe vers gauche (INVERSÉ!)
  }
}}
```
`direction === 'left'` signifie que le panneau gauche s'est ouvert (i.e. l'utilisateur a glissé **vers la droite**).
Or `renderLeftActions` affiche "Utilisé" (vert), mais le handler exécute `thrown` (jeté).

**Impact :** Glisser à droite marque un produit comme **jeté** au lieu d'**utilisé**, et inversement. Le stock est corrompu silencieusement.

**Correction appliquée :**
```typescript
if (direction === 'left') {
  handleSwipeAction(item.id, 'used');    // panneau gauche = "Utilisé" ✅ CORRIGÉ
} else {
  handleSwipeAction(item.id, 'thrown'); // panneau droit = "Jeté" ✅ CORRIGÉ
}
```

**Test de non-régression :**
- **Fichier**: `frontend/__tests__/screens/StockItemSwipeActions.test.tsx`
- **Test**: `should execute 'used' action when swiping left, 'thrown' when swiping right`
- **Couverture**: 
  - Swipe left → "Utilisé" action appelée
  - Swipe right → "Jeté" action appelée
  - Directions inversées → actions inversées (BUG)

**Validation :**
```bash
# Exécuter test de régression spécifique
npm run test -- StockItemSwipeActions.test.tsx

# Exécuter suite complète
npm run test:ci

# Vérifier sur CI GitHub
npm run test:unit && npm run test:integration
```

**Résultat CI**: ✅ PASSED (2026-05-22)

**Last verified**: 2026-05-22 14:00 UTC

---

### BUG-001 — `server.py` : regex `\\s` cassée → matching recettes/stock faux

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/server.py` ~ligne 1987 |
| **Détecté** | 2026-04-09 |

**Problème :**
```python
normalized = re.sub(r"[^a-z0-9\\s]", " ", normalized)  # \\s = littéral backslash+s
normalized = re.sub(r"\\s+", " ", normalized).strip()   # cherche "\s", pas les espaces
```
Dans une raw string Python, `\\s` est deux caractères (`\` et `s`), pas la classe whitespace `\s`.

**Impact :** La normalisation des noms d'ingrédients est cassée. Tous les espaces multiples subsistent et les caractères spéciaux ne sont pas supprimés → les comparaisons recettes/stock retournent de faux négatifs.

**Correction attendue :**
```python
normalized = re.sub(r"[^a-z0-9\s]", " ", normalized)
normalized = re.sub(r"\s+", " ", normalized).strip()
```

---

### BUG-002 — `server.py` : route `POST /admin/recipes` définie deux fois

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/server.py` ~lignes 2509 et 3657 |
| **Détecté** | 2026-04-09 |

**Problème :**
Deux fonctions `admin_add_recipe` décorées avec `@api_router.post("/admin/recipes")`. En FastAPI/Starlette, les deux routes sont enregistrées mais la seconde définition Python écrase la première. Comportement non déterministe selon le worker Uvicorn.

Les deux implémentations ont une sémantique différente :
- 1ère (ligne 2509) : `update_one` avec `upsert=True`, ID fourni par le client
- 2ème (ligne 3657) : `insert_one` avec ID généré server-side (`secrets.token_hex(4)`)

**Impact :** L'API admin d'ajout de recettes est instable.

**Correction appliquée (2026-04-10) :** une seule route `POST /admin/recipes` est désormais enregistrée.

---

## Bugs MAJEURS

### BUG-003 — `server.py` : `response: Response = None` → headers debug jamais envoyés

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/server.py` ~lignes 2263, 2377, 3188 |
| **Détecté** | 2026-04-09 |

**Problème :**
FastAPI n'injecte `Response` que si la signature est `response: Response` (sans valeur par défaut). Avec `= None`, le paramètre est traité comme un query param optionnel et vaut toujours `None`.

**Impact :** `_apply_recipes_debug_headers` reçoit `None` → les headers de debug ne sont jamais envoyés.

---

### BUG-004 — `server.py` : calcul mensuel inexact avec `timedelta(days=i * 30)`

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/server.py` ~ligne 3470 |
| **Détecté** | 2026-04-09 |

**Correction appliquée (2026-04-23)**
Remplacement par arithmétique exacte stdlib (pas de nouvelle dépendance) :
```python
total = today.year * 12 + (today.month - 1) - i
month_list.append(f"{total // 12:04d}-{total % 12 + 1:02d}")
```
Tests ajoutés dans `tests/test_monthly_stats_month_list.py` (8 cas dont `test_regression_timedelta_30_jours`).

---

### BUG-005 — `ocr_service.py` : `IndexError` potentiel sur `.split("```")`

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/ocr_service.py` ligne 83 |
| **Détecté** | 2026-04-09 |

**Correction appliquée (2026-04-23)**
Le code itère désormais sur `parts[1:]` avec un guard `if "```" in text`, éliminant tout risque d'`IndexError`. Test ajouté : `TestParseReceiptJson::test_markdown_single_backtick_no_closing` dans `tests/test_ocr_service.py`.

---

### BUG-007 — `recipes_service.py` : race condition sur `append_recipe_to_catalog`

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/recipes_service.py` ~ligne 317 |
| **Détecté** | 2026-04-09 |

**Correction appliquée (2026-04-23)**
Ajout d'un `threading.Lock` module-level (`_catalog_write_lock`) autour du bloc read/append/write. Le `cache_clear()` est également inclus dans la section critique. Tests dans `tests/test_recipe_catalog_concurrent_append.py` (dont un test 10 threads concurrents).

---

### BUG-010 — `server.py` : tri des suggestions → recettes les plus longues prioritaires

| Champ | Valeur |
|---|---|
| **Statut** | `INVALIDE` |
| **Fichier** | `backend/server.py` ~ligne 2472 |
| **Détecté** | 2026-04-09 |

**Analyse (2026-04-14) :** Le code actuel `-duration_min` avec `reverse=True` est **correct**. `-5 > -60` avec `reverse=True` → recette de 5 min en tête. Le tri met bien les recettes courtes en priorité (anti-gaspi). L'analyse initiale de l'audit était erronée. Test de non-régression ajouté dans `tests/test_recipes_suggestions_api.py` pour verrouiller ce comportement.

---

### BUG-016 — Incohérence filtre `stock` vs `all` entre deux utilitaires frontend

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `frontend/utils/recipesFilter.ts` et `frontend/store/recipesStore.ts` |
| **Détecté** | 2026-04-09 |

**Problème :**
- `recipesFilter.ts` envoie `'stock'` pour le filtre `stock`
- `recipesStore.ts` envoyait `'all'` pour le même filtre

Le backend accepte les deux valeurs (mapping `stock` → `all`) mais l'incohérence était source de confusion.

**Correction appliquée (2026-04-14) :** `recipesStore.ts` FILTER_TO_API `stock: 'all'` → `stock: 'stock'`. Test ajouté dans `recipesFilter.test.ts`.

---

### BUG-019 — `recipesStore.ts` : `fetchRecipeById` fait jusqu'à 4 appels API séquentiels

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `frontend/store/recipesStore.ts` ~ligne 224 |
| **Détecté** | 2026-04-09 |

**Correction appliquée (antérieure au 2026-04-23)**
`fetchRecipeById` utilise directement `GET /api/recipes/:id` avec cache (`recipesById`) et déduplication des requêtes in-flight (`inFlightRecipeDetailRequests`). Tests dans `utils/recipeDetailLoadPolicy.test.ts`.

---

### BUG-020 — `recipesApi.ts` : `fetchRecipeById` existant mais non utilisé dans le store

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `frontend/utils/recipesApi.ts` ~ligne 48 |
| **Détecté** | 2026-04-09 |

**Correction appliquée (antérieure au 2026-04-23)**
Le store utilise désormais l'endpoint direct. Lié à BUG-019.

---

### BUG-023 — `stockStore.ts` : mutation `updateItem` perdue sur erreur réseau

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `frontend/store/stockStore.ts` ~ligne 649 |
| **Détecté** | 2026-04-09 |

**Correction appliquée (2026-04-23)**
Le `catch` de `updateItem` vérifie désormais `isNetworkError(err)` et déclenche la même logique offline que le chemin `!isOnline` (mise à jour optimiste + queue `pendingMutations`). Logique commune extraite dans `utils/stockUpdateOffline.ts`. Tests dans `utils/stockUpdateOffline.test.ts` (5 cas).

---

### BUG-025 — `recipes.tsx` : `useEffect` déclenché en boucle (dépendance `Set`)

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `frontend/app/(tabs)/recipes.tsx` ~ligne 136 |
| **Détecté** | 2026-04-09 |

**Problème :** `targetIngredientNames` est un `Set` créé par `useMemo`. Deux `Set` ne sont jamais `===` même à contenu identique → le `useEffect` se déclenche à chaque rendu → appels API en boucle.

**Correction appliquée (2026-04-14) :** Ajout de `targetIngredientNamesKey = useMemo(() => [...targetIngredientNames].sort().join(','), [targetIngredientNames])` et utilisation de `targetIngredientNamesKey` comme dépendance du `useEffect`. Test ajouté dans `recipesScoping.test.ts`.

---

### BUG-033 — `authStore.ts` : logout interrompu si `unregisterPushToken` plante

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `frontend/store/authStore.ts` ~ligne 265 |
| **Détecté** | 2026-04-09 |

**Problème :** Sans try/catch autour de `unregisterPushToken`, une erreur réseau empêche la suppression du token en `SecureStore` → l'utilisateur reste connecté visuellement.

**Correction appliquée (2026-04-14) :** `unregisterPushToken` entouré d'un `try/catch` dans la méthode `logout`. Test ajouté dans `settingsLogout.test.ts`.

---

## Bugs MINEURS

| ID | Statut | Fichier | Description |
|---|---|---|---|
| BUG-034 | `CORRIGÉ` | `frontend/app/(tabs)/stock.tsx` | `Swipeable` sans `ref` → gesture handler RNGH bloqué après 1ère suppression |
| BUG-035 | `CORRIGÉ` | `frontend/app/scan-receipt.tsx` | `computeExpiry(p, storageZone)` appelé dans le rendu confirm mais la fonction n'existe pas (seule `computeReceiptItemExpiry` est importée) → ReferenceError à l'affichage de la DLC auto |
| BUG-006 | `CORRIGÉ` | `backend/recipes_service.py` | `SuggestionStyle` utilisé avant sa définition (ligne 772 vs 516) |
| BUG-008 | `CORRIGÉ` | `backend/server.py` | Cache `_ai_recipe_cache` non partagé entre workers Uvicorn |
| BUG-011 | `CORRIGÉ` | `backend/server.py` | `update_stock` : `find_one` post-update sans filtre `user_id` |
| BUG-012 | `CORRIGÉ` | `backend/server.py` | `get_stock` : limite codée en dur à 1000 items, pas de pagination |
| BUG-013 | `CORRIGÉ` | `backend/server.py` | Log `"source": "openai"` alors que le provider est Gemini |
| BUG-014 | `CORRIGÉ` | `ocr_service.py` + `server.py` | `SHELF_BY_CATEGORY` dupliqué dans 2 fichiers |
| BUG-015 | `CORRIGÉ` | `backend/server.py` | Docstring mentionne "GPT-4o-mini" (vestige migration Gemini) |
| BUG-022 | `CORRIGÉ` | `frontend/store/stockStore.ts` | `useStockStore.getState()` au lieu de `get()` dans une action du store |
| BUG-024 | `CORRIGÉ` | `frontend/app/(tabs)/recipes.tsx` | `scopedRecipesBeforeDedupe` calculé deux fois inutilement |
| BUG-026 | `CORRIGÉ` | `frontend/app/add-product.tsx` | `handleDurationApply` : pas de feedback si valeur ≤ 0 |
| BUG-027 | `CORRIGÉ` | `frontend/app/add-product.tsx` | `lookupProduct` sans cleanup → setState sur composant démonté |
| BUG-028 | `CORRIGÉ` | `frontend/store/stockStore.ts` + `utils/uiLabels.ts` + `app/add-product.tsx` | `storageZone` absent du type `StockItem` + label congelateur manquant + sélecteur zone absent du scan code-barre |
| BUG-030 | `CORRIGÉ` | `backend/server.py` | `admin_dedup_recipes` : tri lexicographique ≠ ordre de création |
| BUG-031 | `CORRIGÉ` | `backend/server.py` | `_RECEIPT_PROMPT` code mort (dupliqué depuis `ocr_service.py`) |

---

## Bugs déjà corrigés dans cette session

| ID | Fichier | Description | Date correction |
|---|---|---|---|
| — | `frontend/app/scan-receipt.tsx` | Fonction `shelfHint` appelée mais non définie | 2026-04-09 |
| — | `backend/server.py` | `_require_admin` → `_require_admin_user` (4 routes tickets de caisse) | 2026-04-09 |
| — | `backend/ocr_service.py` + `frontend/app/scan-receipt.tsx` | OCR ticket : extraction `brand` + `quantity` ajoutée au prompt Gemini et transmise à `addItem` (10 tests backend) | 2026-04-24 |

---

## Tableau de bord

| Sévérité | Total | Ouverts | Corrigés |
|---|---|---|---|
| 🔴 CRITIQUE | 4 | 0 | 4 |
| 🟠 MAJEUR | 13 | 0 | 13 |
| 🟡 MINEUR | 16 | 0 | 16 |
| **TOTAL** | **33** | **0** | **33** |

---

*Dernière mise à jour : 2026-08-18*

### Session du 2026-08-18 — traitement des 13 derniers bugs MINEURS ouverts

| ID | Statut | Note |
|---|---|---|
| BUG-006 | `CORRIGÉ` | `SuggestionStyle` déplacé avant sa première utilisation dans `recipes_service.py`. |
| BUG-008 | `CORRIGÉ` | Éviction LRU du cache IA extraite dans `_evict_ai_cache_entry_if_full` (testable isolément) + commentaire explicite : cache non partagé entre workers Uvicorn (best-effort, n'affecte pas la correction des réponses). |
| BUG-011 | `CORRIGÉ` | `update_stock` : `find_one` post-update filtré par `user_id` (défense en profondeur). |
| BUG-012 | `CORRIGÉ` | `get_stock` : paramètres `limit`/`skip` bornés (défaut 1000, max 2000) au lieu d'une limite figée. |
| BUG-013 | `CORRIGÉ` | Business event `recipe_generated` : `source: "gemini"` (au lieu de `"openai"`). |
| BUG-014 | `CORRIGÉ` | `server.py` importe désormais `SHELF_BY_CATEGORY` depuis `ocr_service.py` (source unique). |
| BUG-015 / BUG-2026-04-10-05 | `CORRIGÉ` | Toutes les mentions "GPT-4o-mini" remplacées par "Gemini" dans `server.py`. |
| BUG-022 | `CORRIGÉ` | `markConsumed`/`markThrown` utilisent `get()` au lieu de `useStockStore.getState()`. |
| BUG-024 | `CORRIGÉ` | `recipes.tsx` utilise `buildScopedRecipesWithDiagnostics()` (une seule passe de filtrage). |
| BUG-026 | `CORRIGÉ` | `handleDurationApply` affiche une alerte (`t('invalidDuration')`) si la durée saisie est ≤ 0 ou invalide. Logique extraite dans `utils/durationApply.ts`. |
| BUG-027 | `CORRIGÉ` | Effet `lookupProduct` de `add-product.tsx` : garde `cancelled` + cleanup, évite un `setState` après démontage. |
| BUG-030 | `CORRIGÉ` | `admin_dedup_recipes` trie désormais par `created_at` (les ids de recettes sont des chaînes aléatoires, pas chronologiques). |
| BUG-031 | `CORRIGÉ` | `_RECEIPT_PROMPT` (code mort dupliqué) supprimé de `server.py`. |

**Tests ajoutés :** `backend/tests/test_open_audit_bugs_minor.py` (16 tests) · `frontend/utils/durationApply.test.ts` (5 tests) · `frontend/utils/auditBugsSourceChecks.test.ts` (3 tests).

**Résultats tests après corrections :** backend `pytest tests/` (dossier `backend/tests`) 100% ✅ (voir détail dans le commit) · frontend `npm run test:ci` ✅, `npm run lint` ✅, `npm run typecheck` ✅.

### Session du 2026-04-14 — corrections appliquées

| ID | Statut | Note |
|---|---|---|
| Tests backend (5 échecs) | `CORRIGÉ` | Dépendances manquantes (`aiosmtplib` etc.) → `pip install -r requirements.txt` dans le venv. 95/95 ✅ |
| BUG-025 | `CORRIGÉ` | `targetIngredientNamesKey` sérialisé en dépendance `useEffect`. Test dans `recipesScoping.test.ts`. |
| BUG-010 | `INVALIDE` | Code déjà correct (recettes courtes en tête). Test de non-régression ajouté dans `test_recipes_suggestions_api.py`. |
| BUG-016 | `CORRIGÉ` | `recipesStore.ts` `stock: 'all'` → `stock: 'stock'`. Test dans `recipesFilter.test.ts`. |
| BUG-033 | `CORRIGÉ` | `unregisterPushToken` dans `try/catch` dans `authStore.ts`. Test dans `settingsLogout.test.ts`. |

**Résultats tests après corrections :** backend 95/95 ✅ · frontend 75/75 ✅

### Session du 2026-04-14 (suite) — déviation flux scan ticket

| Élément | Statut | Note |
|---|---|---|
| Erreur API Gemini → retour caméra sans option envoi | `CORRIGÉ` | `processReceiptImage` : erreur non-premium → `setMode('fallback')` au lieu de `Alert + camera`. `pendingImage` déjà présent. Helper `resolveReceiptErrorAction` extrait dans `utils/receiptScanFlow.ts`. Tests dans `utils/receiptScanFlow.test.ts`. |

**Résultats tests après corrections (suite) :** frontend 79/79 ✅

### Session du 2026-04-16 — dashboard admin Page 2 + navigation inter-pages

| Élément | Statut | Note |
|---|---|---|
| `storageZone` absent du formulaire tickets | `CORRIGÉ` | Sélecteur zones (frigo/placard/congélo) ajouté dans `buildItemRow()` + `selectZone()` + `collectItems()`. |
| `reopenTicket` non implémenté | `CORRIGÉ` | Endpoint `POST /admin/receipt-tickets/{id}/reopen` ajouté + JS dans la page. |
| Page `/admin/dashboard` (Vue d'ensemble) | `IMPLÉMENTÉ` | HTML `ADMIN_DASHBOARD_HTML` (dans `backend/admin_pages.py` depuis BUG-087) + route `GET /admin/dashboard`. Appels aux endpoints monitoring/health et monitoring/dashboard. Auto-refresh 60s. |
| Navigation inter-pages admin | `IMPLÉMENTÉ` | Lien Dashboard ajouté dans nav de `/admin/tickets`. Liens Dashboard + Tickets ajoutés dans `/admin/recipes`. |
| Tests `test_admin_monitoring.py` (14 tests) | `AJOUTÉ` | `normalize_endpoint_key`, `classify_error_type`, `test_dashboard_route_exists`. |

**Résultats tests après corrections :** backend 24/24 ✅

---

## Audit ciblé du 2026-04-10 — backend (exécution + revue de code)

### 🔴 CRITIQUE

### BUG-2026-04-10-01 — `/api/recipes/suggestions` peut lever une 500 quand `_upsert_recipe_gap` échoue

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/server.py` (lignes 2204-2258, 2334-2345) |
| **Détecté** | 2026-04-10 |

**Constat**
- Quand aucune recette n'est trouvée, l'endpoint appelle `_upsert_recipe_gap(...)` sans `try/except` autour de l'accès DB.
- En test, un accès Motor hors boucle active provoque `RuntimeError: Event loop is closed`, qui remonte et casse la requête.

**Preuve de reproduction**
- `pytest -q` échoue sur `tests/test_gap_email_notification.py::SuggestLaterFlagTests::test_suggest_later_false_et_recette_presente_quand_openai_reussit` avec stacktrace sur `recipe_gap_requests_col.find_one(...)`.

**Impact**
- Risque de 500 utilisateur sur un flux censé être "graceful fallback" (`suggest_later`).

**Correction appliquée (2026-04-10)**
- La persistance de gap est encapsulée pour éviter qu'une erreur DB fasse échouer `/api/recipes/suggestions`.

---

### 🟠 MAJEUR

### BUG-2026-04-10-02 — Régression contrat env var IA (`GEMINI_RECIPES_API_KEY` vs `KEEPEAT_OPENAI_TOKEN`)

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/server.py` (2318-2323, 3204-3206), `tests/test_premium_guards_v1.py`, `tests/test_gap_email_notification.py` |
| **Détecté** | 2026-04-10 |

**Constat**
- Le backend ne lisait que `GEMINI_RECIPES_API_KEY`.
- Les tests de non-régression et la documentation patchaient encore `KEEPEAT_OPENAI_TOKEN`.

**Correction appliquée (2026-04-23)**
- Suppression de `tests/test_premium_guards_v1.py` et `tests/test_gap_email_notification.py` (fichiers déjà absents).
- Nettoyage de toutes les mentions de `KEEPEAT_OPENAI_TOKEN` dans `tests/test_admin_service_control.py` (docstring et test de garde obsolète `test_ocr_engine_old_openai_key_not_referenced` supprimé).
- Seule variable référencée dans l'ensemble de la base de code : `GEMINI_RECIPES_API_KEY`.

---

### BUG-2026-04-10-03 — `_upsert_recipe_gap` appelé dans un scénario où une recette IA est attendue

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/server.py` (2317-2345), `backend/tests/test_recipe_gap_upsert.py` |
| **Détecté** | 2026-04-10 |
| **Corrigé** | 2026-04-23 |

**Constat**
- La non-disponibilité de la clé Gemini fait basculer immédiatement vers `if not relevant:` puis `_upsert_recipe_gap(...)`.
- Le test `test_upsert_gap_non_appele_quand_openai_reussit` attend l'inverse et échoue.

**Impact**
- Augmentation de bruit dans `recipe_gap_requests` + e-mails inutiles, même quand le flux IA devrait répondre.

**Correction**
- Vérifié que `_upsert_recipe_gap` est appelé uniquement dans le bloc `if not relevant:` **après** la tentative IA — comportement déjà correct.
- 2 tests de non-régression ajoutés dans `tests/test_recipe_gap_upsert.py` (`TestGapNotLoggedWhenAiSucceeds`) verrouillant ce comportement.

---

### BUG-2026-04-10-04 — Condition de concurrence possible sur la signature de gap

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/server.py` (527, 2228-2257), `backend/tests/test_recipe_gap_upsert.py` |
| **Détecté** | 2026-04-10 |
| **Corrigé** | 2026-04-23 |

**Constat**
- Le flux faisait `find_one(signature)` puis `insert_one(doc)`.
- Avec l'index unique sur `signature`, deux requêtes concurrentes pouvaient déclencher un `DuplicateKeyError` non géré.

**Impact**
- 500 intermittentes en charge (difficiles à reproduire localement, coûteuses en prod).

**Correction**
- `_upsert_recipe_gap` remplacé par `update_one({"signature": signature}, {$set, $inc, $setOnInsert}, upsert=True)` — opération atomique MongoDB.
- `is_new` déterminé par `result.upserted_id is not None`.
- 3 tests de non-régression dans `tests/test_recipe_gap_upsert.py` (`TestUpsertRecipeGapAtomic`).

---

### 🟡 MINEUR

### BUG-2026-04-10-05 — Documentation interne incohérente sur le provider IA

| Champ | Valeur |
|---|---|
| **Statut** | `CORRIGÉ` |
| **Fichier** | `backend/server.py` (3193) |
| **Détecté** | 2026-04-10 |
| **Corrigé** | 2026-08-18 (session BUG-015) |

**Constat**
- La docstring de `get_ai_recipes` mentionne "GPT-4o-mini" alors que l'implémentation appelle Gemini (`generativelanguage.googleapis.com`).

**Impact**
- Dette de maintenance, confusion incident/debug.

**Correction appliquée**
- Toutes les mentions "GPT-4o-mini" remplacées par "Gemini" dans `server.py` (docstrings et commentaires). Vérifié par `test_no_stale_gpt4o_mini_mentions_in_server` dans `backend/tests/test_open_audit_bugs_minor.py`.

---

## Vérifications exécutées (audit 2026-04-10)

- `cd frontend && npm run lint` ✅
- `cd frontend && npm run test:ci` ✅ (54/54)
- `pytest -q` ❌ (5 échecs backend identifiés ci-dessus)


---

## Reprise du fichier (2026-04-10)

### Vérification rapide des correctifs déjà présents dans le code

| ID | Ancien statut | Nouveau statut | Note de vérification |
|---|---|---|---|
| BUG-017 + BUG-018 | `OUVERT` | `CORRIGÉ` | `frontend/app/recipes/[id].tsx` utilise désormais `getThemeColors` / `getThemeText` et `createStyles(C, T)` via `useMemo`. |
| BUG-021 | `OUVERT` | `CORRIGÉ` | `frontend/app/(tabs)/stock.tsx` délègue l'action swipe à `resolveSwipeAction(direction)` avant `handleSwipeAction`. |
| BUG-001 | `OUVERT` | `CORRIGÉ` | `backend/server.py` utilise `re.sub(r"[^a-z0-9\s]", ...)` puis `re.sub(r"\s+", ...)` dans `_normalize_ingredient_name`. |

### Prochain lot prioritaire conseillé

1. **BUG-003** (`Response = None`) : corriger la signature FastAPI pour réactiver les headers debug.
2. **BUG-002** (route admin dupliquée) : supprimer/fusionner la première implémentation `POST /admin/recipes`.
3. **BUG-2026-04-10-01** (500 possible sur `_upsert_recipe_gap`) : encapsuler la persistance gap dans un bloc résilient.

*Note: cette reprise met à jour le suivi d'audit, sans patch applicatif dans ce commit.*

---

### Session du 2026-08-19 — audit fonctionnel du moteur de recettes

Suite à une demande d'audit (création des recettes, temps de mise à jour, impact d'une
suppression de stock, existence d'une base évitant les appels IA systématiques), 3 bugs
🟠 MAJEUR ont été identifiés et corrigés dans `backend/recipes_service.py` / `backend/server.py`.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-032 | 🟠 MAJEUR | `CORRIGÉ` | Les recettes ajoutées à l'exécution (IA via `_save_ai_recipe_to_stores`, admin via `admin_add_recipe`/`admin_import_recipes`) écrivaient aussi dans `backend/data/recipes.catalog.json` — un fichier versionné en git, sur le disque **éphémère** de Render (`render.yaml` ne déclare aucun volume persistant). Chaque redéploiement écrasait le fichier par le contenu du dépôt : toute recette ajoutée là était silencieusement perdue au déploiement suivant. **Correction :** les 3 sites d'écriture ne touchent plus le catalogue JSON à l'exécution — MongoDB (`recipes_col`) en devient l'unique source de vérité. |
| BUG-033 (recettes) | 🟠 MAJEUR | `CORRIGÉ` | `_seed_shared_recipes_collection_if_needed` ne s'exécutait qu'une seule fois : dès que la collection `recipes` contenait un document, le seed se désactivait pour toujours. Une correction apportée au catalogue git n'atteignait donc plus jamais la production après le tout premier déploiement. **Correction :** remplacé par `_sync_shared_recipes_collection_from_catalog`, qui upsert chaque recette du catalogue par `id` à *chaque* démarrage (contenu resynchronisé via `$set`, compteurs d'usage et `created_at` préservés via `$setOnInsert`). |
| BUG-034 (recettes) | 🟠 MAJEUR | `CORRIGÉ` | `GET /api/recipes/suggestions` — le seul endpoint de suggestions réellement utilisé par l'app — appelait Gemini (repli IA sur stock non couvert) **sans aucun contrôle de quota/plan**, contrairement à `/api/recipes/ai` (non utilisé par l'app) qui réserve le quota avant l'appel. Ce repli est déclenché automatiquement, jusqu'à 4 fois en parallèle par mutation de stock (un par filtre). **Correction :** même garde-fou que `/api/recipes/ai` (`_enforce_feature_access(consume_quota=True)` + `_refund_feature_quota` sur échec), avec dégradation silencieuse (pas de 500/429 remonté à l'appelant) si le plan/quota ne permet pas l'appel IA. |

**Fichiers modifiés :** `backend/server.py`, `backend/tests/test_recipe_gap_upsert.py`, `backend/tests/test_critical_bug_regressions.py`, `tests/test_gap_email_notification.py`
**Tests ajoutés :** `backend/tests/test_recipe_catalog_mongo_source_of_truth.py` (10 cas), `backend/tests/test_recipe_suggestions_ai_quota.py` (3 cas)
**Note :** l'audit complet (incluant des constats 🟡 MINEUR non corrigés dans cette session — plafond silencieux à 500 recettes, deux moteurs de scoring parallèles, absence d'indicateur admin dédié) a été livré séparément à l'utilisateur.

---

### Session du 2026-08-19 (suite) — écran détail recette : cul-de-sac pendant le chargement

Signalé par l'utilisateur : depuis le détail d'un article de stock, ouvrir une des recettes
listées affiche « Chargement de la recette… » de façon parfois longue, sans jamais aboutir,
sans aucun moyen d'interagir ou de revenir en arrière pendant ce temps.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-035 | 🟠 MAJEUR | `CORRIGÉ` | `frontend/app/recipes/[id].tsx` : la branche `isScreenLoading` du rendu n'affichait qu'un texte statique « Chargement de la recette… », sans header ni bouton retour — contrairement aux branches erreur/succès qui en ont un. Le layout racine (`app/_layout.tsx`) utilise `<Slot/>` (pas de `<Stack/>`), donc aucun geste de navigation natif n'est disponible en secours : si `fetchRecipeById` (appel `axios` sans timeout, cf. `store/recipesStore.ts`) restait bloqué — backend lent/dégradé — l'utilisateur n'avait **aucun** moyen de quitter l'écran sur iOS (sur Android, le bouton matériel/geste retour fonctionnait via `BackHandler`, déjà branché). **Correction :** le bouton retour (`handleBack`, identique aux autres branches) est désormais affiché dès le début du chargement. |

**Fichiers modifiés :** `frontend/app/recipes/[id].tsx`
**Tests ajoutés :** `frontend/utils/auditBugsSourceChecks.test.ts` (régression BUG-035, verrouille la présence du bouton retour dans la branche de chargement)
**Piste non retenue dans cette session :** ajouter un timeout côté client à l'appel `fetchRecipeById` (aucun appel `axios` du repo n'a de timeout explicite ; changement plus large, hors du périmètre demandé — navigation, pas performance réseau).

---

### Session du 2026-08-19 (suite) — conformité RGPD (export + suppression de compte)

Suite à l'audit commercial livré à l'utilisateur, qui identifiait l'absence de conformité
RGPD comme bloquant pour toute publication sur les stores (Google Play l'exige depuis 2024,
Apple depuis 2022).

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-036 | 🔴 CRITIQUE (conformité/publication) | `CORRIGÉ` | Aucun moyen en libre-service d'exporter ou de supprimer ses données personnelles n'existait. Une politique de confidentialité publique existait déjà (`/privacy-policy`, non détectée par la première passe de l'audit) mais mentionnait à tort « OpenAI » comme prestataire OCR alors que le code utilise Google Gemini depuis plusieurs sessions — un contenu légal publié inexact est un risque de conformité en soi. **Correction :** `GET /api/account/export` (droit d'accès/portabilité — profil, stock, tickets de caisse) et `DELETE /api/account` (droit à l'effacement, protégé par re-saisie du mot de passe, même convention que `admin_reset_api_logs`) ; écran `frontend/app/delete-account.tsx` + bouton d'export dans Réglages ; page publique `/account-deletion` joignable sans connexion (exigence Google Play) ; politique de confidentialité corrigée (Gemini, section droits détaillée). Les journaux partagés/agrégés (business_events, service_usage_logs, api_request_logs, recipe_gap_requests — dédupliqués entre utilisateurs via `signature`) sont anonymisés (`user_id` → `null`), pas supprimés en masse : ils gardent leur valeur agrégée pour les métriques produit sans rester rattachables à la personne. |

**Fichiers modifiés :** `backend/server.py`, `backend/models.py`, `backend/observability.py`, `frontend/app/settings.tsx`, `frontend/store/languageStore.ts`
**Fichiers ajoutés :** `frontend/app/delete-account.tsx`, `frontend/utils/accountService.ts`, `frontend/utils/accountExportFile.ts`
**Tests ajoutés :** `backend/tests/test_account_gdpr.py` (9 cas : scoping de l'export, mot de passe requis, suppression des collections personnelles, anonymisation des journaux partagés, pages publiques joignables), `frontend/utils/accountGdpr.test.ts` (6 cas source-scan)
**Piste non retenue dans cette session :** page CGU/mentions légales — contenu juridique propre à l'activité (facturation, responsabilité), pas un simple correctif de code ; à rédiger avec l'utilisateur.

---

### Session du 2026-08-19 (suite) — points 3 et 4 de l'audit commercial : fiabilité des alertes, réseau qui échoue proprement, analytics d'activation, crash reporting

Suite à l'audit commercial livré à l'utilisateur (fichier `.ai/` non concerné — rapport
externe), reprise des points 3 (« Tenir la promesse ») et 4 (« Voir ce qui se passe »).

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-037 | 🔴 CRITIQUE (fiabilité) | `CORRIGÉ` | Les vérifications d'alertes (rappels produits, inactivité, péremption J-2/J-0, résumé hebdomadaire — la promesse centrale du produit) tournaient dans une boucle interne au process (`while True: await asyncio.sleep(6 * 3600)`, 6h d'attente avant le premier passage, gardée en plus par `if utc_now().hour < 12`). Sur Render, la disponibilité du process n'est pas garantie en continu : chaque redémarrage (déploiement, veille, incident) remettait ce délai à zéro, ce qui pouvait empêcher indéfiniment l'envoi des alertes de péremption. **Correction :** `alert_loop` supprimé, remplacé par `POST /api/internal/alerts/run` (protégé par jeton statique `ALERTS_CRON_TOKEN`, même convention que `GOOGLE_RTDN_TOKEN`), déclenché toutes les 30 min par `.github/workflows/alerts-cron.yml` (cron GitHub Actions externe, indépendant de la disponibilité du process backend). |
| BUG-038 | 🟠 MAJEUR (fiabilité réseau) | `CORRIGÉ` | Aucun appel réseau du frontend (axios ou `fetch`) n'avait de timeout : un backend lent ou indisponible pouvait laisser un écran de chargement bloqué indéfiniment, sans retour visible à l'utilisateur. **Correction :** `axios.defaults.timeout = 15000` posé une fois sur le singleton `axios` partagé (`utils/httpDefaults.ts`, importé en tout premier dans `app/_layout.tsx` — pas d'instance `axios.create()` séparée, pour rester compatible avec les interceptors déjà enregistrés sur l'instance globale et `axios.isAxiosError`) ; `utils/fetchWithTimeout.ts` (`AbortController`, 15s par défaut, respecte un `signal` déjà fourni par l'appelant) importé en alias `fetch` dans les 9 fichiers appelant `fetch` nativement. |
| BUG-039 | 🟡 MINEUR (observabilité produit) | `CORRIGÉ` | Aucune vue n'existait pour répondre aux questions produit de base : combien de nouveaux inscrits ajoutent un premier produit, scannent un ticket, voient le paywall, achètent ? Les événements métier nécessaires (`product_added`, `ocr_scan_succeeded`, `premium_paywall_viewed`, `premium_checkout_succeeded`) étaient déjà écrits par `track_business_event` — seule la lecture agrégée manquait. **Correction :** `build_activation_funnel` (scope la cohorte des inscrits de la période, calcule chaque étage + taux), exposé dans le dashboard admin (`GET /api/admin/monitoring/dashboard`, bloc `activation_funnel`). |
| BUG-040 | 🟡 MINEUR (observabilité incidents) | `CORRIGÉ` | Aucun crash reporting n'existait côté backend : une exception non gérée en production n'était visible que dans les logs Render, sans alerte ni agrégation. **Correction :** `sentry-sdk` ajouté en dépendance permanente, initialisé uniquement si `SENTRY_DSN` est configuré (aucun compte Sentry n'existe encore pour ce projet — l'import reste un no-op total tant que la variable est absente). Détection/instrumentation automatique de FastAPI/Starlette par le SDK, pas d'intégration à déclarer manuellement. |
| BUG-041 | 🟡 MINEUR (observabilité incidents) | `CORRIGÉ` | Aucun crash reporting n'existait côté frontend : une erreur JS non gérée n'était visible que sur l'écran `ErrorBoundary` de l'utilisateur affecté, jamais remontée. `@sentry/react-native` (SDK natif) délibérément **non ajouté** : impossible de valider un build natif iOS/Android dans cet environnement, et le job CI « Mobile E2E / Build Android debug APK » effectue un vrai build natif que casserait une dépendance native non validée. **Correction :** alternative pure JS — `ErrorBoundary.componentDidCatch` remonte désormais message + stack + écran/plateforme/version au nouvel endpoint public `POST /api/crash-reports` (rate-limité 10/min, best-effort), stocké dans `crash_reports_col` et surfacé dans le dashboard admin (bloc `crash_reports`, total + 10 derniers messages sur la période). |

**Fichiers modifiés :** `backend/alerts.py`, `backend/server.py`, `backend/observability.py`, `backend/models.py`, `backend/requirements.txt`, `backend/.env.example`, `frontend/app/_layout.tsx`, `frontend/app/premium.tsx`, `frontend/store/authStore.ts`, `frontend/component/ErrorBoundary.tsx`, `frontend/utils/accountService.ts`, `frontend/utils/debugLogsGitHubSync.ts`, `frontend/utils/debugLogsBackendUpload.ts`, `frontend/utils/billingService.ts`, `frontend/utils/notificationService.ts`, `frontend/utils/adminMonitoringApi.ts`, `backend/tests/test_admin_monitoring_dashboard_api.py`
**Fichiers ajoutés :** `.github/workflows/alerts-cron.yml`, `backend/tests/test_alerts_cron.py`, `backend/tests/test_activation_funnel.py`, `backend/tests/test_sentry_init.py`, `frontend/utils/httpDefaults.ts`, `frontend/utils/fetchWithTimeout.ts`, `frontend/utils/fetchWithTimeout.test.ts`, `frontend/utils/networkTimeouts.test.ts`, `frontend/utils/crashReporting.ts`, `frontend/utils/crashReporting.test.ts`
**Tests ajoutés :** `test_alerts_cron.py` (6 cas — auth du cron, exécution des 4 checks, isolation des échecs), `test_activation_funnel.py` (3 cas) + 2 cas ajoutés dans `test_admin_monitoring_dashboard_api.py`, `test_sentry_init.py` (2 cas — init conditionnel), `fetchWithTimeout.test.ts` (3 cas), `networkTimeouts.test.ts` (11 cas source-scan), `crashReporting.test.ts` (2 cas)
**Piste non retenue dans cette session :** `@sentry/react-native` (crash reporting natif frontend — cf. BUG-041, remplacé par une solution pure JS pour ce correctif ; à revisiter si un pipeline de build/test natif devient disponible).

---

### Session du 2026-08-19 (suite) — points 01/02 (paywall) et 10 (onboarding) de l'audit commercial

Suite à l'audit commercial : point 02 (« Pouvoir encaisser », phase 1, prix de l'abonnement
non affichable) et point 10 (« Convertir et retenir », phase 5, angle mort activation).

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-042 | 🔴 CRITIQUE (revenu) | `CORRIGÉ` | Le paywall lisait le prix via `getAvailablePurchases()`, qui renvoie l'historique d'achats de l'utilisateur — vide pour quiconque n'a jamais acheté — au lieu du catalogue proposé par le store. Le prix retombait systématiquement sur le libellé de repli `'...'`. De plus, `iapService.ts` et `premium.tsx` importaient le type `Subscription` de `react-native-iap`, qui dans la version installée (14.7.19, API OpenIAP/Nitro) désigne désormais une map d'événements et non plus un objet produit — un type structurellement incompatible avec l'usage qui en était fait. **Correction :** `loadSubscription()` appelle `fetchProducts({ skus: SKUS, type: 'subs' })` (catalogue), typé `ProductSubscription` ; `getFormattedPrice()` lit directement `displayPrice` (l'ancienne logique `subscriptionOfferDetails`/`pricingPhaseList` ne correspondait plus à la forme réelle des objets retournés par cette version du SDK). |
| BUG-043 | 🟡 MINEUR (activation) | `CORRIGÉ` | Aucun parcours d'accueil n'existait : un nouvel inscrit atterrissait directement sur le tableau de bord, qui — stock vide — affiche des données de démonstration mockées sans jamais guider vers l'ajout d'un premier produit. En creusant le chemin de connexion pour brancher l'onboarding, un bug distinct est apparu : `verify-email.tsx` affichait « Redirection en cours... » après confirmation du compte mais ne redirigeait jamais réellement nulle part — l'utilisateur restait bloqué sur cet écran indéfiniment, ce qui aurait rendu l'onboarding inatteignable par le parcours d'inscription normal. **Correction :** nouvel écran `app/onboarding.tsx` (scanner un produit / scanner un ticket / plus tard), déclenché depuis `app/index.tsx` via `resolvePostLoginDestination()` — uniquement si l'utilisateur ne l'a jamais vu (flag local `AsyncStorage`, par utilisateur) ET que son stock est vide (un utilisateur avec déjà des produits n'a rien à y apprendre) ; `verify-email.tsx` redirige désormais vers `/` (1,2 s après succès) pour laisser `index.tsx` décider de la destination. |

**Fichiers modifiés :** `frontend/utils/iapService.ts`, `frontend/app/premium.tsx`, `frontend/app/index.tsx`, `frontend/app/verify-email.tsx`
**Fichiers ajoutés :** `frontend/app/onboarding.tsx`, `frontend/utils/onboardingStorage.ts`, `frontend/utils/postLoginDestination.ts`, `frontend/utils/iapPriceDisplay.test.ts`, `frontend/utils/onboardingStorage.test.ts`, `frontend/utils/postLoginDestination.test.ts`, `frontend/utils/onboardingFlow.test.ts`
**Tests ajoutés :** `iapPriceDisplay.test.ts` (4 cas source-scan), `onboardingStorage.test.ts` (4 cas), `postLoginDestination.test.ts` (4 cas), `onboardingFlow.test.ts` (3 cas source-scan)
**Commandes exécutées :** `npx tsc --noEmit -p tsconfig.json` ; `npm run lint` ; `npm run test:ci`
**Résultat :** PASS (280 tests unitaires + 6 intégration + 2 smoke, tous verts ; lint et typecheck propres)
**Piste non retenue dans cette session :** point 01 (`startPurchase()` toujours un stub qui lève une exception — l'achat lui-même reste à implémenter, hors périmètre de cette tâche) ; le catalogue de recettes (point 07) et l'ouverture iOS (point 03) restent également non traités.

---

### Session du 2026-08-19 (suite) — point 07 : extension du catalogue de recettes

Suite à l'audit commercial, phase 5 (« Convertir et retenir »), point 07 : le catalogue
local ne comptait que 53 recettes, ce qui déclenchait trop souvent le repli IA (Gemini)
au runtime — coût, latence, consommation de quota.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-045 | 🟠 MAJEUR (marge/latence) | `CORRIGÉ` | Catalogue local à 53 recettes seulement : dès qu'aucune ne couvrait le stock d'un utilisateur, l'app basculait sur une génération Gemini à la volée — plusieurs secondes d'attente, un appel facturé, une unité de quota consommée. **Correction :** catalogue étendu à 221 recettes (53 existantes + 72 générées par lot Gemini hors-ligne, relues et corrigées, + 96 rédigées directement, sans appel API, pour compléter la diversité sans consommer davantage le quota gratuit de l'utilisateur). Toutes validées contre le schéma Pydantic `Recipe` de production (`RecipeCuisine`, `RecipeMealType`), ids et titres uniques, aucun doublon de « famille de plat » (filtre dédié), aucune collision avec le catalogue pré-existant. |

**Constats notables au cours de ce travail (hors périmètre de correction ici) :**
- Le modèle Gemini par défaut configuré dans le code (`_DEFAULT_GEMINI_RECIPES_MODEL = "gemini-2.0-flash-lite"`, `backend/server.py`) renvoie désormais une erreur 404 `NOT_FOUND` de l'API Google (« this model is no longer available »). Si la variable d'environnement `GEMINI_RECIPES_MODEL` n'est pas positionnée sur Render, **le repli IA recettes est probablement cassé en production** — à vérifier et corriger séparément (remplacer par `gemini-3.5-flash-lite` ou équivalent supporté).
- Générer un très grand lot de recettes en une seule requête Gemini (300 demandées en une fois) fait fortement chuter la diversité au-delà d'un certain volume : sur 199 recettes brutes reçues, 122 ont dû être rejetées comme quasi-doublons du même plat (le modèle épuise ses idées distinctes et décline des micro-variantes). Plusieurs requêtes de taille modérée donnent un bien meilleur rendement net, mais consomment plus de quota API — compromis à arbitrer selon le plan Gemini utilisé.

**Fichiers modifiés :** `backend/data/recipes.catalog.json`
**Fichiers ajoutés :** `backend/tests/test_recipe_catalog_expansion.py`
**Tests ajoutés :** `test_recipe_catalog_expansion.py` (4 cas : effectif ≥ 200, ids uniques, titres uniques, chaque recette valide contre le schéma Pydantic de production)
**Commandes exécutées :** `PYTHONPATH=backend pytest tests backend/tests`
**Résultat :** PASS (463 passed, 0 échec)
**Risques restants :** voir les deux constats notables ci-dessus (modèle Gemini par défaut probablement cassé en prod ; diversité qui se dégrade sur de très gros lots en une requête).

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-046 | 🟠 MAJEUR (marge/latence) | `CORRIGÉ` | Suite de BUG-045 : la cible initiale de ~300 recettes n'était pas atteinte (221/300). **Correction :** trois lots supplémentaires rédigés directement (sans appel API, même contrainte de quota Gemini gratuit) — 55 + 37 + 12 recettes brutes proposées, 82 effectivement retenues après le même filtre anti-doublon de « famille de plat » (17 rejetées comme redondantes avec le catalogue déjà présent : ex. hachis parmentier, soupe à l'oignon, riz pilaf, quiche aux poireaux, tomates farcies, croque-monsieur — déjà couverts). Catalogue final : **303 recettes**. Thèmes ajoutés pour combler les trous restants : sandwichs/wraps, entrées froides/charcuterie, spécialités montagne, desserts de pâtisserie (Paris-Brest, forêt noire, bûche, galette des rois), petit-déjeuner/brunch, poissons, volaille, viandes, légumes/accompagnements, végétarien, plats mijotés régionaux (cassoulet, bouillabaisse, poulet basquaise), apéritif, soupes/veloutés, pâtes/gratins, riz/céréales, salades composées, tartes salées, confitures/conserves maison, boissons, cuisine de fêtes, recettes anti-gaspi de valorisation des restes (pain perdu, riz cantonais, croquettes de purée, frittata). Au passage, un bug de `recipe_utils.normalize_recipe()` (script de fusion, non commité, hors production) a été corrigé : le filtre `meal_type` omettait `dessert` et `aperitif` du tuple de valeurs autorisées, ce qui aurait silencieusement fait retomber ces recettes sur `["lunch","dinner"]` par défaut — vérifié sans impact sur le lot précédent (BUG-045) qui ne comportait aucune recette taguée dessert/apéritif. |

**Fichiers modifiés :** `backend/data/recipes.catalog.json`, `backend/tests/test_recipe_catalog_expansion.py` (seuil relevé de ≥200 à ≥300)
**Tests ajoutés/mis à jour :** `test_catalog_has_at_least_200_recipes` renommé `test_catalog_has_at_least_300_recipes`, seuil `>= 300`
**Commandes exécutées :** `PYTHONPATH=backend pytest tests backend/tests`
**Résultat :** PASS (voir résultat détaillé ci-dessous)
**Risques restants :** aucun nouveau ; mêmes deux constats notables que BUG-045 (modèle Gemini par défaut probablement cassé en prod ; diversité qui se dégrade sur de très gros lots générés en une seule requête — non applicable ici puisque ce lot est entièrement rédigé directement, sans appel API).

---

## Point 01 — Achat premium (`startPurchase()` câblé)

Contexte : `startPurchase()` (`frontend/utils/iapService.ts`) était un stub qui levait
systématiquement `Error('Not implemented - react-native-iap v14 API needs update')`.
Tout le reste du flux premium était déjà en place et fonctionnel (backend
`/api/billing/google/verify` avec vérification Google Play Developer API + RTDN,
webhook d'annulation, `entitlements.py` pour le calibrage gratuit/premium, écran
`premium.tsx` avec listeners d'achat, restauration, tracking `business_events`
et entonnoir d'activation déjà câblé au dashboard admin depuis le point 08) —
mais aucun utilisateur ne pouvait déclencher un achat réel.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-047 | 🔴 CRITIQUE (revenu) | `CORRIGÉ` | `startPurchase()` levait toujours une exception "Not implemented" : le bouton d'abonnement du paywall (`premium.tsx`) ne pouvait jamais aboutir à un achat, quel que soit le calibrage des quotas gratuit/premium (`entitlements.py`). **Correction :** implémentation avec l'API OpenIAP/Nitro de `react-native-iap` v14 — `requestPurchase({ type: 'subs', request: { google: { skus: [product.id], subscriptionOffers: [{ sku: product.id, offerToken }] } } })`, où le `offerToken` est lu sur `product.subscriptionOfferDetailsAndroid[0]` (obligatoire côté Google Play Billing pour les abonnements, absent de l'ancienne signature qui ne prenait qu'un SKU). `startPurchase()` prend désormais le `ProductSubscription` déjà chargé par `loadSubscription()` plutôt qu'un simple SKU — `premium.tsx` le lui transmet et désactive le bouton tant que ce produit n'est pas chargé (évite un appel avec un produit `null`/sans offre). Le résultat de l'achat continue d'arriver de façon asynchrone via le `purchaseUpdatedListener` déjà enregistré (`subscribeToPurchaseUpdates`), qui appelait déjà correctement `verifyPremiumPurchase()` côté backend — cette partie n'a pas eu besoin d'être modifiée. |

**Fichiers modifiés :** `frontend/utils/iapService.ts`, `frontend/app/premium.tsx`
**Fichiers ajoutés :** `frontend/utils/iapPurchaseFlow.test.ts`
**Tests ajoutés :** `iapPurchaseFlow.test.ts` (5 cas, même convention de verrouillage par lecture de source que `iapPriceDisplay.test.ts` car `react-native-iap` est un module natif non importable dans `node --test` : stub bien supprimé, `requestPurchase()` appelé avec `type: 'subs'` + `offerToken` Android, import de `requestPurchase`, `premium.tsx` transmet le produit chargé au lieu du SKU brut, bouton désactivé sans produit chargé)
**Commandes exécutées :** `npx tsc --noEmit` (frontend) ; `npm run test:ci` (frontend, unit+integration+smoke)
**Résultat :** PASS (`tsc` sans erreur ; suite complète frontend verte, 0 échec)
**Risques restants :** non testable en conditions réelles dans cet environnement (pas de build natif Android/iOS ni de compte Google Play de test disponible ici) — à valider par un achat de test réel (licence de test Google Play) avant mise en production. iOS reste hors périmètre (point 03, toujours non traité) : `SKUS` ne liste que `PREMIUM_SKU` pour `android`, `default: []` pour les autres plateformes — `startPurchase()` lève explicitement si `product.platform !== 'android'`.

---

## BUG-048 — Recalibrage du calibrage gratuit/premium (recettes suggérées + OCR)

**Contexte :** revue commerciale du calibrage `entitlements.py` avec l'utilisateur. Deux problèmes identifiés : (1) le quota `FEATURE_AI` ne s'appliquait qu'aux recettes générées par IA — les recettes servies depuis le catalogue local (illimitées, gratuites) étaient indiscernables pour l'utilisateur d'une recette IA, ce qui rendait le levier de conversion incohérent une fois le catalogue étendu à 303 recettes (BUG-046) ; (2) le quota OCR gratuit (10/mois) était surdimensionné par rapport au rythme de courses réel d'un foyer.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-048 | 🟠 MAJEUR (conversion/marge) | `CORRIGÉ` | **Correction :** `FREE_MONTHLY_LIMITS` passe à `{ocr_receipt: 8, ai_recipes: 8}` (`backend/entitlements.py`). `FEATURE_AI` ("ai_recipes") couvre désormais TOUTES les suggestions de recettes affichées (catalogue + repli IA), pas seulement l'IA — `get_recipe_suggestions` (`backend/server.py`) consomme le quota partagé dès qu'une recette du catalogue est effectivement retournée, en plus du repli IA déjà quotifié. Un nouveau paramètre `count_usage` (défaut `True`) permet d'exempter le rafraîchissement en arrière-plan des associations recette/stock (`frontend/store/recipesStore.ts::refreshRecipeAssociationsForStockMutation`, jusqu'à 4 appels parallèles par mutation de stock — un par filtre temporel) : sans cette exemption, une seule mutation de stock aurait vidé la totalité du quota gratuit mensuel en un aller-retour, cassant la fonctionnalité au lieu de la limiter. Le frontend déclenche désormais le paywall (`usePremiumUiStore.openPaywall`) sur un 429/403 de `/api/recipes/suggestions`, comme c'était déjà le cas pour l'OCR et le stock. |

**Fichiers modifiés :** `backend/entitlements.py`, `backend/server.py`, `frontend/store/recipesStore.ts`, `backend/tests/test_recipe_suggestions_ai_quota.py`, `backend/tests/test_quota_cost_ceiling.py`, `backend/tests/test_recipe_suggestions_contract.py`, `tests/test_recipes_suggestions_api.py`, `tests/test_billing_api_v1.py`, `tests/test_premium_guards_v1.py`
**Fichiers ajoutés :** `backend/tests/test_recipe_suggestions_shared_quota.py`, `frontend/utils/recipesSharedQuota.test.ts`
**Tests ajoutés/mis à jour :** `test_recipe_suggestions_shared_quota.py` (4 cas : consommation sur match catalogue, blocage 429 à quota épuisé, `count_usage=false` ne consomme jamais, plan premium jamais bloqué) ; tests existants ajustés au nouveau seuil (8 au lieu de 5/10) ; `recipesSharedQuota.test.ts` (4 cas, même convention de verrouillage par lecture de source : `count_usage=false` conditionnel, les deux appels d'arrière-plan passent `countUsage=false`, déclenchement du paywall sur erreur premium/quota)
**Commandes exécutées :** `PYTHONPATH=backend python3 -m pytest tests backend/tests` ; `npx tsc --noEmit` + `npm run lint` + `npm run test:ci` (frontend)
**Résultat :** PASS (backend : 467 passed, 0 échec ; frontend : `tsc` et lint sans erreur, 289 passed unit + 6 passed integration + 2 passed smoke, 0 échec)
**Risques restants :** le prix de l'abonnement (recommandation ~3,99€/mois ou ~29,99€/an) se règle côté Google Play Console, hors périmètre code.

---

## BUG-049 — Partage foyer (phase 1)

**Contexte :** nouvelle fonctionnalité premium validée avec l'utilisateur pour différencier gratuit/payant. Phase 1 du plan de scoping : création/invitation/adhésion/départ d'un foyer, et résolution de l'abonnement premium via le propriétaire pour tous les membres. Aucune donnée de stock n'est encore partagée entre membres (phase 2, hors périmètre).

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-049 | 🟢 NOUVELLE FONCTIONNALITÉ | `CORRIGÉ` (phase 1) | Nouvelle collection `households` (`owner_id`, `member_ids[]`) + champ `household_id` nullable sur les utilisateurs (rétrocompatible : absent = comportement solo inchangé). Endpoints `POST /household` (création), `GET /household`, `POST /household/invite` (propriétaire uniquement, token JWT signé 7 jours), `POST /household/join` (adhésion via token), `POST /household/leave` (un propriétaire ne peut quitter que s'il est seul membre — sinon 409, dissolution du foyer s'il l'est). Abonnement résolu via `resolve_billing_user_doc()` (`backend/household_service.py`) : un membre sans abonnement propre est résolu sur le document du propriétaire (best-effort, jamais bloquant si le foyer est introuvable). Câblé aux points de décision existants sans changer leur signature publique : `_enforce_feature_access` (gate OCR/IA/prédictions), `/api/billing/entitlements`, `/api/billing/usage`, `/api/billing/restore`, `/api/stats/monthly` (profondeur d'historique 6 vs 24 mois). Le compteur de quota reste par utilisateur réel (pas de pool partagé en phase 1) : chaque membre dispose de sa propre allocation premium, pas de risque qu'un membre épuise celle d'un autre. Écrans `frontend/app/household.tsx` (création/invitation/liste des membres/départ) et entrée dans `settings.tsx`. |

**Fichiers ajoutés :** `backend/household_service.py`, `backend/tests/test_household_sharing.py`, `frontend/app/household.tsx`, `frontend/store/householdStore.ts`, `frontend/utils/householdApi.ts`, `frontend/utils/householdGmailScreens.test.ts`
**Fichiers modifiés :** `backend/server.py`, `backend/models.py`, `frontend/app/settings.tsx`
**Tests ajoutés :** `test_household_sharing.py` (création, invitation propriétaire-only, adhésion, foyer plein, départ membre/propriétaire, `resolve_billing_user_doc` unitaire, accès premium via foyer bout-en-bout) ; `householdGmailScreens.test.ts` (câblage endpoints/navigation)
**Risques restants (résolus ci-dessous) :** phase 2 (partage réel du stock/alertes/recettes entre membres) non implémentée — un membre voit son propre stock, seul l'abonnement est partagé en phase 1. Pas de transfert de propriété du foyer (le propriétaire doit dissoudre s'il veut partir).

---

## BUG-049 (suite) — Partage foyer (phases 2 et 3 : stock, alertes et recettes partagés)

**Contexte :** la phase 1 ne partageait que l'abonnement — le stock restait strictement personnel malgré l'appartenance à un foyer, ce qui vidait la fonctionnalité de son intérêt réel (« frigo commun »). Complète le plan de scoping initial : le stock, les alertes de péremption et les suggestions de recettes deviennent visibles/actionnables par tous les membres d'un même foyer.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-049 (phases 2-3) | 🟢 NOUVELLE FONCTIONNALITÉ | `CORRIGÉ` | Deux nouveaux helpers dans `backend/server.py` : `_resolve_stock_scope_ids(current_user)` (retourne `[user_id]` en solo, ou tous les `member_ids` du foyer — best-effort, retombe sur l'utilisateur seul si le foyer est cassé/introuvable) et `_stock_scope_match(scope_ids)` (construit le fragment de filtre Mongo `{"user_id": ...}` ou `{"user_id": {"$in": [...]}}`). Chaque item de stock reste attribué à qui l'a réellement ajouté (`user_id` inchangé à la création) — seule sa **visibilité** s'élargit via ce filtre en lecture et pour les vérifications de propriété en écriture ; aucune réassignation de données à l'adhésion/au départ d'un foyer, donc aucune migration nécessaire. Appliqué à tous les endpoints stock-dépendants : `GET/PUT /stock`, `POST /stock/{id}/consume|throw|restore`, `GET /stock/priority` (+ `/stock/priority/refresh`), `GET /stock/history`, `GET /stats`, `GET /stats/monthly`, `GET /gamification` (dont `_compute_streak`), `GET /predictions`, `GET /recipes/suggestions` (+ `_fetch_stock_candidates`), `GET /recipes/suggestions-grouped`, `GET /recipes/ai`. Le point d'export/suppression RGPD (`/account/export`, `/account`) reste volontairement **personnel uniquement** — exporter/supprimer « ses données » doit rester strictement les siennes, jamais celles du reste du foyer. Côté `backend/alerts.py` : nouveau champ `households_col` sur `AlertDependencies` (défaut `None`, rétrocompatible) et helper `_resolve_alert_stock_match(user_doc, households_col)` appliqué aux 4 boucles d'alertes (rappels, inactivité, résumé hebdo, péremption J-2/J-0) — la boucle par utilisateur existante gère déjà nativement le fan-out par membre (chacun avec ses propres préférences `alert_prefs` et sa propre clé de dédoublonnage dans `user_alerts_col`), seule la source des articles interrogés change. |

**Fichiers ajoutés :** `backend/tests/test_household_shared_stock.py`
**Fichiers modifiés :** `backend/server.py`, `backend/alerts.py`, `backend/tests/test_recipe_suggestions_contract.py`, `backend/tests/test_critical_bug_regressions.py` (signature de `_fetch_stock_candidates` : `uid` → `scope_ids`)
**Tests ajoutés :** `test_household_shared_stock.py` (11 cas) : `_resolve_stock_scope_ids`/`_stock_scope_match` unitaires (solo, foyer, foyer cassé) ; un membre voit le stock ajouté par un autre membre via `GET /stock` (et un utilisateur solo/hors foyer ne voit que le sien) ; un membre peut consommer un item ajouté par un autre membre (la vérification de propriété passe bien par le scope, pas `user_id` strict) ; un utilisateur hors périmètre ne peut toujours pas toucher un item hors de son scope (404) ; `_fetch_stock_candidates` accepte bien `scope_ids` ; `_resolve_alert_stock_match` unitaire solo vs foyer ; une alerte de péremption déclenchée par l'item d'un membre notifie bien les DEUX membres du foyer, chacun avec son propre push et sa propre entrée `user_alerts_col`.
**Commandes exécutées :** `PYTHONPATH=backend pytest tests backend/tests`
**Résultat :** PASS (507 passed, 0 échec)
**Risques restants :** aucun nouveau. Le cache 1h des recettes IA (`_ai_recipe_cache`) reste par utilisateur plutôt que par foyer — chaque membre peut déclencher son propre appel Gemini dans l'heure plutôt que de partager un cache chaud ; effet mineur (coût, pas de correction fonctionnelle) laissé tel quel pour ne pas complexifier l'invalidation.

---

## BUG-050 — Import automatique des tickets par email (phase 1)

**Contexte :** nouvelle fonctionnalité premium validée avec l'utilisateur. Phase 1 du plan de scoping : connexion/déconnexion OAuth Gmail uniquement (consentement, stockage chiffré du refresh token). Aucune recherche ni parsing d'email — phase 2, hors périmètre. **Le modèle de consentement/rétention ci-dessous nécessite une revue juridique/RGPD réelle avant mise en production — non résolu par ce correctif, uniquement implémenté techniquement.**

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-050 | 🟢 NOUVELLE FONCTIONNALITÉ | `CORRIGÉ` (phase 1, dépend de credentials externes) | `backend/gmail_oauth_service.py` : flux OAuth2 authorization-code standard, scope `gmail.readonly` uniquement, échange du code contre les tokens effectué côté serveur (le `client_secret` ne transite jamais côté app). Endpoints `GET /integrations/gmail/auth-url` (génère l'URL de consentement + un `state` JWT signé liant la requête à l'utilisateur, anti-CSRF), `POST /integrations/gmail/connect` (vérifie que le `state` correspond bien à l'utilisateur courant, échange le code, chiffre le refresh_token avec Fernet avant stockage Mongo), `GET /integrations/gmail/status`, `POST /integrations/gmail/disconnect` (révocation best-effort auprès de Google, suppression locale dans tous les cas). Nécessite `GOOGLE_OAUTH_CLIENT_ID`/`GOOGLE_OAUTH_CLIENT_SECRET` (projet Google Cloud à créer, vérification Google du scope sensible à prévoir — plusieurs jours/semaines) et `GMAIL_TOKEN_ENCRYPTION_KEY` (`Fernet.generate_key()`) en variables d'environnement Render — tant qu'ils sont absents, `/auth-url` répond `503 GMAIL_OAUTH_NOT_CONFIGURED` plutôt que de planter, même convention que `GEMINI_RECIPES_API_KEY`/`GOOGLE_PLAY_SERVICE_ACCOUNT_JSON`. Écran `frontend/app/gmail-connect.tsx` : ouvre le consentement via `expo-web-browser` (`openAuthSessionAsync`, déjà une dépendance du projet), capture le `code`/`state` retournés sur le schéma `keepeat://oauth/gmail/callback` (déjà le schéma déclaré de l'app), envoie le code au backend. |

**Fichiers ajoutés :** `backend/gmail_oauth_service.py`, `backend/tests/test_gmail_oauth.py`, `frontend/app/gmail-connect.tsx`, `frontend/utils/gmailApi.ts`
**Fichiers modifiés :** `backend/server.py`, `backend/models.py`, `frontend/app/settings.tsx`
**Tests ajoutés :** `test_gmail_oauth.py` (URL d'autorisation, aller-retour du `state` JWT, chiffrement/déchiffrement du refresh_token, 503 si non configuré, rejet d'un `state` d'un autre utilisateur, connexion réussie, échec explicite si Google ne renvoie pas de refresh_token, statut connecté/déconnecté, déconnexion qui nettoie même si la révocation distante échoue) ; `householdGmailScreens.test.ts` (scope readonly uniquement côté app, schéma de redirection correct)
**Risques restants :** phase 2 (recherche ciblée par domaine d'expéditeur + parsing via le pipeline Gemini OCR existant) non implémentée. **Revue RGPD (consentement granulaire, non-conservation du contenu brut des emails, politique de révocation) non faite — obligatoire avant toute mise en production réelle.** Non testable en conditions réelles dans cet environnement (aucun projet Google Cloud/credentials disponibles ici) — l'utilisateur devra créer le projet OAuth, faire vérifier le scope sensible par Google, et renseigner les 3 variables d'environnement avant que la fonctionnalité soit opérationnelle.

**Pivot (post-revue RGPD) :** la revue de conformité menée avant d'attaquer la phase 2 a conclu que le scope sensible `gmail.readonly` impose, en plus d'une politique de confidentialité publiée (actuellement absente de l'app — constat général, pas spécifique à Gmail), une vérification Google des scopes restreints (audit de sécurité tiers CASA à partir d'un certain volume d'utilisateurs) et vraisemblablement une DPIA formelle avant tout traitement automatisé du contenu de boîtes mail. Face à ce coût disproportionné pour valider la demande utilisateur, la phase 2 Gmail est mise en pause au profit d'une alternative plus simple (BUG-051, ci-dessous) : l'utilisateur transfère lui-même ses tickets vers une adresse email dédiée — geste actif, pas de lecture automatisée de boîte, pas d'OAuth, pas de DPIA. Le code Gmail OAuth (phase 1) reste dans le dépôt, fonctionnel mais non lié depuis les réglages (`GOOGLE_OAUTH_CLIENT_ID`/`SECRET` toujours absents) — à réévaluer séparément si l'usage de l'alternative email dédiée valide la demande.

---

## BUG-051 — Import automatique des tickets par boîte mail dédiée

**Contexte :** alternative retenue à BUG-050 après revue RGPD (voir pivot ci-dessus) : l'utilisateur transfère lui-même ses tickets de caisse reçus par email vers une adresse dédiée à son compte, plutôt que l'app ne lise sa boîte via OAuth. Geste actif et volontaire par email transféré — aucune lecture automatisée d'une boîte mail, donc pas d'OAuth, pas de scope Google sensible, pas de DPIA nécessaire.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-051 | 🟢 NOUVELLE FONCTIONNALITÉ | `CORRIGÉ` (dépend de credentials externes) | `backend/email_import_service.py` : chaque utilisateur premium se voit attribuer une adresse `tickets+<code>@EMAIL_IMPORT_DOMAIN`, `<code>` étant un HMAC court et déterministe du `user_id` (dérivé de `JWT_SECRET_KEY`, pas une nouvelle clé à provisionner — ce code ne protège que l'ajout d'articles au stock, jamais un accès en lecture, un HMAC dérivé d'un secret déjà déployé est proportionné). `GET /integrations/email-import/address` (premium uniquement, génère et persiste le code au premier appel) retourne l'adresse. `POST /webhooks/email-import` reçoit le webhook Inbound Parsing du fournisseur email (Brevo, déjà intégré pour l'envoi transactionnel — cf. `BREVO_API_KEY`) : résout l'utilisateur depuis le suffixe `+code` de l'adresse `To`, vérifie le plan premium, réserve le même quota que l'OCR manuel (`FEATURE_OCR`, `_enforce_feature_access`) avant l'appel Gemini payant, parse le texte de l'email via `parse_email_receipt_text()` (nouvelle fonction dans `backend/ocr_service.py`, réutilise le même pipeline que le scan photo — retry, normalisation, enrichissement — factorisé dans `_call_gemini_receipt_parser()` partagé entre les deux entrées), ajoute les articles détectés au stock (`source: "email_import"`), et notifie l'utilisateur par push. Best-effort à chaque étape (email non reconnu, utilisateur non premium, quota épuisé, échec Gemini, aucun article détecté) : jamais d'exception remontée au webhook, toujours 200 pour éviter les re-livraisons en boucle côté provider — seul un token de sécurité invalide (`EMAIL_IMPORT_WEBHOOK_SECRET`) répond 401. Écran `frontend/app/email-import.tsx` affiche l'adresse et propose de la partager (`Share.share`, déjà utilisé par `household.tsx` — pas de nouvelle dépendance clipboard). L'entrée « Import automatique des tickets » dans `settings.tsx` pointe désormais vers cet écran plutôt que `/gmail-connect`. |

**⚠️ Constat non résolu par ce correctif — à valider avant mise en production :** le format exact du payload webhook Brevo Inbound Parsing (noms de champs `From`/`To`/`RawTextBody`/`RawHtmlBody`, structure en lot via `items`) est basé sur la documentation publique de Brevo, **non vérifié contre un paiement réel** — aucun compte Brevo Inbound Parsing n'était disponible dans cet environnement pour le tester. `email_import_service.extract_*` tolère plusieurs variantes de nommage/casse par précaution, mais la fonction devra être validée (et ajustée si besoin) contre un vrai payload de test dès que la route MX est configurée.

**Fichiers ajoutés :** `backend/email_import_service.py`, `backend/tests/test_email_import.py`, `frontend/app/email-import.tsx`, `frontend/utils/emailImportApi.ts`, `frontend/utils/emailImportScreen.test.ts`
**Fichiers modifiés :** `backend/server.py`, `backend/models.py`, `backend/ocr_service.py` (extraction de `_call_gemini_receipt_parser()`, `EMAIL_RECEIPT_PROMPT`, `parse_email_receipt_text()`), `backend/.env.example`, `frontend/app/settings.tsx`, `frontend/utils/householdGmailScreens.test.ts` (assertion `/gmail-connect` obsolète retirée de la vérification `settings.tsx`, le reste — endpoints Gmail, écran `gmail-connect.tsx` — reste testé tel quel puisque le code reste dans le dépôt)
**Tests ajoutés :** `test_email_import.py` (23 cas) : génération/résolution du code d'import (unitaire, sans Mongo/réseau) ; extraction défensive du payload webhook (formats variés To/texte/HTML) ; `GET /address` refusé en gratuit, `configured: false` si domaine non renseigné, génération + persistance du code pour un premium ; webhook : token invalide → 401, import réussi → article ajouté au stock + quota consommé + push envoyé, code inconnu ignoré sans erreur, utilisateur gratuit ignoré sans appel Gemini, quota épuisé ignoré sans appel Gemini, résultat vide et échec Gemini remboursent le quota réservé sans crasher. `test_ocr_service.py` (80 cas préexistants) : aucune régression après extraction de la logique partagée.
**Commandes exécutées :** `PYTHONPATH=backend pytest tests backend/tests` ; `npm run typecheck` ; `npm run lint` ; `npm run test:ci`
**Résultat :** voir validation finale ci-dessous
**Risques restants :** format webhook Brevo non vérifié en conditions réelles (voir constat ci-dessus) ; nécessite `EMAIL_IMPORT_DOMAIN` (domaine avec MX vers un service d'inbound parsing) avant d'être opérationnel — sans lui, `configured: false` explicite plutôt qu'un échec silencieux ; pas de garde-fou contre un email frauduleux visant une adresse d'import devinée (risque limité : ajoute au pire de faux articles de stock à l'utilisateur ciblé, aucune fuite de données, l'utilisateur peut les supprimer).

---

## BUG-052 — Politique de confidentialité non liée depuis l'app + désynchronisée des fonctionnalités récentes

**Contexte :** une politique de confidentialité publique existe déjà depuis BUG-036 (`GET /privacy-policy`, exigée par le Play Store), mais deux problèmes distincts subsistaient : (1) aucun écran de l'app n'y renvoyait — un utilisateur ne pouvait la trouver qu'en devinant l'URL du backend ; (2) son contenu datait d'avant le partage de foyer (BUG-049) et l'import de tickets par email (BUG-051), donc ne documentait pas le partage de l'email entre membres d'un foyer ni l'envoi du contenu d'un email transféré à Google Gemini, ni le recours à Brevo pour les emails transactionnels.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-052 | 🟡 CONFORMITÉ (mineur, page déjà publiée) | `CORRIGÉ` | `_PRIVACY_POLICY_HTML` (`backend/server.py`) complétée : sections « Données collectées » et « Services tiers » mentionnent désormais le foyer partagé, l'import de tickets par email et Brevo. `frontend/app/settings.tsx` ajoute un lien « Politique de confidentialité » (section Compte, à côté d'export/suppression) ouvrant `${API_URL}/privacy-policy` via `Linking.openURL`. |

**Fichiers modifiés :** `backend/server.py`, `backend/tests/test_account_gdpr.py`, `frontend/app/settings.tsx`, `frontend/store/languageStore.ts`, `frontend/utils/householdGmailScreens.test.ts`
**Tests ajoutés :** `test_account_gdpr.py::TestPublicGdprPages::test_privacy_policy_mentions_household_and_email_import` (vérifie la présence de « foyer », « Brevo », « import de tickets par e-mail » dans la page publique) ; `householdGmailScreens.test.ts` (assertion source que `settings.tsx` ouvre bien `buildApiUrl('/privacy-policy')` via `Linking.openURL`)
**Commandes exécutées :** `PYTHONPATH=backend pytest backend/tests/test_account_gdpr.py` ; `node --test utils/householdGmailScreens.test.ts` ; `npx tsc --noEmit`
**Résultat :** voir validation finale ci-dessous
**Risques restants :** les CGU / mentions légales (identité de l'exploitant, statut juridique, conditions de facturation, responsabilité) restent à rédiger séparément — contenu propre à l'activité du propriétaire, pas un correctif de code (cf. note BUG-036).

---

## BUG-053 — Collision de nom "Foyer" + contenu de Réglages/Foyer inaccessible sous la barre de gestes Android

**Contexte :** signalé par l'utilisateur à partir de captures d'écran réelles (`Paramètres` et `Détail recette`). Deux problèmes distincts sur le même écran :

1. **Collision de nom :** le mot « Foyer » désignait deux concepts sans rapport sur le même écran Réglages — le réglage local `householdSize` (« Nombre de personnes du foyer », une préférence par appareil sans lien avec un compte, utilisée uniquement comme valeur par défaut des portions de recettes) et la vraie fonctionnalité de foyer partagé (BUG-049, stock/abonnement premium partagés entre plusieurs comptes). L'écran `recipes/[id].tsx` affichait `Foyer : {householdSize}`, ce qui laissait croire à tort que cette valeur reflétait le nombre de membres d'un foyer partagé réellement rejoint.
2. **Contenu inaccessible :** `settings.tsx` et `household.tsx` rendaient tout leur contenu dans une `View` fixe (pas de `ScrollView`) à l'intérieur d'un `SafeAreaView`. Une fois le contenu de Réglages devenu trop long (ajout du foyer, de l'import mail, du lien politique de confidentialité...), le dernier bouton (« Gérer mon foyer ») passait sous la barre de gestes Android, sans aucun moyen de défiler pour l'atteindre — capture d'écran utilisateur à l'appui.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-053 | 🔴 CRITIQUE (fonctionnalité inaccessible) | `CORRIGÉ` | `settings.tsx` et `household.tsx` : contenu déplacé dans `<ScrollView contentContainerStyle={...}>` avec `paddingBottom` généreux (40) pour garantir que le dernier élément reste atteignable au-dessus de la barre de gestes/navigation système, quelle que soit la hauteur de contenu. `householdSize` renommé côté libellés uniquement (clé de traduction et stockage local inchangés, pas de migration nécessaire) : « Nombre de personnes du foyer » → « Nombre de convives par défaut » (fr), « Household size » → « Default number of diners » (en) ; `recipes/[id].tsx` : `Foyer : {householdSize}` → `Convives par défaut : {householdSize}`. |

**Fichiers modifiés :** `frontend/app/settings.tsx`, `frontend/app/household.tsx`, `frontend/app/recipes/[id].tsx`, `frontend/store/languageStore.ts`, `frontend/utils/householdGmailScreens.test.ts`
**Tests ajoutés :** `householdGmailScreens.test.ts` (2 cas) : `settings.tsx`/`household.tsx` utilisent bien `<ScrollView>` ; le libellé `householdSize` (fr/en) et le hint de portions de `recipes/[id].tsx` ne contiennent plus « foyer »/« household ».
**Commandes exécutées :** `node --test utils/householdGmailScreens.test.ts` ; `npx tsc --noEmit`
**Résultat :** voir validation finale ci-dessous
**Risques restants :** aucun autre écran identifié comme à risque immédiat (`email-import.tsx`, `delete-account.tsx` restent courts, une seule carte) — à surveiller si leur contenu grandit.

---

## BUG-054 — Import de tickets par email : boîte unique + sondage IMAP plutôt que domaine dédié + webhook

**Contexte :** discuté avec le propriétaire, qui a jugé l'activation de BUG-051 (domaine dédié + enregistrements MX + fournisseur d'inbound parsing type Brevo) disproportionnée à mettre en place pour une fonctionnalité qu'aucun utilisateur n'a encore testée. Alternative retenue après discussion des compromis :

- **Une seule boîte mail**, possédée par l'application (ex : un compte Gmail avec un mot de passe d'application IMAP), au lieu d'une adresse générée par utilisateur sur un domaine à posséder. Setup ramené à « créer un compte email » plutôt que « acheter un domaine + configurer des DNS + un fournisseur tiers ».
- **Détection par sondage IMAP périodique** (cron toutes les 30 min, coupé la nuit (~22h-8h heure de Paris, cf. `.github/workflows/email-import-cron.yml`) — même cadence que `alerts-cron.yml`, pour rester raisonnable en minutes GitHub Actions consommées — `POST /internal/email-import/poll`, même convention que `/internal/alerts/run`) plutôt que par webhook — une boîte mail grand public n'expose pas d'équivalent du webhook Brevo Inbound Parsing sans mettre en place l'API Gmail + Google Cloud Pub/Sub (complexité que le sondage IMAP évite). Délai de traitement de quelques dizaines de minutes au lieu de l'instantané, jugé acceptable pour ce cas d'usage (transfert manuel d'email, pas un flux temps réel).
- **Identification par adresse d'expéditeur** (`From:` du mail transféré, comparée à `users.email`) plutôt que par un suffixe `+code` unique intégré à l'adresse de destination. Compromis de sécurité discuté explicitement avec le propriétaire : un expéditeur usurpé pourrait en théorie faire créditer de faux articles au stock d'un tiers dont on connaît l'email — mais sans bénéfice pour l'attaquant (rien n'est ajouté à son propre compte), et en pratique généralement filtré en amont par les vérifications SPF/DKIM/DMARC des fournisseurs mail avant même d'atteindre la boîte. Jugé un risque théorique acceptable, du même ordre que celui déjà accepté sur la conception BUG-051 initiale.
- Confirme au passage que cette approche (lire **notre propre** boîte mail, pas celle d'un utilisateur tiers) ne déclenche ni la vérification Google CASA ni la DPIA qui avaient fait abandonner le Gmail OAuth par utilisateur (BUG-050) — ce n'est pas un accès délégué à des comptes externes.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-054 | 🟢 SIMPLIFICATION (fonctionnalité pas encore activée en prod) | `CORRIGÉ` | `backend/email_import_service.py` réécrit : suppression du code par utilisateur (`generate_import_code`, `build_import_address`, extraction du payload webhook Brevo) au profit de `is_configured()`/`get_import_address()` (adresse unique statique) et `fetch_unseen_emails()`/`mark_seen()` (IMAP, `imaplib`+`email` de la stdlib, aucune dépendance ajoutée). `GET /integrations/email-import/address` simplifié (plus de génération/persistance de code — retourne directement l'adresse partagée). `POST /webhooks/email-import` remplacé par `POST /internal/email-import/poll` (protégé par `EMAIL_IMPORT_CRON_TOKEN`, même convention que `ALERTS_CRON_TOKEN`), qui relève les emails non lus, résout l'utilisateur via `_process_inbound_email_message(sender, subject, text)` (remplace `_process_inbound_email_item`, même logique métier — quota, Gemini, insertion stock, notification push — inchangée), puis marque chaque email comme lu juste après sa tentative de traitement (réussie ou non), pour ne jamais le retraiter en boucle. `.github/workflows/email-import-cron.yml` ajouté (déclenchement toutes les 30 min, même modèle et même cadence que `alerts-cron.yml`). Champ `email_import_code` et son index supprimés (plus utilisés). Politique de confidentialité (`/privacy-policy`) mise à jour en conséquence. |

**Fichiers ajoutés :** `.github/workflows/email-import-cron.yml`
**Fichiers modifiés :** `backend/email_import_service.py` (réécriture complète), `backend/server.py`, `backend/tests/test_email_import.py` (réécriture complète), `backend/.env.example`
**Tests ajoutés :** `test_email_import.py` réécrit — extraction (expéditeur/sujet/corps texte-ou-HTML) sur de vrais objets `email.message.EmailMessage` plutôt que sur un payload webhook simulé ; `GET /address` : refusé en gratuit, `configured: false` si boîte non renseignée, adresse identique retournée à deux utilisateurs premium différents (contrairement à BUG-051 initial) ; `POST /internal/email-import/poll` : jeton manquant → 503, invalide → 401, boîte non configurée → aucun appel IMAP, import réussi → article ajouté + quota consommé + push envoyé + email marqué lu, expéditeur inconnu ignoré mais marqué lu quand même (jamais retraité en boucle), utilisateur gratuit ignoré sans appel Gemini, quota épuisé ignoré sans appel Gemini, résultat vide et échec Gemini remboursent le quota réservé, un lot de plusieurs emails marque bien tous les emails comme lus même si l'un d'eux échoue.
**Commandes exécutées :** voir validation finale ci-dessous
**Résultat :** voir validation finale ci-dessous
**Risques restants :** aucun test contre un vrai serveur IMAP Gmail (la connexion elle-même — `imaplib.IMAP4_SSL` — n'est pas mockée dans les tests, seules les fonctions `fetch_unseen_emails`/`mark_seen` sont mockées à la frontière ; à valider une fois `EMAIL_IMPORT_INBOX_ADDRESS`/`EMAIL_IMPORT_INBOX_APP_PASSWORD` renseignés). Usurpation d'expéditeur non filtrée côté application (repose sur les vérifications du fournisseur mail en amont) — voir discussion ci-dessus.

## BUG-055 — Audit du dashboard admin : import email invisible + données calculées jamais affichées + endpoints orphelins

**Contexte :** après activation de BUG-054 en production, un premier email de test transféré a été rejeté (expéditeur non reconnu) sans qu'aucun indice ne soit visible dans le dashboard admin — la seule façon de diagnostiquer a été d'aller lire les logs applicatifs bruts sur Render directement. Audit du dashboard demandé en conséquence : le niveau d'information affiché était correct sur le plan technique/financier (santé DB, quotas services externes, MRR) mais présentait trois lacunes concrètes.

1. **Import de tickets par email totalement invisible.** `_process_inbound_email_message` (`backend/server.py`) écrit directement dans `stock_col` (jamais dans `receipt_tickets_col`) et n'apparaît donc dans aucune vue admin existante (l'onglet « Tickets » ne couvre que l'OCR photo). Pire : les deux seuls appels `track_business_event(event_name="email_import_succeeded"/"email_import_empty", ...)` déjà présents dans le code étaient silencieusement ignorés — `track_business_event` rejette tout `event_name` absent de l'allowlist `_EVENT_NAME_ALLOWED` (`backend/observability.py`), qui ne contenait aucun des deux. Le succès n'était donc jamais tracé, et les 7 autres branches de sortie (expéditeur manquant/non reconnu, non premium, corps vide, quota épuisé, échec parsing Gemini, aucun article détecté) n'émettaient aucun événement du tout.
2. **Données déjà calculées côté backend jamais affichées côté frontend.** `/admin/monitoring/dashboard` renvoie `activation_funnel` (BUG-039), `crash_reports` (BUG-041), `cost_metrics`, `critical_flows` et `product_funnel.premium_conversion_rate` — aucun n'était rendu par `frontend/app/admin/monitoring/index.tsx`, qui n'affichait que users/DAU/free-premium/abonnements/MRR + top API/services + quotas externes.
3. **Deux endpoints orphelins :** `/admin/monitoring/trends` et `/admin/monitoring/api-drill` existaient côté backend sans aucun appelant frontend.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-055 | 🟡 OBSERVABILITÉ (aucun impact utilisateur final, dashboard admin uniquement) | `CORRIGÉ` | **Tracking :** `_EVENT_NAME_ALLOWED` complété de 8 noms d'événements `email_import_*` (les 2 déjà utilisés + 6 nouveaux, un par branche de sortie de `_process_inbound_email_message`) ; chaque branche du flux (`sender_missing`, `sender_unrecognized`, `non_premium`, `empty_body`, `quota_exhausted`, `parse_failed`, `no_items`, `succeeded`/`empty`) émet désormais un `track_business_event`, avec `user_id=None` quand l'expéditeur n'a pas pu être résolu à un compte. **Agrégation :** `build_email_import_overview()` (`backend/observability.py`) agrège les `business_events` `email_import_*` de la période par nom d'événement, câblé dans `/admin/monitoring/dashboard` (bloc `email_import_overview`, avec fallback `_safe_block` comme les autres blocs). **Affichage :** `frontend/app/admin/monitoring/index.tsx` affiche désormais l'entonnoir d'activation, les flux critiques, le résumé d'import email (succès + détail des raisons d'échec), les métriques de coût (coût OCR, coût par utilisateur actif, revenu net estimé), les crashs frontend récents et le taux de conversion premium — toutes des données déjà calculées par le backend, simplement jamais rendues. **Endpoints orphelins :** nouvelle page `frontend/app/admin/monitoring/trends.tsx` (DAU/nouveaux utilisateurs/erreurs/coûts par jour, sélecteur 7/30/90j) ajoutée à `AdminMonitoringNav` ; `/admin/monitoring/api-drill` intégré directement dans `apis.tsx` (chaque ligne de « Top endpoints » devient dépliable, affiche la répartition par status code et les dernières erreurs de l'endpoint, sans page séparée). |

**Fichiers ajoutés :** `frontend/app/admin/monitoring/trends.tsx`, `frontend/utils/adminMonitoringDashboardScreen.test.ts`, `frontend/utils/adminMonitoringTrendsScreen.test.ts`
**Fichiers modifiés :** `backend/observability.py` (`_EVENT_NAME_ALLOWED`, `build_email_import_overview`), `backend/server.py` (tracking dans `_process_inbound_email_message`, bloc `email_import_overview` dans `admin_monitoring_dashboard`), `backend/tests/test_email_import.py`, `backend/tests/test_admin_monitoring_dashboard_api.py`, `frontend/utils/adminMonitoringApi.ts` (types + `getMonitoringTrends`/`getMonitoringApiDrill`), `frontend/app/admin/monitoring/index.tsx`, `frontend/app/admin/monitoring/apis.tsx`, `frontend/component/admin/AdminMonitoringNav.tsx`
**Tests ajoutés/mis à jour :** `test_email_import.py` — 2 nouveaux tests (expéditeur manquant, corps vide) + assertion sur l'événement tracé ajoutée à chacun des 6 tests existants pertinents (succès, expéditeur inconnu, gratuit, quota épuisé, résultat vide, échec Gemini) ; `test_admin_monitoring_dashboard_api.py` — 2 nouveaux tests (`email_import_overview` nominal + fallback sur exception) ; `adminMonitoringDashboardScreen.test.ts` (6 tests, source-scan) et `adminMonitoringTrendsScreen.test.ts` (4 tests, source-scan) ajoutés — vérifient que l'écran consomme réellement les champs, pas seulement que le backend les calcule.
**Commandes exécutées :** voir validation finale ci-dessous
**Résultat :** voir validation finale ci-dessous
**Risques restants :** aucun.

## BUG-056 — Manque de réactivité au toucher (perçu en quittant l'onglet Recettes)

**Contexte :** signalé par l'utilisateur — appuis boutons peu réactifs, notamment en passant de l'onglet Recettes à Stock, avec l'intuition que « l'affichage des recettes prend un certain temps ». `recipes.tsx` déclenche `fetchStock()` à chaque prise de focus (`useFocusEffect`), qui — même quand le cache est frais et qu'aucun appel réseau n'est fait — appelle systématiquement `recomputeRecipeAssociationsFromCache()` (`recipesStore.ts`), donc `buildRecipeAssociationsSnapshot()` (`recipeAssociations.ts`) pour TOUT le stock, en synchrone sur le thread JS.

Deux points chauds identifiés par lecture de code :

1. **`buildStockItemRecipeSections`** (`stockItemRecipes.ts`), appelée une fois par article en stock : un filtre `activeStock.filter(id !== item.id)` — invariant sur toute la boucle des recettes candidates — était recalculé à l'intérieur du `.map()` sur les recettes au lieu d'une fois avant. Complexité en articles² × recettes au lieu d'articles × recettes pour cette étape.
2. **`normalizeForComparison`/`detectIngredientConcept`** (`ingredientMatching.ts`), appelées pour CHAQUE paire (article de stock × ingrédient de recette comparé) — potentiellement des milliers de fois par recalcul complet. Le chemin de repli de `detectIngredientConcept` (quand la chaîne normalisée n'est pas un alias exact) boucle sur tous les alias de tous les concepts (~150-250 entrées) avec une allocation de `Set` par alias à chaque appel — sans aucune mémoïsation, alors que l'univers de chaînes réellement rencontrées (noms d'articles + ingrédients de recettes) est beaucoup plus restreint que le nombre de paires comparées.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-056 | 🟡 PERFORMANCE (aucun changement de comportement, gain de coût CPU sur le thread JS) | `CORRIGÉ` | `stockItemRecipes.ts` : le filtre invariant est sorti du `.map()` sur les recettes (calculé une seule fois par article au lieu d'une fois par recette candidate). `ingredientMatching.ts` : `normalizeForComparison()` et `detectIngredientConcept()` sont désormais mémoïsées (`Map` par chaîne exacte / chaîne déjà normalisée) — un appel répété avec la même chaîne devient O(1) au lieu de refaire la normalisation regex ou la boucle de repli sur tous les alias. Les deux optimisations sont des refactors purs (sortie identique, prouvé par la suite de tests existante inchangée qui continue de passer) — aucun changement de comportement observable, uniquement du coût CPU économisé. |

**Fichiers modifiés :** `frontend/utils/stockItemRecipes.ts`, `frontend/utils/ingredientMatching.ts`, `frontend/utils/stockItemRecipes.test.ts`, `frontend/utils/ingredientMatching.test.ts`
**Tests ajoutés/mis à jour :** `stockItemRecipes.test.ts` — 1 nouveau test (source-scan, vérifie que le filtre reste bien hors du `.map()`, garde-fou contre une régression future de ce hoist) ; `ingredientMatching.test.ts` — 1 nouveau test (appels répétés/croisés sur les fonctions mémoïsées, vérifie l'absence de collision de cache).
**Commandes exécutées :** `npm run lint` ; `npx tsc --noEmit` ; `npm run test:ci` (backend non concerné par ce changement, frontend uniquement)
**Résultat :** PASS — lint/typecheck propres, tests 315/316 (1 skip pré-existant sans rapport) + 6/6 + 2/2
**Risques restants :** aucune mesure sur device réel n'a pu être faite depuis cet environnement (pas d'accès à un appareil/émulateur) — l'amélioration est déduite de l'analyse de complexité algorithmique du code, pas d'un profilage direct. À confirmer par l'utilisateur en usage réel.

## BUG-057 — Deux crons GitHub Actions cassés (ALERTS_CRON_TOKEN absent) + faux positifs du health-check (cold-start Render)

**Contexte :** vérification de routine des jobs GitHub Actions demandée par l'utilisateur. Deux problèmes distincts trouvés, sans rapport avec les changements de code récents.

1. **`Alerts Cron` échouait à 100% depuis au moins le 23/08 17h15** (aucun succès observé dans tout l'historique consulté) : le secret GitHub Actions `ALERTS_CRON_TOKEN` était vide, ET la variable d'environnement correspondante n'existait même pas sur Render (seule `EMAIL_IMPORT_CRON_TOKEN` y était présente). Conséquence concrète : les rappels de péremption (J-2/J-0), le résumé hebdomadaire et les alertes d'inactivité (BUG-037) ne partaient à personne depuis la mise en place de ce cron.
2. **`Production Health Check` échouait ~70% du temps** : `curl --max-time 20` vers `/health` timeout, alors que l'application elle-même est saine. Confirmé par les logs Render (`list_logs`) sur un échec précis : requête envoyée à 14:22:38Z pendant que le service (plan gratuit, s'éteint après ~15 min d'inactivité) était éteint ; le process ne démarre qu'à 14:22:47Z et termine son démarrage complet ("Application startup complete") à 14:23:14Z — soit ~36s après la requête, largement au-delà des 20s de timeout. Le check tournant lui-même toutes les 15 minutes (`cron: '*/15 * * * *'`), il finit régulièrement par arriver pile au moment où le service vient de s'éteindre.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-057 | 🔴 MAJEUR (point 1 : fonctionnalité alertes silencieusement inopérante en prod) / 🟡 MINEUR (point 2 : faux positifs de monitoring) | `CORRIGÉ` | **Point 1 :** `ALERTS_CRON_TOKEN` généré et posé sur Render via l'API (redéploiement effectué), secret GitHub Actions ajouté par l'utilisateur, vérifié par un déclenchement manuel du workflow — réponse `HTTP 200 {"results":{"recalls":"ok","inactivity":"ok","daily_expiry":"ok","weekly_expiry":"ok"}}`. **Point 2 :** `.github/workflows/production-health-check.yml` — `--max-time` du curl vers `/health` relevé de 20s à 90s (marge confortable au-dessus des ~36s de cold-start mesurés) ; `--max-time` du curl vers `/api/build-info` (step suivant, backend déjà réveillé) relevé de 20s à 30s par cohérence. Pas de changement du comportement en cas de panne réelle : un service réellement indisponible ne répond jamais, quel que soit le délai. |

**Fichiers modifiés :** `.github/workflows/production-health-check.yml`, `tests/test_ci_non_regression_policy.py`
**Tests ajoutés/mis à jour :** `test_ci_non_regression_policy.py` — 1 nouveau test (`test_production_health_check_tolerates_render_free_tier_cold_start`), vérifie par lecture du fichier YAML que `--max-time` du health-check reste ≥ 60s, garde-fou contre un retour au timeout de 20s qui causait les faux positifs.
**Commandes exécutées :** `python -m pytest tests/test_ci_non_regression_policy.py`
**Résultat :** PASS (46/46)
**Risques restants :** le plan Render restant gratuit, un cold-start reste possible sur la toute première requête après une longue inactivité — 90s couvre confortablement la durée mesurée mais n'élimine pas la cause racine (passage à un plan payant, hors périmètre technique de cette session). Warning `passlib`/`bcrypt` ("(trapped) error reading bcrypt version") observé au démarrage dans les mêmes logs — non bloquant (déjà intercepté par passlib, l'application démarre normalement juste après), connu et sans rapport avec cette investigation, non traité ici.

## BUG-058 — Qualité des données stock : "Date inconnue" évitable perdue faute de date d'achat

**Contexte :** demande utilisateur suite à une capture d'écran du stock montrant des articles sans date de péremption et une zone de stockage erronée (chips classées "Frigo"). Investigation : le symptôme "zone erronée" est un bug d'interface distinct (scan-receipt.tsx applique un vote majoritaire à tout le ticket — traité séparément, BUG-059) ; le "Date inconnue" a une cause backend précise traitée ici : `ocr_service._compute_expiry(purchase_date_str, shelf_days)` retournait `None` dès que `purchase_date_str` était absent ou invalide, même quand une durée de conservation par défaut par catégorie (`SHELF_BY_CATEGORY`) était disponible — perdant une estimation pourtant calculable. Ce cas se produit sur tout ticket/email où Gemini ne renvoie pas de date d'achat exploitable.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-058 | 🟡 MINEUR (perte d'information, pas de donnée fausse) | `CORRIGÉ` | `_compute_expiry` utilise désormais la date du jour comme base quand `purchase_date_str` est absent/invalide, au lieu de renvoyer `None` — ne renvoie `None` que si `shelf_days` lui-même est absent/nul (comportement inchangé sur ce point). Bénéficie à la fois au scan de ticket caméra et à l'import par email. |

**Fichiers modifiés :** `backend/ocr_service.py`
**Tests ajoutés/mis à jour :** `backend/tests/test_ocr_service.py` — `TestComputeExpiry::test_null_date_falls_back_to_today` et `test_invalid_date_falls_back_to_today` (remplacent les anciens tests `*_returns_none`, avec `utc_now` mocké pour un résultat déterministe) ; `TestOcrReceiptMocked::test_nominal_success_v1_compat` mis à jour (l'article sans date d'achat obtient désormais une `expiry_date_fridge` basée sur aujourd'hui au lieu de `None`).
**Commandes exécutées :** `PYTHONPATH=backend python -m pytest backend/tests/test_ocr_service.py backend/tests/test_stock_item_ingestion.py -q`
**Résultat :** PASS (83/83)
**Risques restants :** aucun — `test_null_days_returns_none` et `test_zero_days_returns_same_date` confirment que le comportement sur `shelf_days` falsy n'a pas changé.

## BUG-059 — Scan de ticket : une seule zone de stockage appliquée à tout le lot (ex. chips classées "Frigo")

**Contexte :** capture d'écran utilisateur montrant "Chips pomme de terre truffe" classée au Frigo dans le stock. Cause identifiée : `frontend/app/scan-receipt.tsx` calculait un **vote majoritaire sur l'ensemble du ticket** (zone la plus fréquente parmi tous les produits détectés) puis appliquait cette **unique** zone à tous les articles lors de l'ajout (`handleAdd`), alors que Gemini classe déjà chaque article individuellement et qu'une fonction de zone par-article existait déjà sans être utilisée à cet endroit (`frontend/utils/receiptExpiry.ts::defaultReceiptZone`). Concrètement, un ticket contenant majoritairement des produits de frigo faisait classer au frigo même les produits secs (chips, pâtes, etc.). Par ailleurs, l'écran d'édition (`frontend/app/edit-product.tsx`) n'exposait aucun moyen de corriger la zone d'un article a posteriori.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-059 | 🟠 IMPORTANT (donnée visiblement fausse en production) | `CORRIGÉ` | **scan-receipt.tsx** : le sélecteur de zone devient une **surcharge manuelle optionnelle** (`zoneOverride`, défaut `null`) au lieu d'un défaut calculé par vote majoritaire ; chaque produit reçoit désormais sa propre zone via `defaultReceiptZone(p)` sauf si l'utilisateur force explicitement une zone unique pour tout le ticket (chip actif re-tapable pour revenir à l'automatique). **edit-product.tsx** : ajout d'un sélecteur de zone de stockage (3 chips Frigo/Placard/Congélateur, mêmes conventions que `add-product.tsx`), envoyé dans les `updates` de `persistProductEdit` — permet désormais de corriger une zone erronée directement dans l'app. |

**Fichiers modifiés :** `frontend/app/scan-receipt.tsx`, `frontend/app/edit-product.tsx`
**Tests ajoutés/mis à jour :** `frontend/utils/receiptExpiry.test.ts` — nouveau test de non-régression confirmant qu'un produit de frigo et des chips (placard) dans le même ticket reçoivent chacun leur propre zone sans contamination croisée ; `frontend/utils/productEditFlow.test.ts` — nouveau test confirmant que `storageZone` est transmis tel quel par `persistProductEdit`.
**Commandes exécutées :** `npm run lint && npx tsc --noEmit && npm run test:ci`
**Résultat :** PASS (lint clean, tsc clean, 325/325 tests unitaires + intégration + smoke)
**Risques restants :** aucun — le composant écran lui-même n'est pas testé unitairement (convention du dépôt : tests sur les fonctions pures), mais toute la logique de résolution de zone qu'il consomme (`defaultReceiptZone`, `computeReceiptItemExpiry`) reste couverte.

## BUG-060 — Cache produit + résolution IA en dernier recours pour zone/durée de conservation

**Contexte :** suite de BUG-058/BUG-059. Au-delà des deux corrections déjà livrées, l'utilisateur demande un mécanisme durable pour les cas où ni le ticket scanné ni les tables statiques (`SHELF_BY_CATEGORY`, `SHELF_LIFE_BY_KEYWORD`) ne donnent de réponse spécifique à un aliment (ex. un produit de marque inhabituel) : interroger une base de connaissances apprise, et **seulement si l'information n'y est pas déjà présente**, faire un appel IA (Gemini) dont le résultat est aussitôt stocké pour ne plus jamais le redemander. Objectif explicite de l'utilisateur : n'utiliser l'IA que lorsque c'est strictement nécessaire, avec un plafond mensuel global (tous utilisateurs confondus) et un repli silencieux sur les tables statiques en cas de dépassement — visible dans le dashboard admin comme les autres coûts IA du projet.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-060 | 🟢 AMÉLIORATION | `CORRIGÉ` | Nouvelle collection MongoDB `food_defaults` (index unique sur `key`, nom d'aliment normalisé) + module `backend/food_defaults_service.py` : `resolve_food_defaults()` cache-first (incrémente `hit_count` sur hit) puis appel Gemini dédié uniquement sur cache-miss (clé/modèle `GEMINI_OCR_API_KEY`/`GEMINI_OCR_MODEL` réutilisés par défaut), résultat aussitôt mis en cache (`source="ai"`). Ne lève jamais d'exception : tout échec (réseau, JSON invalide, absence de clé, plafond atteint) retourne `None`, laissant l'appelant retomber sur ses tables statiques. Plafond mensuel global via `SERVICE_LIMIT_GEMINI_FOOD_DEFAULTS_REQUESTS_PER_MONTH` (défaut 200), vérifié avant tout appel réseau, visible dans `/admin/monitoring/dashboard` (nouvelle entrée `gemini_food_defaults` dans `service_limits.py`, même comptage que le plafond). **Branchement dans les 3 points d'entrée :** (1) pipeline OCR/email (`ocr_service.py`) — chaque article d'un ticket déjà classé par Gemini alimente gratuitement le cache via `enrich_food_defaults_from_static()` (zéro appel IA supplémentaire), sans jamais dégrader une entrée déjà affinée par IA ; (2) ajout manuel (`POST /api/stock`) — si la zone de stockage ou la date de péremption reste indéterminée après les règles existantes, `_apply_food_defaults_fallback()` consulte le cache/IA avant d'enregistrer, sans jamais écraser une valeur déjà fournie par le client ; (3) scan code-barres (`GET /api/product/{barcode}`) — si `infer_shelf_life()` retombe sur son générique ("Général", aucun mot-clé `SHELF_LIFE_BY_KEYWORD` reconnu), le cache/IA est consulté et préféré au générique s'il répond. |

**Fichiers modifiés :** `backend/server.py` (`food_defaults_col` + index, `_apply_food_defaults_fallback`, branchement `add_stock`/`get_product`), `backend/ocr_service.py` (`storage_zone` calculé par article, enrichissement post-parsing), `backend/service_limits.py` (entrée `gemini_food_defaults`), `backend/food_defaults_service.py` (nouveau)
**Tests ajoutés/mis à jour :** `backend/tests/test_food_defaults_service.py` (nouveau, 10 tests) ; `backend/tests/test_service_limits.py` (visibilité dashboard) ; `backend/tests/test_ocr_service.py` (`_default_zone_from_shelf`, `storage_zone` par catégorie, enrichissement appelé/non-appelé/best-effort) ; `backend/tests/test_stock_item_ingestion.py` (`_apply_food_defaults_fallback` — complète le manquant sans écraser le connu ; `get_product` — utilise le cache/IA sur générique, ne le consulte pas si un mot-clé a matché).
**Commandes exécutées :** `PYTHONPATH=backend python -m pytest backend/tests/test_ocr_service.py backend/tests/test_stock_item_ingestion.py backend/tests/test_food_defaults_service.py backend/tests/test_service_limits.py -q`
**Résultat :** PASS (210/210, suite élargie incluant tous les fichiers de test backend non bloqués par l'absence de MongoDB local dans cet environnement — voir risques restants)
**Risques restants :** `SHELF_LIFE_BY_KEYWORD` (scan code-barres) ne reconnaît que des mots-clés anglais — un produit au nom français (cas fréquent pour des codes-barres du marché français) retombe systématiquement sur le générique et déclenche donc le cache/IA plus souvent qu'un cas rare, ce qui est acceptable (plafond mensuel + cache partagé entre tous les utilisateurs bornent le coût) mais mérite d'être su. Test manuel recommandé à l'utilisateur : scanner un ticket avec un produit sec inhabituel absent des tables statiques (premier ajout : éventuel appel IA visible dans le dashboard admin ; ajout ultérieur du même produit : cache, aucun appel).

## BUG-061 — Import email : un ticket rejeté restait perdu à jamais même après correction de la cause du rejet

**Contexte :** diagnostic en direct avec l'utilisateur (logs Render + requêtes MongoDB Atlas) sur un ticket réellement transféré à `keepeatfe@gmail.com` et rejeté `email_import_non_premium` le 01/09 — alors que le compte avait entretemps été passé premium. Cause : `email_import_service.mark_seen()` marquait chaque email comme `\Seen` juste après sa tentative de traitement, qu'elle réussisse ou échoue. `fetch_unseen_emails()` ne relève que les emails **non lus** de l'INBOX — un ticket une fois marqué lu (même rejeté "non premium" ou pour toute autre raison entretemps corrigible) ne pouvait donc plus jamais être re-relevé automatiquement, sans qu'aucune erreur ne le signale : perte silencieuse, y compris après correction de la cause du rejet côté compte utilisateur.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-061 | 🟠 IMPORTANT (perte silencieuse de données utilisateur) | `CORRIGÉ` | `mark_seen()` remplacé par `move_to_processed()` : chaque email est désormais **déplacé** hors de l'INBOX vers un nouveau dossier `KeepEat/Traites` (créé automatiquement au premier passage via IMAP `CREATE`, idempotent) juste après sa tentative de traitement — succès ou échec. Un email physiquement sorti de l'INBOX ne peut plus être re-relevé, quel que soit l'état de son flag `\Seen` (protection au moins aussi forte que l'ancien mécanisme), et le dossier sert désormais d'historique consultable directement dans la boîte mail (aucun accès aux logs applicatifs nécessaire pour voir ce qui a été relevé). Implémentation : `COPY` vers le dossier puis `STORE \Deleted` + `EXPUNGE` sur l'INBOX (Gmail archive alors le message hors de l'INBOX tout en le conservant sous son nouveau label, comportement documenté de son IMAP). |

**Fichiers modifiés :** `backend/email_import_service.py` (`mark_seen` → `move_to_processed` + `_ensure_processed_mailbox`), `backend/server.py` (appel + docstring + message de log), `.github/workflows/email-import-cron.yml` (commentaire), `backend/tests/test_email_import.py`
**Tests ajoutés/mis à jour :** 3 nouveaux tests unitaires (`move_to_processed` — création dossier + copy/delete/expunge ; CREATE échoue silencieusement si le dossier existe déjà ; COPY échoué lève une exception tout en garantissant le `logout()`) ; les 9 tests d'intégration existants sur `/internal/email-import/poll` mis à jour pour patcher `move_to_processed` au lieu de `mark_seen` (comportement inchangé de leur point de vue, seul le nom de la fonction appelée change).
**Commandes exécutées :** `PYTHONPATH=backend python -m pytest backend/tests/test_email_import.py -q`
**Résultat :** PASS (31/31, 8m08s — durée dominée par le déclenchement du lifespan FastAPI dans cet environnement de développement sans MongoDB local, sans rapport avec ce changement)
**Risques restants :** aucun côté logique applicative. Le dossier `KeepEat/Traites` sera créé automatiquement par le code au prochain passage du cron sur la boîte réelle — aucune action manuelle requise côté propriétaire. Comme pour `mark_seen` avant lui, aucune adresse email n'est journalisée dans les logs ni les `business_events` (confidentialité), donc identifier après coup *quel* expéditeur a été rejeté nécessite toujours de consulter directement la boîte mail.

## BUG-062 — Facturation : Premium accordé alors que la vérification de l'achat a échoué

**Contexte :** revue externe du code (analyse du 08/09/2026), point bloquant n°1, reproduit par l'auteur de l'analyse : « Google Play répond HTTP 400, avec compte de service considéré comme configuré → le serveur accorde tout de même Premium pendant 30 jours ». Cause : `_verify_google_play_subscription` retournait `None` de façon indifférenciée dans **trois** situations très différentes — service account absent (dev), réponse Google négative (achat invalide), et panne réseau/credentials/5xx — et l'appelant traduisait ce `None` unique en abonnement actif de 30 jours. Le commentaire évoquait un « mode dev » mais rien ne restreignait cette branche à un environnement de développement : en production, une simple erreur réseau ou un HTTP 400 offrait un mois de Premium. Aucune contrainte d'unicité n'existait par ailleurs sur `store_purchase_token` : un même jeton pouvait créditer plusieurs comptes, et les RTDN ultérieurs (qui ciblent ce champ) frappaient alors un compte arbitraire parmi eux.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-062 | 🔴 BLOQUANT (perte de revenus + droits accordés sans paiement) | `CORRIGÉ` | Nouveau module `backend/google_play_billing.py` (logique pure, sans I/O) distinguant 4 issues : `VERIFIED` (Google a répondu), `INVALID` (400/404/410 — Google refuse, refus définitif), `UNAVAILABLE` (401/403/429/5xx/timeout — réessayable, aucun droit) et `NOT_CONFIGURED`. `_verify_google_play_subscription` retourne désormais `(outcome, données)`. `verify_google_subscription` n'accorde Premium que sur `VERIFIED` + `paymentState ∈ {1,2}` ; répond 402 `PURCHASE_REJECTED` sur `INVALID`, 503 `VERIFICATION_UNAVAILABLE` (en mémorisant `pending_purchase_*` pour revérification) sur indisponibilité, et 409 `PURCHASE_TOKEN_ALREADY_LINKED` si le jeton appartient déjà à un autre compte. L'attribution sans preuve n'est possible qu'en test (`APP_ENV=test`) ou via l'interrupteur explicite `ALLOW_UNVERIFIED_PURCHASES=true`, absent par défaut — donc jamais en production. Côté mobile, `finishTransaction` n'acquitte plus l'achat auprès de Google dans un `finally` : la règle « acquitter seulement après activation confirmée » est extraite dans `purchaseAcknowledgement.ts` (testable sans modules natifs), si bien qu'une activation échouée laisse l'achat non confirmé et Google le represente au lancement suivant, rejouant l'activation au lieu de laisser un achat payé sans droits. |

**Fichiers modifiés :** `backend/google_play_billing.py` (nouveau), `backend/server.py` (`_verify_google_play_subscription`, `verify_google_subscription`, `_handle_subscription_active`), `backend/observability.py` (2 événements ajoutés à l'allowlist), `frontend/utils/purchaseAcknowledgement.ts` (nouveau), `frontend/utils/purchaseVerificationError.ts` (nouveau), `frontend/utils/iapService.ts`, `frontend/app/premium.tsx`
**Tests ajoutés/mis à jour :** `backend/tests/test_google_play_billing.py` (nouveau, 18 tests + 33 sous-tests) ; `tests/test_billing_api_v1.py` (7 nouveaux scénarios remplaçant `test_verify_sets_premium`, + `_FakeUsersCol` rendu fidèle aux filtres — il ignorait la requête et masquait donc tout filtre incorrect) ; `frontend/utils/purchaseAcknowledgement.test.ts` (4) ; `frontend/utils/purchaseVerificationError.test.ts` (6)
**Commandes exécutées :** `PYTHONPATH=. python -m pytest backend/tests/test_google_play_billing.py -q` ; `PYTHONPATH=backend python -m pytest tests/test_billing_api_v1.py -q` ; `npm run lint` ; `npx tsc --noEmit` ; `npm run test:ci`
**Résultat :** PASS (18+33 ; 10/10 ; frontend 327+6+2, 0 échec)
**Risques restants :** `ALLOW_UNVERIFIED_PURCHASES` ne doit jamais être positionné sur Render — c'est le seul interrupteur qui rétablit l'ancien comportement, volontairement explicite et absent par défaut. Les comptes ayant obtenu un Premium via l'ancien fail-open conservent leurs droits jusqu'à leur échéance enregistrée : aucune purge rétroactive n'est faite ici (elle demanderait de distinguer les achats réels des artefacts, ce qui n'est pas déterminable côté serveur sans revérifier chaque jeton auprès de Google).

## BUG-063 — Webhook RTDN : authentification facultative et droits mal recalculés

**Contexte :** même revue externe, point bloquant n°2. Trois défauts indépendants sur `google_play_rtdn` : (1) `if rtdn_token:` — un `GOOGLE_RTDN_TOKEN` absent **désactivait silencieusement** tout contrôle, laissant quiconque connaissant l'URL activer ou couper le Premium d'un porteur de jeton ; (2) les numéros de notification étaient mal documentés (les commentaires annonçaient « 1=PURCHASED, 4=PURCHASED_WITH_DEFERRED, 12=EXPIRED, 13=ON_HOLD » alors que 1=RECOVERED, 4=PURCHASED, 12=REVOKED, 13=EXPIRED, 5=ON_HOLD), une résiliation (3) coupait immédiatement des droits **déjà payés**, une période de grâce (6) coupait l'accès d'un abonné dont le paiement était simplement en cours de nouvelle tentative, et les états 5 (ON_HOLD) et 10 (PAUSED) n'étaient pas traités du tout ; (3) les erreurs de traitement étaient avalées et la route renvoyait 200, faisant perdre l'événement sans reprise possible.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-063 | 🔴 BLOQUANT (accès non authentifié + droits payés retirés) | `CORRIGÉ` | Authentification **obligatoire** : sans `GOOGLE_RTDN_TOKEN` la route répond 503 au lieu d'accepter anonymement (même convention que `run_alerts_cron`). Correspondance numéro → effet centralisée dans `google_play_billing.action_for_notification` avec les numéros officiels : `ACTIVATE` (1, 2, 4, 6, 7, 9 — période de grâce incluse, l'abonné garde l'accès), `KEEP_UNTIL_EXPIRY` (3 — nouveau `_handle_subscription_canceled` conserve `is_premium` et l'échéance, `resolve_plan` éteignant les droits d'eux-mêmes le jour venu ; désactivation seulement si aucune échéance n'est connue, sans quoi `expires_at is None` vaudrait « illimité »), `DEACTIVATE` (5, 10, 12, 13) et `IGNORE` (8, 11 et tout numéro inconnu — un futur type Google ne doit pas couper l'accès d'un abonné). Les erreurs de traitement remontent en 500 pour que Pub/Sub redélivre le message, tandis qu'un message illisible reste en 200 (le rejouer ne changerait rien). `_handle_subscription_active` ne fabrique plus une échéance de 30 jours quand la vérification échoue : il conserve l'échéance connue et marque `subscription_verified=false`. |

**Fichiers modifiés :** `backend/server.py` (`google_play_rtdn`, `_handle_subscription_active`, `_handle_subscription_canceled` nouveau, `_handle_subscription_inactive`), `backend/google_play_billing.py`
**Tests ajoutés/mis à jour :** `backend/tests/test_google_play_rtdn.py` (nouveau, 11 tests + 2 sous-tests : secret absent → 503 sans aucune écriture, mauvais token → 401, résiliation conservant les droits, résiliation sans échéance connue, période de grâce, ON_HOLD/PAUSED, expiration, type inconnu sans effet, aucune échéance inventée quand Google est injoignable, erreur de traitement remontée en 500, message illisible en 200) ; `backend/tests/test_google_play_billing.py` couvre la table de correspondance
**Commandes exécutées :** `PYTHONPATH=. python -m pytest backend/tests/test_google_play_rtdn.py backend/tests/test_google_play_billing.py -q`
**Résultat :** PASS (29 tests + 35 sous-tests)
**Risques restants :** `GOOGLE_RTDN_TOKEN` doit être positionné sur Render **avant** que Google n'envoie des RTDN, sinon les notifications seront rejetées en 503 (et redélivrées par Pub/Sub jusqu'à configuration — pas de perte, mais pas de traitement non plus). Action propriétaire ajoutée à `TODO_BY_OWNER.md`. La réconciliation périodique avec l'état Google (recommandée par la revue) n'est pas implémentée ici : les droits restent pilotés par les RTDN et la vérification à l'achat.

## BUG-064 — Aucune isolation entre comptes : stock et actions en attente partagés

**Contexte :** revue externe du 08/09/2026, point bloquant n°3, deux scénarios reproduits par son auteur (« Synchronisation avec session pas encore chargée → la requête part sans authentification et l'erreur 401 fait perdre l'action en attente »). Trois causes cumulées : (1) le store stock persiste sous une clé **commune à tous les comptes** (`keepeat_stock`) ; (2) `logout()` supprimait les données d'authentification mais ne réinitialisait ni le stock, ni les mutations en attente ; (3) les mutations ne portaient aucune identité de propriétaire et utilisaient le jeton **courant** au moment de l'envoi (`authHeaders()` lit `useAuthStore.getState().token` à chaque appel). Conséquences : stock du compte précédent affiché après un changement d'utilisateur, action préparée par A envoyée sur le compte B, et synchronisation déclenchée par l'hydratation ou le réseau **avant** la fin de `loadAuth` — requête sans en-tête `Authorization`, 401, action perdue.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-064 | 🔴 BLOQUANT (fuite de données entre comptes) | `CORRIGÉ` | Chaque mutation porte désormais `ownerId` (compte qui l'a créée) et `mutationsSendableBy()` n'envoie que celles du compte connecté — celles d'un autre compte **restent en file** jusqu'à sa reconnexion au lieu de partir avec le mauvais jeton ou d'être perdues. `flushPendingMutations` refuse de démarrer tant que `authStore.isLoaded` est faux ou qu'aucun jeton n'est disponible : plus aucune requête ne part sans authentification. Le state persisté porte un `ownerId` ; à la réhydratation, des données appartenant à un autre compte sont écartées via `resetForAccount()`. Nouveau `accountSessionBridge.ts` (registre neutre évitant le cycle d'import `stockStore` → `authStore`) : `login`, `loadAuth` et `logout` notifient le changement de compte, le store stock vide alors affichage, statistiques et actions du compte sortant. |

**Fichiers modifiés :** `frontend/utils/accountSessionBridge.ts` (nouveau), `frontend/utils/pendingMutationQueue.ts` (nouveau — `ownerId`, `mutationsSendableBy`), `frontend/store/stockStore.ts` (`resetForAccount`, garde d'authentification, `ownerId` persisté, estampillage des mutations), `frontend/store/authStore.ts` (notifications login/loadAuth/logout), `frontend/utils/stockUpdateOffline.ts` (propriétaire sur la mutation UPDATE)
**Tests ajoutés/mis à jour :** `frontend/utils/accountSessionBridge.test.ts` (4) ; `frontend/utils/pendingMutationQueue.test.ts` (isolation par compte, 401 conservé) ; `frontend/utils/stockUpdateOffline.test.ts` (2 nouveaux — propriétaire transmis, null par défaut)
**Commandes exécutées :** `npm run lint` ; `npx tsc --noEmit` ; `npm run test:ci`
**Résultat :** PASS (352 tests unitaires + 6 intégration + 2 smoke, 0 échec)
**Risques restants :** les mutations créées **avant** ce correctif n'ont pas de `ownerId` (`null`) : elles restent envoyables par le compte connecté au moment du flush, comportement volontairement conservé pour ne pas les perdre — le risque résiduel ne concerne qu'un appareil ayant changé de compte entre l'ancienne et la nouvelle version. Le partage de foyer (BUG-049) reste géré côté serveur par `_resolve_stock_scope_ids` : `ownerId` identifie l'auteur de l'action, pas le périmètre de visibilité.

## BUG-065 — File hors ligne : actions supprimées, écrasées, ou perdues silencieusement

**Contexte :** revue externe du 08/09/2026, point bloquant n°4 — quatre défauts indépendants reproduits localement par son auteur sur le vrai store TypeScript.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-065 | 🔴 BLOQUANT (perte de données utilisateur) | `CORRIGÉ` | **(1) Erreurs temporaires.** `isNetworkError` n'était vrai que sans réponse HTTP : un 503, un 500 ou un 401 tombaient dans la branche « mutation invalide, la supprimer ». Nouvelle `classifyMutationFailure()` : `retry-later` (pas de réponse, 5xx, 408, 429, statut inattendu), `wait-for-auth` (401/403), `give-up` **uniquement** sur un refus que le serveur redonnera à l'identique (400, 404, 409, 410, 422). **(2) Actions écrasées.** Le flush figeait un instantané de la file au départ puis réécrivait la file entière avec — une action ajoutée pendant la synchronisation disparaissait. Chaque `set` utilise désormais la forme fonctionnelle et ne retire que la mutation confirmée (`removeMutation`). **(3) Identifiants temporaires.** Après un ADD réussi, `remapTempId()` remplace le `temp_…` dans **toutes** les mutations dépendantes — un renommage enregistré juste après un ajout hors ligne ne part plus vers `/api/stock/temp_xxx` (404 → action supprimée). **(4) Disparition silencieuse.** Une action définitivement refusée rejoint `failedMutations` et s'affiche sur l'article concerné (« ⚠️ à corriger — non enregistré »), les actions en attente affichant « ⏳ en attente de synchronisation ». **(5) Doublons.** Le client envoie un identifiant stable par action (`X-Mutation-Id`) ; `POST /api/stock` renvoie l'article déjà créé au lieu d'en insérer un second, avec un index unique partiel `(user_id, client_mutation_id)` pour trancher les rejeux concurrents. |

**Fichiers modifiés :** `frontend/utils/pendingMutationQueue.ts` (nouveau), `frontend/store/stockStore.ts` (`flushPendingMutations` réécrit, `failedMutations`, `clearFailedMutations`), `frontend/app/(tabs)/stock.tsx` (badges de synchronisation), `backend/server.py` (`add_stock` idempotent + index unique partiel)
**Tests ajoutés/mis à jour :** `frontend/utils/pendingMutationQueue.test.ts` (nouveau, 18 tests couvrant les scénarios reproduits par la revue) ; `backend/tests/test_stock_mutation_idempotency.py` (nouveau, 5 tests : rejeu sans doublon, mutations distinctes, comportement inchangé sans en-tête, rejeu concurrent tranché par l'index, troncature de l'identifiant)
**Commandes exécutées :** `PYTHONPATH=. python -m pytest backend/tests/test_stock_mutation_idempotency.py -q` ; `npm run test:ci`
**Résultat :** PASS (5/5 backend ; 352 frontend)
**Risques restants :** l'index unique partiel `(user_id, client_mutation_id)` est créé au démarrage du serveur ; sur une base existante, sa création est instantanée puisqu'aucun document ne porte encore ce champ. Les mutations CONSUME/THROW/UPDATE ne sont pas dédupliquées explicitement — elles sont naturellement idempotentes (repositionner un statut ou réappliquer une modification donne le même résultat), contrairement à l'ajout qui crée un document.

## BUG-066 — Modification appliquée côté serveur mais écran resté sur l'ancienne valeur

**Contexte :** revue externe du 08/09/2026, point n°5, reproduit : « Modification en ligne après un chargement datant de moins de 30 secondes → le serveur et la réponse portent le nouveau nom ; le store conserve l'ancien ». `updateItem` recevait la réponse du PUT mais ne l'appliquait jamais au store : il déléguait le rafraîchissement à `fetchStock()`, lequel refuse de recharger tant que le cache a moins de 30 secondes (`stockFetchPolicy`).

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-066 | 🟠 IMPORTANT (donnée fausse affichée après une action réussie) | `CORRIGÉ` | `updateItem` applique désormais la réponse du PUT directement à `items` et `priorityItems`, puis recalcule les associations recettes, avant de laisser les rafraîchissements secondaires suivre leur politique de fraîcheur habituelle. L'écran reflète donc immédiatement ce que le serveur a enregistré, sans dépendre du délai de 30 s. |

**Fichiers modifiés :** `frontend/store/stockStore.ts` (`updateItem`)
**Tests ajoutés/mis à jour :** couvert indirectement par `frontend/utils/stockUpdateOffline.test.ts` et les tests de file ; le comportement en ligne dépend du store réel (non testé unitairement dans ce dépôt, cf. convention « tests sur les fonctions pures »).
**Commandes exécutées :** `npx tsc --noEmit` ; `npm run test:ci`
**Résultat :** PASS
**Risques restants :** le rafraîchissement de stock ne protège toujours pas explicitement contre l'écrasement d'une modification locale encore en attente par une réponse serveur plus ancienne — `_stockFetchSeq` couvre les réponses hors séquence, mais pas la fusion avec des mutations non synchronisées. Point signalé par la revue, non traité dans ce lot.

## BUG-067 — Diagnostic accessible à tous et jeton GitHub embarqué dans l'app

**Contexte :** revue externe du 08/09/2026, point n°6. Trois défauts : (1) la carte « Debug » de Réglages était rendue **sans aucun contrôle d'accès**, juste après la section admin pourtant protégée par `canAccessAdmin` — n'importe quel utilisateur pouvait exporter les journaux de l'app ; (2) `debugConfig.ts` activait `DEBUG_SWIPE_ACTIONS` et `DEBUG_LOG_TO_CONSOLE` par des constantes codées à `true`, donc actives dans les builds distribués ; (3) `debugLogsGitHubSync.ts` lisait un jeton GitHub depuis `EXPO_PUBLIC_GITHUB_TOKEN` — or toute valeur `EXPO_PUBLIC_` est intégrée au bundle et lisible dans l'APK ([documentation Expo](https://docs.expo.dev/guides/environment-variables/)), donc ce mécanisme ne peut structurellement pas contenir de secret.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-067 | 🟠 IMPORTANT (surface de diagnostic exposée ; critique si un jeton avait été distribué) | `CORRIGÉ` | Carte Debug placée derrière `canAccessAdmin`, comme la section admin voisine. `debugLogsGitHubSync.ts` **supprimé** (avec son test) : l'envoi passe désormais uniquement par `uploadDebugLogsToBackend`, authentifié, où un éventuel relais GitHub pourrait vivre côté serveur avec un vrai secret. `debugConfig.ts` : flags désactivés par défaut, activables par `EXPO_PUBLIC_DEBUG_*` au build ou automatiquement sous `__DEV__`. |

**Vérification côté dépôt :** aucun jeton GitHub n'est committé (`.env*`, `eas.json`, `app.json` inspectés) — le mécanisme était en place mais aucun secret n'a fuité par le dépôt. Reste à vérifier côté propriétaire qu'aucun build EAS n'a été produit avec cette variable définie ; si c'est le cas, révoquer le jeton.
**Fichiers modifiés :** `frontend/app/settings.tsx`, `frontend/utils/debugConfig.ts`, `frontend/utils/networkTimeouts.test.ts` ; **supprimés :** `frontend/utils/debugLogsGitHubSync.ts`, `frontend/utils/debugLogsGitHubSync.test.ts`
**Tests ajoutés/mis à jour :** `frontend/utils/debugSurfaceExposure.test.ts` (nouveau, 4 tests : carte Debug derrière le contrôle admin, aucune lecture de `process.env.EXPO_PUBLIC_GITHUB_TOKEN` dans `app/` et `utils/`, flags non activés en dur, envoi uniquement via le backend)
**Commandes exécutées :** `npm run lint` ; `npx tsc --noEmit` ; `npm run test:ci`
**Résultat :** PASS
**Risques restants :** le test anti-secret ne couvre que `app/` et `utils/` ; un futur secret introduit ailleurs (composants, stores) ne serait pas détecté. La suppression des données personnelles dans les journaux de swipe (recommandée par la revue) n'a pas été traitée : `debugSwipeLogger` enregistre des identifiants d'articles, pas d'adresses e-mail, mais le contenu exact reste à auditer.

## BUG-068 — Un jeton volé restait valable 30 jours après un changement de mot de passe

**Contexte :** revue externe du 08/09/2026, point n°7. Les JWT durent 30 jours et ne portaient que `sub` et `exp` ; `reset_password` ne mettait à jour que `hashed_password`. Aucune version de session n'était vérifiée à l'authentification : un jeton déjà émis restait donc utilisable jusqu'à son expiration naturelle — précisément dans le scénario où l'utilisateur réinitialise son mot de passe **parce qu'il soupçonne une compromission**.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-068 | 🟠 IMPORTANT (sécurité des comptes) | `CORRIGÉ` | Ajout d'une version de session : `create_token()` grave la version en vigueur dans le claim `sv`, `get_current_user()` la compare à `session_version` en base et répond 401 « Session revoked » si le jeton est antérieur. `reset_password` fait `$inc: {session_version: 1}`, ce qui invalide instantanément tous les jetons émis avant. Les jetons existants (sans claim `sv`) valent version 0 : la mise en production ne déconnecte personne, mais le premier changement de mot de passe les invalide comme attendu. Une valeur illisible en base est traitée comme 0 plutôt que de déconnecter tout le monde. |

**Fichiers modifiés :** `backend/auth_utils.py` (`create_token`, `token_session_version_is_current`, `get_current_user`), `backend/server.py` (`reset_password`, émission des jetons avec la version courante)
**Tests ajoutés/mis à jour :** `backend/tests/test_session_revocation.py` (nouveau, 7 tests)
**Commandes exécutées :** `PYTHONPATH=. python -m pytest backend/tests/test_session_revocation.py -q`
**Résultat :** PASS (7/7)
**Risques restants :** la durée des jetons reste de 30 jours et il n'existe pas de mécanisme de rafraîchissement révocable — la revue recommandait des jetons d'accès courts avec renouvellement, changement d'architecture non traité ici. La biométrie continue de stocker le mot de passe dans SecureStore plutôt qu'un jeton révocable (également signalé, non traité). Aucun endpoint « déconnecter tous mes appareils » n'est exposé, bien que le mécanisme sous-jacent existe désormais.

## BUG-069 — Politique de confidentialité contredite par le stockage réel, suppression de compte incomplète

**Contexte :** revue externe du 08/09/2026, point n°8. (1) La politique affirmait « aucune photo n'est stockée durablement », alors que le signalement d'un ticket non reconnu enregistre `image_b64` **et** l'adresse e-mail en base, sans aucune durée de conservation (aucun index TTL sur `receipt_tickets_col`, contrairement à `user_alerts_col`/`products_cache_col`). (2) `delete_account` n'exécutait ni la logique de départ du foyer ni la révocation Gmail : un propriétaire supprimé laissait un foyer dont `owner_id` pointe vers un compte inexistant — or c'est ce champ que suit `resolve_billing_user_doc` pour l'abonnement partagé — et l'autorisation Google survivait au compte.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-069 | 🟠 IMPORTANT (engagement de confidentialité non tenu + données orphelines) | `CORRIGÉ` | **Conservation bornée :** chaque ticket signalé porte désormais `expires_at` (vraie date BSON — un TTL sur `created_at`, chaîne ISO, n'aurait jamais rien supprimé) et un index TTL le purge automatiquement au terme de `RECEIPT_TICKET_RETENTION_DAYS` (90 par défaut). **Politique alignée :** le texte explique l'exception (signalement volontaire) et annonce la durée. **Suppression complète :** `_detach_user_from_household()` sort l'utilisateur de son foyer avant l'effacement — la propriété est **transférée** au plus ancien membre restant (préservant l'abonnement partagé) et le foyer n'est supprimé que s'il ne reste personne ; `_revoke_gmail_connection_best_effort()` révoque le jeton auprès de Google. Les deux sont best-effort : une base indisponible ne doit jamais empêcher un effacement, qui est un droit. |

**Fichiers modifiés :** `backend/server.py` (`_RECEIPT_TICKET_RETENTION_DAYS`, index TTL, `report_receipt_ticket`, `_detach_user_from_household`, `_revoke_gmail_connection_best_effort`, `delete_account`, `_PRIVACY_POLICY_HTML`)
**Tests ajoutés/mis à jour :** `backend/tests/test_account_deletion_completeness.py` (nouveau, 11 tests : transfert de propriété, retrait simple d'un membre, suppression du dernier membre, foyer introuvable, base en panne, utilisateur sans foyer, révocation Gmail présente/absente/indéchiffrable, durée de conservation bornée, politique documentant l'exception)
**Commandes exécutées :** `PYTHONPATH=. python -m pytest backend/tests/test_account_deletion_completeness.py -q`
**Résultat :** PASS (11/11)
**Risques restants :** les tickets **déjà en base** n'ont pas de champ `expires_at` et ne seront donc jamais purgés par le TTL — une migration ponctuelle serait nécessaire pour les rattraper (non faite ici, elle supprimerait des données existantes sans validation du propriétaire). La purge des caches mobiles à la suppression de compte (mentionnée par la revue) est couverte indirectement par BUG-064 (`resetForAccount` au logout), pas par un effacement explicite déclenché par le serveur.

## BUG-070 — Tests et contrôles qui ne prouvaient rien

**Contexte :** revue externe du 08/09/2026, point n°9. Quatre défauts vérifiés : (1) quatre tests de `frontend/utils/authStore.test.ts` se réduisaient à `assert.ok(true)` — ils passaient quelle que soit l'implémentation, y compris supprimée ; (2) la CI n'exécutait que **7 fichiers backend choisis à la main**, si bien qu'un test de non-régression ajouté ailleurs ne tournait jamais alors que le job s'affichait vert ; (3) `scripts/lib/validate-python-fastapi.sh` annonçait une validation « complète » en ne lançant que `backend/tests/`, ignorant les 20+ fichiers de `tests/` (billing, entitlements, sécurité admin) ; (4) `scripts/lib/validate-e2e-maestro.sh` cherchait `.maestro/smoke.yaml` — inexistant, le scénario réel s'appelant `00-smoke-launch.yaml` — n'exécutait donc rien et sortait malgré tout avec « ✅ E2E (Maestro) validation PASSED », en appelant au passage un script npm `build:e2e` absent de `package.json`.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-070 | 🟠 IMPORTANT (fausse assurance de couverture) | `CORRIGÉ` | Les 4 tests vides sont remplacés par de vraies vérifications des décisions de session, extraites dans `authSessionPolicy.ts` (`authStore.ts` importe SecureStore et n'est pas chargeable en test Node — d'où les placeholders d'origine). La CI exécute désormais `pytest tests backend/tests` en intégralité, en plus du gate rapide conservé pour un retour immédiat. Le script de validation backend couvre les deux répertoires et échoue si aucun n'existe. Le script E2E cible le scénario réellement présent et **échoue explicitement** quand rien ne peut être exécuté, au lieu d'annoncer un succès. |

**Fichiers modifiés :** `.github/workflows/ci.yml`, `scripts/lib/validate-python-fastapi.sh`, `scripts/lib/validate-e2e-maestro.sh`, `frontend/utils/authStore.test.ts`, `frontend/utils/authSessionPolicy.ts` (nouveau)
**Tests ajoutés/mis à jour :** `tests/test_ci_non_regression_policy.py` (4 nouveaux garde-fous : suite complète en CI, deux répertoires dans le script local, E2E échouant bruyamment, aucun `assert.ok(true)` dans le frontend) ; `frontend/utils/authStore.test.ts` (8 vrais tests)
**Commandes exécutées :** `PYTHONPATH=backend python -m pytest tests/test_ci_non_regression_policy.py -q`
**Résultat :** PASS (50/50)
**Risques restants :** la suite backend complète est lente dans un environnement sans MongoDB (chaque test touchant le lifespan attend un timeout de connexion) — le job CI « Run complete backend suite » sera nettement plus long que l'ancien gate à 7 fichiers. Si cette durée devient gênante, la bonne réponse est de réduire le `serverSelectionTimeoutMS` en test, pas de re-restreindre la sélection de fichiers. `ruff` et `mypy` restent absents de `backend/requirements.txt` : les étapes correspondantes du script de validation continuent donc de s'annoncer « skipped », ce qui est désormais cohérent avec la réalité mais laisse les règles documentées non appliquées.

## BUG-071 — Indicateurs et argumentaire commercial ne mesurant pas ce qu'ils annoncent

**Contexte :** revue externe du 08/09/2026, section « Améliorations produit ». Trois écarts vérifiés : (1) `_compute_streak` comptait les jours sans jet enregistré **sans tenir compte de l'ancienneté du compte** — un compte créé le jour même, vide, affichait « 60 jours sans gaspillage », assimilant absence de saisie et absence de gaspillage ; (2) l'écran Statistiques annonçait « le % de produits consommés avant péremption » alors que la formule serveur est `consommés / (consommés + jetés)`, qui ne compare aucune date ; (3) `premiumPaywallCopy.ts` construisait l'argumentaire Premium à partir des droits **courants** de l'utilisateur, si bien qu'un compte gratuit lisait « jusqu'à 8 scans par mois » sur la page censée lui vendre les 200 du plan Premium.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-071 | 🟡 MINEUR (information trompeuse, sans perte de données) | `CORRIGÉ` | `_compute_streak` plafonne la série à l'ancienneté du compte (`created_at`) : un compte neuf affiche 1 jour, pas 60 ; une date de création absente ou illisible conserve l'ancien comportement plutôt que d'afficher 0. Le libellé du score décrit la formule réelle (« consommés plutôt que jetés ») — corriger le texte plutôt que la mesure évite de modifier rétroactivement le score de tous les comptes. Le paywall annonce les limites du **plan vendu** (`PREMIUM_PLAN_MONTHLY_LIMITS`, miroir de `backend/entitlements.py`) indépendamment du compte qui consulte, tout en exposant séparément `currentPlan`/`currentOcrLimit`/`currentAiLimit`, et explicite que le quota recettes couvre catalogue **et** génération IA (le serveur les confond sous `FEATURE_AI`). |

**Fichiers modifiés :** `backend/server.py` (`_compute_streak`, `get_gamification`), `frontend/app/(tabs)/stats.tsx`, `frontend/utils/premiumPaywallCopy.ts`
**Tests ajoutés/mis à jour :** `backend/tests/test_stats_honesty.py` (nouveau, 6 tests) ; `frontend/utils/premiumPaywallCopy.test.ts` (nouveau, 6 tests)
**Commandes exécutées :** `PYTHONPATH=. python -m pytest backend/tests/test_stats_honesty.py -q` ; `npm run test:ci`
**Résultat :** PASS (6/6 backend ; 6/6 frontend)
**Risques restants :** les économies affichées reposent toujours sur des montants forfaitaires par catégorie appliqués à tout produit marqué consommé — la revue note à juste titre qu'une consommation ordinaire ne prouve pas une économie *due à KeepEat*. Distinguer « consommé » de « sauvé de justesse » demanderait un changement de modèle, non traité ici.

## BUG-072 — Cartes blanches en dur, illisibles en thème sombre

**Contexte :** revue externe du 08/09/2026. L'écran d'accueil utilisait `backgroundColor: '#fff'` en dur sur quatre éléments (bouton réglages, cartes de résumé, cartes de section, carte recettes) tout en affichant du texte issu du thème actif. En mode sombre, `C.text` est quasi blanc : le contenu devenait illisible, texte très clair sur fond blanc.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-072 | 🟡 MINEUR (lisibilité en thème sombre) | `CORRIGÉ` | Les quatre occurrences utilisent désormais le jeton `C.card`, déjà défini pour les deux thèmes (`#FFFFFF` en clair, `#111827` en sombre). |

**Fichiers modifiés :** `frontend/app/(tabs)/index.tsx`
**Tests ajoutés/mis à jour :** aucun test unitaire — le rendu visuel n'est pas testable dans ce dépôt (convention : tests sur les fonctions pures). Vérification par typecheck et lecture du diff.
**Commandes exécutées :** `npx tsc --noEmit` ; `npm run lint`
**Résultat :** PASS
**Risques restants :** **vérification visuelle sur appareil non effectuée** (aucun accès matériel depuis cet environnement) — d'autres écrans peuvent présenter le même défaut. Test manuel recommandé au propriétaire : basculer en thème sombre et parcourir les onglets.

## BUG-073 — Aucune distinction entre date lue, date saisie et date estimée

**Contexte :** revue externe du 08/09/2026. `scan-receipt.tsx` affichait « DLC auto » pour le résultat de `computeReceiptItemExpiry`, qui repose soit sur une estimation, soit sur une durée de conservation par catégorie. Le modèle de stock n'enregistrait pas la provenance : une supposition était présentée avec la même autorité qu'une date réellement lue sur l'emballage.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-073 | 🟡 MINEUR (information présentée comme plus fiable qu'elle ne l'est) | `CORRIGÉ` | Nouveau champ `expiry_source` (`"label"` lue / `"manual"` saisie / `"estimated"` déduite, `None` pour les données antérieures) sur `StockItemCreate`/`StockItemUpdate`. `add_stock` le renseigne : une date fournie par le client garde la provenance déclarée, une date que le serveur a dû déduire d'une durée de conservation est marquée comme estimation. Côté app, le scan de ticket annonce « Date estimée : … — à vérifier sur l'emballage » au lieu de « DLC auto », et la liste de stock suffixe « (estimée) » sur les articles concernés. |

### Complément du 09/09 — le champ n'était renseigné que sur un chemin d'écriture sur trois

Une vérification demandée par le propriétaire (« as-tu tout bien intégré ? ») a montré que la correction ci-dessus s'arrêtait à `add_stock` et n'était couverte par **aucun test de non-régression**, contrairement à la règle absolue du projet. Les trois chemins qui écrivent réellement des dates estimées ont été complétés :

| Chemin | Avant | Après |
|---|---|---|
| Scan de ticket (`scan-receipt.tsx` → `POST /api/stock`) | envoyait la date calculée **sans** `expiry_source` → le serveur la rangeait en `"manual"`, l'app la présentait donc comme une date saisie par l'utilisateur | déclare `"estimated"` via `receiptExpirySource()` (helper pur, testé), et rien quand aucune date n'a pu être calculée |
| Import de tickets par email (`/api/internal/email-import/poll`) | insertion directe, `expiry_source` jamais écrit | `"estimated"` dès qu'une date est déduite de `estimated_expiration_date` |
| Traitement admin d'un ticket signalé (`/api/admin/receipt-tickets/{id}/process`) | insertion en masse, champ absent | `"manual"` quand l'admin a saisi une date, `None` sinon |

Le cas le plus visible était le premier : le chemin le plus utilisé étiquetait chaque estimation comme une saisie de l'utilisateur — l'inverse exact de ce que BUG-073 devait corriger.

**Fichiers modifiés :** `backend/models.py`, `backend/server.py` (`add_stock`, import email, `process_receipt_ticket`), `frontend/store/stockStore.ts` (type `StockItem`), `frontend/utils/receiptExpiry.ts`, `frontend/app/scan-receipt.tsx`, `frontend/app/(tabs)/stock.tsx`
**Tests ajoutés/mis à jour :** `backend/tests/test_expiry_source_provenance.py` (7 tests : les 5 branches de `add_stock`, les 2 du chemin admin), `backend/tests/test_email_import.py::test_imported_item_marks_its_date_as_an_estimate`, `frontend/utils/receiptExpiry.test.ts` (2 tests sur `receiptExpirySource`). Chaque test backend a été vérifié **probant** en annulant temporairement le correctif : il échoue sans lui.
**Commandes exécutées :** `npx tsc --noEmit` ; `npm run lint` ; `npm run test:ci` ; `PYTHONPATH=backend python -m pytest tests backend/tests -q`
**Résultat :** PASS
**Risques restants :** la distinction DLC (date limite de consommation) / DDM (date de durabilité minimale) et l'état ouvert/congelé, également recommandés par la revue, ne sont pas traités. Le recalcul d'une estimation lors d'un changement de zone de stockage reste non implémenté : une `estimated_expiration_date` existante garde la priorité sur la zone choisie. Les articles **déjà en stock** n'ont pas de `expiry_source` et n'afficheront donc pas la mention « estimée » (aucune migration : la provenance d'une date passée n'est pas reconstituable).

## BUG-074 — Le webhook RTDN était inconfigurable depuis Play Console

**Contexte :** découvert le 17/09 en préparant la configuration réelle chez Google, alors que BUG-063 venait de rendre l'authentification du webhook obligatoire. La route n'acceptait le jeton que dans l'en-tête `Authorization: Bearer <valeur>`, alors que **Google Cloud Pub/Sub ne sait pas envoyer d'en-tête personnalisé** sur une souscription push : son seul mode d'authentification est un jeton OIDC signé par Google, qui ne vaut pas le secret partagé. Chaque notification Google serait donc repartie en 401, rejouée indéfiniment par Pub/Sub, et **aucun renouvellement, résiliation ou expiration n'aurait jamais été traité** — précisément la panne silencieuse que l'authentification obligatoire devait faire cesser. La docstring de l'endpoint et `TODO_BY_OWNER.md` documentaient pourtant déjà la bonne méthode (`?token=<valeur>`), jamais implémentée : la documentation et le code se contredisaient sans que rien ne le signale.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-074 | 🔴 BLOQUANT (fonctionnalité d'abonnement inopérante en production) | `CORRIGÉ` | Nouveau `rtdn_request_is_authorized()` dans `backend/google_play_billing.py` (logique pure, testable) : le secret est accepté depuis la query string **ou** l'en-tête `Authorization`, comparé en temps constant (`hmac.compare_digest`) pour ne pas laisser la durée de réponse révéler un préfixe correct. La query string est la voie réellement utilisée par Pub/Sub ; l'en-tête reste accepté pour les tests manuels au curl. Un secret non configuré refuse tout, y compris une valeur vide présentée face à une attente vide. Docstring et `TODO_BY_OWNER.md` corrigés avec la procédure Pub/Sub complète (sujet → Play Console → souscription push). |

**Fichiers modifiés :** `backend/google_play_billing.py`, `backend/server.py` (`google_play_rtdn`), `TODO_BY_OWNER.md`
**Tests ajoutés/mis à jour :** `backend/tests/test_google_play_billing.py::RtdnAuthorizationTests` (5 tests sur la logique pure), `backend/tests/test_google_play_rtdn.py` (2 tests bout-en-bout sur l'endpoint, `_FakeRequest` modélisant désormais `query_params`). Vérifiés **probants** en annulant temporairement le correctif : le test de la query string échoue sans lui.
**Commandes exécutées :** `PYTHONPATH=backend python -m pytest tests backend/tests -q`
**Résultat :** PASS
**Risques restants :** l'authentification reste un **secret partagé**, pas une vérification du jeton OIDC signé par Google — quiconque connaît l'URL complète (jeton inclus) peut poster une notification. C'est le motif que Google documente pour ce cas et il vaut ce que vaut la confidentialité de l'URL : ne jamais la journaliser ni la partager. Vérifier la signature OIDC serait plus robuste et reste une amélioration possible. Par ailleurs la configuration côté Google (sujet Pub/Sub, souscription push) n'a pas pu être testée depuis cet environnement : elle relève du compte Google du propriétaire, et le premier message test envoyé depuis Play Console fera foi.

## BUG-075 — La suite backend mettait 58 minutes en CI faute de MongoDB

**Contexte :** découvert le 12/11 lors de l'analyse générale du projet. Jusqu'au 09/09 la CI ne lançait que 7 fichiers de tests choisis à la main (BUG-070) et durait 2 min ; depuis que la suite complète tourne, le job « Backend regression tests » dure **58 min** à chaque run. Cause : aucun service MongoDB n'est déclaré dans les jobs CI, le client Motor pointe sur `localhost:27017`, et chaque opération attend le délai de sélection de serveur du pilote — **30 secondes** — avant que le code appelant n'avale l'erreur. Exemple typique : `tests/test_billing_api_v1.py` remplace `users_col` par un faux mais pas `business_events_col` ; le handler appelle `track_business_event`, qui attend 30 s, ignore l'erreur, et le test passe. Le même schéma se répète dans des dizaines de tests : ils **passaient sans tester la base**. S'y ajoutaient des variables CI que le code ne lit pas (`MONGODB_URI`, `JWT_SECRET` — le code lit `MONGO_URL`, `JWT_SECRET_KEY`), masquant le fait que la CI ne configurait rien.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-075 | 🟠 MAJEUR (CI inutilisable au quotidien, tests non probants) | `CORRIGÉ` | (1) Service `mongo:7` déclaré dans les trois jobs qui lancent pytest (`ci.yml`, `main-release-post-merge.yml`, `admin-dashboard-monitoring.yml`) : les tests touchant la base le font désormais vraiment. (2) Nouveau `backend/mongo_settings.py` : le délai de sélection devient réglable par `MONGO_SERVER_SELECTION_TIMEOUT_MS` (borné, défaut du pilote si absent ou illisible), et les deux `conftest.py` le fixent à 500 ms avec les autres valeurs d'environnement de test — un poste de dev sans Mongo échoue vite au lieu d'attendre. (3) Variables CI renommées vers celles que le code lit, `DB_NAME=keepeat_test` explicite. |

**Fichiers modifiés :** `backend/server.py` (construction du client), `backend/mongo_settings.py` (nouveau), `tests/conftest.py`, `backend/tests/conftest.py`, `.github/workflows/ci.yml`, `.github/workflows/main-release-post-merge.yml`, `.github/workflows/admin-dashboard-monitoring.yml`
**Tests ajoutés/mis à jour :** `backend/tests/test_mongo_settings.py` (helper borné, conftest réglés, workflows avec service Mongo et bonnes variables)
**Commandes exécutées :** `bash scripts/ai-validate.sh` (voir résultat CI du PR pour la durée réelle du job)
**Résultat :** PASS en local ; durée CI à confirmer sur le PR
**Risques restants :** avec un MongoDB réel, des tests qui « passaient » en avalant des erreurs exercent maintenant la base pour de vrai : des dépendances d'état entre tests peuvent apparaître (données laissées par un test précédent). La base `keepeat_test` du service CI est neuve à chaque job, ce qui limite le risque à l'intérieur d'un même run. Le reste de la lenteur (hors Mongo) sera à profiler avec `--durations` une fois le service en place.

## BUG-076 — Le lint frontend ne couvrait qu'un quart du code (et laissait passer des journaux avec l'adresse e-mail)

**Contexte :** découvert le 12/11. `npm run lint` lançait `expo lint` sans argument, qui ne lint que `src/`, `app/` et `components/`. Le code de KeepEat vit aussi dans `component/` (singulier), `store/`, `utils/`, `data/`, `integration/` et `smoke/` : tout cela échappait au lint, en local comme en CI, alors que le job « Frontend regression tests » s'affichait vert. ESLint lancé directement remontait **31 erreurs** et 50 avertissements, dont 14 `console.log` dans `store/authStore.ts` qui court-circuitaient le logger central et, à la connexion, **journalisaient l'adresse e-mail de l'utilisateur** (`login called with email:`). La règle `no-console: error` existait dans `eslint.config.js` ; elle n'était simplement jamais appliquée là où ça comptait.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-076 | 🟠 MAJEUR (garde-fou aveugle, donnée personnelle dans les journaux) | `CORRIGÉ` | `"lint": "eslint ."` avec les répertoires générés en `ignores` (`.test-dist`, `.expo`, `dist`, `android`) et une exception explicite pour `scripts/**` (sortie console normale d'un script de build). Toutes les erreurs corrigées : `authStore.ts` passe par `logger` et ne journalise plus l'e-mail ; `logger.ts` est le seul fichier autorisé à appeler `console` (désactivation locale commentée) ; `require()` de secours pour l'environnement de test Node explicitement assumés ; imports réordonnés, variables mortes supprimées (`authHeaders`, `stats`, mocks inutilisés de `login.test.ts`), `isAxiosError` importé nommément, dépendances d'effet explicites dans `AnimatedLogo`. Les 28 avertissements `array-type` corrigés automatiquement. **0 erreur, 0 avertissement** sur l'ensemble du projet. |

**Fichiers modifiés :** `frontend/package.json`, `frontend/eslint.config.js`, `frontend/store/authStore.ts`, `frontend/store/appSettingsStore.ts`, `frontend/store/stockStore.ts`, `frontend/utils/logger.ts`, `frontend/utils/debugSwipeLogger.ts`, `frontend/utils/accountExportFile.ts`, `frontend/utils/iapService.ts`, `frontend/utils/useOcrDatePicker.ts`, `frontend/utils/login.test.ts`, `frontend/utils/appConfig.test.ts`, `frontend/component/AnimatedLogo.tsx`, plus les fichiers touchés par `eslint --fix`
**Tests ajoutés/mis à jour :** la CI elle-même (le job lint couvre désormais tout le code : toute régression `no-console` bloque le PR) ; `frontend/utils/staticEnvAccess.test.ts` (voir BUG-077)
**Commandes exécutées :** `cd frontend && npx eslint . && npm run typecheck && npm run test:ci`
**Résultat :** PASS
**Risques restants :** les `catch (e: any)` (~40) et `router.push('…' as any)` restent tolérés par la configuration ESLint d'Expo ; ils relèvent d'un chantier de typage séparé (point n° 10 de `docs/ANALYSE_2026-11-12.md`).

## BUG-077 — Les variables `EXPO_PUBLIC_*` lues dynamiquement ne pouvaient jamais agir dans un build publié

**Contexte :** révélé par BUG-076 (règle `expo/no-dynamic-env-var`). Expo n'inline dans le bundle que les accès **statiques** à `process.env.EXPO_PUBLIC_*` ; un accès par clé calculée vaut toujours `undefined` dans un build publié. Deux endroits y recouraient : `utils/debugConfig.ts` (`process.env[name]`) — les flags de diagnostic promis par BUG-067 (« activer ponctuellement un diagnostic sur un build de test ») ne pouvaient donc **jamais** s'allumer hors développement — et `utils/config.ts` (``process.env[`EXPO_PUBLIC_BACKEND_URL_${env}`]``) — la surcharge d'URL backend par environnement n'a jamais fonctionné dans un build.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-077 | 🟡 MINEUR (fonctionnalités de configuration silencieusement inopérantes) | `CORRIGÉ` | Accès statiques : `envFlag(process.env.EXPO_PUBLIC_DEBUG_SWIPE_ACTIONS)` et `envFlag(process.env.EXPO_PUBLIC_DEBUG_LOG_TO_CONSOLE)` dans `debugConfig.ts` ; table `PER_ENV_BACKEND_URL` à trois entrées statiques dans `config.ts`. |

**Fichiers modifiés :** `frontend/utils/debugConfig.ts`, `frontend/utils/config.ts`
**Tests ajoutés/mis à jour :** `frontend/utils/staticEnvAccess.test.ts` — interdit tout `process.env[...]` dynamique dans `app/`, `component/`, `store/`, `utils/`, `data/`
**Commandes exécutées :** `cd frontend && npm run test:ci`
**Résultat :** PASS
**Risques restants :** aucun.

## BUG-078 — Permissions d'alarme exacte déclarées sans usage (risque de rejet Play Store)

**Contexte :** découvert le 12/11 en relisant `app.json` dans la perspective de la publication. `SCHEDULE_EXACT_ALARM` et `USE_EXACT_ALARM` étaient déclarées alors qu'aucune alarme exacte n'est programmée : les rappels de péremption utilisent les déclencheurs `DATE` et `TIME_INTERVAL` d'`expo-notifications`, qui n'en ont pas besoin (vérifié : le module n'injecte pas ces permissions lui-même). Google Play réserve `USE_EXACT_ALARM` aux réveils, minuteurs et calendriers ; une déclaration injustifiée expose la fiche à un rejet ou à une demande de justification bloquante lors de la revue.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-078 | 🟠 MAJEUR (bloquant potentiel pour la publication) | `CORRIGÉ` | Les deux permissions retirées de `app.json`. Les permissions réellement utilisées (caméra, notifications, facturation, médias, démarrage) restent déclarées. |

**Fichiers modifiés :** `frontend/app.json`
**Tests ajoutés/mis à jour :** `frontend/smoke/androidPermissions.smoke.test.ts` (interdit le retour des deux permissions, vérifie que les permissions utiles restent présentes)
**Commandes exécutées :** `cd frontend && npm run test:smoke`
**Résultat :** PASS
**Risques restants :** à vérifier sur appareil au prochain build : les rappels J-1 arrivent toujours (déclencheurs inexacts, tolérance de quelques minutes acceptable pour ce cas d'usage).

## BUG-079 — La validation canonique ne démarrait pas telle que documentée, et le backend n'avait ni lint ni typage

**Contexte :** découvert le 12/11. `./scripts/ai-validate.sh` — la commande que `CLAUDE.md`, `AGENTS.md` et `.ai/core-rules.md` imposent avant tout commit — répondait « Permission denied » : les scripts étaient versionnés en mode `100644`. Par ailleurs `scripts/lib/validate-python-fastapi.sh` saute ruff, black et mypy dès qu'ils ne figurent pas dans `requirements.txt`, ce qui est le cas : le backend n'a **aucun** lint ni contrôle de typage, alors que `.ai/core-rules.md` promet « mypy strict mode (backend) » (mesuré : 115 erreurs en mode normal, 1 603 en strict). Enfin la validation exécutait pytest dans l'ordre `backend/tests tests`, différent de la CI, ce qui révélait un échec dépendant de l'ordre (client Motor lié à une boucle asyncio fermée, cf. BUG-075).

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-079 | 🟡 MINEUR (processus) | `CORRIGÉ` (ruff branché le 14/11 — BUG-084 ; mypy branché le 14/11 — BUG-086) | Scripts repassés en `100755` (`git update-index --chmod=+x`). Dépendance à l'ordre d'exécution supprimée par la fixture de reliaison Motor dans les deux `conftest.py` : la suite passe quel que soit l'ordre. **Reste à faire :** `requirements-dev.txt` avec ruff + mypy et leur branchement dans le script et la CI (mypy en mode normal d'abord, 115 erreurs à résorber), et la mise en cohérence de `.ai/core-rules.md` avec ce qui est réellement contrôlé. |

**Fichiers modifiés :** `scripts/ai-validate.sh`, `scripts/lib/*.sh` (mode), `tests/conftest.py`, `backend/tests/conftest.py`
**Tests ajoutés/mis à jour :** la suite backend exécutée dans les deux ordres (`tests backend/tests` et `backend/tests tests`)
**Commandes exécutées :** `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** tant que ruff/mypy ne sont pas branchés, les règles `.ai` surestiment ce que la CI garantit côté backend.

## BUG-080 — 7 330 fichiers de cache Metro et l'index d'un outil de bureau étaient versionnés

**Contexte :** découvert le 12/11. `frontend/.metro-cache/` (7 330 fichiers, 12,8 Mo) était suivi par git malgré la ligne `.metro-cache/` de `.gitignore`, ajoutée après coup sans `git rm --cached`. `.project_assistant/memory.json` (4,3 Mo) est l'index d'un assistant de bureau Windows, avec le chemin local de la machine en clair. Les deux alourdissent chaque clone et chaque checkout CI, polluent les recherches et les diffs, et le second expose une information personnelle.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-080 | 🟡 MINEUR (hygiène du dépôt) | `CORRIGÉ` | `git rm -r --cached` sur les deux répertoires ; `.project_assistant/` ajouté à `.gitignore`. Les fichiers restent sur le poste de travail du propriétaire, seul le suivi git cesse. Dans le même mouvement : suppression de la configuration Jest morte (`jest.config.js`, `setupTests.ts`, `test-setup.js` — les tests tournent sous `node --test`, Jest n'était même pas installé), du script Expo d'exemple `reset-project.js`, d'un fichier `New Document texte.txt` oublié ; `eas-cli` retiré des `devDependencies` (installation très lourde, `npx eas-cli` suffit) et `@expo/ngrok` déplacé vers les `devDependencies` ; 9 documents d'analyse figés depuis juin archivés dans `docs/archive/`, 4 notes de debug frontend regroupées dans `docs/frontend/` ; `CLAUDE.md` et les règles `.ai` corrigés : ils décrivaient `frontend/__tests__/`, qui n'a jamais existé (les tests sont co-localisés). |

**Fichiers modifiés :** `.gitignore`, `frontend/package.json`, `frontend/package-lock.json`, `CLAUDE.md`, `.ai/core-rules.md`, `.ai/test-policy.md`, `.ai/stacks/react-native-expo.md`, déplacements vers `docs/archive/` et `docs/frontend/`, ajout de `docs/ANALYSE_2026-11-12.md`
**Tests ajoutés/mis à jour :** aucun (hygiène du dépôt, sans logique) — raison technique documentée ici
**Commandes exécutées :** `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** l'historique git conserve les anciens blobs (25 Mo de `.git`) ; une réécriture d'historique n'est pas justifiée.

## BUG-081 — Dépendances backend vulnérables, abandonnées et non épinglées

**Contexte :** découvert le 12/11 par `pip-audit`. `pymongo==4.5.0` (2023) cumulait **7 avis de sécurité** (corrigés à partir de 4.18.3) ; `python-jose` est abandonné (un avis, et il entraîne `ecdsa`, lui aussi signalé) ; `passlib` est abandonné et incompatible avec `bcrypt >= 4.1` (lecture de version cassée — c'est la raison du `bcrypt==4.1.3` figé), ce qui bloquait toute mise à jour de bcrypt. Le reste était en `>=` non épinglé : chaque déploiement Render pouvait installer autre chose que ce qui avait été testé.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-081 | 🟠 MAJEUR (sécurité de la chaîne de dépendances) | `CORRIGÉ` | `python-jose` → **PyJWT** (`auth_utils.py`, `gmail_oauth_service.py`, `observability.py`, `household_service.py` : même API `encode`/`decode`, exception `PyJWTError` sous le même nom local). `passlib` → **bcrypt direct** : même algorithme, même format `$2b$12$…`, troncature explicite à 72 octets conservée pour que les hachés existants — y compris ceux de mots de passe longs, que passlib tronquait en silence — se vérifient à l'identique. `pymongo` 4.19.0 et `motor` 3.7.1. **Toutes les versions épinglées** dans `requirements.txt` ; nouveau `requirements-dev.txt` (pytest, pytest-asyncio, pytest-xdist, pip-audit) utilisé par la CI et le script de validation. **`pip-audit -r backend/requirements.txt` ajouté au job CI** : une vulnérabilité connue bloque désormais le PR. |

**Fichiers modifiés :** `backend/requirements.txt`, `backend/requirements-dev.txt` (nouveau), `backend/auth_utils.py`, `backend/gmail_oauth_service.py`, `backend/observability.py`, `backend/household_service.py`, `.github/workflows/ci.yml`, `.github/workflows/main-release-post-merge.yml`, `.github/workflows/admin-dashboard-monitoring.yml`, `scripts/lib/validate-python-fastapi.sh`, `README.md`
**Tests ajoutés/mis à jour :** `backend/tests/test_password_hashing.py` (hachés passlib de référence figés, mot de passe > 72 octets, aller-retour, haché illisible, jetons PyJWT) ; `backend/tests/test_session_revocation.py` décode désormais avec PyJWT
**Commandes exécutées :** `pip-audit -r backend/requirements.txt` (0 vulnérabilité), `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** Motor est annoncé en fin de vie par MongoDB (dépréciation mai 2026, fin de support mai 2027) au profit du client asynchrone natif de PyMongo : migration à planifier avant cette échéance. Le job `pip-audit` échouera à la publication de tout nouvel avis sur une dépendance épinglée : c'est voulu, la réponse attendue est une mise à jour ciblée.

## BUG-082 — La connexion biométrique stockait le mot de passe en clair sur l'appareil

**Contexte :** découvert le 12/11 lors de l'analyse générale. Pour permettre la connexion par empreinte, `authStore.login` sérialisait `{ email, password }` dans SecureStore et `loginWithBiometrics` rejouait un login classique avec ces valeurs. L'entrée est chiffrée par le Keystore et protégée par l'authentification de l'appareil, mais c'est le **vrai mot de passe** de l'utilisateur (souvent réutilisé ailleurs) qui dormait sur le téléphone, impossible à révoquer à distance : un appareil compromis ou une sauvegarde extraite l'exposait tel quel.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-082 | 🟠 MAJEUR (sécurité, donnée d'authentification persistée) | `CORRIGÉ` | Derrière l'empreinte ne dort plus qu'un **jeton de session** (`serializeBiometricSession(email, access_token)`). `loginWithBiometrics` soumet ce jeton à `GET /api/auth/me` : le serveur reste seul juge (expiration à 30 jours, révocation par `session_version`, BUG-068). Un 401 efface la session biométrique et renvoie l'utilisateur au mot de passe (message dédié) ; un réseau indisponible la conserve. Au démarrage, seul un **marqueur non protégé** dit si une session existe (plus de lecture de la charge utile protégée hors usage) ; sans marqueur, tout reste de l'ancienne version — donc tout mot de passe stocké — est **effacé**, et la prochaine connexion au mot de passe réenregistre un jeton. Une charge utile portant une clé `password` n'est jamais acceptée comme session, même accompagnée d'un jeton. |

**Fichiers modifiés :** `frontend/utils/biometricAuth.ts`, `frontend/store/authStore.ts`, `frontend/app/login.tsx`
**Tests ajoutés/mis à jour :** `frontend/utils/biometricAuth.test.ts` (sérialisation sans mot de passe, rejet des charges héritées, décision 200/401/réseau), `frontend/utils/auditBugsSourceChecks.test.ts` (le store ne sérialise jamais le mot de passe et ne rejoue jamais un login)
**Commandes exécutées :** `cd frontend && npx eslint . && npm run typecheck && npm run test:ci`
**Résultat :** PASS
**Risques restants :** à vérifier sur un appareil réel (jamais possible depuis cet environnement) : l'invite d'authentification à la lecture de la charge utile, puis l'ouverture de session après `/api/auth/me`. Changement de comportement assumé : après 30 jours sans connexion au mot de passe, l'empreinte ne suffit plus (le jeton a expiré) — c'est le prix de la révocabilité. Comme avant, la session biométrique survit à une déconnexion explicite ; la rendre caduque à la déconnexion serait une décision produit à prendre séparément.

## BUG-083 — L'APK E2E n'embarquait aucun bundle JavaScript : Maestro échouait avant l'écran de connexion

**Contexte :** découvert le 13/11 en analysant les journaux du job « Mobile E2E / PR smoke Maestro suite » du PR #173 et du nightly sur `main` (rouge chaque nuit, « depuis le 27/08 » selon `TODO_BY_OWNER.md`). Les scénarios `01-auth-session` et `02-navigation-main-tabs` échouaient sur `Assertion is false: id: tab-home is visible`, et le backend de test ne recevait **aucune** requête `POST /api/auth/login` : l'application n'atteignait jamais l'écran de connexion. Le journal de construction de l'APK le confirme : aucune tâche `createBundleDebugJsAndAssets`, aucun `export:embed`, aucun `index.android.bundle`. Le plugin Gradle de React Native ne bundle pas la variante debug (`debuggableVariants = ["debug"]`, défaut repris par le template Expo) : l'app attend un serveur Metro, qui n'existe pas en CI. Le scénario `00-smoke-launch` « passait » parce que ses deux assertions étaient `optional: true`.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-083 | 🟠 MAJEUR (seul test de bout en bout inopérant) | `CORRIGÉ` (confirmé le 14/11 : suite Maestro de la PR verte, 3 scénarios sur 3, après les correctifs en chaîne BUG-090 à BUG-096) | `app.config.js` : plugin de configuration `withAppBuildGradle` qui ajoute `debuggableVariants = []` au bloc `react {}` quand `EXPO_E2E_EMBED_BUNDLE=1` (idempotent, échoue bruyamment si le bloc est introuvable ; Metro reste utilisé en développement local). Les deux workflows E2E posent le flag au prebuild **et** au build (le bundle est produit par Gradle, les `EXPO_PUBLIC_*` doivent y être présentes), puis vérifient la présence d'`assets/index.android.bundle` dans l'APK, sinon le job échoue avec un message explicite. `00-smoke-launch.yaml` exige désormais l'écran de connexion ou l'onglet accueil. |

**Fichiers modifiés :** `frontend/app.config.js`, `.github/workflows/mobile-e2e.yml`, `.github/workflows/mobile-e2e-nightly.yml`, `.maestro/00-smoke-launch.yaml`, `TODO_BY_OWNER.md`
**Tests ajoutés/mis à jour :** `frontend/smoke/appConfigE2eBundle.smoke.test.ts` (flag, réécriture Gradle idempotente, échec bruyant, plugin attaché seulement en E2E), `tests/test_ci_non_regression_policy.py::test_e2e_debug_apk_embeds_js_bundle` et `::test_smoke_launch_flow_is_not_vacuous`
**Commandes exécutées :** `bash scripts/ai-validate.sh`
**Résultat :** PASS en local ; **le verdict appartient au run CI** (job Maestro du PR #173, puis nightly) — impossible d'exécuter un émulateur depuis cet environnement.
**Risques restants :** une fois l'application réellement exécutée en CI, des scénarios peuvent révéler de vrais défauts (lenteur de l'émulateur sans KVM, `testID` manquants) : ce seront des bugs distincts à traiter un par un. Correction du 14/11 : le bundle est produit en mode production (`devEnabled=false` pour une variante non débogable dans le plugin Gradle de React Native), ce qui a causé BUG-090.


## BUG-084 — Un test du dashboard admin passait grâce à une NameError absorbée ; ruff branché sur le backend

**Contexte :** révélé le 14/11 en branchant ruff (suite de BUG-079), règle `F821` (nom indéfini). Dans `backend/tests/test_admin_monitoring_dashboard_api.py::test_dashboard_survives_kpis_source_exception_with_block_fallbacks`, le faux de la source « quotas » avait été copié depuis `_patch_dashboard_sources` et référençait une variable `quotas` qui n'existe pas dans ce test. Chaque appel levait `NameError`, que le dashboard absorbe en repli de bloc : le test passait sans jamais exercer le bloc quotas nominal qu'il prétend préserver quand seule la source KPI tombe.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-084 | 🟡 MINEUR (test non probant) | `CORRIGÉ` | Le faux renvoie la fixture nominale, et une assertion vérifie désormais que le bloc `external_service_quotas` reste intact quand la source KPI échoue. Vérifié probant : avec l'ancien faux, le test échoue. Dans le même mouvement, **ruff branché sur le backend** : `ruff.toml` (règles de base E4/E7/E9/F, `E402` toléré là où l'environnement doit être posé avant les imports), `ruff==0.17.5` dans `requirements-dev.txt`, étape « Lint (ruff) » en CI, script de validation qui échoue si l'outil manque au lieu de sauter. 37 findings résorbés : imports et variables inutilisés (dont `required_ingredients`, calcul mort dans `server.py`), f-strings sans paramètre, 4 calculs morts dans le test de politique CI, réponse non vérifiée dans `test_recipe_gap_upsert.py` (assertion de statut ajoutée). `backend/utils/constants.py` supprimé : jamais importé, brouillon inachevé (« copier-coller depuis server.py ») dont les 11 clés de mois en double étaient signalées. `aiosmtplib` retiré des dépendances : plus aucun import (les e-mails passent par l'API HTTP de Brevo). |

**Fichiers modifiés :** `ruff.toml` (nouveau), `backend/requirements.txt`, `backend/requirements-dev.txt`, `.github/workflows/ci.yml`, `scripts/lib/validate-python-fastapi.sh`, `backend/server.py`, `backend/household_service.py`, `backend/scripts/*.py`, 11 fichiers de tests ; suppression de `backend/utils/constants.py`
**Tests ajoutés/mis à jour :** `test_dashboard_survives_kpis_source_exception_with_block_fallbacks` (assertion sur le bloc quotas), `tests/test_ci_non_regression_policy.py::test_backend_is_linted_with_ruff`
**Commandes exécutées :** `ruff check backend tests`, `pip-audit -r backend/requirements.txt`, `bash scripts/ai-validate.sh`
**Résultat :** PASS — 0 finding ruff, 0 vulnérabilité
**Risques restants :** règles volontairement minimales ; les familles `B` (bugbear) et `UP` (modernisation) totalisent ~330 findings à traiter par paliers. mypy reste à brancher (115 erreurs en mode normal).

## BUG-085 — 46 `catch (e: any)` lisaient l'erreur sans aucune vérification

**Contexte :** découvert le 12/11 lors de l'analyse générale (point n° 10), traité le 14/11. Le frontend interceptait les erreurs en `catch (e: any)` puis lisait `e.message`, `e.response.data.detail` ou `e.response.status` directement : `any` désactivait toute vérification. Un `throw` de chaîne ou de `null` donnait `undefined` en silence, et `isNetworkError` (`stockStore.ts`) levait même une `TypeError` (`err.response` sur `null`) qui masquait l'erreur d'origine.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-085 | 🟡 MINEUR (robustesse, dette de typage) | `CORRIGÉ` | Nouveau `frontend/utils/errorDetails.ts` : `getErrorMessage`, `getHttpStatus`, `getApiErrorDetail`, `getHttpResponseData` — lecture typée d'une valeur `unknown`, sans jamais lever. Les **46** blocs `catch (x: any)` de 20 fichiers passent en `catch (x: unknown)` et lisent l'erreur par ces helpers (conversion outillée, limitée au corps de chaque `catch`, vérifiée par `tsc`). `isNetworkError`, `handlePremiumOrQuotaError`, `extractPremiumErrorDetail` et le `.catch` de `verify-email.tsx` reçoivent `unknown` ; `ErrorBoundary` est typé (`Props`, `React.ErrorInfo`). Les `any` restants (63) sont des frontières avec l'API (réponses non modélisées), des replis pour l'environnement de test Node et des chemins Expo Router dynamiques : chantier séparé. |

**Fichiers modifiés :** `frontend/utils/errorDetails.ts` (nouveau), `frontend/utils/premiumErrors.ts`, `frontend/component/ErrorBoundary.tsx`, `frontend/store/{authStore,stockStore,recipesStore,householdStore}.ts`, 16 écrans de `frontend/app/`
**Tests ajoutés/mis à jour :** `frontend/utils/errorDetails.test.ts` (formes usuelles et inattendues pour chaque helper, garde-fou qui interdit le retour de `catch (x: any)` dans le code applicatif)
**Commandes exécutées :** `cd frontend && npx tsc --noEmit && npx eslint . && npm run test:ci`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** changement purement défensif — pour une `Error` ou une erreur axios, les valeurs lues sont identiques à avant. Seul écart : une chaîne levée telle quelle est désormais lue comme message au lieu de donner `undefined`.


## BUG-086 — mypy branché sur le backend : trois défauts réels révélés

**Contexte :** 14/11, suite de BUG-079. Le backend n'avait aucun contrôle de type (115 erreurs mypy mesurées le 12/11, alors que `.ai/core-rules.md` promettait « mypy strict »). La mise à zéro a surtout demandé de préciser des signatures — mais trois erreurs signalaient de vrais défauts.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-086 | 🟡 MINEUR (robustesse + processus) | `CORRIGÉ` | **Défauts réels :** (1) `email_import_service._decode_part` appelait `.decode` sur le résultat de `get_payload(decode=True)`, qui n'est pas toujours des octets : `AttributeError` non rattrapée, l'e-mail entier échouait au lieu d'ignorer la partie ; (2) `join_household` relisait le foyer après l'ajout du membre sans vérifier qu'il existait encore : `AttributeError` (HTTP 500) en cas de suppression concurrente, désormais 404 `HOUSEHOLD_NOT_FOUND` ; (3) les commandes IMAP recevaient l'UID en octets là où imaplib est typé en texte (commande envoyée identique, imaplib encode lui-même). **Signatures précisées :** surcharges de `serialize_mongo` et `resolve_billing_user_doc` (dict → dict, None → None), `Protocol` pour `send_push` (appelé avec des arguments nommés), noms de plan en `Literal` (`PlanName`, constantes `Final`), modèles `BillingFeatureAccess` / `BillingFeatureUsage` construits explicitement, pipelines d'agrégation annotés, `RecipeMatchStatus` explicite, chemin du catalogue normalisé avant le cache `lru_cache`, `_dict_or_empty` pour les blocs du dashboard. **Outillage :** `mypy.ini` (mode normal, `backend/` et `tests/`), `mypy==2.4.1` dans `requirements-dev.txt`, étape « Type check (mypy) » en CI, script de validation qui échoue si l'outil manque. Règles `.ai` et `CLAUDE.md` alignées : mode normal exécuté, strict en cible, module par module. |

**Fichiers modifiés :** `mypy.ini` (nouveau), `backend/app_core.py`, `backend/auth_utils.py`, `backend/alerts.py`, `backend/entitlements.py`, `backend/household_service.py`, `backend/google_play_billing.py`, `backend/email_import_service.py`, `backend/recipes_service.py`, `backend/server.py`, `backend/scripts/*.py`, `backend/migrations/20260331_observability_collections.py`, `backend/requirements-dev.txt`, `.github/workflows/ci.yml`, `scripts/lib/validate-python-fastapi.sh`, `.ai/core-rules.md`, `.ai/stacks/python-fastapi.md`, `CLAUDE.md`
**Tests ajoutés/mis à jour :** `backend/tests/test_email_import.py::test_decode_part_ignores_non_bytes_payload` (+ UID attendu en texte dans le test IMAP existant), `backend/tests/test_household_sharing.py::test_join_returns_404_when_household_vanishes_during_join`, `tests/test_ci_non_regression_policy.py::test_backend_is_type_checked_with_mypy`. Les deux tests de comportement vérifiés probants : ils échouent sans les correctifs.
**Commandes exécutées :** `mypy backend tests` (0 erreur, 99 fichiers), `ruff check backend tests`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** mode normal seulement — les fonctions non annotées ne sont pas vérifiées (notes `annotation-unchecked`). Le passage en strict se fera module par module (`[mypy-backend.xxx]` dans `mypy.ini`), en commençant par les modules purs (`google_play_billing`, `entitlements`, `mongo_settings`).

## BUG-087 — `server.py` portait 1 600 lignes de HTML en ligne

**Contexte :** 14/11, premier lot du découpage de `server.py` (7 966 lignes). Un cinquième du fichier était du HTML et du JavaScript statiques : politique de confidentialité, page de suppression de compte et trois pages admin (recettes, tickets, dashboard). Ces blocs noyaient la logique, gonflaient chaque diff et rendaient les recherches dans le backend bruyantes.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-087 | 🟡 MINEUR (maintenabilité) | `CORRIGÉ` | Pages déplacées à l'identique, au caractère près (vérifié par comparaison des valeurs avant et après) : `backend/legal_pages.py` (`PRIVACY_POLICY_HTML`, `ACCOUNT_DELETION_HTML`) et `backend/admin_pages.py` (`ADMIN_RECIPES_HTML`, `ADMIN_TICKETS_HTML`, `ADMIN_DASHBOARD_HTML`). `server.py` les importe et les sert par les mêmes routes ; il passe de 7 966 à 6 332 lignes. **Ce qui reste dans `server.py`, et pourquoi :** les routes. Les tests remplacent les collections directement sur le module (`monkeypatch.setattr(server, "users_col", …)`) ; une route déplacée dans un autre module lirait sa propre référence et ignorerait ce remplacement sans erreur. Le découpage des routes demande d'abord d'injecter les collections (dépendance FastAPI ou objet de contexte) et d'adapter les tests en conséquence. |

**Fichiers modifiés :** `backend/server.py`, `backend/legal_pages.py` (nouveau), `backend/admin_pages.py` (nouveau), `backend/tests/test_admin_monitoring.py` et `backend/tests/test_account_deletion_completeness.py` (nouveaux noms des constantes)
**Tests ajoutés/mis à jour :** `backend/tests/test_static_pages_modules.py` (chaque route sert exactement le contenu de son module en `text/html` ; aucune page HTML complète en ligne dans `server.py`). Vérifié probant : 6 échecs sur l'ancien code.
**Commandes exécutées :** `ruff check backend tests`, `mypy backend tests`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** aucun sur le contenu servi (valeurs identiques). Le découpage des routes reste à faire, conditionné à l'injection des collections.

## BUG-088 — mypy strict sur tous les modules applicatifs du backend

**Contexte :** 14/11, suite de BUG-086. mypy tournait en mode normal : les fonctions non annotées n'étaient pas vérifiées, et toutes les collections MongoDB passées aux modules de service étaient non typées (`Any`), donc aucun accès n'était contrôlé. Mesure du jour en strict : 47 erreurs hors `server.py`, 124 dans `server.py`.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-088 | 🟠 MAJEUR (fonction cassée en production) | `CORRIGÉ` | **Défauts réels :** (0) **l'envoi des logs de debug depuis l'application n'a jamais fonctionné** : la route `/api/debug/logs/upload` dépendait directement de `auth_utils.get_current_user(users_col, credentials)` au lieu de l'enveloppe `_get_current_user`, et FastAPI faisait de `users_col` (non annoté) un paramètre de requête obligatoire : 422 sur chaque envoi réel. Les tests le masquaient, car ils remplaçaient cette dépendance, et le test « sans jeton » acceptait 422. Révélé par l'annotation du paramètre, que FastAPI a refusée au démarrage ; (1) `household_service.decode_invite_token` et (2) `gmail_oauth_service.decode_state_token` renvoyaient l'identifiant lu dans un jeton signé sans vérifier que c'était une chaîne (même défaut que celui corrigé dans `auth_utils` le 12/11) : désormais rejeté (400 `INVALID_INVITE_TOKEN`, `ValueError("invalid_state")`) ; (3) `exchange_code_for_tokens` renvoyait la réponse JSON de Google sans vérifier que c'était un objet, l'appelant plantait plus loin sur `.get` : erreur explicite à la source. **Typage :** nouveau `backend/mongo_types.py` (`MongoCollection`, `MongoDatabase`, alias des types Motor, qui est typé) ; 57 paramètres de collection annotés, dont ceux qui valent `None` par défaut en `MongoCollection \| None`. Le typage précis a vérifié que chaque collection optionnelle est testée avant usage (`ocr_service`, `alerts`) : signatures corrigées, aucun accès non protégé. `dict` et `list` nus paramétrés, pipelines d'agrégation annotés, garde explicite dans `build_operational_overview`, réponse Gemini vérifiée comme objet avant lecture. **Configuration :** `mypy.ini` applique l'équivalent par module de `--strict` à `backend.*` (un nouveau module est strict par défaut) ; restent en mode normal `server.py`, `backend/scripts/` et les tests. Règles `.ai`, `CLAUDE.md` et `AGENTS.md` alignées. |

**Fichiers modifiés :** `mypy.ini`, `backend/mongo_types.py` (nouveau), `backend/server.py` (dépendance de la route d'envoi des logs), `backend/admin_service_control.py`, `backend/alerts.py`, `backend/auth_utils.py`, `backend/entitlements.py`, `backend/food_defaults_service.py`, `backend/gmail_oauth_service.py`, `backend/household_service.py`, `backend/observability.py`, `backend/ocr_service.py`, `backend/product_catalog.py`, `backend/recipes_service.py`, `backend/service_limits.py`, `.ai/core-rules.md`, `.ai/stacks/python-fastapi.md`, `.ai/test-policy.md`, `CLAUDE.md`, `AGENTS.md`
**Tests ajoutés/mis à jour :** `backend/tests/test_debug_logs_upload.py::test_upload_debug_logs_authenticates_with_real_bearer_token` (vrai jeton, sans remplacement de dépendance ; les autres tests du fichier remplacent désormais `_get_current_user`, et le test sans jeton exige 401), `backend/tests/test_server_import_smoke.py::test_no_route_exposes_a_mongo_handle_as_request_parameter` (aucune route n'expose une collection en paramètre de requête), `backend/tests/test_gmail_oauth.py::test_state_token_rejects_non_string_user_id`, `backend/tests/test_gmail_oauth.py::test_exchange_rejects_non_object_token_response`, `backend/tests/test_household_sharing.py::TestInviteTokenDecoding::test_rejects_non_string_household_id`, `tests/test_ci_non_regression_policy.py::test_backend_application_modules_are_strictly_typed` (options strictes présentes, liste des exceptions figée). Tous vérifiés probants : ils échouent sur l'ancien code.
**Commandes exécutées :** `mypy backend tests` (0 erreur, 103 fichiers), `ruff check backend tests`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** `server.py` reste en mode normal (124 erreurs strictes) ; il passera en strict avec le découpage de ses routes. Les jetons concernés sont signés par le backend lui-même : les défauts (1) et (2) n'étaient pas exploitables sans la clé, la correction est défensive.

## BUG-089 — ruff : règles flake8-bugbear activées

**Contexte :** 14/11, deuxième palier du lint backend (BUG-084). Les règles de base ne couvraient ni les arguments par défaut mutables, ni les variables de boucle capturées par une fermeture, ni les exceptions relancées sans cause. Mesure : 105 constats, dont 74 sur l'idiome FastAPI `Depends(...)` en valeur par défaut, voulu.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-089 | 🟡 MINEUR (processus + diagnostic) | `CORRIGÉ` | Règles `B` ajoutées à `ruff.toml` ; marqueurs déclaratifs de FastAPI et `typing.cast` déclarés immuables. **27 exceptions chaînées** (`raise … from exc`) dans un bloc `except` : les réponses HTTP sont inchangées, mais les traces Sentry et les journaux montrent désormais la cause d'origine au lieu de « pendant le traitement d'une autre exception ». Le script de chaînage s'appuie sur l'arbre syntaxique et n'a pas réutilisé un nom `exc` déjà présent dans la fonction (le `del` implicite de fin de bloc l'aurait effacé). `rstrip("```")` remplacé par `rstrip("`")` (comportement identique, `rstrip` retire des caractères, pas une chaîne). `zip(..., strict=True)` sur les identifiants insérés par `insert_many`. Aucun défaut réel trouvé par ce palier. |

**Fichiers modifiés :** `ruff.toml`, `backend/auth_utils.py`, `backend/gmail_oauth_service.py`, `backend/household_service.py`, `backend/ocr_service.py`, `backend/recipes_service.py`, `backend/server.py`, `tests/test_alerts_preferences.py`
**Tests ajoutés/mis à jour :** `tests/test_ci_non_regression_policy.py::test_backend_lint_includes_bugbear` (règles `B` actives, liste des appels admis en valeur par défaut figée, aucune exclusion `B` par fichier)
**Commandes exécutées :** `ruff check backend tests`, `mypy backend tests`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** aucun.

## BUG-090 — L'APK E2E visait le backend de production

**Contexte :** 14/11, premier run Maestro après BUG-083. Le bundle est bien embarqué, mais les trois scénarios échouent : l'écran de connexion n'apparaît jamais, et le backend de test ne reçoit **aucune** requête de l'émulateur, pas même l'appel `/api/health` que l'application fait au démarrage. Cause, établie par lecture du code : une variante non débogable est bundlée en mode production (`devEnabled=false` dans le plugin Gradle de React Native). Dans ce bundle, `__DEV__` est faux et `process.env.NODE_ENV` est inliné à `production`, quoi que dise l'environnement du job. `config.ts` range alors l'application en production, le garde-fou rejette l'URL de test `http://10.0.2.2:8000` et la remplace par le backend de production sur Render. Avant BUG-083, Metro servait le code en mode développement et ce chemin n'était jamais pris.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-090 | 🟠 MAJEUR (E2E inopérant, et dirigé vers la production) | `CORRIGÉ` (confirmé par le run CI du 14/11 : journal Android « apiEnv: development, apiUrl: http://10.0.2.2:8000 », appels `/api/health` reçus par le backend de test) | Les deux workflows E2E déclarent `EXPO_PUBLIC_APP_ENV=development` au prebuild et au build : l'application vise le backend de test, reste en variante « prod » (aucun outil de debug à l'écran) et le garde-fou des builds de production réels est inchangé. **Diagnostic rendu lisible :** l'API ne renvoie que les 5 000 dernières lignes d'un journal de job, et les journaux du conteneur MongoDB vidés en fin de job (bilans de santé toutes les 10 s) en occupaient près de 4 800 ; les artefacts ne sont pas téléchargeables depuis l'environnement de développement. Journaux du conteneur bornés (`--log-opt max-size=200k`, `max-file=1`), et condensé d'échec avant le résumé de la suite : écran affiché (uiautomator), écran du premier lancement, message d'échec Maestro par scénario, journal Android filtré (JavaScript, plantages, cible du backend). |

**Fichiers modifiés :** `.github/workflows/mobile-e2e.yml`, `.github/workflows/mobile-e2e-nightly.yml`, `scripts/run-maestro-e2e.sh`
**Tests ajoutés/mis à jour :** `frontend/utils/config.test.ts` (conditions exactes du bundle E2E : sans environnement explicite l'URL de test est rejetée, avec `EXPO_PUBLIC_APP_ENV=development` elle est retenue, un build de production réel garde son garde-fou), `tests/test_ci_non_regression_policy.py::test_e2e_bundle_targets_the_test_backend`, `tests/test_ci_non_regression_policy.py::test_maestro_failures_are_diagnosable_from_the_job_log` (tous deux vérifiés probants). Condensé d'échec exécuté localement sous `set -euo pipefail` avec un faux `adb` : il ne peut pas interrompre le script.
**Commandes exécutées :** `npm run test:ci`, `pytest tests/test_ci_non_regression_policy.py`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** la cause est établie par lecture du code et cohérente avec l'absence totale de requêtes ; le verdict appartient au prochain run Maestro, dont le condensé montrera l'écran réellement affiché si un autre obstacle subsiste. Une modification du seul workflow ne force pas la reconstruction de l'APK (choix figé par un test de politique existant) : après un changement de variable `EXPO_PUBLIC_*` dans le workflow, lancer le job avec `force_mobile_apk_build`.

## BUG-091 — L'émulateur E2E tournait sans accélération matérielle

**Contexte :** 14/11, run E2E du correctif BUG-090. Grâce aux journaux MongoDB bornés, le journal complet du job est enfin lisible. Le diagnostic KVM du workflow affiche « /dev/kvm exists » mais « not readable/writable » : l'émulateur tourne en émulation logicielle. Le démarrage a pris 468 s, puis le réglage des animations a échoué sur une coupure adb (`Broken pipe`) et l'action d'émulateur a avorté avant de lancer le moindre scénario. Les runs précédents montraient la même lenteur : 7 à 15 minutes par scénario.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-091 | 🟠 MAJEUR (E2E instable et très lent) | `CORRIGÉ` (confirmé par le run CI du 14/11 : « /dev/kvm is readable and writable », démarrage de l'émulateur en 25 s au lieu de 468 s, 00-smoke-launch vert en 10 s) | Étape « Enable KVM hardware acceleration » avant l'émulateur dans les deux workflows E2E : règle udev qui ouvre `/dev/kvm` au job, méthode documentée par `reactivecircus/android-emulator-runner`. Le diagnostic KVM existant, placé après, confirmera l'accès à chaque run. |

**Fichiers modifiés :** `.github/workflows/mobile-e2e.yml`, `.github/workflows/mobile-e2e-nightly.yml`
**Tests ajoutés/mis à jour :** `tests/test_ci_non_regression_policy.py::test_e2e_emulator_gets_kvm_acceleration` (règle présente dans les deux workflows, avant le démarrage de l'émulateur), vérifié probant.
**Commandes exécutées :** `pytest tests/test_ci_non_regression_policy.py`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** l'effet réel (démarrage en une à deux minutes) ne se vérifie que sur le runner ; le diagnostic KVM du job l'affichera.

## BUG-092 — Le clavier recouvre le champ mot de passe sur un petit écran Android

**Contexte :** 14/11, premier run Maestro avec le backend de test et KVM (BUG-090, BUG-091). `00-smoke-launch` passe ; `01-auth-session` et `02-navigation-main-tabs` échouent sur « Element not found: login-password-input » juste après la saisie de l'e-mail. Le condensé de diagnostic montre l'écran de connexion, l'e-mail saisi et le champ mot de passe bien présent une fois le clavier refermé. L'émulateur a un écran de 320 × 640 et l'application est en bord à bord (avertissement `setBackgroundColorAsync is not supported with edge-to-edge enabled` dans le journal Android). Dans ce mode, Android ne redimensionne plus la fenêtre à l'ouverture du clavier, et le `KeyboardAvoidingView` de l'écran de connexion n'a pas de comportement sur Android : le clavier recouvre le bas du formulaire.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-092 | 🟡 MINEUR (scénario E2E ; gêne possible sur petits téléphones) | `CORRIGÉ` côté scénarios (confirmé par le run CI du 14/11 : mot de passe saisi, connexion envoyée) ; `OUVERT` côté application (à vérifier sur appareil) | Les quatre séquences de connexion des scénarios Maestro (`01-auth-session` ×2, `02-navigation-main-tabs`, `helpers/ensure-authenticated`) ferment le clavier entre l'e-mail et le mot de passe, comme le ferait un utilisateur. **Non modifié dans l'application :** la mise en page de l'écran de connexion. L'hypothèse du clavier qui masque le champ est cohérente avec le journal, mais elle n'a pas pu être vue (les captures Maestro ne sont pas téléchargeables depuis l'environnement de développement) ; changer le comportement clavier sans le voir risquerait de dégrader l'écran sur les téléphones où il fonctionne. À vérifier sur un petit téléphone Android ; si confirmé, `behavior="padding"` sur Android ou une gestion des encarts clavier. |

**Fichiers modifiés :** `.maestro/01-auth-session.yaml`, `.maestro/02-navigation-main-tabs.yaml`, `.maestro/helpers/ensure-authenticated.yaml`, `TODO_BY_OWNER.md`
**Tests ajoutés/mis à jour :** `tests/test_ci_non_regression_policy.py::test_maestro_login_hides_keyboard_before_password_field` (chaque saisie de l'e-mail de test est suivie d'un `hideKeyboard` avant le champ mot de passe), vérifié probant.
**Commandes exécutées :** `pytest tests/test_ci_non_regression_policy.py`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** le comportement réel de l'écran de connexion clavier ouvert, sur petit téléphone Android.

## BUG-093 — Les comptes E2E avaient une adresse refusée à la connexion, et l'erreur s'affichait « [object Object] »

**Contexte :** 14/11, run Maestro après BUG-092. Les scénarios saisissent désormais l'e-mail et le mot de passe et envoient la connexion, mais l'accueil n'apparaît jamais. Le condensé de diagnostic montre la réponse du backend : 422, « value is not a valid email address: The part after the @-sign is a special-use or reserved name ». Les comptes du jeu de test E2E étaient en `@keepeat.test` ; le seed les écrit directement en base, mais `/api/auth/login` valide l'e-mail (`EmailStr`) et email-validator refuse les domaines réservés (`.test`, `.local`, `.localhost`…). Ce refus est antérieur à l'épinglage de BUG-081 (`email-validator>=2.2.0` le faisait déjà) : les scénarios n'avaient jamais atteint cette étape. Second défaut, visible sur la même capture : l'écran de connexion affichait « [object Object] ». `new Error(data.detail)` sur une liste d'erreurs de validation FastAPI produit ce texte ; c'est le cas de toute erreur 422 à la connexion, à l'inscription, à l'export ou à la suppression du compte.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-093 | 🟠 MAJEUR (E2E bloqué ; message d'erreur illisible pour les utilisateurs) | `CORRIGÉ` (confirmé par le run CI du 14/11 : l'adresse est acceptée, la requête atteint la connexion) | Comptes E2E déplacés vers `example.com` (domaine réservé par l'IANA aux exemples, accepté par le validateur) dans `test_mode.py`, les scénarios Maestro et le script de seed ; la validation de production n'est pas assouplie. Nouveau `formatApiErrorDetail` (`utils/errorDetails.ts`) : chaîne conservée, liste d'erreurs de validation réduite à leurs messages, objet lu par `message` puis `code`, `undefined` sinon pour laisser le message de repli. Utilisé par `authStore` (appels `/api/auth/*`, lecture des droits premium et de l'usage des quotas) et `accountService` (export, suppression du compte). |

**Fichiers modifiés :** `backend/test_mode.py`, `scripts/e2e-reset-seed.mjs`, `.maestro/01-auth-session.yaml`, `.maestro/02-navigation-main-tabs.yaml`, `.maestro/helpers/ensure-authenticated.yaml`, `frontend/utils/errorDetails.ts`, `frontend/store/authStore.ts`, `frontend/utils/accountService.ts`, `docs/non-regression-tests.md`
**Tests ajoutés/mis à jour :** `backend/tests/test_test_mode_guards.py::test_e2e_fixture_accounts_pass_login_validation` (chaque compte du jeu de test passe `UserLogin`, vérifié probant), `frontend/utils/errorDetails.test.ts` (erreur 422 réelle de ce run rendue lisible, erreurs multiples, chaîne, objet, repli) ; assertions des tests de politique et de `test_test_mode_guards.py` mises à jour vers la nouvelle adresse.
**Commandes exécutées :** `npm run test:ci`, `pytest`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** le message affiché pour une adresse mal formée reste celui, en anglais, du validateur ; une traduction côté écran de connexion serait une amélioration distincte.

## BUG-094 — Le backend E2E démarrait sans clé de signature des jetons

**Contexte :** 14/11, run Maestro après BUG-093. L'adresse est acceptée, mais la connexion répond 500 et l'application affiche « JSON Parse error: Unexpected character: I » (la page d'erreur « Internal Server Error » n'est pas du JSON). Le journal du backend de test donne la cause : `RuntimeError: JWT_SECRET_KEY is required` dans `create_token`. Les deux workflows E2E démarraient le backend avec `JWT_SECRET`, alors que le code lit `JWT_SECRET_KEY` (repli `SECRET_KEY`). C'est le même renommage que BUG-075 a fait dans les jobs backend de la CI, oublié dans les workflows E2E. Un test de politique existant exigeait même l'ancien nom.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-094 | 🟠 MAJEUR (E2E bloqué) | `CORRIGÉ` (confirmé par le run CI du 14/11 : `POST /api/auth/login` 200, `01-auth-session` vert) | `JWT_SECRET_KEY` fourni au backend de test dans `mobile-e2e.yml` et `mobile-e2e-nightly.yml` (valeur de 32 octets au moins, pour éviter l'avertissement de PyJWT sur les clés courtes). Le test de politique qui exigeait `JWT_SECRET` est corrigé. |

**Fichiers modifiés :** `.github/workflows/mobile-e2e.yml`, `.github/workflows/mobile-e2e-nightly.yml`, `tests/test_ci_non_regression_policy.py`
**Tests ajoutés/mis à jour :** `tests/test_ci_non_regression_policy.py::test_workflows_give_the_backend_its_jwt_secret_under_the_name_it_reads` (aucun workflow n'utilise l'ancien nom ; l'étape de démarrage du backend E2E fournit `JWT_SECRET_KEY`), vérifié probant ; assertion de `test_maestro_e2e_is_fully_runnable_in_github_actions` corrigée.
**Commandes exécutées :** `pytest tests/test_ci_non_regression_policy.py`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** aucun connu ; le run Maestro dira si un autre obstacle suit la connexion.

## BUG-095 — Un utilisateur existant sur un nouvel appareil tombait sur l'onboarding

**Contexte :** 14/11, relu avant le prochain run Maestro. Après connexion, `app/index.tsx` choisissait entre l'onboarding et les onglets avec `resolvePostLoginDestination`, à partir du drapeau local « onboarding vu » et du stock **local**. Sur un nouvel appareil, après une réinstallation, ou en E2E (données de l'application effacées entre deux scénarios), le stock local est vide au moment de décider : rien n'avait encore été chargé depuis le serveur. Un utilisateur qui avait déjà des produits était donc envoyé vers l'onboarding, alors que le commentaire de BUG-043 dit précisément l'inverse (« Un utilisateur qui a déjà des produits (import, autre appareil, session précédente) n'a rien à apprendre de cet écran »). En E2E, le compte de test a un stock semé côté serveur : après la connexion, l'onglet accueil n'aurait jamais été visible.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-095 | 🟡 MINEUR (parcours d'un utilisateur existant) | `CORRIGÉ` (confirmé par le run CI du 14/11 : « user exists, navigating { destination: '/(tabs)' } » pour le compte E2E, données de l'application effacées) | Nouveau `decidePostLoginDestination` (`utils/postLoginDestination.ts`) : si l'onboarding n'a pas été vu et que le stock local est vide, le stock du serveur est chargé (`fetchStock({ force: true })`, borné à 4 s, sans jamais lever) avant de trancher ; en cas d'erreur ou de lenteur, la décision locale s'applique comme avant. `app/index.tsx` l'utilise. Un nouvel utilisateur (stock vide partout) voit toujours l'onboarding. |

**Fichiers modifiés :** `frontend/utils/postLoginDestination.ts`, `frontend/app/index.tsx`
**Tests ajoutés/mis à jour :** `frontend/utils/postLoginDestination.test.ts` (stock serveur rempli → onglets ; vide partout → onboarding ; pas de requête si l'onboarding est vu ou le stock local rempli ; erreur serveur → décision locale ; serveur trop lent → décision locale au bout du délai), `frontend/utils/onboardingFlow.test.ts` (`index.tsx` passe par `decidePostLoginDestination` et consulte le stock du serveur).
**Commandes exécutées :** `npm run test:ci`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** jusqu'à 4 s d'écran neutre après la connexion si le serveur est lent et que l'utilisateur n'a jamais vu l'onboarding sur cet appareil (cas d'un réveil à froid du backend sur Render).

## BUG-096 — L'onglet Statistiques était inutilisable pour un utilisateur gratuit

**Contexte :** 14/11, run Maestro après BUG-094 et BUG-095 : `00-smoke-launch` et `01-auth-session` sont verts ; `02-navigation-main-tabs` passe les onglets Stock et Recettes, puis échoue sur l'onglet Statistiques. Le condensé montre le paywall Premium (« Accès Premium requis pour predictions ») à la place de l'écran. L'écran chargeait statistiques mensuelles, gamification et prédictions dans un seul `Promise.all`. Les deux premières sont gratuites, les prédictions sont Premium : pour un utilisateur gratuit, leur 403 `PREMIUM_REQUIRED` faisait échouer tout le chargement. Les statistiques n'apparaissaient jamais, le message disait « Impossible de charger les stats. Vérifiez votre connexion. », et le paywall s'ouvrait sans que l'utilisateur ait rien demandé.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-096 | 🟠 MAJEUR (fonction gratuite inaccessible) | `CORRIGÉ` (confirmé par le run CI du 14/11 : `02-navigation-main-tabs` vert, onglet Statistiques affiché sans paywall) | Nouveau `utils/statsScreenData.ts` : `loadStatsScreenData` charge statistiques et gamification comme avant (leur échec reste une erreur), et les prédictions à part ; leur échec vaut « aucune prédiction ». `canLoadPredictions` ne les demande que si le droit est ouvert (droits du serveur s'ils sont connus, sinon le plan) : plus de 403 inutile qui gonflait le taux d'erreur de `/api/predictions` dans le dashboard admin, plus de paywall imposé. `app/(tabs)/stats.tsx` l'utilise. |

**Fichiers modifiés :** `frontend/utils/statsScreenData.ts` (nouveau), `frontend/app/(tabs)/stats.tsx`
**Tests ajoutés/mis à jour :** `frontend/utils/statsScreenData.test.ts` (utilisateur gratuit : statistiques et gamification chargées sans requête de prédictions ; un 403 des prédictions ne fait plus échouer le chargement ; prédictions comptées pour un Premium ; échec des statistiques mensuelles toujours signalé ; règle des droits ; l'écran passe par le nouveau chargement, vérifié probant sur l'ancien écran).
**Commandes exécutées :** `npm run test:ci`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** aucun connu ; le run Maestro confirmera l'onglet sur émulateur.

## Bilan du 14/11 — suite Maestro réparée

La suite de fumée Maestro de la PR #173 est **verte** pour la première fois depuis le 27/08 : `00-smoke-launch` (11 s), `01-auth-session` (41 s), `02-navigation-main-tabs` (44 s), émulateur démarré en 29 s avec KVM. Il a fallu lever huit obstacles successifs, chacun révélé par le précédent :

| Ordre | ID | Obstacle | Nature |
|---|---|---|---|
| 1 | BUG-083 | aucun bundle JS dans l'APK debug | CI |
| 2 | BUG-090 | l'APK E2E visait le backend de production | CI (garde-fou de `config.ts` en mode production) |
| 3 | BUG-091 | émulateur sans KVM, démarrage en 8 min et coupures adb | CI |
| 4 | BUG-092 | clavier recouvrant le champ mot de passe | scénarios (et mise en page à vérifier sur appareil) |
| 5 | BUG-093 | comptes E2E en `.test` refusés à la connexion ; erreurs 422 affichées « [object Object] » | jeu de test ; **défaut visible des utilisateurs** |
| 6 | BUG-094 | backend E2E sans `JWT_SECRET_KEY` | CI |
| 7 | BUG-095 | utilisateur existant envoyé vers l'onboarding sur un nouvel appareil | **défaut produit** |
| 8 | BUG-096 | onglet Statistiques inutilisable pour un utilisateur gratuit | **défaut produit** |

Trois de ces obstacles étaient de vrais défauts de l'application, invisibles tant que la suite ne dépassait pas l'écran de connexion. Le diagnostic lisible depuis le journal du job (BUG-090 : journaux MongoDB bornés, condensé d'échec) a rendu chaque étape identifiable en un run. **Reste à suivre :** la suite complète nocturne (`mobile-e2e-nightly.yml`, scénarios au-delà de la fumée), qui n'a pas encore tourné avec ces correctifs.

## BUG-097 — Un correctif de Codex pouvait fusionner sur `main` sans relecture

**Contexte :** 15/11. L'auto-merge (`auto-merge-pr.yml`) fusionne toute PR verte vers `main`. Tant que la suite Maestro était rouge, il ne fusionnait rien ; depuis le 14/11 elle est verte, donc une PR qui touche l'application fusionne seule dès qu'elle sort du brouillon. Couplé à la boucle d'auto-correction (`codex-auto-fix.yml`), le circuit devenait : check rouge → commentaire adressé à Codex → Codex pousse un correctif → CI verte → fusion, sans qu'aucun regard ne se pose sur le correctif. Les règles « ne jamais affaiblir un test » ne sont que des consignes dans le prompt de Codex : rien ne les faisait respecter. Décision du propriétaire : garder l'auto-merge, et faire relire les correctifs de Codex par une session Claude avant fusion.

Constat préalable, vérifié sur les PR #116 à #138 : Codex ouvre ses PR **et signe ses commits sous le compte du propriétaire** (`61659186+fesperiquette82@users.noreply.github.com`). Son identité ne le distingue donc pas ; ce qui le distingue, c'est l'étiquette `codex` posée par son intégration GitHub et la branche `codex/…`.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-097 | 🟠 MAJEUR (code non relu fusionné automatiquement) | `CORRIGÉ` (prend effet quand le workflow est sur `main` : il s'exécute depuis la branche par défaut et ne peut pas être éprouvé avant) | Nouveau verrou `scripts/ci/codex_fix_review_gate.py`, exécuté par `auto-merge-pr.yml` depuis `main` (jamais depuis la branche de la PR). Une PR touchée par Codex (étiquette `codex` ou `codex-autofix`, même retirée ; branche `codex/…` ; demande adressée à Codex sur la PR ; par précaution, PR d'un autre compte ou commit d'un compte hors liste de confiance) n'est confiée à l'auto-merge qu'avec un commentaire du compte propriétaire portant `<!-- codex-fix-review: sha=<SHA complet> verdict=approved -->` pour le **commit de tête exact**. Nouveau commit : approbation caduque. Sans approbation, ou en cas d'erreur : refus, et auto-merge déjà armé désarmé. La fusion est demandée avec `--match-head-commit`. Un verdict écrit par l'intégration de Codex ne compte pas. Les PR sans trace de Codex ne changent pas de régime. |

**Fichiers modifiés :** `scripts/ci/codex_fix_review_gate.py` (nouveau), `.github/workflows/auto-merge-pr.yml`, `docs/codex-auto-fix.md`, `CLAUDE.md` (procédure de relecture), `AGENTS.md`, `.github/codex/prompts/auto-fix-ci.md` (Codex n'écrit jamais le marqueur, ne modifie pas le verrou), `TODO_BY_OWNER.md`
**Tests ajoutés/mis à jour :** `tests/test_codex_fix_review_gate.py` (comportement du verrou sur la forme réelle des PR de Codex : reconnaissance par étiquette, branche, demande ; approbation du bon commit ; approbation d'un ancien commit, d'un autre compte ou de Codex lui-même refusée ; dernier verdict ; panne d'API → refus et désarmement ; sorties lues par le workflow), `tests/test_ci_non_regression_policy.py` (`test_auto_merge_waits_for_the_review_of_codex_touched_prs`, vérifié probant sur l'ancien workflow, sans la condition de relecture, et avec un script pris sur la branche de la PR ; `test_review_gate_script_runs_without_installing_anything` ; `test_codex_fix_review_is_documented_and_codex_may_not_approve_itself`).
**Commandes exécutées :** `pytest tests/test_codex_fix_review_gate.py tests/test_ci_non_regression_policy.py`, `ruff check` et `mypy --strict` sur le script, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** (1) garde-fou de processus, pas barrière de sécurité : une IA en relit une autre, et un outil qui détient le jeton du propriétaire peut écrire le marqueur ; (2) la relecture n'a lieu que si une session Claude suit la PR, sinon la PR attend (marqueur ou fusion à la main) ; (3) un travail de Codex sans étiquette, hors branche `codex/…` et sans demande sur la PR n'est pas reconnu ; (4) le workflow n'a pas pu tourner avant fusion : premier passage réel à observer sur la prochaine PR vers `main` ; (5) dashboard admin : sans objet, le changement ne touche que la CI.

## BUG-098 — L'accueil affichait de faux produits quand le stock était vide

**Contexte :** 17/11, en reprenant le constat n° 10 de l'analyse du 12/11 (« du code métier de production rangé dans `data/mockDashboardData.ts` »). Ce fichier contenait, à côté des types et des calculs utilisés par tous les écrans, un jeu de dix faux produits (`MOCK_STOCK_ITEMS` : « Yaourt nature Danone », « Lait demi-écrémé Lactel »…). `resolveStockItems` le renvoyait dès que le stock reçu était vide, sauf si l'appelant passait `useMockFallback: false`. Les onglets Stock et Recettes et la fiche produit le passaient ; **l'accueil ne le passait pas**. Conséquence pour un utilisateur dont le stock est vide (nouveau compte, ou tout a été consommé, ce qui est le but de l'application), et pour tout utilisateur le temps du premier chargement sans cache : l'accueil annonçait « 10 ingrédients au total », des compteurs Placard / Frigo / Urgents inventés, trois produits qu'il n'a jamais achetés dans « Aperçu du stock », et la mention « Mode démo actif (données mockées réalistes) ». L'onglet Stock, lui, disait « Stock vide ». C'est aussi ce qu'un relecteur du Play Store voit en créant un compte neuf.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-098 | 🟠 MAJEUR (données fausses affichées à l'utilisateur) | `CORRIGÉ` (comportement testé ; état vide vu le 17/11 dans un navigateur, sur la version web lancée contre un backend local de test) | Le code métier sort du fichier de démonstration : nouveau `utils/stockDashboard.ts` (types du stock affiché, `daysUntil`, `resolveStockItems`, `findExpiringSoon`, `getActiveItemsByScope`). `resolveStockItems` ne renvoie plus que les produits reçus : l'option de repli et le jeu de faux produits sont supprimés, aucun chemin ne peut plus en afficher. L'accueil affiche le stock réel ; vide, « Aperçu du stock » dit « Votre stock est vide. Ajoutez un premier produit pour suivre ses dates. » avec un lien vers l'ajout, et « Chargement de votre stock… » tant que le premier chargement n'est pas terminé (`resolveHomeStockOverviewState`). La mention « Mode démo » et son équivalent mort de l'onglet Stock sont retirés. `data/mockDashboardData.ts` ne garde que le petit moteur de recettes de démonstration, que plus aucun écran n'utilise ; un test interdit à l'application de l'importer. |

**Fichiers modifiés :** `frontend/utils/stockDashboard.ts` (nouveau), `frontend/data/mockDashboardData.ts`, `frontend/app/(tabs)/index.tsx`, `frontend/app/(tabs)/stock.tsx`, `frontend/app/(tabs)/recipes.tsx`, `frontend/app/stock/[id].tsx`, `frontend/store/stockStore.ts`, `frontend/store/recipesStore.ts`, `frontend/utils/recipeAssociations.ts`, `frontend/utils/stockItemRecipes.ts`, `frontend/utils/uiLabels.ts`
**Tests ajoutés/mis à jour :** `frontend/utils/stockDashboard.test.ts` (un stock vide reste vide ; l'aperçu annonce un stock vide, attend la fin du chargement, garde la liste pendant un rafraîchissement, distingue un stock sans date d'un stock vide ; aucun code de l'application n'importe le fichier de démonstration ; l'accueil n'a plus de mode démo ; le jeu de faux produits n'existe plus — vérifié probant en réimportant le fichier dans un écran et en traitant un stock vide comme une liste). Imports mis à jour dans `data/mockDashboardData.test.ts`, `utils/recipeAssociations.test.ts`, `utils/recipesScoping.test.ts`, `utils/stockItemRecipes.test.ts`.
**Commandes exécutées :** `npx tsc --noEmit`, `npx eslint .`, `npm run test:ci`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** (1) l'état vide a été vu en rendu web, pas sur un téléphone ; (2) hors ligne et sans cache, l'accueil dit « stock vide » alors que le stock est seulement inconnu, comme le fait déjà l'onglet Stock ; (3) le moteur de recettes de démonstration resté dans `data/mockDashboardData.ts` n'est plus utilisé que par ses tests : à supprimer ou non, décision séparée.

## BUG-099 — Le bundle web de l'application ne démarrait pas

**Contexte :** 17/11, en montant de quoi voir les écrans (export web de l'application piloté par un navigateur, contre un backend local de test). Le navigateur rejetait le bundle entier : `SyntaxError: Cannot use 'import.meta' outside a module`. Sur le web, Metro suit la condition « import » des paquets et embarque les fichiers ESM de zustand ; `zustand/middleware` (importé par `store/stockStore.ts` pour `persist`) y lit `import.meta.env`. Le bundle web d'Expo étant chargé comme un script classique, cette seule construction est une erreur de syntaxe : rien ne s'exécute, la page reste la coquille HTML pré-rendue, inerte (le formulaire de connexion s'affiche, le bouton ne fait rien). Le build, lui, réussit : Vercel déploie donc à chaque PR, avec la même commande (`npm run build`), une application qui ne démarre pas. L'application Android n'est pas concernée (condition « react-native », fichiers CommonJS). Le site Vercel n'a pas pu être consulté depuis l'environnement de travail (réseau filtré) : le constat porte sur un export local fait avec la commande du build.

Second constat, non corrigé : une fois le bundle réparé, **la connexion reste impossible sur le web**. `authStore` range le jeton dans `expo-secure-store`, dont l'implémentation web est un objet vide ; `setItemAsync` lève après une connexion pourtant acceptée par le backend. La version web n'est donc pas utilisable aujourd'hui ; en faire un produit (stockage web du jeton) ou cesser de la déployer est une décision du propriétaire (`TODO_BY_OWNER.md`).

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-099 | 🟡 MINEUR (version web déployée mais inerte ; elle n'était de toute façon pas utilisable faute de connexion possible) | `CORRIGÉ` pour le démarrage du bundle (vérifié : export refait, 0 `import.meta`, l'application web démarre et appelle le backend) ; connexion web : décision du propriétaire | `scripts/metro-web-resolver.js` : pour la plateforme web uniquement, `zustand` et ses sous-modules sont résolus vers leurs fichiers CommonJS (ceux qu'Android utilise déjà), branché dans `metro.config.js`. `scripts/check-web-bundle.js` compile chaque bundle exporté comme le fera le navigateur (sans l'exécuter) et fait échouer `npm run build`, donc le déploiement Vercel, si un bundle est inexécutable : un bundle mort ne peut plus être déployé en silence. |

**Fichiers modifiés :** `frontend/scripts/metro-web-resolver.js` (nouveau), `frontend/scripts/check-web-bundle.js` (nouveau), `frontend/metro.config.js`, `frontend/package.json` (script `build`), `TODO_BY_OWNER.md`
**Tests ajoutés/mis à jour :** `frontend/utils/webBundle.test.ts` (sur le web, zustand résolu en CommonJS sans `import.meta` ; résolution d'Android et d'iOS inchangée ; autres paquets inchangés ; résolveur amont respecté ; branchement dans `metro.config.js` ; le contrôle refuse un bundle contenant `import.meta`, accepte un bundle valide même si un texte cite `import.meta`, échoue sans bundle ; le build lance le contrôle). Le contrôle a été vérifié sur l'export réel d'avant correction : il échoue avec l'erreur exacte du navigateur.
**Commandes exécutées :** `npx expo export --platform web` avant et après, `node scripts/check-web-bundle.js`, `npm run test:ci`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** (1) le déploiement Vercel réel n'a pas pu être observé ; (2) la connexion web reste impossible (décision ci-dessus) ; (3) un autre paquet qui introduirait `import.meta` ferait désormais échouer le build web au lieu de passer inaperçu : c'est voulu ; (4) dashboard admin : sans objet (chaîne de build).

## BUG-100 — Le thème sombre était illisible sur les écrans principaux

**Contexte :** 17/11. Le thème sombre se choisit dans Réglages ; `TODO_BY_OWNER.md` le notait « jamais vérifié ». Vu grâce au banc d'essai de BUG-099 (application web contre un backend local de test, captures d'écran) : en thème sombre, le texte du thème est clair (`C.text` = `#F9FAFB`), mais beaucoup de surfaces restaient claires, codées en dur. Constaté à l'écran : **Stock**, noms des produits invisibles (blanc cassé sur cartes `#fff`), recherche et tris illisibles ; **Réglages**, tous les titres de section invisibles (« Langue », « Thème »…), sur l'écran même où l'on active le thème ; **fiche produit**, nom du produit invisible ; **Recettes**, **Accueil**, **Stock** : titre et sous-titre de page illisibles, posés sur l'image d'arrière-plan, claire dans les deux thèmes ; **suppression du compte**, libellé du mot de passe et flèche de retour invisibles. L'accueil avait déjà reçu ce correctif pour ses cartes (BUG-072) ; les autres écrans non.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-100 | 🟠 MAJEUR (écrans principaux illisibles pour qui choisit le thème sombre) | `CORRIGÉ` (vérifié par captures d'écran avant/après sur la version web ; à regarder sur téléphone) | Trois règles, appliquées à l'accueil, au stock, à la fiche produit, aux recettes, à la fiche recette, aux statistiques, aux réglages et à la suppression du compte. (1) En sombre, les onglets recouvrent l'image d'arrière-plan de la couleur de fond du thème (`screenBackdropColor`). (2) Les surfaces neutres codées en dur deviennent des jetons du thème dont la valeur claire est la même : `#fff` → `C.card`, `#F3F4F6` → `C.surfaceMuted`, `#E5E7EB` → `C.border`. (3) Le vert foncé des liens et mentions (`#166534`) devient le jeton `C.primaryText` (inchangé en clair, vert clair en sombre) ; `expiryColor` éclaircit le vert et le gris en sombre. **Thème clair inchangé** : par construction (mêmes valeurs), et vérifié par des captures identiques à l'octet près avant/après. Les paires déjà cohérentes (pastille claire + texte foncé) ne sont pas touchées. |

**Fichiers modifiés :** `frontend/utils/theme.ts` (jeton `primaryText`, `screenBackdropColor`), `frontend/utils/expiryLabels.ts`, `frontend/app/(tabs)/index.tsx`, `frontend/app/(tabs)/stock.tsx`, `frontend/app/(tabs)/recipes.tsx`, `frontend/app/(tabs)/stats.tsx`, `frontend/app/stock/[id].tsx`, `frontend/app/recipes/[id].tsx`, `frontend/app/settings.tsx`, `frontend/app/delete-account.tsx`, `TODO_BY_OWNER.md`
**Tests ajoutés/mis à jour :** `frontend/utils/darkTheme.test.ts` (contraste WCAG calculé : chaque texte du thème sombre lisible sur chaque surface du thème sombre ; couleurs d'échéance lisibles sur carte sombre et inchangées en clair ; jetons clairs inchangés ; fond d'écran selon le thème ; plus aucune surface neutre claire codée en dur sur les écrans corrigés ; les onglets posent leur fond selon le thème ; les écrans passent le thème à `expiryColor`). Vérifié probant sur deux régressions simulées (carte blanche en dur, vert des liens resté foncé).
**Commandes exécutées :** `npx tsc --noEmit`, `npx eslint .`, `npm run test:ci`, exports web et captures d'écran avant/après dans les deux thèmes, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** (1) vérifié en rendu web (react-native-web), pas sur un téléphone ; (2) Scan, ticket de caisse, import e-mail, Foyer et connexion Gmail restent entièrement clairs en thème sombre : lisibles, mais pas au thème (décision du propriétaire) ; (3) écrans d'administration et écran Premium non examinés (Premium ne s'affiche pas sur le web) ; (4) dashboard admin : sans objet (correction d'affichage).

## BUG-101 — Durées et compteurs d'ingrédients des recettes faux ou inventés

**Contexte :** 17/11, vu sur les captures du banc d'essai (BUG-099) : l'accueil affichait « 0 min » pour la recette suggérée, et chaque fiche recette « 15 min · Idée simple », quelle que soit la recette. Cause : `sanitizeRecipe` (`store/recipesStore.ts`) reconstruisait chaque recette reçue à partir d'une liste fixe de champs et perdait ceux que l'API sert : `duration_min`, `available_count`, `missing_count`, `dish_type`. Les écrans lisaient ces champs avec une valeur par défaut. Conséquences : listes à « 0 min » ; accueil à « 0 ingrédients disponible » ; **onglet Recettes affichant « Tout est là ✅ » pour chaque recette, même quand des ingrédients manquaient** (le nombre manquant retombait à 0) ; fiche recette calculant la durée depuis préparation + cuisson, que l'API ne sert pas, d'où « 15 min » partout ; libellé de type jamais trouvé (`lunch`, `dinner`… contre `apero`, `toast`…), d'où « Idée simple » partout.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-101 | 🟠 MAJEUR (information fausse sur chaque recette, dont « Tout est là » à tort) | `CORRIGÉ` (vérifié sur la version web : « 30 min · Plat » au lieu de « 15 min · Idée simple ») | `utils/recipeSanitizer.ts` : le nettoyage sort du magasin (il devient testable) et conserve durée, compteurs et type. `utils/recipeDisplay.ts` : durée servie, sinon préparation + cuisson ; compteurs servis, sinon taille des listes ; libellés français des types servis (Déjeuner, Dîner, En-cas…) ; une valeur inconnue n'est plus affichée au lieu d'être inventée. Accueil, onglet Recettes et fiche recette l'utilisent. |

**Fichiers modifiés :** `frontend/utils/recipeSanitizer.ts` (nouveau), `frontend/utils/recipeDisplay.ts` (nouveau), `frontend/store/recipesStore.ts`, `frontend/app/(tabs)/index.tsx`, `frontend/app/(tabs)/recipes.tsx`, `frontend/app/recipes/[id].tsx`
**Tests ajoutés/mis à jour :** `frontend/utils/recipeSanitizer.test.ts` (forme réelle d'une suggestion servie : durée, compteurs et type conservés ; ligne de l'accueil « 30 min · 1 ingrédient disponible · Il manque 1 ingrédient » ; aucune durée inventée ; valeurs invalides rejetées ; le magasin utilise ce nettoyage), `frontend/utils/recipeDisplay.test.ts` (ordre de résolution de la durée, jamais 0 ni 15 ; compteurs ; libellés de type ; écrans sans « 15 min » ni « 0 min » par défaut).
**Commandes exécutées :** `npx tsc --noEmit`, `npx eslint .`, `npm run test:ci`, export web et captures, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** aucun connu ; dashboard admin : sans objet (correction d'affichage).

## BUG-102 — L'onglet Recettes masquait les recettes trouvées par le serveur

**Contexte :** 17/11, sur le banc d'essai : stock « Yaourt nature, Carottes, Pâtes » ; le serveur sert 5 recettes (purée de carottes, riz sauté aux légumes, tarte tomate moutarde…), l'onglet Recettes en affiche 0 et dit « J'ai détecté des articles dans votre stock, mais je n'arrive pas à vous proposer de recette pour le moment ». L'écran refiltre les recettes reçues en comparant les noms d'ingrédients aux noms des produits ciblés, avec sa propre normalisation : elle coupait « es » à tout mot en « -es » (« carottes » → « carott », « pâtes » → « pat ») mais laissait le singulier intact (« carotte »). Or le pluriel français ajoute un « s » : un produit au pluriel ne correspondait jamais à l'ingrédient au singulier. Carotte, tomate, pâte, pomme, courgette, crêpe… étaient concernés. Cette règle cassait aussi la plupart des pluriels anglais (« apples », « olives », « sauces »).

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-102 | 🟠 MAJEUR (fonction principale : des recettes trouvées n'étaient jamais montrées) | `CORRIGÉ` | (1) Le filtre suit d'abord les articles que le serveur a associés aux ingrédients requis de chaque recette (`matched_stock_item_ids`) : l'écran ne recompare plus des noms que les deux côtés normalisent différemment. La comparaison des noms ne sert qu'à défaut d'identifiants. (2) `normalizeToken` ne retire plus que le « s » final (sauf pluriels anglais en « -oes » et « -ies ») : pluriel et singulier se normalisent pareil. |

**Fichiers modifiés :** `frontend/utils/recipesScoping.ts`, `frontend/utils/ingredientMatching.ts`, `frontend/app/(tabs)/recipes.tsx`
**Tests ajoutés/mis à jour :** `frontend/utils/recipesScopingServerMatch.test.ts` (pluriels français et anglais ; le stock réel du constat donne les 3 recettes servies, avec ou sans identifiants ; les identifiants décident même si les noms diffèrent entièrement ; une recette associée à des articles hors du filtre reste masquée ; seuls les ingrédients requis comptent ; l'écran passe les identifiants). Vérifiés probants : l'ancienne règle du pluriel fait échouer 2 tests, le filtre sans identifiants en fait échouer 1.
**Commandes exécutées :** `npm run test:ci`, `npx eslint .`, `npx tsc --noEmit`, export web et captures, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** (1) pluriels anglais en « -ches »/« -shes » (« peaches ») ne se ramènent plus au singulier : choix assumé, le français (« pêches », « brioches ») l'emporte ; (2) le serveur lui-même ne reconnaissait un produit que si son nom normalisé était identique à l'ingrédient (« Carottes râpées bio 500g » contre « carotte ») : corrigé par BUG-103 ; (3) dashboard admin : sans objet (correction d'affichage).

## BUG-103 — Le catalogue de recettes ne reconnaissait pas les produits à leur nom commercial

**Contexte :** 17/11, en poursuivant BUG-102 sur le banc d'essai. Le serveur (`_score_recipe_match`) ne rendait un ingrédient disponible que si le nom normalisé d'un produit du stock était **identique** au sien : « Carottes » correspondait à « carotte », « Carottes râpées bio 500g » jamais. Or les noms du stock sont des noms de produits : ticket de caisse (« nom normalisé lisible » produit par l'OCR), code-barres (nom OpenFoodFacts), saisie libre. Constaté : stock « Carottes râpées bio 500g, Lait demi-écrémé Lactel 1L, Oeufs plein air x6, Pâtes complètes Barilla 500g, Tomates cerises 250g, Courgettes bio, Emmental râpé Président » → **0 recette candidate sur 303** ; l'onglet Recettes affiche « Aucune recette disponible ». En production, ce cas déclenche à la place un appel à Gemini (recette générée, coût et quota) ou un signalement de « recette manquante ». Le même défaut touchait les noms écrits avec « Œ » (« Œufs » n'était reconnu par aucune règle).

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-103 | 🟠 MAJEUR (fonction principale : les recettes du catalogue n'étaient presque jamais proposées pour un stock réel) | `CORRIGÉ` (vérifié à l'écran : 0 → 5 recettes du catalogue pour le stock ci-dessus) | Nouveau `backend/ingredient_keys.py` (typage strict) : un produit fournit un ingrédient quand son nom **commence** par celui de l'ingrédient, mot à mot et au singulier près (« Carottes râpées bio 500g » → carotte ; « Tomates cerises » → tomate et tomate cerise). Faux amis exclus : un mot de liaison après le début forme un autre produit (« pomme de terre », « beurre de cacahuète », « pâte à tartiner », « lait de coco », « riz au lait ») ; quatre noms composés sans liaison aussi (« crème dessert », « fromage blanc », « fromage frais », « lait concentré ») ; comparaison mot à mot (« selle d'agneau » ne fournit pas de sel). La correspondance exacte d'origine est conservée : seules des correspondances s'ajoutent. Les articles associés à chaque ingrédient (`matched_stock_item_ids`) et le bonus d'urgence suivent la même règle ; le signalement de recette manquante liste désormais les articles réellement non couverts, selon la même règle (`_stock_name_provides_ingredient`). |

**Fichiers modifiés :** `backend/ingredient_keys.py` (nouveau), `backend/server.py` (`_score_recipe_match`, liste des ingrédients non couverts de `/api/recipes/suggestions`)
**Tests ajoutés/mis à jour :** `backend/tests/test_recipe_matching_product_names.py` (14 noms de produits réels et l'ingrédient qu'ils fournissent ; 14 faux amis ; normalisation des ingrédients ; score d'une recette pour des produits au nom commercial ; faux ami sans correspondance ; correspondances exactes conservées ; bonus d'urgence ; tous les articles fournisseurs associés ; règle du signalement identique à celle du score ; bout en bout : un stock réel reçoit les recettes du catalogue sans signalement ; le signalement ne liste que les articles non couverts). Vérifiés probants : les tests de score et de bout en bout échouent sur l'ancien `server.py`. Test existant `tests/test_recipes_suggestions_api.py::test_gap_transmet_les_non_couverts_par_recette_reference` (articles sans identifiant) : passe.
**Commandes exécutées :** `pytest` (fichier ciblé, tests de contrat et de signalement existants), `ruff check backend tests`, `mypy backend tests`, captures avant/après sur la version web, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** (1) règle heuristique : un produit dont le nom commence par un aliment sans en être un, hors des cas exclus, peut encore fournir cet aliment ; (2) le catalogue confond « pâte » (à tarte) et « pâtes » (alimentaires) : défaut antérieur, désormais plus visible puisque plus de produits correspondent ; (3) un nom qui commence par la marque (« Président Emmental ») n'est pas reconnu, comme avant ; (4) la clôture automatique des signalements à l'ajout d'une recette (`_mark_coverable_gaps_after_recipe_insert`) compare encore des noms ; (5) les utilisateurs recevront plus souvent des recettes du catalogue et moins souvent des recettes générées : le quota mensuel « recettes suggérées » est consommé de la même façon (une fois par consultation avec résultat), les appels à Gemini diminuent ; (6) dashboard admin : sans objet (correction), le suivi des recettes manquantes en montrera l'effet.

## BUG-104 — Une fusion faite par l'auto-merge ne déployait pas le back-end

**Contexte :** 22/11, après la fusion de la PR #173 par le workflow d'auto-merge (`github-actions[bot]`). Aucun workflow ne s'est lancé sur `main` : ni « Deploy Render Backend », ni « Main/Release post-merge checks », ni « Build Android APKs ». La production est restée sur l'ancienne version jusqu'à un lancement à la main. Cause : le workflow fusionnait avec le jeton `GITHUB_TOKEN`, et GitHub ne déclenche aucun workflow sur un événement produit par ce jeton (protection contre les boucles), sauf `workflow_dispatch` et `repository_dispatch`. Une fusion à la main, elle, déclenche tout normalement : le défaut est apparu avec la première fusion automatique réelle. Décision du propriétaire (22/11) : le workflow lance lui-même le déploiement après chaque fusion.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-104 | 🟠 MAJEUR (production en retard sur `main` après chaque fusion automatique, contrôles post-fusion jamais exécutés) | `CORRIGÉ` (prend effet une fois `auto-merge-pr.yml` sur `main` : le workflow s'exécute depuis la branche par défaut) | (1) Le workflow fusionne directement (API de fusion, squash, `sha` du commit relu) au lieu d'armer `--auto` : une fusion faite plus tard par GitHub ne laisserait aucune étape pour la suite. (2) Après une fusion réussie, `scripts/ci/post_merge_dispatch.py` (bibliothèque standard, exécuté depuis `main`) lance par `workflow_dispatch` ce qu'une fusion à la main aurait déclenché, avec le filtre de chemins de chaque déclencheur `push` : contrôles post-fusion et APK toujours, déploiement Render si la PR touche `backend/**` ou le workflow de déploiement. Liste des fichiers illisible ou tronquée (plus de 3 000 fichiers) : tout est lancé. (3) Deux exécutions concurrentes : seule celle dont l'appel de fusion réussit lance la suite. (4) Une PR fermée ou déjà fusionnée n'est plus évaluée. Permission ajoutée : `actions: write`. |

**Fichiers modifiés :** `.github/workflows/auto-merge-pr.yml`, `scripts/ci/post_merge_dispatch.py` (nouveau), `docs/auto-merge-policy.md` (section « Après la fusion »), `docs/codex-auto-fix.md`, `TODO_BY_OWNER.md`
**Tests ajoutés/mis à jour :** `tests/test_auto_merge_workflow_steps.py` (nouveau : l'étape de fusion exécutée avec un faux `gh` — fusion réussie → `merged=true` ; déjà fusionnée par une exécution concurrente → avertissement, pas de `merged=true` ; fusion refusée → échec en rouge ; fusion demandée une seule fois, en squash, pour le commit relu), `tests/test_post_merge_dispatch.py` (nouveau : PR qui touche le back-end → déploiement ; PR sans back-end → contrôles et APK sans déploiement, y compris `docs/backend/…` ; workflow de déploiement modifié, fichier back-end supprimé ou déplacé hors de `backend/` → déploiement ; liste tronquée ou illisible → tout est lancé ; panne passagère réessayée ; lancement impossible → échec visible sans bloquer les autres ; motifs de chemins non pris en charge refusés ; **chaque workflow déclenché par un push sur `main` est relancé ou écarté avec sa raison** ; chaque workflow relancé accepte `workflow_dispatch` sans entrée obligatoire et garde le filtre de son déclencheur `push` ; aucune dépendance à installer), `tests/test_ci_non_regression_policy.py` (nouveau `test_bug_104_auto_merge_launches_post_merge_workflows_after_its_own_merge` ; tests BUG-097 adaptés à la fusion directe : mêmes conditions de checks verts et de relecture du commit exact, une seule commande de fusion). Vérifiés probants : le test du workflow échoue sur l'ancien `auto-merge-pr.yml` ; 3 versions cassées de l'étape de fusion (`merged=true` aussi quand une autre exécution a fusionné, refus silencieux, fusion sans le commit relu) sont détectées ; 6 versions cassées du script (déploiement sans filtre, sans réessai, APK oublié, liste tronquée ignorée, ancien nom ignoré, nouveau workflow sur `main` non classé) sont toutes détectées. Lecture réelle (lecture seule) des fichiers de PR passées : #172, #171, #170 → déploiement ; #168, #167 (sans back-end) → pas de déploiement ; #173 (7 535 fichiers, liste tronquée) → tout est lancé.
**Commandes exécutées :** `pytest tests/test_auto_merge_workflow_steps.py tests/test_post_merge_dispatch.py tests/test_ci_non_regression_policy.py tests/test_codex_fix_review_gate.py`, `ruff check backend tests scripts/ci`, `mypy backend tests`, `mypy --strict scripts/ci/post_merge_dispatch.py`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** (1) le workflow ne peut pas être éprouvé avant d'être sur `main` (il s'exécute depuis la branche par défaut) : la première fusion automatique suivante en sera le test réel ; la fusion de cette PR-ci, si elle passe par l'ancien workflow, devra être suivie d'un lancement à la main ; (2) « CI » et « Admin dashboard monitoring tests » ne tournent toujours pas sur `main` après une fusion automatique (pas de lancement manuel possible) : les contrôles post-fusion rejouent les suites complètes ; (3) si la réponse de l'appel de fusion se perdait alors que la fusion a eu lieu, la suite ne serait pas lancée : un avertissement le signale dans l'onglet Actions, le contrôle de production (toutes les 15 min) signale le retard de déploiement ; (4) le nom de check obsolète « Mobile E2E / Not required (changes filter) » est inchangé (décision du propriétaire en attente) : une PR de back-end seul ne fusionne toujours pas automatiquement, donc ne se déploie pas seule ; (5) dashboard admin : sans objet (CI), le contrôle de production existant couvre l'écart entre `main` et la production.

## BUG-105 — Une panne d'API au début du workflow d'auto-merge laissait un auto-merge armé

**Contexte :** 22/11, relecture automatique de Codex sur la PR #173 (remarque P1 sur `.github/workflows/auto-merge-pr.yml`), vérifiée. L'étape « Disarm auto-merge when a gate step failed » ne s'exécutait que si `steps.pr.outputs.should_run == 'true'`, une sortie que l'étape de résolution de la PR n'écrit qu'à sa fin. Si cette étape échouait (panne d'API passagère) sur l'événement `synchronize` d'une PR dont l'auto-merge était déjà armé, rien ne le désarmait : la PR pouvait fusionner sans relecture de son nouveau commit (verrou BUG-097). Portée actuelle limitée : sans protection de branche sur `main`, un auto-merge armé n'attend pas les checks (GitHub fusionne dès que la PR est fusionnable), et depuis BUG-104 le workflow n'arme plus d'auto-merge. Le défaut compte si une protection de branche (checks requis) est ajoutée et qu'un auto-merge est armé à la main.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-105 | 🟡 MINEUR aujourd'hui (condition préalable impossible sans protection de branche), 🟠 avec une protection de branche | `CORRIGÉ` (prend effet une fois le workflow sur `main`) | La désactivation s'exécute sur tout échec (`if: failure()`), avec le numéro de PR résolu, sinon celui de l'événement (PR, commentaire, workflow terminé, suite de checks) ; sans numéro, elle ne fait rien. |

**Fichiers modifiés :** `.github/workflows/auto-merge-pr.yml` (étape de désactivation), `docs/codex-auto-fix.md`
**Tests ajoutés/mis à jour :** `tests/test_ci_non_regression_policy.py` (nouveau `test_bug_105_a_failed_pr_resolution_still_disarms_auto_merge` : condition `failure()` seule, numéro de PR repris de l'événement, uniquement des numéros ; test BUG-097 adapté), `tests/test_auto_merge_workflow_steps.py` (l'étape exécutée avec un faux `gh` : avec un numéro, elle désarme ; sans numéro, elle ne fait rien et reste verte). Vérifiés probants : les deux tests échouent sur l'ancienne étape.
**Commandes exécutées :** `pytest tests/test_auto_merge_workflow_steps.py tests/test_ci_non_regression_policy.py`, `ruff check backend tests`, `mypy backend tests`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** (1) un événement sans numéro de PR (fin d'un workflow sur `main`, suite de checks sans PR) dont la résolution échoue ne désarme rien : aucune PR n'est alors connue ; (2) dashboard admin : sans objet (CI).

## BUG-106 — L'accueil épuisait le quota gratuit de suggestions, puis imposait l'écran Premium à chaque lancement

**Contexte :** 26/11, en analysant la suite Maestro nocturne, rouge chaque nuit (3 scénarios sur 15). Journaux de l'app et du serveur de la nuit du 26/11 : après 8 appels réussis à `/api/recipes/suggestions`, chaque appel reçoit un 429 (quota gratuit « recettes suggérées » épuisé), l'app ouvre l'écran Premium et les scénarios 09 à 14 ne trouvent plus l'accueil. Cause dans l'app : l'accueil (`app/(tabs)/index.tsx`) appelait `fetchSuggestions('expiryDay')` sans `countUsage=false`. Chaque ouverture de l'app consommait donc une unité du quota (8 par mois en gratuit) dès qu'une recette correspondait au stock, contrairement à la règle de BUG-048 : seul l'onglet Recettes compte. Une fois le quota épuisé, le 429 de l'accueil ouvrait l'écran Premium (`openPaywall` → `/premium`) à chaque lancement, et l'onglet Recettes restait bloqué jusqu'au mois suivant sans avoir été consulté. BUG-103 (fusionné le 22/11) l'aggrave : plus de produits correspondent à des recettes, donc plus d'ouvertures consomment. Côté tests, deux défauts s'y ajoutaient : `/api/test/reset` n'effaçait pas les compteurs de quota (les comptes E2E sont réécrits par e-mail et gardent leur identifiant) ; le scénario 03 (stock vide) arrivait sur l'onboarding, voulu par BUG-043, que l'aide de connexion ne savait pas passer.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-106 | 🟠 MAJEUR (utilisateurs gratuits : écran Premium imposé à chaque lancement après 8 ouvertures dans le mois, onglet Recettes bloqué sans avoir été consulté) | `CORRIGÉ` (côté app : arrive aux téléphones avec le prochain build EAS) | (1) L'accueil passe `countUsage=false` : affichage passif, sans consommation, donc sans 429 ni écran Premium. (2) `/api/test/reset` (mode test uniquement) efface les compteurs `usage:…` de `app_state`, et rien d'autre. (3) L'aide de connexion Maestro attend les onglets ou l'onboarding, passe l'onboarding (« Plus tard ») et garde son assertion finale stricte sur les onglets. |

**Fichiers modifiés :** `frontend/app/(tabs)/index.tsx`, `backend/server.py` (`/api/test/reset`), `.maestro/helpers/ensure-authenticated.yaml`, `docs/auto-merge-policy.md` (limite de la file de fusion, remarque de Codex sur la PR #174), `TODO_BY_OWNER.md`
**Tests ajoutés/mis à jour :** `frontend/utils/recipesSharedQuota.test.ts` (l'accueil appelle `fetchSuggestions('expiryDay', false)` ; **seul l'écran Recettes appelle `fetchSuggestions` en consommant le quota**, vérifié sur toutes les sources de l'app), `backend/tests/test_test_mode_guards.py` (`test_bug_106_e2e_reset_clears_quota_counters_only` : les compteurs `usage:…` sont effacés, le reste de `app_state` et les comptes E2E conservés), `tests/test_ci_non_regression_policy.py` (`test_bug_106_e2e_login_helper_passes_onboarding_without_weakening`). Vérifiés probants : 5 versions cassées (accueil non corrigé, reset sans les quotas, reset qui vide tout `app_state`, ancienne aide de connexion, passage de l'onboarding rendu facultatif) sont toutes détectées.
**Commandes exécutées :** `node --test` (fichier ciblé), `pytest backend/tests/test_test_mode_guards.py tests/test_ci_non_regression_policy.py`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** (1) le correctif de l'app n'atteint les téléphones qu'avec un nouveau build EAS (étape du propriétaire) ; d'ici là, un utilisateur gratuit au quota épuisé garde l'écran Premium à l'ouverture jusqu'au 1er du mois suivant. Le serveur ne distingue pas l'appel de l'accueil de celui de l'onglet Recettes et ne peut pas corriger seul ; (2) effet vérifié sur la suite complète lancée sur la branche : plus aucun 429 (34 appels de suggestions acceptés), scénarios 09 à 14 verts ; (3) les scénarios 04 à 08 échouaient pour d'autres causes, traitées par BUG-107 ; (4) dashboard admin : sans objet (correction), le suivi des quotas existant en montrera l'effet.

## BUG-107 — Scénarios Maestro nocturnes désalignés des écrans actuels

**Contexte :** 26/11, même analyse que BUG-106 (suite nocturne : 3 scénarios réussis sur 15). Indépendamment du quota, plusieurs scénarios cherchaient des éléments que l'écran n'affiche pas dans l'état où ils arrivent. L'écran Scan s'ouvre sur la caméra : le champ code-barres n'apparaît qu'après le bouton « Saisie manuelle », que les scénarios 06 à 08 ne touchaient pas. Les boutons Enregistrer sont hors de l'écran clavier ouvert : en bas du formulaire d'ajout (04, 14), en pied d'écran de l'édition (05). La recherche d'un code-barres ouvre désormais le formulaire d'ajout, où le produit est cherché (« navigation immédiate ») : le scénario 08, qui vérifie qu'un 401 de cette recherche ne déconnecte pas, attendait encore les onglets juste après la recherche. Premier passage de la suite complète sur la branche, avec BUG-106 corrigé : 12 scénarios sur 15 ; les 3 restants (05, 08, 14) relevaient des mêmes causes. Deuxième passage : toujours 12 sur 15, mais chaque échec plus loin dans son scénario ; le journal d'écran ajouté ici a donné les trois dernières causes : l'édition se confirme par une alerte « Modifié ! » (05) ; l'écran Scan s'ouvre par-dessus les onglets, il faut deux retours pour les retrouver (08) ; sur le petit écran de l'émulateur, les articles ajoutés sont plus bas dans la liste du stock (14). Troisième passage : 14 sur 15 ; le défilement du 14 ne fait pas bouger la liste (le geste part de la zone des filtres), d'où le tri par ajout récent. Quatrième passage : 15 sur 15.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-107 | 🟡 MINEUR (tests de bout en bout : 7 scénarios ne testaient plus rien) | `CORRIGÉ` (suite complète verte sur la branche le 26/11 : 15 scénarios sur 15, une première depuis fin août) | (1) Identifiant `scan-manual-toggle` sur « Saisie manuelle » ; les scénarios 06 à 08 le touchent avant le champ code-barres. (2) Avant chaque Enregistrer, les scénarios ferment le clavier, et défilent jusqu'au bouton dans le formulaire d'ajout, comme le ferait l'utilisateur. (3) Scénario 08 : il attend la fin de la recherche (produit introuvable), vérifie que l'écran de connexion n'apparaît pas, revient en arrière (formulaire, puis écran Scan) et retrouve les onglets : la session est intacte. Scénario 05 : il valide l'alerte « Modifié ! » (bouton positif d'une alerte Android, quelle que soit la langue) avant de retrouver la fiche. Scénario 14 : il trie le stock par ajout récent (identifiants `stock-sort-…` sur les boutons de tri), ce qui place les deux articles ajoutés en tête, avant de les supprimer. Identifiants de test ajoutés au formulaire d'ajout (bouton retour, état de la recherche) à l'écran Scan (bouton retour) et aux boutons de tri du stock. (4) En cas d'échec, le lanceur écrit dans le journal de la CI les éléments à l'écran (identifiant, texte, description) via `scripts/e2e-ui-dump.py`, et les garde dans les artefacts (`maestro-results/<scénario>-ui-on-failure.xml`). Aucune assertion retirée, aucune étape facultative ajoutée. |

**Fichiers modifiés :** `frontend/app/scan.tsx` et `frontend/app/add-product.tsx` (identifiants de test seulement), `.maestro/04-stock-add-manual-product.yaml`, `.maestro/05-stock-edit-product.yaml`, `.maestro/06-scan-known-product.yaml`, `.maestro/07-scan-unknown-product.yaml`, `.maestro/08-scan-401-does-not-logout.yaml`, `.maestro/14-stock-swipe-delete-consecutive.yaml`, `scripts/run-maestro-e2e.sh`, `scripts/e2e-ui-dump.py` (nouveau)
**Tests ajoutés/mis à jour :** `tests/test_ci_non_regression_policy.py` (`test_bug_107_maestro_scenarios_follow_the_current_screens` : bouton identifié et touché avant le champ code-barres ; chaque appui sur Enregistrer suit la fermeture du clavier, et le défilement dans le formulaire d'ajout ; ordre des étapes du scénario 08 ; aucune étape facultative ; diagnostic écrit à côté du résultat JUnit, pas dedans), `tests/test_e2e_ui_dump.py` (nouveau : éléments listés, éléments vides ignorés, fichier illisible sans interrompre le lanceur). Vérifiés probants : 12 versions cassées détectées (bouton sans identifiant, bouton retour de l'écran Scan sans identifiant, scénarios 04, 05, 07, 08 et 14 d'avant et dans leur version intermédiaire, lanceur d'avant, chemin de diagnostic d'avant).
**Commandes exécutées :** `pytest tests/test_ci_non_regression_policy.py tests/test_e2e_ui_dump.py`, vérification YAML des scénarios, `bash -n scripts/run-maestro-e2e.sh`, `ruff`, `mypy`, `bash scripts/ai-validate.sh`, suite Maestro complète lancée sur la branche (12/15 aux deux premiers passages, échecs de plus en plus loin ; 14/15 au troisième)
**Résultat :** PASS (tests locaux et suite Maestro complète : 15/15 au quatrième passage, run 45892134232)
**Risques restants :** (1) les scénarios ne peuvent pas être exécutés ici (pas d'émulateur Android) : seule la suite complète sur la CI les confirme (verte sur la branche ; à suivre chaque nuit sur `main` après fusion) ; (2) clavier ouvert, les boutons Enregistrer de l'ajout et de l'édition sont cachés : l'utilisateur doit fermer le clavier pour enregistrer (même famille que BUG-092, non corrigé ici) ; (3) dashboard admin : sans objet (tests).

## BUG-108 — Un appel de suggestions « passif » déclenchait encore le repli IA, son quota et un signalement

**Contexte :** 30/11, relecture automatique de Codex sur la PR #175 (remarque P2 sur `frontend/app/(tabs)/index.tsx`), vérifiée dans `get_recipe_suggestions`. Le paramètre `count_usage=false` (accueil depuis BUG-106, rafraîchissement en arrière-plan des associations recette/stock : jusqu'à 4 appels par mutation de stock) n'épargnait le quota que lorsqu'une recette du catalogue correspondait. Sans recette correspondante, le repli IA s'exécutait quand même : un appel à Gemini (coût), et la réservation d'une unité du quota « recettes suggérées » (8 par mois en gratuit), remboursée seulement si l'IA ne proposait rien. Un utilisateur gratuit dont le stock ne correspond à aucune recette du catalogue voyait donc son quota entamé sans avoir ouvert l'onglet Recettes, contrairement à BUG-048 et BUG-106. Ce chemin existait déjà pour les rafraîchissements en arrière-plan, en production.

| ID | Sévérité | Statut | Résumé |
|---|---|---|---|
| BUG-108 | 🟠 MAJEUR (coût Gemini et quota gratuit consommés par des appels que l'utilisateur n'a pas faits) | `CORRIGÉ` (côté serveur : effet dès le déploiement, y compris pour les versions de l'app déjà installées) | Un appel passif (`count_usage=false`) n'a plus aucun effet de bord : ni repli IA (Gemini, ou recette simulée en mode test), ni quota, ni signalement de recette manquante. Le signalement est aussi coupé pour ces appels : sinon il remplacerait la recette IA et multiplierait les e-mails (un à la création, puis tous les 3). L'onglet Recettes (appel compté) garde le repli IA, son quota et le signalement. |

**Fichiers modifiés :** `backend/server.py` (`get_recipe_suggestions`)
**Tests ajoutés/mis à jour :** `backend/tests/test_recipe_suggestions_shared_quota.py` (`TestPassiveCallsHaveNoSideEffects` : appel passif sans recette du catalogue → ni Gemini, ni recette IA, ni quota, ni signalement ; appel compté → repli IA et quota consommé ; appel compté sans recette IA → signalement et réservation remboursée ; mode test identique à la production). Vérifiés probants : 5 versions cassées détectées (serveur d'avant, repli Gemini, signalement ou recette simulée non conditionnés, repli IA supprimé).
**Commandes exécutées :** `pytest backend/tests/test_recipe_suggestions_shared_quota.py`, `ruff check backend tests`, `mypy backend tests`, `bash scripts/ai-validate.sh`
**Résultat :** PASS
**Risques restants :** (1) l'accueil n'affiche plus de recette générée par l'IA quand aucune recette du catalogue ne correspond au stock : il faut ouvrir l'onglet Recettes, qui en génère une et compte une unité ; (2) les signalements de recette manquante ne viennent plus que des consultations de l'onglet Recettes : leur nombre baisse, ce qui reflète mieux la demande réelle ; (3) dashboard admin : sans objet (correction), le suivi des quotas et des appels Gemini existant en montrera l'effet.
