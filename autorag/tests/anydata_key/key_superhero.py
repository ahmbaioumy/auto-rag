"""KEY, NOT FOR BUILDERS. Superhero (entertainment)."""
from autorag.tests.anydata_key import q

EXTRA_TRUE_LINKS: list[tuple[str, str, str, str]] = []
ADDITIVITY = {("superhero", "height_cm"): "non-additive", ("superhero", "weight_kg"): "non-additive", ("hero_attribute", "attribute_value"): "non-additive"}
S = "superhero"
QUESTIONS = [
    q("q01", "Number of heroes", S, "COUNT(<superhero.id>)", "SELECT COUNT(id) FROM superhero"),
    q("q02", "Heroes per publisher", S, "<publisher.publisher_name>, COUNT(<superhero.id>)",
      "SELECT p.publisher_name, COUNT(s.id) FROM superhero s JOIN publisher p ON p.id=s.publisher_id GROUP BY p.publisher_name",
      tables=("publisher",), group="<publisher.publisher_name>", links=((S, "publisher_id", "publisher", "id"),)),
    q("q03", "Heroes per alignment", S, "<alignment.alignment>, COUNT(<superhero.id>)",
      "SELECT a.alignment, COUNT(s.id) FROM superhero s JOIN alignment a ON a.id=s.alignment_id GROUP BY a.alignment",
      tables=("alignment",), group="<alignment.alignment>", links=((S, "alignment_id", "alignment", "id"),)),
    q("q04", "Heroes per gender", S, "<gender.gender>, COUNT(<superhero.id>)",
      "SELECT g.gender, COUNT(s.id) FROM superhero s JOIN gender g ON g.id=s.gender_id GROUP BY g.gender",
      tables=("gender",), group="<gender.gender>", links=((S, "gender_id", "gender", "id"),)),
    q("q05", "Heroes per race", S, "<race.race>, COUNT(<superhero.id>)",
      "SELECT r.race, COUNT(s.id) FROM superhero s JOIN race r ON r.id=s.race_id GROUP BY r.race",
      tables=("race",), group="<race.race>", links=((S, "race_id", "race", "id"),)),
    q("q06", "Average height per publisher", S, "<publisher.publisher_name>, AVG(<superhero.height_cm>)",
      "SELECT p.publisher_name, AVG(s.height_cm) FROM superhero s JOIN publisher p ON p.id=s.publisher_id GROUP BY p.publisher_name",
      tables=("publisher",), group="<publisher.publisher_name>", meas=((S, "height_cm"),), links=((S, "publisher_id", "publisher", "id"),)),
    q("q07", "Average weight per alignment", S, "<alignment.alignment>, AVG(<superhero.weight_kg>)",
      "SELECT a.alignment, AVG(s.weight_kg) FROM superhero s JOIN alignment a ON a.id=s.alignment_id GROUP BY a.alignment",
      tables=("alignment",), group="<alignment.alignment>", meas=((S, "weight_kg"),), links=((S, "alignment_id", "alignment", "id"),)),
    q("q08", "Heroes per power", "hero_power", "<superpower.power_name>, COUNT(<hero_power.hero_id>)",
      "SELECT sp.power_name, COUNT(hp.hero_id) FROM hero_power hp JOIN superpower sp ON sp.id=hp.power_id GROUP BY sp.power_name",
      tables=("superpower",), group="<superpower.power_name>", links=(("hero_power", "power_id", "superpower", "id"),)),
    q("q09", "Average attribute value per attribute", "hero_attribute", "<attribute.attribute_name>, AVG(<hero_attribute.attribute_value>)",
      "SELECT a.attribute_name, AVG(ha.attribute_value) FROM hero_attribute ha JOIN attribute a ON a.id=ha.attribute_id GROUP BY a.attribute_name",
      tables=("attribute",), group="<attribute.attribute_name>", meas=(("hero_attribute", "attribute_value"),),
      links=(("hero_attribute", "attribute_id", "attribute", "id"),)),
    q("q10", "Heroes per eye colour", S, "<colour.colour>, COUNT(<superhero.id>)",
      "SELECT c.colour, COUNT(s.id) FROM superhero s JOIN colour c ON c.id=s.eye_colour_id GROUP BY c.colour",
      tables=("colour",), group="<colour.colour>", links=((S, "eye_colour_id", "colour", "id"),)),
]
