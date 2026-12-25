"""KEY, NOT FOR BUILDERS. California schools (education)."""
from autorag.tests.anydata_key import q

EXTRA_TRUE_LINKS: list[tuple[str, str, str, str]] = []
ADDITIVITY = {("frpm", "Enrollment (K-12)"): "semi-additive", ("frpm", "Free Meal Count (K-12)"): "semi-additive",
              ("frpm", "Percent (%) Eligible FRPM (K-12)"): "non-additive", ("satscores", "NumTstTakr"): "additive",
              ("satscores", "AvgScrMath"): "non-additive", ("satscores", "enroll12"): "semi-additive"}
E12 = "Enrollment (K-12)"
QUESTIONS = [
    q("q01", "Number of schools", "schools", "COUNT(<schools.CDSCode>)", "SELECT COUNT(CDSCode) FROM schools"),
    q("q02", "Schools per county", "schools", "<schools.County>, COUNT(<schools.CDSCode>)",
      "SELECT County, COUNT(CDSCode) FROM schools GROUP BY County", group="<schools.County>"),
    q("q03", "Total K-12 enrollment per county", "frpm", "<frpm.County Name>, SUM(<frpm.Enrollment (K-12)>)",
      'SELECT "County Name", SUM("Enrollment (K-12)") FROM frpm GROUP BY "County Name"', group="<frpm.County Name>", meas=(("frpm", E12),)),
    q("q04", "Average SAT math score per county", "satscores", "<schools.County>, AVG(<satscores.AvgScrMath>)",
      "SELECT s.County, AVG(t.AvgScrMath) FROM satscores t JOIN schools s ON s.CDSCode=t.cds GROUP BY s.County",
      tables=("schools",), group="<schools.County>", meas=(("satscores", "AvgScrMath"),), links=(("satscores", "cds", "schools", "CDSCode"),)),
    q("q05", "Free meal count per school type", "frpm", "<schools.SOCType>, SUM(<frpm.Free Meal Count (K-12)>)",
      'SELECT s.SOCType, SUM(f."Free Meal Count (K-12)") FROM frpm f JOIN schools s ON s.CDSCode=f.CDSCode GROUP BY s.SOCType',
      tables=("schools",), group="<schools.SOCType>", meas=(("frpm", "Free Meal Count (K-12)"),), links=(("frpm", "CDSCode", "schools", "CDSCode"),)),
    q("q06", "SAT test takers per district", "satscores", "<satscores.dname>, SUM(<satscores.NumTstTakr>)",
      "SELECT dname, SUM(NumTstTakr) FROM satscores GROUP BY dname", group="<satscores.dname>", meas=(("satscores", "NumTstTakr"),)),
    q("q07", "Schools per charter flag", "schools", "<schools.Charter>, COUNT(<schools.CDSCode>)",
      "SELECT Charter, COUNT(CDSCode) FROM schools GROUP BY Charter", group="<schools.Charter>"),
    q("q08", "K-12 enrollment per charter flag", "frpm", "<schools.Charter>, SUM(<frpm.Enrollment (K-12)>)",
      'SELECT s.Charter, SUM(f."Enrollment (K-12)") FROM frpm f JOIN schools s ON s.CDSCode=f.CDSCode GROUP BY s.Charter',
      tables=("schools",), group="<schools.Charter>", meas=(("frpm", E12),), links=(("frpm", "CDSCode", "schools", "CDSCode"),)),
    q("q09", "SAT test takers per school status", "satscores", "<schools.StatusType>, SUM(<satscores.NumTstTakr>)",
      "SELECT s.StatusType, SUM(t.NumTstTakr) FROM satscores t JOIN schools s ON s.CDSCode=t.cds GROUP BY s.StatusType",
      tables=("schools",), group="<schools.StatusType>", meas=(("satscores", "NumTstTakr"),), links=(("satscores", "cds", "schools", "CDSCode"),)),
    q("q10", "Average FRPM percentage per county", "frpm", "<frpm.County Name>, AVG(<frpm.Percent (%) Eligible FRPM (K-12)>)",
      'SELECT "County Name", AVG("Percent (%) Eligible FRPM (K-12)") FROM frpm GROUP BY "County Name"', group="<frpm.County Name>",
      meas=(("frpm", "Percent (%) Eligible FRPM (K-12)"),)),
]
