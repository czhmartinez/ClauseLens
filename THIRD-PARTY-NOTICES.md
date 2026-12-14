# Third-party components

The ClauseLens project license does not replace the separate rights and terms for the materials below.

| Material | Origin | Terms and attribution |
| --- | --- | --- |
| `frontend/public/ocr-models/*.onnx` | [RapidOCR model registry](https://github.com/RapidAI/RapidOCR/blob/main/python/rapidocr/default_models.yaml), artifacts published under v3.10.0 | These are the original downloadable RapidOCR ONNX conversions of PaddleOCR PP-OCRv6 models (not modified by ClauseLens). Copyright in the upstream weights belongs to Baidu and/or the applicable PaddleOCR rights holders; see the [upstream model notice](frontend/public/third-party/paddleocr/RAPIDOCR-MODEL-LICENSES.md) and [Apache-2.0 text](frontend/public/third-party/paddleocr/LICENSE). |
| The two `ppocrv6*_dict.txt` recognition dictionaries | [PaddleOCR source, revision dab3fe3](https://github.com/PaddlePaddle/PaddleOCR/tree/dab3fe35379033fdcb2d0e9572fac0b36c9a9ebf/ppocr/utils/dict) | Byte-identical to the upstream files, distributed under the [PaddleOCR Apache-2.0 license](frontend/public/third-party/paddleocr/LICENSE). |
| `frontend/public/ort-wasm/*` | [Microsoft ONNX Runtime Web 1.19.2 npm archive](https://registry.npmjs.org/onnxruntime-web/-/onnxruntime-web-1.19.2.tgz) | Unmodified runtime files. [MIT license](frontend/public/third-party/onnxruntime-web/LICENSE) and [version-matched third-party notices](frontend/public/third-party/onnxruntime-web/ThirdPartyNotices.txt). |
| Atkinson Hyperlegible Next | [Google Fonts upstream font directory](https://github.com/google/fonts/tree/main/ofl/atkinsonhyperlegiblenext) | TTF bytes unchanged; local file names identify styles. [SIL Open Font License 1.1](frontend/public/fonts/atkinson-hyperlegible-next/OFL.txt). |
| PDF.js worker and display library | [Mozilla PDF.js](https://github.com/mozilla/pdf.js), version pinned in the frontend manifest | [Apache-2.0 license](frontend/public/third-party/pdfjs/LICENSE). Installed via npm and used by the frontend build. |

[Artifact SHA-256 manifest](frontend/public/third-party/ASSET-SHA256SUMS.txt). Dependencies installed from the frontend and backend manifests are not relicensed by ClauseLens. Review the dependencies and applicable terms separately before redistributing a compiled stack, backend environment or commercial deployment.
