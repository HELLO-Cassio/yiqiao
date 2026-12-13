"""Optional Whisper training, CTranslate2 export and fixed-audio comparison.

No model, dataset or dependency is downloaded on import or during validation.
"""
import json
import math
import random
import time
from datetime import datetime, timezone
from pathlib import Path

from .data import describe_manifest, load_manifest
from .metrics import character_errors, summarize


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def require_multilingual(tokenizer, config):
    vocab = tokenizer.get_vocab()
    vocab_size = getattr(config, 'vocab_size', 0)
    # English-only Whisper may still expose language-looking tokenizer entries.
    # Its model vocabulary has 51864 entries, so tokenizer presence alone is insufficient.
    if (not isinstance(vocab_size, int) or vocab_size < 51865
            or '<|zh|>' not in vocab or vocab['<|zh|>'] >= vocab_size):
        raise ValueError('This is an English-only checkpoint/tokenizer. Use multilingual openai/whisper-small, not small.en.')
    if getattr(config, 'model_type', None) != 'whisper':
        raise ValueError('Only multilingual Whisper checkpoints are supported by this pipeline')


def training_dependencies():
    try:
        import numpy
        import soundfile
        import soxr
        import torch
        from transformers import WhisperForConditionalGeneration, WhisperProcessor
    except ImportError as error:
        raise ValueError('Optional training dependencies are missing. Install speech_training/requirements.txt in a Python 3.10+ environment. Missing: ' + error.name) from None
    return numpy, soundfile, soxr, torch, WhisperForConditionalGeneration, WhisperProcessor


def read_audio(path, sf, soxr):
    audio, rate = sf.read(path, dtype='float32')
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if rate != 16000:
        audio = soxr.resample(audio, rate, 16000)
    return audio


def select_training_checkpoint(provenance, epoch, validation_cer):
    """Select only weights that actually received an optimizer update.

    An epoch where GradScaler skipped every step must not establish the best CER
    before a later epoch first updates the weights.
    """
    if not math.isfinite(validation_cer):
        raise ValueError('Validation produced a non-finite CER')
    if provenance['optimizer_steps'] <= 0 or validation_cer >= provenance.get('best_validation_cer', math.inf):
        return False
    provenance.update(best_epoch=epoch, best_validation_cer=validation_cer,
                      selected_best_optimizer_steps=provenance['optimizer_steps'])
    return True


def train(args):
    rows = load_manifest(args.manifest, args.split_policy)
    audit = describe_manifest(rows, args.split_policy)
    weak = audit['unverified_reference_samples'] > 0
    if weak and not getattr(args, 'allow_weak_labels', False):
        raise ValueError('Unverified task-prompt references require --allow-weak-labels; this is not gold-labelled ASR training.')
    if audit['dysarthric_training_samples'] == 0:
        raise ValueError('No real dysarthric training samples were labelled; cannot produce a dysarthria-adapted model.')
    if args.epochs < 1 or args.accumulation_steps < 1 or args.learning_rate <= 0:
        raise ValueError('epochs, accumulation-steps and learning-rate must be positive')
    if args.base_model.lower().endswith('.en'):
        raise ValueError('Use multilingual Whisper, not an English-only .en model')
    output = Path(args.output).resolve()
    if output.exists() and any(p.name != 'ckpt_last' for p in output.iterdir()):
        raise ValueError('Training output directory must be empty; existing checkpoints are never overwritten')
    np, sf, soxr, torch, Model, Processor = training_dependencies()
    device = 'cuda' if args.device == 'auto' and torch.cuda.is_available() else args.device
    if device == 'auto':
        device = 'cpu'
    if device == 'cuda' and not torch.cuda.is_available():
        raise ValueError('CUDA is unavailable; choose --device cpu or install the matching PyTorch/CUDA build')
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)
        torch.backends.cudnn.deterministic = True
        torch.backends.cudnn.benchmark = False
    resume_path = output / 'ckpt_last'
    resume_info = resume_path / 'resume.json'
    resume_state = json.loads(resume_info.read_text(encoding='utf-8')) if resume_info.is_file() else None
    load_from = resume_path if resume_state else args.base_model
    processor = Processor.from_pretrained(load_from, language='zh', task='transcribe')
    model = Model.from_pretrained(load_from)
    require_multilingual(processor.tokenizer, model.config)
    model.config.forced_decoder_ids = None
    model.generation_config.forced_decoder_ids = None
    model.generation_config.language = 'zh'
    model.generation_config.task = 'transcribe'
    model.config.use_cache = False
    for name, parameter in model.named_parameters():
        # Actual weight updates, not prompt correction. Small default trainable subset.
        parameter.requires_grad = (name.startswith('model.decoder.') if args.tune == 'decoder'
                                   else '.encoder_attn.' in name and ('.q_proj.' in name or '.v_proj.' in name))
    trainable = [parameter for parameter in model.parameters() if parameter.requires_grad]
    if not trainable:
        raise ValueError('No trainable cross-attention parameters found in this checkpoint')
    training_rows = [row for row in rows if row['split'] == 'train']
    validation_rows = [row for row in rows if row['split'] == 'validation']
    # Tokenization preflight: never silently truncate references to fit Whisper's decoder.
    for row in training_rows + validation_rows:
        ids = processor.tokenizer(row['text']).input_ids
        if len(ids) > model.config.max_target_positions:
            raise ValueError('Reference exceeds decoder token limit; split/relabel that utterance')
    model.to(device)
    optimizer = torch.optim.AdamW(trainable, lr=args.learning_rate)
    scaler = torch.cuda.amp.GradScaler(enabled=device == 'cuda')
    if resume_state:
        optimizer.load_state_dict(torch.load(resume_path / 'optimizer.pt', map_location=device))
    if resume_state:
        optimizer.load_state_dict(torch.load(resume_path / 'optimizer.pt', map_location=device))
    if resume_state:
        optimizer.load_state_dict(torch.load(resume_path / 'optimizer.pt', map_location=device))
    output.mkdir(parents=True, exist_ok=True)
    provenance = {**audit, 'base_model': args.base_model, 'language': 'zh', 'adapted': True,
                  'reference_status': 'task_prompt_unverified' if weak else 'human_verified',
                  'evaluation_scope': 'recording-only' if args.split_policy == 'recording-only' else args.split_policy,
                  'deployment_ready': not weak and args.split_policy != 'recording-only',
                  'intended_use': 'counting-task-experiment-only' if weak else 'Chinese ASR adaptation',
                  'status': 'in_progress', 'seed': args.seed, 'tune': args.tune,
                  'trainable_parameters': sum(parameter.numel() for parameter in trainable),
                  'optimizer_steps': 0, 'selected_best_optimizer_steps': 0,
                  'epochs_requested': args.epochs, 'history': [],
                  'normalization': 'NFKC + casefold; remove spaces/punctuation except -+%',
                  'created_utc': datetime.now(timezone.utc).isoformat()}
    for epoch in range(1, args.epochs + 1):
        if resume_state and epoch < resume_state['epoch']:
            continue
        model.train()
        order = list(training_rows)
        random.shuffle(order)
        start_index = resume_state['index'] if (resume_state and epoch == resume_state['epoch']) else 0
        optimizer.zero_grad(set_to_none=True)
        loss_total = 0.0
        counted = 0
        for index, row in enumerate(order):
            if index < start_index:
                continue
            audio = read_audio(row['audio'], sf, soxr)
            features = processor.feature_extractor(audio, sampling_rate=16000, return_tensors='pt').input_features.to(device)
            labels = processor.tokenizer(row['text'], return_tensors='pt').input_ids.to(device)
            if labels[0, 0].item() == model.config.decoder_start_token_id:
                labels = labels[:, 1:]
            group_start = index // args.accumulation_steps * args.accumulation_steps
            group_size = min(args.accumulation_steps, len(order) - group_start)
            with torch.autocast(device_type=device, dtype=torch.float16, enabled=device == 'cuda'):
                loss = model(input_features=features, labels=labels).loss
            if not torch.isfinite(loss):
                raise ValueError('Training produced non-finite loss; checkpoint not exportable')
            loss_total += float(loss.detach().cpu())
            scaler.scale(loss / group_size).backward()
            if (index + 1) % args.accumulation_steps == 0 or index + 1 == len(order):
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(trainable, 1.0)
                previous_scale = scaler.get_scale()
                scaler.step(optimizer)
                scaler.update()
                optimizer.zero_grad(set_to_none=True)
                if scaler.get_scale() >= previous_scale:
                    provenance['optimizer_steps'] += 1
                    if provenance['optimizer_steps'] % 100 == 0:
                        print('step={} running_loss={:.4f} ({}/{})'.format(
                            provenance['optimizer_steps'], loss_total / (index + 1), index + 1, len(order)), flush=True)
                    if provenance['optimizer_steps'] % 500 == 0:
                        model.save_pretrained(resume_path, safe_serialization=True)
                        processor.save_pretrained(resume_path)
                        torch.save(optimizer.state_dict(), resume_path / 'optimizer.pt')
                        write_json(resume_path / 'resume.json', {'epoch': epoch, 'index': index + 1, 'optimizer_steps': provenance['optimizer_steps']})
                    if provenance['optimizer_steps'] % 500 == 0:
                        model.save_pretrained(resume_path, safe_serialization=True)
                        processor.save_pretrained(resume_path)
                        torch.save(optimizer.state_dict(), resume_path / 'optimizer.pt')
                        write_json(resume_path / 'resume.json', {'epoch': epoch, 'index': index + 1, 'optimizer_steps': provenance['optimizer_steps']})
        model.eval()
        predictions = []
        with torch.inference_mode():
            for row in validation_rows:
                audio = read_audio(row['audio'], sf, soxr)
                features = processor.feature_extractor(audio, sampling_rate=16000, return_tensors='pt').input_features.to(device)
                ids = model.generate(features, language='zh', task='transcribe', do_sample=False,
                                     num_beams=1, max_new_tokens=model.config.max_target_positions - 4,
                                     use_cache=True)
                prediction = processor.batch_decode(ids, skip_special_tokens=True)[0]
                predictions.append({**row, 'prediction': prediction})
        validation = summarize(predictions, 'prediction')
        provenance['history'].append({'epoch': epoch, 'train_loss': loss_total / len(order),
                                       'validation_cer': validation['cer']})
        metric_name = 'unverified_task_prompt_CER' if weak else 'validation_CER'
        print('epoch={} train_loss={:.5f} {}={:.4f}'.format(epoch, loss_total / len(order), metric_name, validation['cer']), flush=True)
        if select_training_checkpoint(provenance, epoch, validation['cer']):
            model.save_pretrained(output, safe_serialization=True)
            processor.save_pretrained(output)
            write_json(output / 'training_run.json', provenance)
        if (provenance['selected_best_optimizer_steps'] > 0 and args.patience > 0
                and epoch - provenance['best_epoch'] >= args.patience):
            break
    if not provenance['selected_best_optimizer_steps']:
        raise ValueError('No trained checkpoint was selected; no adapted model was produced')
    provenance.update(status='complete')
    write_json(output / 'training_run.json', provenance)
    print('Saved best validation checkpoint. No test audio was used in training or checkpoint selection.', flush=True)
    return provenance


def training_provenance(checkpoint):
    path = Path(checkpoint) / 'training_run.json'
    if not path.is_file():
        raise ValueError('Local checkpoint has no training_run.json; cannot label generic/English weights as Chinese adapted')
    run = json.loads(path.read_text(encoding='utf-8'))
    if (run.get('status') != 'complete' or run.get('language') != 'zh' or run.get('adapted') is not True
            or not isinstance(run.get('optimizer_steps'), int) or run['optimizer_steps'] <= 0
            or not isinstance(run.get('selected_best_optimizer_steps'), int)
            or not 0 < run['selected_best_optimizer_steps'] <= run['optimizer_steps']
            or run.get('dysarthric_training_samples', 0) <= 0
            or not run.get('manifest_sha256') or not run.get('base_model')):
        raise ValueError('Checkpoint does not contain a completed Chinese dysarthric training run')
    return run


def export(args):
    checkpoint = Path(args.checkpoint).resolve()
    run = training_provenance(checkpoint)
    output = Path(args.output).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError('Export output must be an empty directory')
    try:
        import ctranslate2
        from transformers import WhisperConfig, WhisperProcessor, WhisperTokenizerFast
    except ImportError:
        raise ValueError('Install speech_training/requirements.txt before exporting') from None
    processor = WhisperProcessor.from_pretrained(checkpoint, local_files_only=True)
    require_multilingual(processor.tokenizer, WhisperConfig.from_pretrained(checkpoint, local_files_only=True))
    # WhisperProcessor can save only slow vocab/merges files. Build tokenizer.json
    # explicitly so faster-whisper can run the exported directory fully offline.
    tokenizer = WhisperTokenizerFast.from_pretrained(checkpoint, local_files_only=True)
    converter = ctranslate2.converters.TransformersConverter(str(checkpoint), copy_files=[
        'preprocessor_config.json'])
    converter.convert(str(output), quantization=args.quantization, force=output.exists())
    tokenizer.save_pretrained(output)
    if not (output / 'model.bin').is_file() or not (output / 'tokenizer.json').is_file():
        raise ValueError('CTranslate2 export is incomplete; no ready metadata was written')
    write_json(output / 'yiqiao_model.json', {**run, 'format': 'ctranslate2-whisper',
                                            'quantization': args.quantization,
                                            'exported_utc': datetime.now(timezone.utc).isoformat()})
    print('Exported Chinese adapted model: ' + str(output), flush=True)
    return output


def evaluate(args):
    rows = load_manifest(args.manifest, args.split_policy)
    samples = [row for row in rows if row['split'] == 'test']
    adapted = Path(args.adapted).resolve()
    meta_path = adapted / 'yiqiao_model.json'
    if not meta_path.is_file():
        raise ValueError('Adapted model needs yiqiao_model.json from the export command')
    metadata = json.loads(meta_path.read_text(encoding='utf-8'))
    if metadata.get('language') != 'zh' or metadata.get('adapted') is not True or metadata.get('status') != 'complete':
        raise ValueError('Adapted model metadata is not a completed Chinese training run')
    seen = set(metadata.get('training_audio_sha256', [])) | set(metadata.get('validation_audio_sha256', []))
    if not seen:
        raise ValueError('Training/validation fingerprints missing; evaluation leakage cannot be checked')
    if any(row['audio_sha256'] in seen for row in samples):
        raise ValueError('Test audio overlaps the model training/validation audio')
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise ValueError('Install faster-whisper in the speech environment before evaluation') from None
    from speech_service.runtime import decode_audio
    options = {'language': 'zh', 'task': 'transcribe', 'beam_size': 5, 'temperature': 0,
               'vad_filter': False, 'condition_on_previous_text': False, 'initial_prompt': None}
    # Pass decoded arrays rather than filenames: faster-whisper 1.2.1 forwards
    # a removed metadata_errors option to newer PyAV versions for file inputs.
    # Decode each held-out recording once, identically for both models.
    audio_inputs = {row['audio']: decode_audio(Path(row['audio']).read_bytes()) for row in samples}
    timing = {}
    for key, model_id in [('baseline', args.baseline), ('adapted', str(adapted))]:
        model = WhisperModel(model_id, device='cpu', compute_type='int8')
        if 'zh' not in model.supported_languages:
            raise ValueError('Evaluation requires multilingual Whisper models')
        started = time.monotonic()
        for row in samples:
            segments, _ = model.transcribe(audio_inputs[row['audio']], **options)
            row[key] = ''.join(segment.text for segment in segments).strip()
            row[key + '_errors'] = character_errors(row['text'], row[key])
        timing[key] = time.monotonic() - started
        del model
    baseline, tuned = summarize(samples, 'baseline'), summarize(samples, 'adapted')
    weak = any(row.get('text_status') == 'task_prompt_unverified' for row in samples)
    report = {'status': 'exploratory_task_prompt_comparison' if weak else 'measured',
              'reference_status': 'task_prompt_unverified' if weak else 'human_verified',
              'evaluation_scope': args.split_policy,
              'test_samples': len(samples), 'decoding': options,
              'baseline_model': args.baseline, 'adapted_model': str(adapted),
              'baseline': baseline, 'adapted': tuned,
              'cer_absolute_reduction': baseline['cer'] - tuned['cer'],
              'cer_relative_reduction': (baseline['cer'] - tuned['cer']) / baseline['cer'] if baseline['cer'] else None,
              'inference_seconds': timing, 'training_manifest_sha256': metadata.get('manifest_sha256'),
              'evaluation_manifest': describe_manifest(rows, args.split_policy),
              'normalization': 'NFKC + casefold; remove spaces/punctuation except -+%',
              'samples': samples}
    if weak:
        from .csd import normalize_counting_numerals
        report['limitations'] = [
            'References are the assigned counting task, not verified actual utterances.',
            'Numbers below measure task-prompt disagreement, not validated ASR accuracy.',
            'Speaker/session identities are unknown; speaker independence cannot be claimed.',
            'Repeated counting text cannot establish open-vocabulary, dialect or unfinished-speech performance.',
        ]
        # Raw CER is sensitive to "1" versus "一". Show the same predeclared
        # formatting control on BOTH outputs so numeral rendering is not sold
        # as an acoustic recognition improvement.
        canonical = [{**row, 'text': normalize_counting_numerals(row['text']),
                      'baseline': normalize_counting_numerals(row['baseline']),
                      'adapted': normalize_counting_numerals(row['adapted'])} for row in samples]
        report['counting_numeral_format_control'] = {
            'normalization': 'Standalone Arabic integer tokens 1..10 mapped to 一..十 on both references and hypotheses; then standard CER.',
            'baseline': summarize(canonical, 'baseline'), 'adapted': summarize(canonical, 'adapted')}
        references = {row['text'] for row in samples}
        if len(references) == 1:
            # A model ignoring the waveform can achieve zero error on identical
            # task-prompt labels. Preserve this negative control beside the scores.
            constant = next(iter(references))
            report['constant_task_text_control'] = summarize(
                [{**row, 'constant': constant} for row in samples], 'constant')
            report['constant_task_text_control']['uses_audio'] = False
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    write_json(output, report)
    metric_name = 'Unverified task-prompt CER' if weak else 'Paired Chinese CER'
    print('{}: baseline={:.4f}, adapted={:.4f}; {} reserved recordings'.format(metric_name, baseline['cer'], tuned['cer'], len(samples)), flush=True)
    print('Report: ' + str(output), flush=True)
    return report
