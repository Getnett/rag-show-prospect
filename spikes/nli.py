"""Day 5 scaffold (🟩): a local NLI model. "If the PAGE is true, must the SENTENCE be true?"

Model: cross-encoder/nli-deberta-v3-xsmall (Apache-2.0, ONNX fp32 284 MB, runs on CPU), cached in spikes/out/models.
Model card: SNLI 91.6%, MNLI-mismatched 87.8%, measured on SHORT sentence pairs. Our pages are up to ~400 tokens,
so its accuracy on our data is unknown until we measure it.

    nli(page_text, sentence) -> {"entailment": p, "neutral": p, "contradiction": p}   (probabilities, sum to 1)

The page is the premise and goes first. Pairs longer than 512 tokens are cut from the END OF THE PAGE, never the
sentence; `truncated()` tells you when that happened, because a cut page can hide the supporting text.
"""

from __future__ import annotations

from functools import cache

import numpy as np

from corpus import ROOT

REPO = "cross-encoder/nli-deberta-v3-xsmall"
MAX_TOKENS = 512
LABELS = ("contradiction", "entailment", "neutral")  # config.json id2label order: 0, 1, 2


@cache
def _load():
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download
    from tokenizers import Tokenizer

    cache_dir = str(ROOT / "spikes" / "out" / "models")
    tok = Tokenizer.from_file(hf_hub_download(REPO, "tokenizer.json", cache_dir=cache_dir))
    tok.enable_truncation(max_length=MAX_TOKENS, strategy="only_first")  # cut the page, keep the sentence
    tok.no_padding()
    sess = ort.InferenceSession(hf_hub_download(REPO, "onnx/model.onnx", cache_dir=cache_dir),
                                providers=["CPUExecutionProvider"])
    return tok, sess, {i.name for i in sess.get_inputs()}


def nli(page: str, sentence: str) -> dict[str, float]:
    tok, sess, names = _load()
    enc = tok.encode(page, sentence)
    feed = {"input_ids": np.array([enc.ids], dtype=np.int64),
            "attention_mask": np.array([enc.attention_mask], dtype=np.int64)}
    if "token_type_ids" in names:
        feed["token_type_ids"] = np.array([enc.type_ids], dtype=np.int64)
    logits = sess.run(None, feed)[0][0]
    p = np.exp(logits - logits.max())
    p /= p.sum()
    return {label: float(p[i]) for i, label in enumerate(LABELS)}


def truncated(page: str, sentence: str) -> bool:
    tok, _, _ = _load()
    return len(tok.encode(page, sentence).overflowing) > 0
