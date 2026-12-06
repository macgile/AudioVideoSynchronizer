'CTranslate2 translation into the English pivot language. Load a local Marian model and support both SentencePiece and converted Moses BPE vocabularies.'
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import sentencepiece as spm
from runtime_paths import RESOURCE_DIR

# MarianTokenizer.convert_tokens_to_string treats ▁ as an ordinary token.
# Removing it would join adjacent words.
SPECIAL = {"<s>", "<pad>", "</s>", "<unk>"}
LENGTH_INPUT_ENTRY_MAX = 128
# Marian counts the start token (<pad>), visible tokens and end token
# (</s>) towards its 128 token limit; CT2 counts generated tokens only.
LENGTH_OUTPUT_MAX = 126


def find_cuda_dll() -> Path | None:
    'Locate the directory containing the Windows CUDA cuBLAS library.'
    local = RESOURCE_DIR / "cuda"
    if (local / "cublas64_12.dll").is_file():
        return local
    return None


def load_vocabulary(directory_path: Path) -> dict[str, int]:
    'Load the source vocabulary regardless of its conversion format.'
    for item_name in ("vocab.json", "source_vocabulary.json", "shared_vocabulary.json"):
        file_path = directory_path / item_name
        if not file_path.is_file():
            continue
        raw = json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(lookup_key): int(stored_value) for lookup_key, stored_value in raw.items() if isinstance(stored_value, int)}
        if isinstance(raw, list):
            return {str(single_word): index for index, single_word in enumerate(raw)}
    raise RuntimeError("Vocabulaire Marian introuvable dans le dossier du modèle.")


def is_bpe_moses(directory_path: Path) -> bool:
    'Detect OPUS-MT archives using subword-nmt, such as Portuguese to English.'
    directory_path = Path(directory_path)
    return (directory_path / "source.bpe").is_file() and (directory_path / "target.bpe").is_file()


def rebuild_tokenizers(directory_path: Path) -> None:
    'Rebuild the two missing SentencePiece placeholder files for a Moses BPE model using its vocabulary.'
    directory_path = Path(directory_path)
    if all((directory_path / item_name).is_file() for item_name in ("source.spm", "target.spm")):
        return
    from sentencepiece import sentencepiece_model_pb2 as pb

    vocabulary = load_vocabulary(directory_path)
    proto = pb.ModelProto()
    proto.trainer_spec.model_type = pb.TrainerSpec.BPE
    proto.trainer_spec.vocab_size = len(vocabulary)
    for token, index in vocabulary.items():
        chunk = proto.pieces.add()
        chunk.piece = token
        chunk.score = float(-index)
        if token == "<unk>":
            chunk.type = pb.ModelProto.SentencePiece.UNKNOWN
        elif token in ("<s>", "</s>", "<pad>"):
            chunk.type = pb.ModelProto.SentencePiece.CONTROL
    payload = proto.SerializeToString()
    for item_name in ("source.spm", "target.spm"):
        (directory_path / item_name).write_bytes(payload)


def _detokenize_bpe(tokens: list[str]) -> str:
    'Detokenize Moses BPE output into readable English.'
    message_text = " ".join(tokens)
    message_text = message_text.replace("@-@", "-")
    message_text = message_text.replace("&quot;", '"').replace("&apos;", "'")
    message_text = re.sub(r"\s+([.,!?;:%])", r"\1", message_text)
    return message_text.replace(" 's", "'s").strip()


def validate_model(directory_path: Path) -> None:
    'Validate tokenization and compatibility of a converted model.'
    directory_path = Path(directory_path)
    import ctranslate2

    if not ctranslate2.contains_model(str(directory_path)):
        raise RuntimeError("Modèle CTranslate2 illisible ou incompatible.")
    for item_name in ("config.json", "model.bin", "source.spm", "target.spm"):
        if not (directory_path / item_name).is_file():
            raise RuntimeError(f"Fichier de modèle manquant : {item_name}.")
    vocab = load_vocabulary(directory_path)
    if "</s>" not in vocab or "<unk>" not in vocab:
        raise RuntimeError("Vocabulaire Marian incomplet (jetons spéciaux absents).")
    source = spm.SentencePieceProcessor(model_file=str(directory_path / "source.spm"))
    target_value = spm.SentencePieceProcessor(model_file=str(directory_path / "target.spm"))
    if source.piece_size() == 0 or target_value.piece_size() == 0:
        raise RuntimeError("Modèle SentencePiece source ou cible vide.")
    tokens = source.encode("This is a tokenization check.", out_type=str)
    if not tokens or all(token not in vocab for token in tokens):
        raise RuntimeError("Vocabulaire et tokenisation incohérents pour ce modèle.")


class CT2Translator:
    'Greedy inference equivalent to MarianMT.generate(num_beams=1).'

    def __init__(self, directory_path: Path, device_type: str = "cpu",
                 precision: str = "float32") -> None:
        import ctranslate2

        self.directory_path = Path(directory_path)
        dll = find_cuda_dll()
        if device_type == "cuda" and dll is not None:
            path = os.environ.get("PATH", "")
            if str(dll) not in path.split(os.pathsep):
                os.environ["PATH"] = str(dll) + os.pathsep + path
        self.source = spm.SentencePieceProcessor(model_file=str(self.directory_path / "source.spm"))
        self.target_value = spm.SentencePieceProcessor(model_file=str(self.directory_path / "target.spm"))
        self.vocab = load_vocabulary(self.directory_path)
        self.eos = "</s>"
        self.unk = "<unk>"
        self.model = ctranslate2.Translator(
            str(self.directory_path), device=device_type, compute_type=precision
        )

    def _tokens(self, message_text: str) -> list[str]:
        'Reproduce MarianTokenizer tokenization and insertion of special tokens.'
        code: list[str] = []
        if message_text.startswith(">>"):
            end_pos = message_text.find("<<")
            if end_pos != -1:
                code.append(message_text[:end_pos + 2])
                message_text = message_text[end_pos + 2:]
        # MarianTokenizer maps any token absent from its vocabulary to <unk>,
        # for example an unsupported language tag such as >>fr<<.
        tokens = code + self.source.encode(message_text, out_type=str)
        return [j if j in self.vocab else self.unk for j in tokens] + [self.eos]

    def prepare(self, messages: list[str]) -> list[list[str]]:
        'Prepare up to 32 lines with no more than 128 input tokens each.'
        return [self._tokens(t)[:LENGTH_INPUT_ENTRY_MAX] for t in messages]

    def translate(self, messages: list[str]) -> list[str]:
        'Translate a batch and remove special tokens from the returned lines.'
        inputs = self.prepare(messages)
        outcomes = self.model.translate_batch(
            inputs,
            beam_size=1,
            max_decoding_length=LENGTH_OUTPUT_MAX,
            min_decoding_length=1,
            end_token=self.eos,
            use_vmap=False,
            replace_unknowns=False,
            disable_unk=False,
            return_alternatives=False,
        )
        outputs: list[str] = []
        bpe = is_bpe_moses(self.directory_path)
        for outcome in outcomes:
            chunks = [t for t in outcome.hypotheses[0] if t not in SPECIAL]
            if bpe:
                outputs.append(_detokenize_bpe(chunks))
            else:
                outputs.append(
                    self.source.decode_pieces(chunks).replace("▁", " ").strip()
                )
        return outputs
