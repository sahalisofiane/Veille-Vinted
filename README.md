# Agent de veille Vinted : leurres japonais

L'agent tourne tout seul sur GitHub. À chaque passage, il :

1. lit les annonces récentes de la catégorie « Matériel de pêche et leurres » pour une vingtaine de recherches (`config.yaml`) ;
2. reconnaît les modèles de ta grille (`cibles.csv`, puis l'onglet **Cibles** du Google Sheet), les lots contenant des marques japonaises et les éditions limitées ;
3. estime l'ancienneté de chaque annonce, la marge et l'offre conseillée ;
4. fait analyser les meilleures pistes par Claude (photos, description, authenticité, valeur de revente) ;
5. ajoute les pistes en haut de l'onglet **Opportunités** du Google Sheet ;
6. t'envoie une alerte Telegram quand la marge dépasse 15 €.

L'agent ne se connecte jamais à ton compte Vinted, n'achète rien et n'envoie aucune offre : il lit uniquement les pages publiques. C'est toi qui achètes.

---

## Installation (environ 30 minutes, une seule fois)

### 1. Le Google Sheet

1. Crée une feuille Google Sheets vide, par exemple « Veille Vinted ».
2. Dans son adresse `https://docs.google.com/spreadsheets/d/XXXXXXXX/edit`, copie la partie `XXXXXXXX` : c'est le **SHEET_ID**.

### 2. Le compte de service Google (pour que l'agent écrive dans la feuille)

1. Va sur [console.cloud.google.com](https://console.cloud.google.com) et crée un projet, par exemple « veille-vinted ».
2. Menu **API et services → Bibliothèque** : active **Google Sheets API**.
3. Menu **IAM et administration → Comptes de service** : clique sur **Créer un compte de service**, donne-lui un nom, puis **OK** (aucun rôle à ajouter).
4. Ouvre ce compte, onglet **Clés → Ajouter une clé → JSON**. Un fichier `.json` se télécharge : c'est **GOOGLE_SERVICE_ACCOUNT_JSON**. Garde-le pour toi.
5. Copie l'adresse e-mail du compte de service (`...@...iam.gserviceaccount.com`), puis, dans ta feuille Google, clique sur **Partager** et ajoute cette adresse en **Éditeur**.

### 3. Le bot Telegram

1. Dans Telegram, écris à **@BotFather** : `/newbot`, choisis un nom. Il te donne un jeton : **TELEGRAM_BOT_TOKEN**.
2. Ouvre la conversation avec ton nouveau bot et envoie-lui « bonjour ».
3. Dans ton navigateur, ouvre `https://api.telegram.org/bot<TON_JETON>/getUpdates`. Repère `"chat":{"id":123456789` : ce nombre est **TELEGRAM_CHAT_ID**.

### 4. La clé API Claude

1. Sur [console.anthropic.com](https://console.anthropic.com), crée une clé API : **ANTHROPIC_API_KEY**.
2. Dans **Limits**, fixe un plafond de dépense mensuel (par exemple 20 €). L'agent limite en plus les analyses à 60 par jour (`config.yaml`, `max_appels_par_jour`).

### 5. Le dépôt GitHub

1. Sur [github.com](https://github.com), crée un dépôt, **privé** de préférence.
2. Clique sur **Add file → Upload files** et dépose tout le contenu du dossier, y compris le dossier caché `.github`. Si ton ordinateur masque ce dossier, crée le fichier à la main : **Add file → Create new file**, nomme-le `.github/workflows/agent.yml` et colles-y son contenu.
3. Va dans **Settings → Secrets and variables → Actions → New repository secret** et crée ces 5 secrets :

| Nom | Valeur |
| --- | --- |
| `ANTHROPIC_API_KEY` | ta clé API Claude |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | le contenu complet du fichier `.json` (ouvre-le avec un éditeur de texte, copie tout) |
| `SHEET_ID` | l'identifiant de la feuille |
| `TELEGRAM_BOT_TOKEN` | le jeton du bot |
| `TELEGRAM_CHAT_ID` | ton identifiant de conversation |

### 6. Premier passage

Onglet **Actions → Veille Vinted → Run workflow**. Au bout de 2 à 5 minutes, ta feuille contient trois onglets :

- **Opportunités** : les pistes, les plus récentes en haut ;
- **Cibles** : ta grille de modèles. Modifie-la directement ici, l'agent la relit à chaque passage ;
- **État** : heure du dernier passage, nombre d'annonces lues, analyses IA du jour, et l'erreur s'il y en a une.

Ensuite, l'agent tourne tout seul **toutes les heures, de 7 h à 23 h**.

---

## Réglages utiles (`config.yaml`)

- `recherches` : ajoute ou retire des mots-clés, fautes de frappe comprises.
- `seuils.marge_min_eur` et `seuils.marge_min_alerte_eur` : sensibilité des pistes et des alertes.
- `ia.modele` : `claude-haiku-5-5` coûte moins cher, `claude-sonnet-5-5` juge mieux l'authenticité.
- **Fréquence** : dans `.github/workflows/agent.yml`. Un dépôt privé dispose de 2 000 minutes GitHub gratuites par mois. Un passage dure 2 à 5 minutes, d'où le réglage par défaut (17 passages par jour). Avec un dépôt **public**, les minutes sont illimitées et tu peux passer à `*/15 * * * *` : tes clés restent protégées dans les secrets, seuls le code et tes mots-clés sont visibles.

## Tester sur ton ordinateur

```bash
pip install -r requirements.txt
python -m agent.main --dry-run      # affiche les pistes sans rien écrire
python -m pytest                    # tests automatiques
```

## En cas de problème

- **Onglet État : « Bloqué par Vinted » ou « Aucune annonce lue ».** Vinted refuse peut-être les serveurs de GitHub, ou a modifié sa page. Lance `--dry-run` sur ton ordinateur pour vérifier. Si ça marche chez toi, fais tourner l'agent sur ton ordinateur avec une tâche planifiée (`python -m agent.main`) plutôt que sur GitHub.
- **Pas d'alerte Telegram.** Vérifie que tu as bien écrit au bot au moins une fois et que `TELEGRAM_CHAT_ID` est correct.
- **Le workflow s'arrête après 60 jours sans activité.** GitHub met en pause les tâches planifiées des dépôts publics inactifs. Un clic sur **Enable workflow** les relance.

## Limites à connaître

- L'ancienneté est estimée à partir du numéro d'annonce, environ 17 millions d'annonces publiées par jour sur Vinted. C'est approximatif : compte à un ou deux jours près.
- Les prix de revente de la grille sont des **prix demandés** relevés sur Vinted le 19/12/2026, pas des ventes conclues. Ajuste l'onglet **Cibles** avec tes vraies ventes.
- L'avis de l'IA sur l'authenticité est une aide, pas une garantie : vérifie toujours le poids et le marquage à la réception.
- Les CGU de Vinted encadrent l'usage automatisé du site. L'agent reste discret (quelques requêtes espacées par heure, aucune connexion, aucun achat), mais ce risque existe.
