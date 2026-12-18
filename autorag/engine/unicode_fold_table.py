"""GENERATED FILE - do not edit. Regenerate with `python PROJECT_HQ/tools/gen_unicode_fold_table.py --download`.

Unicode Character Database data, version 15.0.0, as plain strings for the hidden-name redaction in `knowledge_model.py`.
Each table is a string of code point PAIRS: ranges are (first, last); the two mapping tables are (from, to).

Source files (downloaded once at development time; not read at run time):
  DerivedCoreProperties.txt
    https://www.unicode.org/Public/15.0.0/ucd/DerivedCoreProperties.txt
    sha256 d367290bc0867e6b484c68370530bdd1a08b6b32404601b8c7accaf83e05628d
  HangulSyllableType.txt
    https://www.unicode.org/Public/15.0.0/ucd/HangulSyllableType.txt
    sha256 9a3ab36d36a22bdb84de7a17b17e9b9c242134f0080f0a8b4b28d209465a8fc8
  UnicodeData.txt
    https://www.unicode.org/Public/15.0.0/ucd/UnicodeData.txt
    sha256 806e9aed65037197f1ec85e12be6e8cd870fc5608b4de0fffd990f689f376a73
  confusables.txt
    https://www.unicode.org/Public/security/15.0.0/confusables.txt
    sha256 2b10130885c3370b101c52d7baedc452ab7f0e257b86c1e52ee657ecfc29ce64
  license.txt
    https://www.unicode.org/license.txt
    sha256 e7a93b009565cfce55919a381437ac4db883e9da2126fa28b91d12732bc53d96

Licence notice: these tables are derived from Unicode Data Files and are used under the Unicode License v3 (https://www.unicode.org/license.txt).
The complete licence text follows, verbatim from that file:

UNICODE LICENSE V3

COPYRIGHT AND PERMISSION NOTICE

Copyright © 1991-2026 Unicode, Inc.

NOTICE TO USER: Carefully read the following legal agreement. BY
DOWNLOADING, INSTALLING, COPYING OR OTHERWISE USING DATA FILES, AND/OR
SOFTWARE, YOU UNEQUIVOCALLY ACCEPT, AND AGREE TO BE BOUND BY, ALL OF THE
TERMS AND CONDITIONS OF THIS AGREEMENT. IF YOU DO NOT AGREE, DO NOT
DOWNLOAD, INSTALL, COPY, DISTRIBUTE OR USE THE DATA FILES OR SOFTWARE.

Permission is hereby granted, free of charge, to any person obtaining a
copy of data files and any associated documentation (the "Data Files") or
software and any associated documentation (the "Software") to deal in the
Data Files or Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, and/or sell
copies of the Data Files or Software, and to permit persons to whom the
Data Files or Software are furnished to do so, provided that either (a)
this copyright and permission notice appear with all copies of the Data
Files or Software, or (b) this copyright and permission notice appear in
associated Documentation.

THE DATA FILES AND SOFTWARE ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY
KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT OF
THIRD PARTY RIGHTS.

IN NO EVENT SHALL THE COPYRIGHT HOLDER OR HOLDERS INCLUDED IN THIS NOTICE
BE LIABLE FOR ANY CLAIM, OR ANY SPECIAL INDIRECT OR CONSEQUENTIAL DAMAGES,
OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION,
ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THE DATA
FILES OR SOFTWARE.

Except as contained in this notice, the name of a copyright holder shall
not be used in advertising or otherwise to promote the sale, use or other
dealings in these Data Files or Software without prior written
authorization of the copyright holder.
(No separate third-party notices file exists in this repository; this header is the NOTICE entry for the data.)

Trailing jamo with no leading twin of the same name (left unchanged): U+11AA HANGUL JONGSEONG KIYEOK-SIOS; U+11B4 HANGUL JONGSEONG RIEUL-THIEUTH; U+11B5 HANGUL JONGSEONG RIEUL-PHIEUPH; U+11C3 HANGUL JONGSEONG KIYEOK-RIEUL; U+11C4 HANGUL JONGSEONG KIYEOK-SIOS-KIYEOK; U+11C8 HANGUL JONGSEONG NIEUN-PANSIOS; U+11C9 HANGUL JONGSEONG NIEUN-THIEUTH; U+11CC HANGUL JONGSEONG RIEUL-KIYEOK-SIOS; U+11CF HANGUL JONGSEONG RIEUL-TIKEUT-HIEUH; U+11D1 HANGUL JONGSEONG RIEUL-MIEUM-KIYEOK; U+11D2 HANGUL JONGSEONG RIEUL-MIEUM-SIOS; U+11D3 HANGUL JONGSEONG RIEUL-PIEUP-SIOS; U+11D4 HANGUL JONGSEONG RIEUL-PIEUP-HIEUH; U+11D6 HANGUL JONGSEONG RIEUL-SSANGSIOS; U+11D7 HANGUL JONGSEONG RIEUL-PANSIOS; U+11D9 HANGUL JONGSEONG RIEUL-YEORINHIEUH; U+11DB HANGUL JONGSEONG MIEUM-RIEUL; U+11DE HANGUL JONGSEONG MIEUM-SSANGSIOS; U+11DF HANGUL JONGSEONG MIEUM-PANSIOS; U+11E0 HANGUL JONGSEONG MIEUM-CHIEUCH; U+11E1 HANGUL JONGSEONG MIEUM-HIEUH; U+11E3 HANGUL JONGSEONG PIEUP-RIEUL; U+11ED HANGUL JONGSEONG IEUNG-SSANGKIYEOK; U+11EF HANGUL JONGSEONG IEUNG-KHIEUKH; U+11F1 HANGUL JONGSEONG YESIEUNG-SIOS; U+11F2 HANGUL JONGSEONG YESIEUNG-PANSIOS; U+11F5 HANGUL JONGSEONG HIEUH-NIEUN; U+11F6 HANGUL JONGSEONG HIEUH-RIEUL; U+11F7 HANGUL JONGSEONG HIEUH-MIEUM; U+11F8 HANGUL JONGSEONG HIEUH-PIEUP; U+11FA HANGUL JONGSEONG KIYEOK-NIEUN; U+11FB HANGUL JONGSEONG KIYEOK-PIEUP; U+11FC HANGUL JONGSEONG KIYEOK-CHIEUCH; U+11FD HANGUL JONGSEONG KIYEOK-KHIEUKH; U+11FE HANGUL JONGSEONG KIYEOK-HIEUH; U+D7CB HANGUL JONGSEONG NIEUN-RIEUL; U+D7CC HANGUL JONGSEONG NIEUN-CHIEUCH; U+D7CE HANGUL JONGSEONG SSANGTIKEUT-PIEUP; U+D7D1 HANGUL JONGSEONG TIKEUT-SIOS-KIYEOK; U+D7D3 HANGUL JONGSEONG TIKEUT-CHIEUCH; U+D7D4 HANGUL JONGSEONG TIKEUT-THIEUTH; U+D7D6 HANGUL JONGSEONG RIEUL-KIYEOK-HIEUH; U+D7D7 HANGUL JONGSEONG SSANGRIEUL-KHIEUKH; U+D7D8 HANGUL JONGSEONG RIEUL-MIEUM-HIEUH; U+D7D9 HANGUL JONGSEONG RIEUL-PIEUP-TIKEUT; U+D7DA HANGUL JONGSEONG RIEUL-PIEUP-PHIEUPH; U+D7DB HANGUL JONGSEONG RIEUL-YESIEUNG; U+D7DC HANGUL JONGSEONG RIEUL-YEORINHIEUH-HIEUH; U+D7DE HANGUL JONGSEONG MIEUM-NIEUN; U+D7DF HANGUL JONGSEONG MIEUM-SSANGNIEUN; U+D7E0 HANGUL JONGSEONG SSANGMIEUM; U+D7E1 HANGUL JONGSEONG MIEUM-PIEUP-SIOS; U+D7E2 HANGUL JONGSEONG MIEUM-CIEUC; U+D7E4 HANGUL JONGSEONG PIEUP-RIEUL-PHIEUPH; U+D7E5 HANGUL JONGSEONG PIEUP-MIEUM; U+D7EB HANGUL JONGSEONG SIOS-KAPYEOUNPIEUP; U+D7EC HANGUL JONGSEONG SSANGSIOS-KIYEOK; U+D7ED HANGUL JONGSEONG SSANGSIOS-TIKEUT; U+D7EE HANGUL JONGSEONG SIOS-PANSIOS; U+D7F3 HANGUL JONGSEONG PANSIOS-PIEUP; U+D7F4 HANGUL JONGSEONG PANSIOS-KAPYEOUNPIEUP; U+D7F5 HANGUL JONGSEONG YESIEUNG-MIEUM; U+D7F6 HANGUL JONGSEONG YESIEUNG-HIEUH; U+D7F7 HANGUL JONGSEONG CIEUC-PIEUP; U+D7F8 HANGUL JONGSEONG CIEUC-SSANGPIEUP; U+D7FA HANGUL JONGSEONG PHIEUPH-SIOS; U+D7FB HANGUL JONGSEONG PHIEUPH-THIEUTH

"""

from __future__ import annotations

UNICODE_VERSION = "15.0.0"

# Default_Ignorable_Code_Point (DerivedCoreProperties.txt) plus U+0640 and U+2800 (ruling)
IGNORABLE_RANGES = (
    "\u00ad\u00ad\u034f\u034f\u061c\u061c\u0640\u0640\u115f\u1160\u17b4\u17b5\u180b\u180f\u200b\u200f"
    "\u202a\u202e\u2060\u206f\u2800\u2800\u3164\u3164\ufe00\ufe0f\ufeff\ufeff\uffa0\uffa0\ufff0\ufff8"
    "\U0001bca0\U0001bca3\U0001d173\U0001d17a\U000e0000\U000e0fff"
)

# Hangul_Syllable_Type=L (HangulSyllableType.txt)
HANGUL_LEADING_RANGES = (
    "\u1100\u115f\ua960\ua97c"
)

# Hangul_Syllable_Type=V (HangulSyllableType.txt)
HANGUL_VOWEL_RANGES = (
    "\u1160\u11a7\ud7b0\ud7c6"
)

# Hangul_Syllable_Type=T (HangulSyllableType.txt)
HANGUL_TRAILING_RANGES = (
    "\u11a8\u11ff\ud7cb\ud7fb"
)

# trailing jamo -> leading jamo of the same Unicode name (UnicodeData.txt names)
TRAILING_TO_LEADING = (
    "\u11a8\u1100\u11a9\u1101\u11ab\u1102\u11ac\u115c\u11ad\u115d\u11ae\u1103\u11af\u1105\u11b0\ua964"
    "\u11b1\ua968\u11b2\ua969\u11b3\ua96c\u11b6\u111a\u11b7\u1106\u11b8\u1107\u11b9\u1121\u11ba\u1109"
    "\u11bb\u110a\u11bc\u110b\u11bd\u110c\u11be\u110e\u11bf\u110f\u11c0\u1110\u11c1\u1111\u11c2\u1112"
    "\u11c5\u1113\u11c6\u1115\u11c7\u115b\u11ca\u1117\u11cb\u115e\u11cd\u1118\u11ce\ua966\u11d0\u1119"
    "\u11d5\ua96b\u11d8\ua96e\u11da\ua96f\u11dc\u111c\u11dd\ua971\u11e2\u111d\u11e4\u112a\u11e5\ua974"
    "\u11e6\u112b\u11e7\u112d\u11e8\u112f\u11e9\u1130\u11ea\u1132\u11eb\u1140\u11ec\u1141\u11ee\u1147"
    "\u11f0\u114c\u11f3\u1156\u11f4\u1157\u11f9\u1159\u11ff\u1114\ud7cd\u1104\ud7cf\ua961\ud7d0\ua962"
    "\ud7d2\ua963\ud7d5\ua965\ud7dd\u111b\ud7e3\u1120\ud7e6\u1108\ud7e7\u1123\ud7e8\u1127\ud7e9\u1128"
    "\ud7ea\u1131\ud7ef\u1136\ud7f0\u1137\ud7f1\u1139\ud7f2\u113b\ud7f9\u110d"
)

# Hebrew final forms -> ordinary letters (UnicodeData.txt names); confusables.txt entries for U+06A9, U+064A, U+06CC, U+0131
LETTER_FOLDS = (
    "\u0131\u0069\u05da\u05db\u05dd\u05de\u05df\u05e0\u05e3\u05e4\u05e5\u05e6\u064a\u0649\u06a9\u0643"
    "\u06cc\u0649"
)
