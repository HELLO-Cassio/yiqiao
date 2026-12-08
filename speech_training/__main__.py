"""Run python -m speech_training --help; validation needs no ML packages."""
import argparse
import json
import sys

from .data import describe_manifest, load_manifest
from . import pipeline


def main(argv=None):
    parser = argparse.ArgumentParser(description='Chinese dysarthric Whisper training and same-audio CER evaluation')
    commands = parser.add_subparsers(dest='command', required=True)
    validate = commands.add_parser('validate', help='Check labelled WAVs and split leakage, without loading a model')
    train = commands.add_parser('train', help='Actually fine-tune multilingual Whisper on real Chinese data')
    evaluate = commands.add_parser('evaluate', help='Compare base and adapted models on the same reserved test audio')
    for command in (validate, train, evaluate):
        command.add_argument('--manifest', required=True, help='UTF-8 JSONL containing train/validation/test records')
        command.add_argument('--split-policy', choices=['personalized', 'speaker-independent', 'recording-only'], default='personalized')
    train.add_argument('--base-model', default='openai/whisper-small', help='Multilingual HF model or local checkpoint; never .en')
    train.add_argument('--output', required=True)
    train.add_argument('--epochs', type=int, default=3)
    train.add_argument('--learning-rate', type=float, default=5e-5)
    train.add_argument('--accumulation-steps', type=int, default=4)
    train.add_argument('--tune', choices=['decoder_cross_attention', 'decoder'], default='decoder_cross_attention')
    train.add_argument('--device', choices=['auto', 'cpu', 'cuda'], default='auto')
    train.add_argument('--seed', type=int, default=42)
    train.add_argument('--patience', type=int, default=2)
    train.add_argument('--allow-weak-labels', action='store_true',
                       help='Allow unverified task-prompt targets; output is experimental and not deployable')
    prepare = commands.add_parser('prepare-csd', help='Audit CSD severity metadata and decode the eight preview recordings')
    prepare.add_argument('--source', required=True, help='Local csd-615-preview directory; originals are never changed')
    prepare.add_argument('--output', required=True, help='New/empty directory for WAVs, audit, and annotation template')
    prepare.add_argument('--weak-counting', action='store_true',
                         help='Also write an explicitly unverified counting-task experiment manifest')
    convert = commands.add_parser('export', help='Convert a completed Chinese checkpoint to faster-whisper/CTranslate2')
    convert.add_argument('--checkpoint', required=True)
    convert.add_argument('--output', required=True)
    convert.add_argument('--quantization', choices=['int8', 'float32', 'float16'], default='int8')
    evaluate.add_argument('--baseline', default='small', help='faster-whisper model ID or CTranslate2 directory')
    evaluate.add_argument('--adapted', required=True, help='Exported Chinese CTranslate2 model directory')
    evaluate.add_argument('--output', required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'validate':
            rows = load_manifest(args.manifest, args.split_policy)
            result = describe_manifest(rows, args.split_policy)
            # A compact validation summary, not the training audio fingerprint list.
            print(json.dumps({key: value for key, value in result.items() if not key.endswith('audio_sha256')}, ensure_ascii=False, indent=2))
        elif args.command == 'prepare-csd':
            from .csd import prepare_preview
            prepare_preview(args)
        else:
            getattr(pipeline, args.command)(args)
    except (ValueError, OSError) as error:
        print('Speech training: ' + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
