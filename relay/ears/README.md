# Speech to text (optional)

`novid_ears.py` turns speech from the PSP's microphone into words on your own computer. No sound and no words are stored
or sent anywhere. It needs numpy and onnxruntime (Python 3.13 or 3.14, there is no onnxruntime for 3.15 yet) and two files that are
not in this repository:

- `model.int8.onnx` and `tokens.txt` from [VocaHQ/sherpa-onnx-nemo-parakeet-tdt-ctc-110m-en-int8](https://huggingface.co/VocaHQ/sherpa-onnx-nemo-parakeet-tdt-ctc-110m-en-int8)
  on Hugging Face: NVIDIA's Parakeet TDT-CTC 110M for English, licence CC-BY-4.0. Put both into this folder.

**`add-voice.bat` does all of this**: it installs numpy and onnxruntime, gets both files, compares their SHA-256 (`get_model.py`) and sets
`"voice": true` in `config.json`. If something is missing, the PSP says so and everything else works.

By hand: put the files here, set `"voice": true`, and if the Python that runs the relay has no numpy and onnxruntime, write the full path of one that
has them into `voice_python`. The engine starts when somebody talks and leaves the memory (about 320 MB) after ten quiet minutes.

## Recordings for the tests

`test_voice.py` and the class `Voice` in `psp-app/test/live6.py` use seven short recordings (WAV, 22050 Hz, one channel, 16 bit).
They are not included, because the voice they were made with does not allow sharing. Record your own and point `SPOKEN` to
the folder:

| File | Sentence |
|---|---|
| `youtube.wav` | Open YouTube. |
| `screen.wav` | Show my screen. |
| `sea.wav` | Why is the sea salty? |
| `cats.wav` | Funny cats jumping into boxes. |
| `note.wav` | Remember to charge the big battery tonight. |
| `dot.wav` | Open example dot com. |
| `long.wav` | I would like to know how a tesseract is built, and what its shadow looks like when it slowly turns in four dimensions. Please explain it with one simple picture that I can keep in my head. |
