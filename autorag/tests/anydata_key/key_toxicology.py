"""KEY, NOT FOR BUILDERS. Toxicology (chemistry)."""
from autorag.tests.anydata_key import q

EXTRA_TRUE_LINKS: list[tuple[str, str, str, str]] = []
ADDITIVITY: dict = {}  # no numeric measures in this database (counts only)
QUESTIONS = [
    q("q01", "Number of molecules", "molecule", "COUNT(<molecule.molecule_id>)", "SELECT COUNT(molecule_id) FROM molecule"),
    q("q02", "Molecules per label", "molecule", "<molecule.label>, COUNT(<molecule.molecule_id>)",
      "SELECT label, COUNT(molecule_id) FROM molecule GROUP BY label", group="<molecule.label>"),
    q("q03", "Atoms per element", "atom", "<atom.element>, COUNT(<atom.atom_id>)",
      "SELECT element, COUNT(atom_id) FROM atom GROUP BY element", group="<atom.element>"),
    q("q04", "Atoms per molecule label", "atom", "<molecule.label>, COUNT(<atom.atom_id>)",
      "SELECT m.label, COUNT(a.atom_id) FROM atom a JOIN molecule m ON m.molecule_id=a.molecule_id GROUP BY m.label",
      tables=("molecule",), group="<molecule.label>", links=(("atom", "molecule_id", "molecule", "molecule_id"),)),
    q("q05", "Bonds per bond type", "bond", "<bond.bond_type>, COUNT(<bond.bond_id>)",
      "SELECT bond_type, COUNT(bond_id) FROM bond GROUP BY bond_type", group="<bond.bond_type>"),
    q("q06", "Bonds per molecule label", "bond", "<molecule.label>, COUNT(<bond.bond_id>)",
      "SELECT m.label, COUNT(b.bond_id) FROM bond b JOIN molecule m ON m.molecule_id=b.molecule_id GROUP BY m.label",
      tables=("molecule",), group="<molecule.label>", links=(("bond", "molecule_id", "molecule", "molecule_id"),)),
    q("q07", "Connections per bond type", "connected", "<bond.bond_type>, COUNT(<connected.bond_id>)",
      "SELECT b.bond_type, COUNT(c.bond_id) FROM connected c JOIN bond b ON b.bond_id=c.bond_id GROUP BY b.bond_type",
      tables=("bond",), group="<bond.bond_type>", links=(("connected", "bond_id", "bond", "bond_id"),)),
    q("q08", "Connections per first-atom element", "connected", "<atom.element>, COUNT(<connected.bond_id>)",
      "SELECT a.element, COUNT(c.bond_id) FROM connected c JOIN atom a ON a.atom_id=c.atom_id GROUP BY a.element",
      tables=("atom",), group="<atom.element>", links=(("connected", "atom_id", "atom", "atom_id"),)),
    q("q09", "Distinct elements per molecule label", "atom", "<molecule.label>, COUNT(DISTINCT <atom.element>)",
      "SELECT m.label, COUNT(DISTINCT a.element) FROM atom a JOIN molecule m ON m.molecule_id=a.molecule_id GROUP BY m.label",
      tables=("molecule",), group="<molecule.label>", links=(("atom", "molecule_id", "molecule", "molecule_id"),)),
    q("q10", "Connections per molecule label via bond", "connected", "<molecule.label>, COUNT(<connected.bond_id>)",
      "SELECT m.label, COUNT(c.bond_id) FROM connected c JOIN bond b ON b.bond_id=c.bond_id JOIN molecule m ON m.molecule_id=b.molecule_id GROUP BY m.label",
      tables=("bond", "molecule"), group="<molecule.label>",
      links=(("connected", "bond_id", "bond", "bond_id"), ("bond", "molecule_id", "molecule", "molecule_id"))),
]
