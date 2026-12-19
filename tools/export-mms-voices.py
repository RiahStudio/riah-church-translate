"""Export Meta MMS VITS voices (Acholi, Luganda) to ONNX for Riah Translate.

Run on a machine with torch + transformers + onnx installed:
    python tools/export-mms-voices.py OUTDIR
Then upload each OUTDIR/mms-<lang>/{model.onnx,vocab.json,riah.json} to the riah-translate-packs
"packs" release as mms-<lang>-<file>, and pin the sizes and SHA-256 in riah_translate/voice_pack.py.
The sample lines are rough Matthew 11:28 renderings, only there to prove the export speaks.
Writes OUTDIR/mms-<lang>/{model.onnx,vocab.json,config.json} and a test wav per language.
"""
import json, os, sys, wave
import numpy as np
import torch
from transformers import VitsModel, AutoTokenizer

OUT = sys.argv[1]
TEXT = {
    "ach": "Wun ducu ma wuol dok ma wuting jami ma pek, wubin bota, an abimiyo wuyweyo.",
    "lug": "Mujje gye ndi mwenna abakoowu era abazitoowereddwa, nange ndibawummuza.",
}


for lang, text in TEXT.items():
    name = f"facebook/mms-tts-{lang}"
    model = VitsModel.from_pretrained(name).eval()
    tok = AutoTokenizer.from_pretrained(name)
    d = os.path.join(OUT, f"mms-{lang}")
    os.makedirs(d, exist_ok=True)
    ids = tok(text, return_tensors="pt").input_ids
    with torch.no_grad():
        ref = model(input_ids=ids).waveform[0].numpy()
    # Plain-float export: HF's VITS reads these as python floats, so bake the defaults in.
    model.noise_scale = 0.667
    model.noise_scale_duration = 0.8
    model.speaking_rate = 1.0

    class Fixed(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m

        def forward(self, input_ids):
            return self.m(input_ids=input_ids).waveform

    torch.onnx.export(
        Fixed(model), (ids,), os.path.join(d, "model.onnx"),
        input_names=["input_ids"], output_names=["waveform"],
        dynamic_axes={"input_ids": {0: "b", 1: "t"}, "waveform": {0: "b", 1: "n"}},
        opset_version=17, dynamo=False,
    )
    tok.save_pretrained(d)  # vocab.json + tokenizer_config.json (normalize/add_blank flags)
    cfg = {"sampling_rate": model.config.sampling_rate, "lang": lang,
           "noise_scale": 0.667, "noise_scale_duration": 0.8,
           "license": "CC-BY-NC-4.0 (Meta MMS)", "source": name}
    json.dump(cfg, open(os.path.join(d, "riah.json"), "w"), indent=1)
    json.dump({"text": text, "ids": ids[0].tolist()}, open(os.path.join(d, "sample.json"), "w"))
    with wave.open(os.path.join(d, "torch-sample.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(model.config.sampling_rate)
        w.writeframes((np.clip(ref, -1, 1) * 32767).astype("<i2").tobytes())
    print(lang, "ok", ids.shape, len(ref) / model.config.sampling_rate, "s")
