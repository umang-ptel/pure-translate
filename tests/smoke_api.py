"""End-to-end smoke test of the HTTP surface, in-process."""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from fastapi.testclient import TestClient
from pure_translate.api import app

c = TestClient(app)
fails = []
def check(label, cond, detail=""):
    print(f"  [{'ok  ' if cond else 'FAIL'}] {label}" + (f" -- {detail}" if not cond else ""))
    if not cond: fails.append(label)

h = c.get("/api/health").json()
print("health:", json.dumps({k: h[k] for k in ("ok","baseRef","allowPush")}, indent=None))
check("health ok", h["ok"], str(h.get("error")))
check("gh detected", h["gh"]["available"])
check("author resolved", bool(h["author"]["name"] and h["author"]["email"]), str(h["author"]))
check("base ref present", h.get("baseRefPresent") is True)
if h.get("warnings"): print("   warnings:", h["warnings"])

s = c.get("/api/sets").json()
check("one locale set listed", len(s["sets"]) == 1, str([x["id"] for x in s["sets"]]))
check("the set is available", all(x["available"] for x in s["sets"]), str([(x["id"],x["available"]) for x in s["sets"]]))

r = c.get("/api/rows", params={"setId":"react","locale":"fr-CA"})
check("rows 200", r.status_code == 200, r.text[:200])
d = r.json()
print("counts:", d["counts"])
check("rows loaded", d["counts"]["total"] > 1000, str(d["counts"]["total"]))
check("placeholders detected", d["counts"]["placeholder"] > 0, str(d["counts"]["placeholder"]))
check("same-as-en detected", d["counts"]["same"] > 0, str(d["counts"]["same"]))
check("counts are internally consistent",
      d["counts"]["needsWork"] + d["counts"]["translated"] == d["counts"]["total"],
      str(d["counts"]))
check("no orphans", d["counts"]["orphans"] == 0)
check("namespaces ranked", d["namespaces"][0]["needsWork"] >= d["namespaces"][-1]["needsWork"])
check("gate metadata exposed", "placeholders" in d["gates"])

dup = c.get("/api/duplicates", params={"setId":"react","locale":"fr-CA"}).json()
print("duplicate groups:", dup["total"], "inconsistent:", dup["inconsistent"])
check("duplicate groups found", dup["total"] > 100, str(dup["total"]))
check("inconsistent duplicates flagged", dup["inconsistent"] > 0, str(dup["inconsistent"]))

v = c.post("/api/validate", json={"setId":"react","locale":"fr-CA","changes":[
    {"key":"glMappings.title","value":"Mappages du grand livre"},
    {"key":"glMappings.dialog.delete.message","value":"Voulez-vous vraiment supprimer ce mappage ?"},
]}).json()
print("validate:", v["blocking"], "blocking;", [f["gate"] for f in v["findings"]])
check("dropped placeholder blocks", v["blocking"] == 1, json.dumps(v["findings"]))

fx = c.post("/api/fix", json={"locale":"fr-CA","values":{"a":"Bonjour  !  ","b":"l'ajustement"}}).json()
print("autofix:", json.dumps(fx["values"], ensure_ascii=False))
check("autofix normalises", "a" in fx["values"] and "b" in fx["values"])

# ---- editing the English source as well -----------------------------------
EN_KEY = "glMappings.title"
srcv = c.post("/api/validate", json={"setId":"react","locale":"fr-CA","changes":[],
    "sourceChanges":[{"key":EN_KEY,"value":"General Ledger Mappings"}]}).json()
gates_hit = {f["gate"] for f in srcv["findings"]}
print("english-only edit ->", srcv["blocking"], "blocking; gates:", sorted(gates_hit))
check("rewording English alone is not blocked", srcv["blocking"] == 0, str(srcv["findings"]))

# The stale-translation warning only makes sense where a *real* translation
# exists; a row still marked [FR] has nothing to go stale, so pick a translated key.
TRANSLATED_KEY = next(
    r["key"] for r in d["rows"] if r["status"] == "translated" and r["source"]
)
stale = c.post("/api/validate", json={"setId":"react","locale":"fr-CA","changes":[],
    "sourceChanges":[{"key":TRANSLATED_KEY,"value":"Reworded English text"}]}).json()
stale_gates = {f["gate"] for f in stale["findings"]}
print(f"reworded English of a translated key ({TRANSLATED_KEY}) -> gates:", sorted(stale_gates))
check("stale-translation warning raised", "source-changed" in stale_gates, str(sorted(stale_gates)))
check("...but it does not block", stale["blocking"] == 0, str(stale["findings"]))

srcbad = c.post("/api/validate", json={"setId":"react","locale":"fr-CA","changes":[],
    "sourceChanges":[{"key":EN_KEY,"value":"<b>GL</b> Mappings"}]}).json()
check("markup in English is blocked", srcbad["blocking"] >= 1, str(srcbad["findings"]))

# Adding a placeholder to English that the French lacks must block.
srcvar = c.post("/api/validate", json={"setId":"react","locale":"fr-CA","changes":[],
    "sourceChanges":[{"key":EN_KEY,"value":"GL Mappings for {{tenant}}"}]}).json()
check("new English placeholder missing from French is blocked",
      srcvar["blocking"] >= 1, str(srcvar["findings"]))

both = c.post("/api/submit", json={"setId":"react","locale":"fr-CA","baseSha":d["baseSha"],
    "changes":[{"key":EN_KEY,"value":"Mappages du grand livre"}],
    "sourceChanges":[{"key":EN_KEY,"value":"General Ledger Mappings"}],
    "note":"Smoke test — both files.","intent":"dry-run"})
check("submit touching both files 200", both.status_code == 200, both.text[:300])
if both.status_code == 200:
    bj = both.json()
    print("both-files commit:", bj["message"])
    print("  files:", bj["files"], "| target:", bj["changedTarget"], "source:", bj["changedSource"])
    check("two files in one commit", len(bj["files"]) == 2, str(bj["files"]))
    check("counts split correctly", bj["changedTarget"] == 1 and bj["changedSource"] == 1)
    check("diff spans both files", bj["diff"].count("diff --git") == 2,
          str(bj["diff"].count("diff --git")))

sub = c.post("/api/submit", json={"setId":"react","locale":"fr-CA","baseSha":d["baseSha"],
    "changes":[{"key":"glMappings.title","value":"Mappages du grand livre"}],
    "note":"Smoke test — dry run.","intent":"dry-run"})
check("submit dry-run 200", sub.status_code == 200, sub.text[:400])
if sub.status_code == 200:
    sj = sub.json()
    print("dry run branch:", sj["branch"])
    print("diffstat:", sj["diffstat"])
    print("diff:\n" + "\n".join(sj["diff"].splitlines()[:12]))
    check("dry run did not push", sj["pushed"] is False)
    check("commit built", bool(sj["commitSha"]))
    check("one file changed", sj["files"] == ["ui/public/locales/fr-CA.json"])
    check("diff has one +/- pair", sum(1 for l in sj["diff"].splitlines() if l[:1] in "+-" and l[:3] not in ("+++","---")) == 2)

bad = c.post("/api/submit", json={"setId":"react","locale":"fr-CA","baseSha":d["baseSha"],
    "changes":[{"key":"nope.not.a.key","value":"x"}],"intent":"dry-run"})
check("unknown key rejected 422", bad.status_code == 422, str(bad.status_code))

pr = c.post("/api/submit", json={"setId":"react","locale":"fr-CA","baseSha":d["baseSha"],
    "changes":[{"key":"glMappings.title","value":"X"}],"intent":"pull-request"})
check("push blocked without opt-in", pr.status_code == 403, str(pr.status_code)+pr.text[:160])

csvr = c.get("/api/export.csv", params={"setId":"react","locale":"fr-CA","status":"placeholder"})
check("csv export", csvr.status_code == 200 and csvr.content.startswith(b"\xef\xbb\xbf"))
check("csv row count matches the placeholder count",
      csvr.text.strip().count("\n") == d["counts"]["placeholder"],
      f'{csvr.text.strip().count(chr(10))} rows vs {d["counts"]["placeholder"]} placeholders')

print()
if fails:
    print(f"{len(fails)} FAILED: {fails}"); raise SystemExit(1)
print("all api checks passed")
