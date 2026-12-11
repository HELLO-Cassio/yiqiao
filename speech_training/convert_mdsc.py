"""Convert the MDSC (AISHELL-6B) enrollment layout to a speech_training manifest.

MDSC ships audio as enrollment/wav/<speaker>/<utt>.wav and transcripts as
enrollment/transcript/<speaker>/label.txt with "UTTID TEXT" lines. This script
emits one JSON object per line using the fields required by
`python -m speech_training validate` (audio/text/speaker_id/session_id/
recording_id/split/language/is_dysarthric). Speaker directories are assigned
to splits deterministically so every utterance of one speaker stays in one
partition; the same split policy must be requested with --split-policy
personalized (default) when validating or training.
"""

import argparse
import json
import os
import random
import wave
from pathlib import Path

SPLIT_RATIO = {"train": 0.7, "validation": 0.15, "test": 0.15}


def wav_seconds(path: Path):
    try:
        with wave.open(str(path), "rb") as handle:
            return handle.getnframes() / max(handle.getframerate(), 1)
    except (wave.Error, OSError):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True,
                        help="Directory containing wav/ and transcript/ (e.g. .../enrollment)")
    parser.add_argument("--output", type=Path, required=True, help="Manifest .jsonl to write")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-seconds", type=float, default=30.0,
                        help="Skip utterances longer than the pipeline limit")
    args = parser.parse_args()

    wav_root = args.root / "wav"
    text_root = args.root / "transcript"
    speakers = sorted(path.name for path in wav_root.iterdir() if path.is_dir())
    if not speakers:
        raise SystemExit(f"No speaker directories under {wav_root}")

    generator = random.Random(args.seed)
    generator.shuffle(speakers)
    split_of = {}
    start = 0
    for split, ratio in SPLIT_RATIO.items():
        count = round(len(speakers) * ratio) if split != "train" else 0
        count = max(count, 1) if split != "train" else 0
        for name in speakers[start:start + count]:
            split_of[name] = split
        start += count
    for name in speakers[start:]:
        split_of[name] = "train"

    rows, skipped = [], []
    for speaker in speakers:
        labels = {}
        label_file = text_root / speaker / "label.txt"
        for line in label_file.read_text(encoding="utf-8").splitlines():
            parts = line.strip().split(maxsplit=1)
            if len(parts) == 2:
                labels[parts[0]] = parts[1].strip()
        session = f"{speaker}_s1"
        matched = 0
        for audio in sorted((wav_root / speaker).glob("*.wav")):
            text = labels.get(audio.stem)
            if not text:
                skipped.append(f"{audio.stem}: no transcript")
                continue
            seconds = wav_seconds(audio)
            if seconds is None or not 0.3 <= seconds <= args.max_seconds:
                skipped.append(f"{audio.stem}: duration {seconds}")
                continue
            rows.append({
                "audio": os.path.relpath(audio, args.output.parent),
                "text": text,
                "speaker_id": speaker,
                "session_id": session,
                "recording_id": session,
                "split": split_of[speaker],
                "language": "zh",
                "is_dysarthric": True,
            })
            matched += 1
        if not matched:
            raise SystemExit(f"Speaker {speaker} has no usable utterances")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    counts = {}
    for row in rows:
        counts[row["split"]] = counts.get(row["split"], 0) + 1
    print(f"speakers={len(speakers)} utterances={len(rows)} by_split={counts}")
    if skipped:
        print(f"skipped={len(skipped)} (first 5: {skipped[:5]})")


if __name__ == "__main__":
    main()
