# Mise en ligne de QR VIIM FAANGRÉ

La pile de production tourne dans Docker : **application** (FastAPI), **PostgreSQL**, et un service de **sauvegarde quotidienne**. Le HTTPS et le routage sont assurés par le **Traefik partagé** déjà en place sur le VPS (stack `reverse-proxy/` du projet sms-marketing-platform). Cette pile ne lance donc pas de reverse proxy : elle s'y branche par le réseau Docker `web-proxy`. La base reste sur un réseau interne privé.

Domaine prévu : **`qrapp.marikxgroup.com`**, sur le VPS qui héberge déjà `app.marikxgroup.com` (IP `141.94.94.14`).

## 1. Ce qu'il faut avant de commencer

| Élément | Détail |
|---|---|
| Un serveur Linux (VPS) | Le VPS existant (Traefik déjà démarré, réseau `web-proxy` créé). Sinon : Ubuntu 22.04 ou 24.04, 1 vCPU, 1 à 2 Go de mémoire, 20 Go de disque, et la stack Traefik à installer d'abord. |
| Un enregistrement DNS | Chez Hostinger : enregistrement **A** `qrapp` vers `141.94.94.14` (inutile si un wildcard `*` existe déjà). Vérifier : `dig +short qrapp.marikxgroup.com`. |
| Ports 80 et 443 | Déjà ouverts et tenus par Traefik. Ne les publiez pas dans cette pile. |

**Fixez le nom de domaine avant d'imprimer le moindre autocollant.** L'adresse est écrite dans chaque QR code. Si elle change, les autocollants déjà collés ne fonctionnent plus.

## 2. Préparer le serveur

```bash
# connexion en SSH. Sur le VPS existant, Docker et le pare-feu sont déjà prêts :
docker network ls | grep web-proxy              # doit exister (sinon : docker network create web-proxy)
docker ps | grep traefik                        # doit tourner
# Sur un serveur neuf seulement :
curl -fsSL https://get.docker.com | sh          # installe Docker et Docker Compose
sudo ufw allow OpenSSH && sudo ufw allow 80 && sudo ufw allow 443 && sudo ufw enable
sudo apt install -y unattended-upgrades          # mises à jour de sécurité automatiques
```
Utilisez de préférence une clé SSH et désactivez la connexion SSH par mot de passe.

## 3. Envoyer le projet

Depuis votre Mac, dans le dossier du projet :

```bash
rsync -av --exclude .venv --exclude .git --exclude data --exclude backups --exclude '*.db' --exclude .env \
  ./ utilisateur@IP-DU-SERVEUR:~/viim/
```

## 4. Configurer

Sur le serveur :

```bash
cd ~/viim
scripts/make_env.sh qrapp.marikxgroup.com admin@marikxgroup.com
```
Le script crée `.env.production` avec un mot de passe PostgreSQL, une `SECRET_KEY` et un mot de passe administrateur aléatoires. Il affiche le mot de passe administrateur **une seule fois** : notez-le.

**Sauvegardez `.env.production` hors du serveur** (gestionnaire de mots de passe). Si vous perdez `SECRET_KEY`, les codes d'accès déjà remis aux clients ne fonctionnent plus.

Réglages facultatifs de `.env.production` :
- `COMMISSION_FCFA` : commission par activation proposée par défaut sur la page **Commissions** (0 si absent). Elle reste modifiable sur la page. Après un changement : `scripts/prod.sh up -d` (recrée l'application, sans toucher aux données).
- `EMERGENCY_NUMBER` : numéro des secours affiché aux visiteurs qui scannent un casque (18 par défaut). À vérifier avant la mise en service.
- `BACKUP_KEEP_DAYS` : nombre de jours de sauvegardes conservées (14 par défaut).
## 5. Démarrer

```bash
scripts/prod.sh up -d --build
scripts/prod.sh ps                 # les services doivent être "Up", app et db "healthy"
docker logs -f traefik             # vérifie l'obtention du certificat HTTPS (conteneur Traefik)
```
Ouvrez `https://qrapp.marikxgroup.com/connexion` et connectez-vous avec l'e-mail et le mot de passe administrateur. Changez ce mot de passe, puis créez un compte par agent dans **Équipe**.

Si le certificat n'est pas obtenu, la cause est presque toujours le DNS (le domaine ne pointe pas encore vers le serveur) ou le port 80 bloqué.

## 6. Avant d'ouvrir au public

- [ ] Un client de test enregistré de bout en bout, **autocollant imprimé et QR code scanné avec un vrai téléphone** (le QR code d'environ 4 cm se lit bien ?).
- [ ] La page de scan s'ouvre sur un téléphone en 4G, sans Wi-Fi.
- [ ] Le test de restauration ci-dessous a été fait une fois.
- [ ] Un compte **sapeur-pompier** est créé dans Équipe et testé **dans l'application mobile** : scan d'un autocollant activé (fiche visible), puis scan avec l'appareil photo du téléphone sans compte (page « réservée aux secours » et numéro d'appel correct).
- [ ] Un compte **agent** est testé dans l'application mobile (connexion, scan, activation). Le site refuse les agents et les pompiers : seuls les administrateurs s'y connectent.
- [ ] Le dossier de présentation est corrigé : il dit que la plateforme ne collecte « ni photo ». Elle collecte maintenant la photo, la date de naissance, le numéro de pièce d'identité et affiche nom, photo, âge et téléphone au scan, uniquement aux sapeurs-pompiers connectés.
- [ ] Les formalités auprès de la **CIL** sont engagées (loi n° 001-2021/AN).
- [ ] Les clients de test sont supprimés (fiche client, bouton « Supprimer les données »).
- [ ] Une surveillance externe est configurée (voir plus bas).

## 7. Sauvegardes

Le service `backup` enregistre chaque jour dans `~/viim/backups/` :
- `viim-AAAA-MM-JJ_HHMM.sql.gz` : la base de données ;
- `photos-AAAA-MM-JJ_HHMM.tar.gz` : les photos des clients.

Il garde 14 jours (`BACKUP_KEEP_DAYS`). **Ces sauvegardes sont sur le même serveur** : si le serveur disparaît, elles disparaissent aussi. Copiez-les régulièrement ailleurs, par exemple depuis votre Mac :

```bash
rsync -av utilisateur@IP-DU-SERVEUR:~/viim/backups/ ~/Sauvegardes-viim/
```

### Restaurer (sur une base vide)

```bash
cd ~/viim
scripts/prod.sh down                                   # arrête tout, garde les données
scripts/prod.sh up -d db                               # démarre seulement la base
scripts/prod.sh exec -T db psql -U viim -d postgres -c "DROP DATABASE viim" -c "CREATE DATABASE viim"
gunzip -c backups/viim-AAAA-MM-JJ_HHMM.sql.gz | scripts/prod.sh exec -T db psql -U viim -d viim
# photos :
docker run --rm -v viim-prod_photos:/data -v "$PWD/backups:/b" alpine tar -xzf /b/photos-AAAA-MM-JJ_HHMM.tar.gz -C /data
scripts/prod.sh up -d
```

## 8. Mettre à jour l'application

```bash
# depuis le Mac : renvoyer les fichiers (étape 3), puis sur le serveur :
cd ~/viim && scripts/prod.sh up -d --build
```
Les colonnes ajoutées par une nouvelle version sont créées automatiquement au démarrage. Faites une sauvegarde juste avant : `scripts/prod.sh exec -T db pg_dump -U viim viim | gzip > backups/avant-maj.sql.gz`.

## 9. Surveillance

- Adresse à surveiller : `https://qrapp.marikxgroup.com/healthz` (répond `{"ok": true}`).
- Un service gratuit comme UptimeRobot peut envoyer un message ou un e-mail si elle ne répond plus.
- Les journaux : `scripts/prod.sh logs -f app`.
- Un usage anormal se repère dans **Journal des scans** de l'administration.

## 10. Limites à connaître

- **Un seul processus.** La limitation des essais de connexion (5 par 15 minutes) est gardée en mémoire : ne lancez pas plusieurs copies de l'application. Un redémarrage remet les compteurs à zéro.
- **Un seul serveur.** Il n'y a pas de reprise automatique si le serveur tombe. `restart: unless-stopped` relance les services après un redémarrage de la machine.
- **Pas de relance par SMS.** Un client qui perd son code d'accès doit se présenter à un agent, qui en génère un nouveau (bouton « Nouveau code d'accès »).
- **Aucun test sur un vrai serveur.** Le paquet a été testé en local avec Docker (HTTPS, parcours complet, sauvegarde, restauration). Le premier déploiement réel peut révéler des détails propres à votre hébergeur.
