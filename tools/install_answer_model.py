"""Fetch only the pinned public model assets into the project's virtual environment."""
import hashlib
from pathlib import Path
import sys
from urllib.request import urlopen

BASE='https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9/'
ASSETS={
    'onnx/model_quantized.onnx':'afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1',
    'tokenizer.json':'da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0',
}


def main():
    if sys.prefix==sys.base_prefix:
        raise SystemExit('Use the project virtual environment')
    root=Path(sys.prefix)/'answer-model'
    root.mkdir(exist_ok=True)
    for path,digest in ASSETS.items():
        target=root/Path(path).name
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest()==digest:continue
        with urlopen(BASE+path,timeout=90) as response:
            data=response.read(32_000_000)
        if hashlib.sha256(data).hexdigest()!=digest:raise ValueError('Model checksum mismatch')
        tmp=target.with_suffix('.partial')
        tmp.write_bytes(data)
        tmp.replace(target)


if __name__=='__main__':
    main()
