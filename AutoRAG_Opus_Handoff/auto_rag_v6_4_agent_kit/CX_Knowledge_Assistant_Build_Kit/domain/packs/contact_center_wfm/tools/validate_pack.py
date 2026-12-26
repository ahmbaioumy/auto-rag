#!/usr/bin/env python3
"""Validate definitions.yaml of the contact_center_wfm domain pack.
Usage: python3 -I validate_pack.py [path/to/definitions.yaml]     (stdlib + pyyaml only)
Checks: YAML parses; unique KPI ids; every identifier in a formula exists (standard field, KPI id, parameter);
every standard field declares type, unit, grain, additivity (valid syntax) and meaning/description;
every KPI has the required keys; variants and references (glossary, drivers, benchmarks, channels) resolve."""
import os, re, sys
try:
    import yaml
except ImportError:
    sys.exit("pyyaml is required")

path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "definitions.yaml")
errors, warnings = [], []
def err(m): errors.append(m)
def warn(m): warnings.append(m)

try:
    with open(path, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
except Exception as e:
    print("FAIL: YAML does not parse:", e); sys.exit(1)

REQUIRED_SECTIONS = ["pack","standard_fields","time_grains","entities","relationships","validation_rules","channels","kpis","wfm_methods","diagnosis","activity_groups","glossary","calendar","answer_rules"]
for s in REQUIRED_SECTIONS:
    if s not in doc: err(f"missing section: {s}")

FUNCS = {"SUM","AVG","MAX","MIN","ABS"}
ADD_RE = re.compile(r"^(additive|semi_additive:(avg|first|last)|non_additive(:[A-Za-z_]+(\([A-Za-z_,\s]*\))?)?)$")
GRAINS = {"interval","day","agent_day","interaction","event"}
DIRECTIONS = {"higher_better","lower_better","target_band","none"}
TOKEN = re.compile(r"\s*(?:([A-Za-z_][A-Za-z0-9_]*)|(\d+(?:\.\d+)?)|([-+*/(),<>=!]+))")

fields = doc.get("standard_fields", {}) or {}
params = set((doc.get("parameters") or {}).keys())
channels = set((doc.get("channels") or {}).keys())
kpis = doc.get("kpis", []) or []

# ---- standard fields
for n, f in fields.items():
    if not isinstance(f, dict): err(f"field {n}: not a mapping"); continue
    for k in ("type","unit","grain","additivity"):
        if not f.get(k): err(f"field {n}: missing {k}")
    if not (f.get("meaning") or f.get("description")): err(f"field {n}: missing meaning/description")
    a = f.get("additivity")
    if a and not ADD_RE.match(str(a)): err(f"field {n}: invalid additivity '{a}'")
    if f.get("grain") and f["grain"] not in GRAINS: err(f"field {n}: unknown grain '{f['grain']}'")
    if a and str(a).startswith("non_additive:weighted_avg("):
        dep = str(a)[len("non_additive:weighted_avg("):-1]
        if dep not in fields: err(f"field {n}: weighted_avg weight '{dep}' is not a standard field")

# ---- KPIs
kpi_ids = [k.get("id") for k in kpis]
seen = set()
for i in kpi_ids:
    if i in seen: err(f"duplicate KPI id: {i}")
    seen.add(i)
kpi_set = set(kpi_ids)
REQ = ["id","name","name_ar","category","unit","direction","default_target","additivity","applies_to","notes","source"]

def check_formula(kid, label, formula, extra_params):
    if not isinstance(formula, str) or not formula.strip():
        err(f"{kid} {label}: empty formula"); return set()
    pos, used, depth = 0, set(), 0
    s = formula
    while pos < len(s):
        m = TOKEN.match(s, pos)
        if not m or m.end() == pos:
            if s[pos:].strip() == "": break
            err(f"{kid} {label}: cannot parse near '{s[pos:pos+25]}'"); return used
        pos = m.end()
        ident, num, op = m.groups()
        if ident:
            if ident in FUNCS: continue
            if ident in fields: used.add(ident)
            elif ident in kpi_set or ident in params or ident in extra_params: pass
            else: err(f"{kid} {label}: unknown identifier '{ident}'")
        elif op:
            depth += op.count("(") - op.count(")")
            if depth < 0: err(f"{kid} {label}: unbalanced parentheses"); return used
    if depth != 0: err(f"{kid} {label}: unbalanced parentheses")
    return used

used_fields = set()
for k in kpis:
    kid = k.get("id", "?")
    for r in REQ:
        if r not in k: err(f"{kid}: missing key {r}")
    if k.get("notes") in (None, ""): err(f"{kid}: empty notes")
    if k.get("direction") not in DIRECTIONS: err(f"{kid}: invalid direction '{k.get('direction')}'")
    if not ADD_RE.match(str(k.get("additivity", ""))): err(f"{kid}: invalid additivity '{k.get('additivity')}'")
    if not isinstance(k.get("applies_to"), list) or not k.get("applies_to"): err(f"{kid}: applies_to must be a non-empty list")
    else:
        for c in k["applies_to"]:
            if c not in channels: err(f"{kid}: applies_to unknown channel '{c}'")
    if not k.get("source"): err(f"{kid}: empty source")
    extra = set((k.get("parameters") or {}).keys())
    has_f, has_v = "formula" in k, "formula_variants" in k
    if has_f == has_v: err(f"{kid}: needs exactly one of formula or formula_variants")
    if has_f:
        used_fields |= check_formula(kid, "formula", k["formula"], extra)
    if has_v:
        av = k.get("active_variant")
        if av not in k["formula_variants"]: err(f"{kid}: active_variant '{av}' not in formula_variants")
        for vn, v in k["formula_variants"].items():
            if not isinstance(v, dict) or "formula" not in v: err(f"{kid}.{vn}: variant needs formula"); continue
            used_fields |= check_formula(kid, f"variant {vn}", v["formula"], extra)
    if k.get("where"):
        used_fields |= check_formula(kid, "where", k["where"], extra)
    # ratio KPIs must be non-additive
    f = k.get("formula") or (k.get("formula_variants", {}).get(k.get("active_variant"), {}) or {}).get("formula", "")
    divs = [m for m in re.findall(r"/\s*\(*\s*([A-Za-z_][A-Za-z0-9_]*)", f) if m not in params]
    if divs and k.get("additivity") == "additive": warn(f"{kid}: ratio formula but additivity is additive")

# ---- references
gl_terms = set()
for g in doc.get("glossary", []) or []:
    t = str(g.get("term", "")).lower()
    if t in gl_terms: err(f"duplicate glossary term: {g.get('term')}")
    gl_terms.add(t)
    if g.get("kpi") and g["kpi"] not in kpi_set: err(f"glossary '{g['term']}': unknown kpi {g['kpi']}")
    if not g.get("synonyms_en") and not g.get("synonyms_ar"): warn(f"glossary '{g['term']}': no synonyms")
for c in doc.get("driver_chains", []) or []:
    if c.get("kpi") not in kpi_set: err(f"driver chain {c.get('id')}: unknown kpi {c.get('kpi')}")
    for d in c.get("drivers", []):
        if not d.get("driver") or not d.get("check"): err(f"driver chain {c.get('id')}: driver needs driver and check")
for b in doc.get("benchmarks", []) or []:
    if b.get("kpi") not in kpi_set: err(f"benchmark {b.get('id')}: unknown kpi {b.get('kpi')}")
    for r in ("range","source","source_type","caveat"):
        if r not in b: err(f"benchmark {b.get('id')}: missing {r}")
vr = [r.get("id") for r in doc.get("validation_rules", [])]
if len(vr) != len(set(vr)): err("duplicate validation rule ids")
for r in doc.get("validation_rules", []):
    if r.get("severity") not in ("error","warning"): err(f"validation rule {r.get('id')}: bad severity")
for n, g in (doc.get("time_grains") or {}).items():
    if "seconds" not in g or "rolls_up_to" not in g: err(f"time grain {n}: needs seconds and rolls_up_to")
for n, e in (doc.get("entities") or {}).items():
    if e.get("primitive") not in ("dimension","time_grain","fact","event_entity"): err(f"entity {n}: bad primitive")
cs = (doc.get("pack") or {})
if not cs.get("version"): err("pack.version missing")
for n, v in ((doc.get("wfm_methods") or {}).get("erlang_c") or {}).items(): pass

key_like = {n for n, f in fields.items() if f.get("type") in ("id","text","datetime") }
unused = sorted(set(fields) - used_fields - key_like)
if unused: warn(f"{len(unused)} measure fields are not used by any KPI formula (informational, allowed): " + ", ".join(unused[:40]) + (" ..." if len(unused) > 40 else ""))

print(f"file: {path}")
print(f"pack version: {cs.get('version')} | KPIs: {len(kpis)} | standard fields: {len(fields)} | glossary terms: {len(doc.get('glossary', []))} | validation rules: {len(vr)} | driver chains: {len(doc.get('driver_chains', []))} | benchmarks: {len(doc.get('benchmarks', []))}")
for w in warnings: print("WARNING:", w)
for e in errors: print("ERROR:", e)
if errors:
    print(f"FAIL: {len(errors)} error(s)"); sys.exit(1)
print("PASS: all checks passed"); sys.exit(0)
