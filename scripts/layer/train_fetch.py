"""Ten public databases of ten trades out of the pinned BIRD train archive (CC BY-SA 4.0), on the runner only.

    python scripts/layer/train_fetch.py <out folder>
"""
from __future__ import annotations

import shutil, sys, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
import source as bird  # noqa: E402

DATABASES = ("car_retails", "beer_factory", "books", "superstore", "movie_platform",
             "shipping", "university", "cookbook", "regional_sales", "student_loan")


def main(out: str) -> None:
    target, work = Path(out).resolve(), Path(".train-work").resolve()
    target.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    url = bird.TRAIN["url"]
    members = bird.remote_members(url, bird.TRAIN["bytes"])
    inner = bird.fetch_inner_zip(url, bird.member(members, bird.TRAIN["inner"]), work)  # checks the SHA-256
    with zipfile.ZipFile(inner) as archive:
        names = [i.filename for i in archive.infolist() if i.filename.endswith(".sqlite") and "__MACOSX" not in i.filename]
        print("available:", " ".join(sorted(Path(n).stem for n in names)), flush=True)
        for db in DATABASES:
            member = next(n for n in names if n.endswith(f"{db}/{db}.sqlite"))
            with archive.open(member) as source, (target / f"{db}.sqlite").open("wb") as out_file:
                shutil.copyfileobj(source, out_file, bird.CHUNK)
            print(f"{db}: {(target / f'{db}.sqlite').stat().st_size} bytes", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
