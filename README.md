# Agent de veille leurres japonais : eBay automatique + Vinted via Telegram

**eBay (automatique)** : toutes les 15 minutes, l'agent interroge l'API officielle d'eBay (France et Allemagne) avec les recherches de `config.yaml`. Il repère les modèles de ta grille, les lots et les éditions limitées vendus sous le prix du marché, ainsi que les enchères qui finissent bientôt. Il fait analyser les meilleures pistes par Claude, les ajoute au Google Sheet et t'alerte sur Telegram quand la marge dépasse 15 €.

**Vinted (à la demande)** : Vinted bloque les programmes, donc l'agent ne parcourt pas Vinted. Tu actives les alertes de recherche dans l'app Vinted. Quand une annonce t'intéresse, tu l'envoies à ton bot Telegram : le lien, 2 à 4 captures d'écran et le prix, dans un seul envoi. Au passage suivant (15 minutes maximum), l'agent analyse l'annonce, te répond avec son verdict et l'ajoute au Google Sheet.

L'agent n'achète rien et ne se connecte à aucun de tes comptes.

---

## Passer de la version 1 à cette version

Les secrets déjà créés (Claude, Google, Sheet, Telegram) restent valables.

1. **Rendre le dépôt public**, pour avoir des minutes GitHub illimitées et passer toutes les 15 minutes : **Settings → General → Danger Zone → Change visibility → Public**. Aucune clé n'est dans les fichiers : elles restent protégées dans les secrets. Si tu préfères le garder privé, fais un passage par heure (voir le fichier de planification).
2. **Envoyer les nouveaux fichiers** : **Code → Add file → Upload files**, glisse tous les fichiers du dossier (ils sont à plat, sans sous-dossier), puis **Commit changes**. Les fichiers du même nom sont remplacés.
3. **Remplacer le fichier de planification** : ouvre `.github/workflows/agent.yml`, clique sur le crayon, efface tout, colle le contenu de `workflow_a_coller.yml`, puis **Commit changes**.
4. **Ajouter les 2 secrets eBay** (voir ci-dessous) : `EBAY_CLIENT_ID` et `EBAY_CLIENT_SECRET`.
5. **Lancer un passage** : **Actions → Veille Vinted → Run workflow**.

---

## Obtenir les clés eBay (gratuit)

1. Va sur [developer.ebay.com](https://developer.ebay.com), clique sur **Register** et connecte-toi avec ton compte eBay. La validation du compte développeur peut prendre jusqu'à un jour ouvré.
2. Menu **Application Keysets** (ou « Hi … → Application Keys ») : crée un jeu de clés **Production**, nommé par exemple `veille-leurres`.
3. eBay demande ensuite de régler les notifications de suppression de compte (« Marketplace Account Deletion »). Choisis l'**exemption** (« I do not persist eBay data » ou équivalent) : l'agent ne stocke aucune donnée sur les utilisateurs eBay.
4. Copie les deux valeurs de la colonne **Production** :
   - **App ID (Client ID)** : secret `EBAY_CLIENT_ID` ;
   - **Cert ID (Client Secret)** : secret `EBAY_CLIENT_SECRET`.
5. Dans GitHub : **Settings → Secrets and variables → Actions → New repository secret**, une fois pour chacun.

Le quota gratuit d'eBay est de 5 000 recherches par jour. L'agent en fait 28 par passage, environ 2 700 par jour toutes les 15 minutes.

---

## Utiliser le bot Telegram pour Vinted

- Dans l'app Vinted, partage l'annonce, puis **Copier le lien**.
- Dans Telegram, envoie à ton bot, **en un seul envoi** : 2 à 4 captures (photos de l'article et de l'écran avec le prix), avec en légende le lien et le prix (ex. `https://www.vinted.fr/items/123… 18 €`).
- Avec un lien seul, l'agent tente d'ouvrir la page. Si Vinted refuse, il te demande des captures.
- Envoie `/aide` au bot pour revoir ces consignes.

Seuls tes messages sont traités : ceux d'autres personnes sont ignorés.

---

## Le Google Sheet

- **Opportunités** : une ligne par piste (eBay ou Vinted), les plus récentes en haut.
- **Cibles** : ta grille. Modifie-la ici, l'agent la relit à chaque passage.
- **État** : dernier passage, état d'eBay, de Telegram et de l'IA, nombre d'analyses du jour. Si la ligne « ia » indique « clé Claude refusée », crée une clé dans la console Claude (**API Keys → Create Key**, elle commence par `sk-ant-api`) et remplace le secret `ANTHROPIC_API_KEY`.

## Réglages (`config.yaml`)

- `ebay.recherches` et `ebay.marketplaces` : quoi chercher et sur quels eBay.
- `seuils` : marges minimales, frais, prix maximum.
- `ia` : deux niveaux d'analyse.
  - **tri** (Haiku, environ 0,001 $ l'analyse, 2 photos) : passe sur toutes les pistes eBay.
  - **expert** (Sonnet, environ 0,02 $ l'analyse, 4 photos) : contre-vérifie les pistes eBay prometteuses avant l'alerte, et analyse les annonces Vinted que tu envoies sur Telegram.
  - Plafonds par jour : 200 pour le tri, 40 pour l'expert, soit au maximum environ 1 $ par jour. L'onglet **État** affiche le coût estimé du jour.

## Limites

- Les prix de revente de la grille sont des prix demandés relevés sur Vinted, pas des ventes conclues : ajuste l'onglet **Cibles** avec tes vraies ventes.
- L'avis de l'IA sur l'authenticité aide mais ne garantit rien : vérifie toujours le poids et le marquage à la réception.
- GitHub peut décaler un passage de quelques minutes.
