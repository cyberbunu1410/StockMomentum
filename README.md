# Stock Momentum
1. Créer un dépôt GitHub et y déposer app.py et requirements.txt.
2. Sur https://share.streamlit.io/ connecter GitHub, créer une application depuis ce dépôt, choisir app.py et Deploy.
3. Ouvrir l'adresse fournie dans Safari, Partager > Sur l'écran d'accueil.

Test local : pip install -r requirements.txt puis streamlit run app.py.
Le CSV exemple est uniquement illustratif. Importer des listes complètes de tickers Yahoo UK/EUR pour élargir la couverture. Les listes US incluent potentiellement des instruments non ordinaires ; le filtre EQUITY ne garantit pas leur exclusion complète. Les capitalisations britanniques sont supposées en GBP, à vérifier. Les données sont indicatives, sans garantie de disponibilité, et les limites Yahoo peuvent interrompre les gros scans. Aucun conseil automatique ni accès presse intégré. Les secteurs sont enrichis uniquement pour les gagnants, donc pas de taux sectoriel exhaustif. Les résultats restent dans la session Streamlit et sont exportables. Les cours historiques sont hors dividendes.
