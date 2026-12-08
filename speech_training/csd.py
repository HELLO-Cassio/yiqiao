"""Local CSD preview import: severity metadata is never treated as ASR text."""
import csv
import json
import re
from collections import Counter
from pathlib import Path
import statistics
import wave

from .data import file_sha256


SEVERITIES = {'normal': 0, 'mild': 1, 'moderate': 2, 'severe': 3}
TASK_TEXT = '一二三四五六七八九十'
SOURCE_FIELDS = {'sample_id', 'site', 'split', 'rater_a', 'rater_b', 'rater_c', 'median'}


def normalize_counting_numerals(text):
    """Count-task formatting control only; do not change ordinary ASR scoring."""
    numbers = {str(index): char for index, char in enumerate(TASK_TEXT, 1)}
    return re.sub(r'(?<!\d)(10|[1-9])(?!\d)', lambda match: numbers[match.group()], text)


def read_severity_manifest(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if set(reader.fieldnames or []) != SOURCE_FIELDS:
            raise ValueError('Expected the CSD severity CSV, not an audio/transcript manifest')
        rows = list(reader)
    if not rows:
        raise ValueError('CSD severity CSV is empty')
    ids = set()
    for row in rows:
        sample_id = row['sample_id'].strip()
        if not sample_id or sample_id in ids:
            raise ValueError('Missing/duplicate sample_id in CSD CSV')
        ids.add(sample_id)
        row['sample_id'] = sample_id
        if row['split'] not in {'train', 'val', 'test'}:
            raise ValueError('Unexpected CSD source split')
        if row['site'] not in {'Hospital ' + code for code in 'ABCDEFGHIJ'}:
            raise ValueError('Unexpected anonymized CSD hospital code')
        for key in ('rater_a', 'rater_b', 'rater_c', 'median'):
            try:
                row[key] = int(row[key])
            except (TypeError, ValueError):
                raise ValueError('CSD ratings must be integers 0..3') from None
            if row[key] not in range(4):
                raise ValueError('CSD ratings must be integers 0..3')
        if row['median'] != statistics.median([row[k] for k in ('rater_a', 'rater_b', 'rater_c')]):
            raise ValueError('CSD reference severity differs from the three-rater median')
    return rows


def site_summary(rows, site):
    records = [row for row in rows if row['site'] == site]
    return {'site': site, 'samples': len(records),
            'severity_counts': {str(level): sum(row['median'] == level for row in records) for level in range(4)},
            'source_split_counts': dict(Counter(row['split'] for row in records))}


def prepare_preview(args):
    """Write derived WAVs/metadata separately; preserve all original files."""
    source, output = Path(args.source).resolve(), Path(args.output).resolve()
    manifest = source / 'manifest_anonymized.csv'
    rows = read_severity_manifest(manifest)
    if output == source or source in output.parents:
        raise ValueError('Use a separate output directory, outside the original data')
    if output.exists() and any(output.iterdir()):
        raise ValueError('CSD preparation output must be empty; previous annotations are never overwritten')
    names = [(severity, index, source / 'audio_{}_{:02d}.mp3'.format(severity, index))
             for severity in SEVERITIES for index in (1, 2)]
    if any(not path.is_file() for _, _, path in names):
        raise ValueError('Expected all eight local CSD preview MP3 recordings')
    from speech_service.runtime import decode_audio
    # Decode all inputs before writing anything. A broken source cannot leave a
    # partial dataset that looks ready for training.
    decoded = [(severity, index, path, decode_audio(path.read_bytes())) for severity, index, path in names]
    output.mkdir(parents=True, exist_ok=True)
    (output / 'wav').mkdir()
    annotations, weak_rows, recordings = [], [], []
    for severity, index, path, audio in decoded:
        relative = 'wav/' + path.stem + '.wav'
        target = output / relative
        with wave.open(str(target), 'wb') as stream:
            stream.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            stream.writeframes((audio * 32768).round().clip(-32768, 32767).astype('<i2').tobytes())
        level = SEVERITIES[severity]
        # These are file IDs, not invented participant IDs. The public preview
        # names have no join key to S001..S615 or to a hospital.
        recording = {'recording_id': path.stem, 'source_audio': str(path), 'audio': relative,
                     'source_audio_sha256': file_sha256(path), 'audio_sha256': file_sha256(target),
                     'duration_seconds': len(audio) / 16000, 'severity_from_filename': level,
                     'sample_id': None, 'site': None, 'speaker_id': None, 'session_id': None}
        recordings.append(recording)
        annotations.append({'audio': relative, 'recording_id': path.stem, 'sample_id': '', 'site': '',
                            'speaker_id': '', 'session_id': '', 'text': '', 'text_status': 'needs_review',
                            'split': '', 'language': 'zh', 'severity_from_filename': level,
                            'task_text_not_verified_transcript': TASK_TEXT})
        # Freeze this split before training: four _01 recordings train; two
        # _02 controls/mild validate; two _02 moderate/severe recordings test.
        # It is NOT the unrelated 615-row CSV split or a speaker-disjoint split.
        split = 'train' if index == 1 else ('validation' if level < 2 else 'test')
        weak_rows.append({'audio': relative, 'text': TASK_TEXT, 'speaker_id': None, 'session_id': None,
                          'recording_id': path.stem, 'split': split, 'language': 'zh',
                          'is_dysarthric': level > 0, 'text_status': 'task_prompt_unverified',
                          'text_source': 'CSD-615 README assigned counting task; actual words not verified',
                          'split_source': 'preview_experiment_only_not_source_csv',
                          'severity': level, 'sample_id': None, 'site': None})
    with (output / 'annotations.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(annotations[0]))
        writer.writeheader()
        writer.writerows(annotations)
    hospitals = [site_summary(rows, site) for site in sorted({row['site'] for row in rows})]
    report = {'source_manifest': str(manifest), 'source_manifest_sha256': file_sha256(manifest),
              'metadata_records': len(rows), 'severity_counts': dict(Counter(str(row['median']) for row in rows)),
              'source_split_counts': dict(Counter(row['split'] for row in rows)),
              'hospitals': hospitals, 'preview_recordings': recordings,
              'preview_seconds': sum(row['duration_seconds'] for row in recordings),
              'matched_preview_sample_ids': 0, 'verified_transcripts': 0,
              'streams': [{'display_stream': 'Hospital ' + code, **site_summary(rows, 'Hospital ' + code),
                           'video_uri': None, 'matched_audio': [],
                           'mapping_status': 'metadata_group_only_no_media_join_key'} for code in 'ABCDEFGH'],
              'sites_outside_eight_display_streams': [site_summary(rows, 'Hospital ' + code) for code in 'IJ'],
              'limitations': ['The 615-row CSV contains severity labels, not transcripts or media paths.',
                              'The eight MP3 previews have no published sample_id/site/speaker/session join key.',
                              'Display stream grouping does not establish actual recording provenance.',
                              'The assigned counting task is not a verified transcript.']}
    if args.weak_counting:
        (output / 'weak-counting.jsonl').write_text(
            ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in weak_rows), encoding='utf-8')
        report['weak_experiment'] = {'manifest': 'weak-counting.jsonl', 'split_policy': 'recording-only',
                                     'counts': dict(Counter(row['split'] for row in weak_rows)),
                                     'deployment_ready': False,
                                     'warning': 'Task-prompt weak labels only; not validated ASR accuracy or open-vocabulary adaptation.'}
    (output / 'audit.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'metadata_records': len(rows), 'local_recordings': len(recordings),
                      'seconds': round(report['preview_seconds'], 3), 'media_sample_id_matches': 0,
                      'verified_transcripts': 0, 'output': str(output),
                      'weak_experiment_written': args.weak_counting}, ensure_ascii=True), flush=True)
    return report
