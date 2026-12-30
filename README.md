# GO3D Stats

Tableau de bord gratuit et auto-actualisé pour l'agence de clipping GO3D.

- Collecte automatique toutes les 5 minutes via une boucle GitHub Actions d'environ 5 h 50 (`scripts/update_stats.py`), relancée par le cron (`*/5` et horaire)
- Le tableau de bord recharge les JSON toutes les 60 secondes depuis `https://raw.githubusercontent.com/jasmine59200-oss/Go3d-stats/main/data/`, avec repli sur les fichiers locaux `data/`
- Publication statique via GitHub Pages depuis la racine de `main` (les commits Actions ne relancent pas toujours Pages, d'où la lecture directe de `main`)
- Aucun jeton, aucune API payante : pages publiques TikTok `@ymsoo_live` et YouTube `@yms_099`
- Stats X `@yms_099` figées (87 vues, 0 abonné) : X exige une connexion
- En cas de limite TikTok ou YouTube, les dernières valeurs connues sont conservées et un commit n'est créé que si les chiffres changent

## Mise en route après merge

1. Vérifier que GitHub Actions est autorisé sur le dépôt.
2. Activer GitHub Pages : **Settings → Pages → Deploy from a branch → `main` / `/ (root)`**.
3. Lancer une première collecte : **Actions → Update GO3D stats → Run workflow**.
4. Ouvrir `https://jasmine59200-oss.github.io/Go3d-stats/`.

Sur iPhone : Safari → Partager → Sur l'écran d'accueil.

## Local

```bash
pip install -r requirements.txt
python3 scripts/update_stats.py
python3 -m http.server 8080
```

Les prévisions sont recalculées uniquement à partir de `data/stats_history.json`.
