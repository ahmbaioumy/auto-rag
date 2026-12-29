# Tesseract OCR, Leptonica and tessdata_fast

The program for reading scans is built by the application's own GitHub job (`scripts/coredata/ocr_portable.ps1`) from the official
sources at fixed commits, static, without any picture library. The application decodes every picture itself and hands it
over as PNM. No GPL, LGPL or AGPL part is in the folder; the job writes `licences/files.json` (file, part, licence,
SHA-256) and refuses any file that is not named there.

| Part | Source | Licence |
|---|---|---|
| Tesseract 5.5.0 (commit 64eab6c457b2337dd690746a5fde5c222b40d5f8) | <https://github.com/tesseract-ocr/tesseract> | Apache-2.0 |
| Leptonica 1.85.0 (commit 63aef18d98432b8582a1565e241f7bd2ee9cc8d9), built into tesseract.exe | <https://github.com/DanBloomberg/leptonica> | BSD-2-Clause |
| tessdata_fast 4.1.0, English and Arabic | <https://github.com/tesseract-ocr/tessdata_fast> | Apache-2.0 |

The full licence texts of Tesseract and Leptonica are copied into the folder `licences/`. The Microsoft C runtime is linked in
statically by the compiler; the program loads only libraries of Windows itself.
