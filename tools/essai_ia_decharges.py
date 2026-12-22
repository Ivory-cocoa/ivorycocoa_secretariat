# -*- coding: utf-8 -*-
"""Essai de l'IA sur de VRAIES décharges du secrétariat.

But : vérifier, avant de s'y fier, que la lecture reconnaît bien sur les
décharges réelles d'Abidjan la photocopie du chèque, le cachet du
fournisseur (apposé, photocopié, cachet d'ICP…), la signature du coursier
et, sans cachet, la photocopie de sa pièce d'identité.

Rien n'est écrit dans Odoo : le script lit les photos d'un dossier, appelle
la même lecture que le module (``models/discharge_reader.py``) puis la même
comparaison que le serveur, et écrit un tableau des résultats.

La clé de l'API est lue dans la variable d'environnement
``ANTHROPIC_API_KEY`` : la personne qui lance l'essai la saisit elle-même,
elle n'est ni enregistrée ni affichée.

Préparer le dossier (par exemple ``~/essai_decharges``) :

* les photos ou scans des décharges (JPEG, PNG, PDF), un fichier par
  décharge (ou ``nom_1.jpg``, ``nom_2.jpg`` pour plusieurs pages) ;
* ``attendus.csv`` (séparateur « ; », première ligne d'en-tête) :

    fichier;numero;montant;beneficiaire;cachet;noms_cachet;piece
    dech_01;7300102;815000;SOCIETE COOPERATIVE AGRICOLE DE KAVOKIVA;oui;SCA KAVOKIVA;
    dech_02;7300140;1250000;ETS KOUAME ET FILS;non;;CNI CI004512879

  ``fichier`` : nom sans extension (les pages ``_1``, ``_2`` sont jointes) ;
  ``cachet`` : oui / non (ce que la décharge porte vraiment) ;
  ``noms_cachet`` : autres noms du cachet, séparés par « | » (facultatif) ;
  ``piece`` : numéro de la pièce présentée, s'il y en a une (facultatif).

Lancer (dans le conteneur Odoo, qui a le paquet ``anthropic``) :

    docker cp ~/essai_decharges odoo17-web-dev:/tmp/essai_decharges
    docker exec -it -e ANTHROPIC_API_KEY odoo17-web-dev \\
        python3 /mnt/extra-addons/ivorycocoa_secretariat/tools/essai_ia_decharges.py \\
        /tmp/essai_decharges
    docker cp odoo17-web-dev:/tmp/essai_decharges/resultats.csv ~/essai_decharges/

Résultat : un tableau à l'écran, ``resultats.csv`` et ``resultats.json``
dans le dossier. Coût indicatif : environ 0,05 $ par décharge.
"""
import csv
import importlib.util
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    'discharge_reader', HERE.parent / 'models' / 'discharge_reader.py')
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)

EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp', '.pdf')


class _Params:
    """Aucun paramètre Odoo : la clé vient de ANTHROPIC_API_KEY."""

    def sudo(self):
        return self

    def get_param(self, key, default=None):
        return ''


class _Env(dict):
    def __getitem__(self, key):
        return _Params()


def _amount(text):
    value = reader.parse_amount(text or '')
    return value if value is not None else 0.0


def _files(folder, stem):
    exact = [folder / (stem + ext) for ext in EXTENSIONS if (folder / (stem + ext)).exists()]
    if exact:
        return exact
    return sorted(p for p in folder.iterdir()
                  if p.suffix.lower() in EXTENSIONS and p.stem.startswith(stem + '_'))


def _yes(value):
    return (value or '').strip().lower() in ('oui', 'o', 'yes', 'y', '1', 'x')


def main(folder):
    folder = Path(folder)
    if not os.environ.get('ANTHROPIC_API_KEY', '').strip():
        sys.exit("Saisissez d'abord la clé : export ANTHROPIC_API_KEY=… (elle n'est pas enregistrée).")
    rows = list(csv.DictReader(open(folder / 'attendus.csv', encoding='utf-8-sig'), delimiter=';'))
    if not rows:
        sys.exit("attendus.csv est vide.")
    results, cost_in, cost_out = [], 0, 0
    header = "%-14s %-10s %-9s %-11s %-30s %-12s %-6s %s" % (
        'Décharge', 'Verdict', 'Cachet', 'Lu cachet', 'Nom lu sur le cachet', 'Signature',
        'Pièce', 'Juste ?')
    print(header)
    print('-' * len(header))
    for row in rows:
        stem = (row.get('fichier') or '').strip()
        files = _files(folder, stem)
        out = {'fichier': stem, 'pages': len(files)}
        if not files:
            out['erreur'] = "aucun fichier"
            results.append(out)
            print("%-14s AUCUN FICHIER" % stem)
            continue
        expected = {'number': (row.get('numero') or '').strip(),
                    'amount': _amount(row.get('montant')), 'rounding': 1.0,
                    'payee': (row.get('beneficiaire') or '').strip()}
        names = [expected['payee']] + [n.strip() for n in (row.get('noms_cachet') or '').split('|')
                                       if n.strip()]
        try:
            result, meta = reader.read_discharge(_Env(), [p.read_bytes() for p in files])
        except reader.DischargeReadError as exc:
            out['erreur'] = str(exc)
            results.append(out)
            print("%-14s ERREUR %s" % (stem, exc))
            continue
        cost_in += meta.get('input_tokens') or 0
        cost_out += meta.get('output_tokens') or 0
        cmp = reader.compare(result, expected)
        stamp = reader.stamp_check(result, names)
        id_number, _id_name, _id_seen = reader.id_document_reading(result)
        piece = (row.get('piece') or '').strip()
        id_result = reader.compare_id_number(piece, id_number) if piece else ''
        stamp_ok = stamp['proves'] == _yes(row.get('cachet'))
        verdict_ok = cmp['verdict'] == 'match'
        out.update({
            'verdict': cmp['verdict'],
            'raisons': " / ".join(cmp['reasons']),
            'cachet_attendu': 'oui' if _yes(row.get('cachet')) else 'non',
            'cachet_lu': stamp['state'],
            'cachet_prouve': stamp['proves'],
            'cachet_nom_lu': stamp.get('name') or '',
            'cachet_nom': stamp.get('name_result') or '',
            'signature': cmp['signature_state'],
            'piece_lue': id_number or '',
            'piece_resultat': id_result,
            'juste': verdict_ok and stamp_ok,
            'duree_s': meta.get('duration_s'),
        })
        results.append(out)
        print("%-14s %-10s %-9s %-11s %-30.30s %-12s %-6s %s" % (
            stem, cmp['verdict'], out['cachet_attendu'], stamp['state'], out['cachet_nom_lu'],
            cmp['signature_state'], id_result or '-', 'oui' if out['juste'] else 'NON'))
    good = sum(1 for r in results if r.get('juste'))
    print("\n%d décharge(s) sur %d lues comme attendu (verdict « match » et cachet "
          "conforme à la colonne « cachet »)." % (good, len(results)))
    print("Jetons : %d en entrée, %d en sortie." % (cost_in, cost_out))
    keys = ['fichier', 'pages', 'verdict', 'cachet_attendu', 'cachet_lu', 'cachet_prouve',
            'cachet_nom_lu', 'cachet_nom', 'signature', 'piece_lue', 'piece_resultat',
            'juste', 'duree_s', 'raisons', 'erreur']
    with open(folder / 'resultats.csv', 'w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=keys, delimiter=';', extrasaction='ignore')
        writer.writeheader()
        writer.writerows(results)
    (folder / 'resultats.json').write_text(json.dumps(results, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
