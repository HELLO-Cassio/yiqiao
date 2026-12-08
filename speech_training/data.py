"""Validate real labelled Mandarin WAVs without importing any model dependency."""
import hashlib
import json
import unicodedata
import wave
from collections import Counter
from pathlib import Path


SPLITS = {'train', 'validation', 'test'}


def normalize_text(text):
    """Shared CER rule: NFKC, case-fold, remove spaces/punctuation, preserve signs."""
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold()
                   if not c.isspace() and (not unicodedata.category(c).startswith('P') or c in '-+%'))


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def load_manifest(path, split_policy='personalized'):
    """All splits must exist; one recording/session cannot cross a split boundary.

    personalized: speaker may recur on different recording days/sessions.
    speaker-independent: speakers must also be disjoint across splits.
    recording-only: explicitly allow unknown speakers/sessions for exploratory data.
    """
    if split_policy not in {'personalized', 'speaker-independent', 'recording-only'}:
        raise ValueError('Unknown split policy')
    manifest = Path(path).resolve()
    if not manifest.is_file():
        raise ValueError('Chinese labelled manifest not found; provide real WAV/text data first.')
    rows, sessions, recordings, speakers, hashes, paths = [], {}, {}, {}, {}, set()
    for line_no, raw in enumerate(manifest.read_text(encoding='utf-8-sig').splitlines(), 1):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
            if not isinstance(row, dict):
                raise ValueError('Each row must be an object')
            required = ('audio', 'text', 'recording_id')
            if split_policy != 'recording-only':
                required += ('speaker_id', 'session_id')
            for key in required:
                if not isinstance(row.get(key), str) or not row[key].strip():
                    raise ValueError('Missing non-empty field: ' + key)
            if not normalize_text(row['text']) or len(row['text']) > 300:
                raise ValueError('Reference text must contain 1..300 meaningful characters')
            if row.get('language') not in ('zh', 'zh-CN'):
                raise ValueError('Explicit language=zh is required for Chinese adaptation')
            if not isinstance(row.get('is_dysarthric'), bool):
                raise ValueError('is_dysarthric must explicitly identify real dysarthric/control recordings')
            if row.get('text_status', 'human_verified') not in {'human_verified', 'task_prompt_unverified'}:
                raise ValueError('Unknown reference text status')
            for key in ('speaker_id', 'session_id'):
                value = row.get(key)
                if value is not None and (not isinstance(value, str) or not value.strip()):
                    raise ValueError('Unknown identifiers must be null, not empty/fabricated identifiers')
                row[key] = value.strip() if isinstance(value, str) else None
            split = row.get('split')
            if split not in SPLITS:
                raise ValueError('split must be train, validation or test')
            audio = (manifest.parent / row['audio']).resolve()
            if not audio.is_file() or audio.suffix.lower() != '.wav':
                raise ValueError('Audio file is missing or is not a WAV: ' + row['audio'])
            if audio in paths:
                raise ValueError('Duplicate audio path')
            paths.add(audio)
            with wave.open(str(audio), 'rb') as stream:
                if stream.getcomptype() != 'NONE' or stream.getnchannels() not in (1, 2):
                    raise ValueError('Use mono/stereo uncompressed PCM WAV')
                rate = stream.getframerate()
                if not 8000 <= rate <= 192000:
                    raise ValueError('Unsupported audio sampling rate')
                duration = stream.getnframes() / rate
                if not 0.3 <= duration <= 30:
                    raise ValueError('WAV duration must be 0.3..30 seconds; split longer recordings before annotation')
            digest = file_sha256(audio)
            speaker = row['speaker_id']
            groups = [(recordings, (speaker, row['recording_id'].strip()), 'source recording/augmentation group'),
                      (hashes, digest, 'identical audio')]
            if speaker is not None and row['session_id'] is not None:
                groups.append((sessions, (speaker, row['session_id']), 'speaker/session'))
            for mapping, key, kind in groups:
                if key in mapping and mapping[key] != split:
                    raise ValueError(kind + ' leaks across splits')
                mapping[key] = split
            if split_policy == 'speaker-independent' and speaker in speakers and speakers[speaker] != split:
                raise ValueError('Speaker leaks across splits under speaker-independent evaluation')
            if speaker is not None:
                speakers[speaker] = split
            rows.append({**row, 'audio': str(audio), 'audio_sha256': digest, 'duration_seconds': duration})
        except (ValueError, TypeError, OSError, EOFError, wave.Error) as error:
            raise ValueError('Manifest line {}: {}'.format(line_no, error)) from None
    missing = SPLITS - {row['split'] for row in rows}
    if missing:
        raise ValueError('Missing reserved splits: ' + ', '.join(sorted(missing)))
    return rows


def describe_manifest(rows, split_policy):
    canonical = [{**{key: row[key] for key in ('text', 'speaker_id', 'session_id', 'recording_id',
                                            'split', 'language', 'is_dysarthric', 'audio_sha256')},
                  'text_status': row.get('text_status', 'human_verified')}
                 for row in rows]
    text_splits = {}
    for row in rows:
        text_splits.setdefault(normalize_text(row['text']), set()).add(row['split'])
    return {
        'manifest_sha256': hashlib.sha256(json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest(),
        'split_policy': split_policy,
        'counts': dict(Counter(row['split'] for row in rows)),
        'speakers': len({row['speaker_id'] for row in rows if row['speaker_id'] is not None}),
        'unknown_speaker_samples': sum(row['speaker_id'] is None for row in rows),
        'unverified_reference_samples': sum(row.get('text_status') == 'task_prompt_unverified' for row in rows),
        'dysarthric_training_samples': sum(row['split'] == 'train' and row['is_dysarthric'] for row in rows),
        'repeated_reference_texts_across_splits': sum(len(splits) > 1 for splits in text_splits.values()),
        'training_audio_sha256': [row['audio_sha256'] for row in rows if row['split'] == 'train'],
        'validation_audio_sha256': [row['audio_sha256'] for row in rows if row['split'] == 'validation'],
    }
