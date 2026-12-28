"""count31 probe: which group columns of a table of persons are closed."""
import sys
sys.path.insert(0, ".")
from autorag.engine import generated_measures as gm
from autorag.tests import test_run_personal as p

def cyc(vals, n): return [vals[i % len(vals)] for i in range(n)]
ST = ["Bavaria","Hesse","Saxony","Bremen","Berlin","Hamburg"]
AB = ["TX","CA","NY","WA"]
for n in (40,):
    cols = {"id": ("INTEGER", list(range(n))), "first_name": ("TEXT", p._FIRST[:n]), "last_name": ("TEXT", p._LAST[:n]),
            "birth_date": ("DATE", p._BIRTH[:n])}
    for c in "country state segment status address_country address_state billing_state mailing_country postal_state zip_country contact_country account_status email_status phone_type user_segment street_country birth_country shipping_address_state ship_country gender health_status marital_status".split():
        cols[c] = ("TEXT", cyc(ST, n))
        cols[c + "_abbr"] = ("TEXT", cyc(AB, n))
    t, v = p._table("customer", cols, "id")
    p.pe.judge([t], v, (), p.ConfigService())
    st = gm.Settings.read(p.ConfigService())
    for c in t.columns:
        if c.name.endswith("_abbr"): continue
        print(c.name, repr(c.person), c.crowd, gm.is_personal(c.name, st, "customer", c.about_a_person, c.cleared))
    print([c.name for c in t.columns if c.name.endswith("_abbr") and c.person])
