# Remise des chèques — application des secrétariats ICP

Application Android de la secrétaire : liste des chèques à remettre, accusé de
réception, et **remise avec photo de la décharge signée**, contrôlée par l'IA
(la décharge est la photocopie du chèque, signée à la main par le
bénéficiaire ; l'IA vérifie numéro, montant, bénéficiaire et que la signature
a bien été ajoutée au stylo — celle du tireur, reproduite par la photocopie,
ne compte pas).

- Serveur : module Odoo `ivorycocoa_secretariat`, API `/api/secretariat/v1`
  (`controllers/mobile_api.py`).
- Connexion par code reçu par e-mail (pas de mot de passe sur le téléphone),
  session de 30 jours, révocable dans Odoo (Secrétariat › Configuration ›
  Sessions de l'application mobile).
- Photo vérifiée sur le téléphone avant envoi (définition, netteté, lumière) ;
  sans réseau, la remise est gardée sur le téléphone et repart seule.

## Construire

```bash
./build_apk.sh                                   # production
BASE_URL=http://192.168.1.20:8069 ./build_apk.sh  # APK de TEST (.test)
```

Signature : `android/key.properties` (hors dépôt) → clé ICP, empreinte
SHA-256 `66d28c…` à vérifier avec `apksigner verify --print-certs`.

## Développer

`dart format lib test` (formatage à l'enregistrement dans VS Code),
`flutter analyze`, `flutter test`. Version : `pubspec.yaml` et
`lib/core/config.dart` (vérifié par un test).
