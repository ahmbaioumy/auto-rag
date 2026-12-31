"""Fill a downloaded description list the way a person does, in LibreOffice: open, go to a cell, type, Enter, save.
Run with LibreOffice's own Python:  python list_fill.py IN OUT EDITS.json
EDITS.json: {item: {column heading: typed text}}. A .csv file is opened and saved with the program's ordinary import."""
import json
import os
import subprocess
import sys
import tempfile
import time

import uno
from com.sun.star.beans import PropertyValue

CSV = "Text - txt - csv (StarCalc)"
CSV_OPTIONS = "59,34,76"  # semicolon, quotes, UTF-8; the columns are read as the program reads them by itself


def prop(name, value):
    made = PropertyValue()
    made.Name, made.Value = name, value
    return made


def main(source, target, edits_file):
    with open(edits_file, encoding="utf-8") as handle:
        edits = json.load(handle)
    profile = uno.systemPathToFileUrl(tempfile.mkdtemp(prefix="lo_profile_"))
    office = subprocess.Popen([os.path.join(os.path.dirname(sys.executable), "soffice"), "--headless", "--norestore",
                               "--accept=pipe,name=listwalk;urp;", "-env:UserInstallation=" + profile])
    try:
        local = uno.getComponentContext()
        resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
        context = None
        for _ in range(120):
            try:
                context = resolver.resolve("uno:pipe,name=listwalk;urp;StarOffice.ComponentContext")
                break
            except Exception:
                time.sleep(1)
        desktop = context.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", context)
        is_csv = source.lower().endswith(".csv")
        load = [prop("FilterName", CSV), prop("FilterOptions", CSV_OPTIONS)] if is_csv else []
        document = desktop.loadComponentFromURL(uno.systemPathToFileUrl(source), "_blank", 0, tuple(load))
        sheet = document.Sheets.getByIndex(0)
        cursor = sheet.createCursor()
        cursor.gotoEndOfUsedArea(False)
        last_column, last_row = cursor.RangeAddress.EndColumn, cursor.RangeAddress.EndRow
        headings = [sheet.getCellByPosition(c, 0).getString() for c in range(last_column + 1)]
        names = {sheet.getCellByPosition(headings.index("item"), r).getString(): r for r in range(1, last_row + 1)}
        dispatcher = context.ServiceManager.createInstanceWithContext("com.sun.star.frame.DispatchHelper", context)
        frame = document.CurrentController.Frame
        for item, cells in edits.items():
            for heading, text in cells.items():
                cell = sheet.getCellByPosition(headings.index(heading), names[item])
                address = cell.AbsoluteName.split(".")[-1]
                dispatcher.executeDispatch(frame, ".uno:GoToCell", "", 0, (prop("ToPoint", address),))
                dispatcher.executeDispatch(frame, ".uno:EnterString", "", 0, (prop("StringName", text),))
                print("typed", item, heading, "->", ascii(cell.getString()), flush=True)
        store = [prop("FilterName", CSV), prop("FilterOptions", CSV_OPTIONS)] if is_csv else \
            [prop("FilterName", "Calc MS Excel 2007 XML")]
        document.storeToURL(uno.systemPathToFileUrl(target), tuple(store))
        document.close(True)
        try:
            desktop.terminate()
        except Exception:
            pass
    finally:
        try:
            office.wait(timeout=60)
        except subprocess.TimeoutExpired:
            office.kill()


if __name__ == "__main__":
    main(*(os.path.abspath(a) for a in sys.argv[1:4]))
