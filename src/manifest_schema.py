"""Read both English and legacy manifest keys without changing resource metadata."""
from __future__ import annotations

import json
from pathlib import Path

# Legacy internal names are retained at this boundary for RC5 compatibility.
LEGACY_TO_ENGLISH = {
    'genere_le': 'generated_at',
    'objet': 'purpose',
    'regles': 'rules',
    'langue_pivot': 'pivot_language',
    'meme_langue': 'same_language',
    'ajout_langue': 'add_language',
    'environnement_principal': 'runtime_environment',
    'environnement_conversion': 'conversion_environment',
    'installation_automatique': 'automatic_installation',
    'donnees_personnelles': 'personal_data',
    'traduction_comparaison': 'comparison_translation',
    'telechargement_differe': 'on_demand_download',
    'source_publique': 'public_source',
    'modeles_whisper': 'whisper_models',
    'source_officielle': 'official_source',
    'alias_faster_whisper': 'faster_whisper_alias',
    'derniere_modification': 'last_modified',
    'licence': 'license',
    'modele_source': 'source_model',
    'depot': 'repository',
    'fichiers_attendus': 'expected_files',
    'motifs_faster_whisper': 'faster_whisper_patterns',
    'tailles_octets': 'file_sizes_bytes',
    'taille_installee': 'installed_size',
    'methode_installation': 'installation_method',
    'commande': 'command',
    'conditions_reutilisation': 'reuse_conditions',
    'dependances': 'dependencies',
    'caractere': 'requirement',
    'statut_verification': 'verification_status',
    'modele_vad': 'vad_model',
    'sha256_wheel': 'wheel_sha256',
    'sha256_fichier_seul': 'file_sha256',
    'master_apres_v6_2': 'master_after_v6_2',
    'taille_telechargement': 'download_size',
    'chargeur': 'loader',
    'regles_traduction': 'translation_rules',
    'langue_cible': 'target_language',
    'langue_pivot_obligatoire': 'required_pivot_language',
    'sans_modele': 'no_model',
    'voie_a': 'route_a',
    'nom': 'name',
    'environnement': 'environment',
    'version_ct2': 'ct2_version',
    'controle_tokenisation': 'tokenization_check',
    'modeles_preconvertis': 'preconverted_models',
    'modeles_traduction': 'translation_models',
    'cible': 'target',
    'poids_principal': 'main_weights',
    'fichier': 'file',
    'octets': 'bytes',
    'alternative_safetensors': 'safetensors_alternative',
    'annexes_octets': 'additional_file_sizes',
    'taille_installee_locale': 'local_installed_size',
    'sha256_local_model_bin': 'local_model_bin_sha256',
    'artefact_ct2': 'ct2_artifact',
    'etat': 'state',
    'methode': 'method',
    'url_archive': 'archive_url',
    'taille_archive': 'archive_size',
    'affichable': 'visible',
    'quantification': 'quantization',
    'validation_locale': 'local_validation',
    'sha256_archive': 'archive_sha256',
    'score_tatoeba': 'tatoeba_score',
    'incertitudes': 'uncertainties',
    'telechargement_automatique': 'automatic_download',
    'ecritures': 'writes',
    'priorite': 'priority',
    'methode_extraction': 'extraction_method',
    'dossier_racine_archive': 'archive_root_directory',
    'fichiers_requis': 'required_files',
    'verifications_effectuees': 'performed_checks',
    'source_verite': 'source_of_truth',
    'mise_a_jour_langues': 'language_updates',
    'composants': 'components',
    'categorie': 'category',
    'alternative_hors_ligne': 'offline_alternative',
    'page_source': 'source_page',
    'python_requis': 'python_requirement',
    'televerse_le': 'uploaded_at',
    'md5_publie': 'published_md5',
    'fichiers_locaux': 'local_files',
    'chemin': 'path',
    'sha256_local': 'local_sha256',
    'racine_interne': 'internal_root',
    'fichiers_extraits': 'extracted_files',
    'partage': 'shared',
    'voie': 'route',
    'catalogue_langues': 'language_catalog',
}
ENGLISH_TO_LEGACY = {value: key for key, value in LEGACY_TO_ENGLISH.items()}


def normalize_manifest(payload):
    """Return the established runtime schema; reject conflicting aliases."""
    if isinstance(payload, list):
        return [normalize_manifest(value) for value in payload]
    if not isinstance(payload, dict):
        return payload
    result = {}
    for key, value in payload.items():
        canonical = ENGLISH_TO_LEGACY.get(key, key)
        value = normalize_manifest(value)
        if canonical in result and result[canonical] != value:
            raise ValueError(f"Conflicting manifest aliases: {canonical}")
        result[canonical] = value
    return result


def read_manifest(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("Manifest must contain a JSON object")
    return normalize_manifest(payload)
