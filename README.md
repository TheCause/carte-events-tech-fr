# Carte des événements tech francophones

La carte recense automatiquement les prochaines dates d’événements tech francophones (France hexagonale et Outre-mer, Belgique, Suisse, Luxembourg, Québec/Canada, Afrique francophone), les appels à conférenciers (**CFP** ouverts) et les communautés signataires de la lettre ouverte de l’AFUP.

L’interface filtrable (recherche, thématique, période, pays/territoire, source, format, signataires AFUP, CFP ouverts) regroupe l’agenda par mois, synchronise ses filtres dans l’URL, permet l’export calendrier `.ics`, s’adapte au thème clair/sombre du système et affiche aussi les événements en ligne ainsi que les communautés sans point sur la carte.

## Démarrage local

Python 3.11 ou supérieur est requis. Le collecteur interroge des pages et services publics sans clé API.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
GEOCODER_CONTACT="https://adresse-de-votre-projet.example" python collect.py
python -m http.server 8000 --directory public
```

Ouvrez [la carte locale](http://localhost:8000). La variable `GEOCODER_CONTACT` permet d’indiquer votre URL de projet ou une adresse de contact dans le User-Agent. Le workflow renseigne l’URL du dépôt automatiquement.

## Sources collectées, CFP et publication

- **Sources interrogées quotidiennement** :
  - [developers.events](https://developers.events/) (`all-events.json` + flux ouvert des appels à orateurs `all-cfps.json`)
  - [Lettre ouverte de l’AFUP](https://lettreouverte.afup.org/) (sites, agendas et liens Luma/Meetup des communautés signataires)
  - [À la French](https://alafrench.org/) et les conférences fédérées [FOST Paris](https://joinfost.io/events/paris)
  - [Agenda Tech](https://www.agenda-tech.com/agenda) (conférences et salons tech B2B en France)
  - [Agenda du Libre](https://www.agendadulibre.org/) (flux JSON public des événements logiciels libres et open source)
  - [dev.events](https://dev.events/), [Luma](https://luma.com/) et [Meetup](https://www.meetup.com/)
- **Déduplication & enrichissement** : les événements partageant un groupe Meetup, un domaine web dédié ou un nom de communauté signataire sont rattachés à l’AFUP. La déduplication fusionne les doublons multi-sources (par aire métropolitaine et plages de dates chevauchantes), privilégie l’URL officielle de l’événement, associe les **CFP ouverts** et classe automatiquement les entrées par **thématiques** (`IA`, `Dev`, `Cloud & DevOps`, `Cyber`, `Data`, `Open Source`, `Produit & UX`, `GreenTech`).
- **Géocodage à 3 niveaux (`exact` > `address` > `city`)** : coordonnées GPS amont lorsqu’elles sont publiques, géocodage à la rue via la [Géoplateforme IGN](https://geoservices.ign.fr/geocodage) (Base Adresse Nationale, France hexagonale et DROM) ou Nominatim (autres pays/territoires francophones, au plus quatre requêtes par minute), puis repli sur le centroïde communal avec cache SQLite. Définissez `NOMINATIM_URL` pour utiliser une instance dédiée. [Politique d’utilisation de Nominatim](https://operations.osmfoundation.org/policies/nominatim/)
- **CI/CD** : le workflow GitHub Actions exécute les tests unitaires puis publie le dossier `public` sur GitHub Pages à chaque push sur `main`, lors d’un déclenchement manuel et chaque jour à 05 h UTC. Une collecte intégralement vide interrompt le workflow avant publication.

## Import dans uMap

Téléchargez `events.geojson` depuis la carte et importez-le au format GeoJSON dans [uMap France](https://umap.openstreetmap.fr/). Pour lire les mises à jour du fichier hébergé, configurez l’URL publique de `events.geojson` dans les données distantes, sélectionnez le format GeoJSON et activez **Dynamique**. Seules les entités géolocalisées peuvent être représentées sur la carte uMap ; les entrées sans point restent dans le fichier et dans la liste web.

## Licences et confidentialité

Le code du projet est sous licence MIT. Leaflet et Leaflet.markercluster sont servis localement avec leurs licences respectives dans `public/vendor`. Les données issues des sources conservent leurs conditions d’utilisation. Le fond de carte charge les tuiles auprès d’OpenStreetMap (`tile.openstreetmap.org`) et affiche les attributions. L’interface n’inclut ni outil de mesure d’audience, ni cookie applicatif, ni script tiers chargé à l’exécution.
