"""The RTM texts in this public repository hold no requirement wording.

The RTM generator, its page, two dashboards, the section 9 report and the requirements matrix quoted
controlled requirements. They now hold words from the list below, chosen by position. The originals
are in the private project repository. Section titles and counts were left as they were.
"""
import ast
import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORDS = set((
    "amber angle apple arrow autumn basket beacon birch blanket border bottle branch bright bronze brush "
    "button candle canvas carpet castle cedar circle cloud clover copper corner cotton cradle crystal "
    "dahlia desert diamond eagle ember evening falcon feather fiddle flower forest garden gentle ginger "
    "golden granite grass harbor harvest hazel hollow honey ivory jasmine kettle ladder lantern laurel "
    "lemon lily linen maple marble meadow mellow mirror morning mosaic nectar olive orange orchard otter "
    "pebble pepper pillow planet pocket poppy purple quarry rabbit raven ribbon river rocket saffron "
    "scarlet silver spring stone summer teapot thistle timber tulip velvet violet walnut willow winter "
    "wooden yellow ant bee elm fig jam oak owl sky tea toy "
).split())
# Parts of words that the generator's rules look for; its results depend on them.
RULE_PARTS = (
    "acceptance analysis box calculation capacity cc cell cold compatibility compression compressor "
    "connection construction control critical cryomodule demonstration design distribution document "
    "efficiency expander flow function header high hp infrastructure inspection interface interlock k "
    "lifetime line material may must operation overall performance piping power pressure project "
    "protection purge qcell qrb qvb rate recommended refrigeration review safety scenario shall should "
    "system test transition turbine utility vessel warm wcs "
).split()
UNITS = {"bar", "cycle", "cycles", "day", "days", "g", "hour", "hours", "k", "l", "month", "months", "s", "year", "years"}
GENERATORS = ["scripts/improved_rtm_generator.py", "scripts/automation/improved_rtm_generator.py"]


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def foreign(texts, generator=False):
    extra = (lambda w: w in UNITS or any(p in w for p in RULE_PARTS)) if generator else (lambda w: w in ("x", "shall"))
    words = {w.lower() for text in texts for w in re.findall(r"[^\W\d_]+", text)} - WORDS
    return sorted(w for w in words if not extra(w))


def records(source):
    """The literal requirement records inside the generator."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Dict):
            row = {k.value: v.value for k, v in zip(node.keys, node.values)
                   if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)}
            if "req_id" in row and "description" in row:
                yield row


def excerpts(source):
    """Hover texts of the plots; the short arrays are labels such as 88%."""
    decoder = json.JSONDecoder()
    arrays = [decoder.raw_decode(source, m.end())[0] for m in re.finditer(r'"text":(?=\[)', source)]
    return [text for array in arrays if len(array) >= 30 for text in array]


def test_the_word_check_finds_a_real_word():
    assert foreign(["amber shall zebrafinch X"]) == ["zebrafinch"]
    assert foreign(["amber compressor zebrafinch 34 days"], generator=True) == ["zebrafinch"]


def test_generator_records_are_generic_and_both_copies_agree():
    first, second = map(read, GENERATORS)
    assert first == second
    rows = list(records(first))
    assert len(rows) == 16
    assert foreign([row["description"] for row in rows], generator=True) == []


def test_handover_page_quotes_only_the_generator():
    known = {row["description"] for row in records(read(GENERATORS[0]))}
    stated = re.findall(r"^\*\*Description:\*\* (.*)$", read("docs/rtm/QPLANT_RTM_Engineering_Handover.md"), re.MULTILINE)
    assert len(stated) == 16 and set(stated) <= known


def test_dashboard_excerpts_are_generic():
    assert len(texts := excerpts(read("dashboard_outputs/requirements_analysis.html"))) == 50
    assert foreign(texts) == []
    assert len(texts := excerpts(read("dashboard_outputs/comprehensive_report.html"))) == 84
    assert foreign(texts) == []


def test_section9_report_and_matrix_are_generic():
    markdown = re.findall(r"REQ_H\d+_\d+ \| (.*?) \|", read("section9_output/section9_report.md"))
    page = re.findall(r"<td>REQ_H\d+_\d+</td>\s*<td>(.*?)</td>", read("section9_output/section9_report.html"))
    assert len(markdown) == 9 and markdown == page
    assert foreign(markdown) == []
    rows = list(csv.DictReader(read("requirements/SoR_Requirements_Matrix.csv").splitlines()))
    assert len(rows) == 10
    assert foreign([row["Shall_Statement"] for row in rows]) == []


def test_a_regenerated_handover_keeps_the_synthetic_label(tmp_path):
    source = read(GENERATORS[0])
    method = source[source.index("    def create_markdown_document("):source.index("\ndef main(")]
    # Only this method is run: importing the module needs pandas, which the lock does not hold.
    scope = {}
    exec("from datetime import datetime\nclass Report:\n" + method, scope)
    scope["Report"]().create_markdown_document([], tmp_path / "page.md")
    for text in ((tmp_path / "page.md").read_text(encoding="utf-8"), read("docs/rtm/QPLANT_RTM_Engineering_Handover.md")):
        assert "GENERIC TWIN: synthetic text" in text
        assert "must not be used for engineering" in text
        assert "extracted from the technical specification" not in text
        assert "from the QPLANT technical requirements specification" not in text
