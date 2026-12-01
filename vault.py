"""Versioned, server-only encryption for the private workflow rules."""
import argparse
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

CONTEXT = b"short-drama:autodl-workflow-rules:v1"


def read_cipher(key_path):
    key = Path(key_path).read_bytes()
    if len(key) != 32:
        raise ValueError("The workflow rules key must be 32 bytes.")
    return AESGCM(key)


def seal(source, target, key_path):
    raw = Path(source).read_bytes()
    rules = json.loads(raw)
    if rules.get("version") != 1:
        raise ValueError("Unsupported workflow rules version.")
    cipher = read_cipher(key_path)
    nonce = os.urandom(12)
    with Path(target).open("xb") as stream:
        stream.write(nonce + cipher.encrypt(nonce, raw, CONTEXT))


def load_rules(bundle, key_path):
    sealed = Path(bundle).read_bytes()
    result = json.loads(read_cipher(key_path).decrypt(sealed[:12], sealed[12:], CONTEXT))
    if result.get("version") != 1:
        raise ValueError("Unsupported workflow rules version.")
    return result


def prepare(directory, source):
    destination = Path(directory)
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = destination / "workflow-rules.key"
    bundle = destination / "workflow-rules.bin"
    if bundle.exists():
        load_rules(bundle, key)
        return
    if not key.exists():
        fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(AESGCM.generate_key(bit_length=256))
    seal(source, bundle, key)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("source", type=Path, nargs="?", default=Path(__file__).with_name("core_rules.owner.json"))
    args = parser.parse_args()
    prepare(args.directory, args.source)
