import { describe, expect, it } from "vitest";
import { ocrAssetPath } from "./assetPaths";

describe("browser OCR public assets", () => {
  it("resolves model, dictionary and runtime paths under the deployment base", () => {
    expect(ocrAssetPath("ocr-models/sample.onnx", "/")).toBe("/ocr-models/sample.onnx");
    expect(ocrAssetPath("ocr-models/dict.txt", "/work/review/")).toBe("/work/review/ocr-models/dict.txt");
    expect(ocrAssetPath("ort-wasm/", "/audit")).toBe("/audit/ort-wasm/");
  });
});
