"""Chinese character edit errors, never expressed as an invented accuracy/confidence."""
from collections import defaultdict
from .data import normalize_text


def character_errors(reference, hypothesis):
    reference, hypothesis = normalize_text(reference), normalize_text(hypothesis)
    if not reference:
        raise ValueError('A meaningful reference is required')
    # Tuple order: total cost, substitutions, deletions, insertions.
    previous = [(i, 0, 0, i) for i in range(len(hypothesis) + 1)]
    for i, source in enumerate(reference, 1):
        current = [(i, 0, i, 0)]
        for j, target in enumerate(hypothesis, 1):
            if source == target:
                current.append(previous[j - 1])
            else:
                diagonal, deletion, insertion = previous[j - 1], previous[j], current[j - 1]
                current.append(min((
                    (diagonal[0] + 1, diagonal[1] + 1, diagonal[2], diagonal[3]),
                    (deletion[0] + 1, deletion[1], deletion[2] + 1, deletion[3]),
                    (insertion[0] + 1, insertion[1], insertion[2], insertion[3] + 1),
                )))
        previous = current
    total, substitutions, deletions, insertions = previous[-1]
    return {'cer': total / len(reference), 'errors': total, 'reference_chars': len(reference),
            'substitutions': substitutions, 'deletions': deletions, 'insertions': insertions}


def summarize(rows, prediction_key):
    by_speaker = defaultdict(lambda: {'errors': 0, 'reference_chars': 0})
    totals = {'errors': 0, 'reference_chars': 0, 'substitutions': 0, 'deletions': 0, 'insertions': 0}
    for row in rows:
        result = character_errors(row['text'], row[prediction_key])
        for key in totals:
            totals[key] += result[key]
        if row.get('speaker_id') is not None:
            for key in ('errors', 'reference_chars'):
                by_speaker[row['speaker_id']][key] += result[key]
    if not rows:
        raise ValueError('No evaluation samples')
    per_speaker = {speaker: values['errors'] / values['reference_chars'] for speaker, values in by_speaker.items()}
    return {**totals, 'cer': totals['errors'] / totals['reference_chars'],
            'speaker_macro_cer': sum(per_speaker.values()) / len(per_speaker) if per_speaker else None,
            'per_speaker_cer': per_speaker,
            'unknown_speaker_samples': sum(row.get('speaker_id') is None for row in rows)}
