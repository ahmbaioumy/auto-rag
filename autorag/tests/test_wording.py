"""One and many of a name, as every sentence of the app builds it."""
from __future__ import annotations

import unittest

from autorag.engine import wording
from autorag.engine.config import ConfigService


class Wording(unittest.TestCase):
    def test_one_and_many(self) -> None:
        endings, irregular = wording.words(ConfigService())
        for one, many in (("invoice", "invoices"), ("invoice line", "invoice lines"), ("category", "categories"),
                          ("address", "addresses"), ("class", "classes"), ("status", "statuses"), ("course", "courses"),
                          ("box", "boxes"), ("branch", "branches"), ("day", "days"), ("person", "people"),
                          ("staff", "staff"), ("movie", "movies"), ("warehouse", "warehouses"), ("media type", "media types")):
            self.assertEqual(wording.one(many, endings, irregular), one, many)
            self.assertEqual(wording.one(one, endings, irregular), one, one)
            self.assertEqual(wording.many(one, endings, irregular), many, one)
            self.assertEqual(wording.many(many, endings, irregular), many, many)


if __name__ == "__main__":
    unittest.main()
