#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cd "$ROOT_DIR"

MODEL_ID="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MODEL_DIR="models/embed"

REQUIRED_FILES=(
    config.json
    tokenizer.json
    tokenizer_config.json
    special_tokens_map.json
    sentencepiece.bpe.model
    modules.json
    config_sentence_transformers.json
    sentence_bert_config.json
    1_Pooling/config.json
    model.safetensors
)

model_complete() {
    local file

    for file in "${REQUIRED_FILES[@]}"
    do
        [[ -s "$MODEL_DIR/$file" ]] || return 1
    done

    return 0
}

if model_complete
then
    echo "PASS: Embedding model already available"
    echo "Model: $MODEL_ID"
    du -sh "$MODEL_DIR"
    exit 0
fi

echo "Downloading embedding model: $MODEL_ID"

if [[ ! -x .venv/bin/python ]]
then
    python3 -m venv .venv
fi

if [[ ! -x .venv/bin/hf ]]
then
    .venv/bin/python -m pip install huggingface_hub==2.7.0
fi

mkdir -p "$MODEL_DIR"

.venv/bin/hf download \
    "$MODEL_ID" \
    "${REQUIRED_FILES[@]}" \
    --local-dir "$MODEL_DIR"

model_complete

echo "PASS: Embedding model downloaded"
du -sh "$MODEL_DIR"
