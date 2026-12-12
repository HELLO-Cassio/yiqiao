"""Convert the CDSD (after_catting) layout to a speech_training manifest.

CDSD ships per-speaker segmented audio as <subset>/Audio/<speaker>/SxxxTyyEzzzNnnnnn.wav
and transcripts as <subset>/Text/<speaker>_label.txt (or "-label.txt") with
"UTTID TEXT" lines. The two subsets reuse the same numeric speaker IDs, so speaker
identity is namespaced by subset (cdsd1h-01, cdsd10h-01). session_id follows the
prompt task (the SxxxTyy part), keeping one recording session inside one split.
Speakers are assigned to splits deterministically (seeded) so every utterance of
one speaker stays in one partition.
"""

import argparse
import json
import os
import random
import wave
from pathlib import Path

SPLIT_RATIO = {"validation": 0.15, "test": 0.15}


def wav_seconds(path: Path):
    try:
        with wave.open(str(path), "rb") as handle:
            return handle.getnframes() / max(handle.getframerate(), 1)
    except (wave.Error, OSError):
        return None


def read_labels(text_root: Path, speaker: str):
    for name in (f"{speaker}_label.txt", f"{speaker}-label.txt"):
        path = text_root / name
        if path.is_file():
            labels = {}
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.strip().split(maxsplit=1)
                if len(parts) == 2 and parts[1].strip():
                    labels[parts[0]] = parts[1].strip()
            return labels, path.name
    return None, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True,
                        help="CDSD after_catting directory containing 1h/ and 10h/")
    parser.add_argument("--output", type=Path, required=True, help="Manifest .jsonl to write")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-seconds", type=float, default=30.0,
                        help="Skip utterances longer than the pipeline limit")
    args = parser.parse_args()

    speaker_dirs = []
    for subset in ("1h", "10h"):
        audio_root = args.root / subset / "Audio"
        text_root = args.root / subset / "Text"
        if not audio_root.is_dir():
            continue
        for speaker_dir in sorted(audio_root.iterdir()):
            if not speaker_dir.is_dir():
                continue
            labels, label_name = read_labels(text_root, speaker_dir.name)
            if labels is None:
                print(f"skip {subset}/{speaker_dir.name}: no label file")
                continue
            speaker_dirs.append((subset, speaker_dir, labels, label_name))

    speakers = [f"cdsd{subset}-{speaker_dir.name}" for subset, speaker_dir, _, _ in speaker_dirs]
    generator = random.Random(args.seed)
    order = list(speakers)
    generator.shuffle(order)
    split_of = {}
    start = 0
    for split, ratio in SPLIT_RATIO.items():
        count = max(round(len(order) * ratio), 1)
        for name in order[start:start + count]:
            split_of[name] = split
        start += count
    for name in order[start:]:
        split_of[name] = "train"

    rows, skipped = [], []
    unmatched_files = 0
    for (subset, speaker_dir, labels, _), speaker in zip(speaker_dirs, speakers):
        matched = 0
        for audio in sorted(speaker_dir.glob("*.wav")):
            text = labels.get(audio.stem)
            if not text:
                unmatched_files += 1
                skipped.append(f"{audio.stem}: no transcript")
                continue
            seconds = wav_seconds(audio)
            if seconds is None or not 0.3 <= seconds <= args.max_seconds:
                skipped.append(f"{audio.stem}: duration {seconds}")
                continue
            session = audio.stem.split("E", 1)[0]
            rows.append({
                "audio": os.path.relpath(audio, args.output.parent),
                "text": text,
                "speaker_id": speaker,
                "session_id": f"{speaker}-{session}",
                "recording_id": f"{speaker}-{session}",
                "split": split_of[speaker],
                "language": "zh",
                "is_dysarthric": True,
            })
            matched += 1
        if not matched:
            print(f"warning: speaker {speaker} produced no usable utterances")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    counts = {}
    speaker_counts = set()
    seconds_total = 0.0
    for row in rows:
        counts[row["split"]] = counts.get(row["split"], 0) + 1
        speaker_counts.add(row["speaker_id"])
    print(f"speakers={len(speaker_counts)} utterances={len(rows)} by_split={counts}")
    print(f"skipped={len(skipped)} unmatched_wav={unmatched_files} (first 5: {skipped[:5]})")


if __name__ == "__main__":
    main()
