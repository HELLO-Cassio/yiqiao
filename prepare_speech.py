"""Explicitly download the multilingual Whisper-small inference model."""

import json
from pathlib import Path


def main():
    from huggingface_hub import HfApi, snapshot_download
    repo = 'Systran/faster-whisper-small'
    target = Path(__file__).resolve().parent / 'models' / 'speech' / 'whisper-small'
    revision = HfApi().model_info(repo, token=False).sha
    snapshot_download(repo, revision=revision, local_dir=str(target), token=False,
                      allow_patterns=['model.bin', 'config.json', 'tokenizer.json',
                                      'vocabulary.*', 'preprocessor_config.json'])
    (target / 'source.json').write_text(json.dumps({
        'repository': repo, 'revision': revision, 'language': 'multilingual', 'adapted': False,
    }, indent=2) + '\n', encoding='utf-8')
    print('Multilingual Chinese-capable baseline prepared. This is not a dysarthria-finetuned model.')
    print(target)


if __name__ == '__main__':
    main()
