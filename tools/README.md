# Local tools

Run `.venv/bin/python tools/install_answer_model.py` after installing requirements.
The installer downloads a pinned tokenizer and quantized ONNX model, checks both
SHA-256 digests and stores them inside the virtual environment. It skips valid
files and never reads candidate data. Restart the app to load new assets.

[research_browser.py](research_browser.py) runs the separate private research browser.
See the [viewer guide](research-browser/README.md). Answer retrieval does not
require a browser session or an authenticated model download.
