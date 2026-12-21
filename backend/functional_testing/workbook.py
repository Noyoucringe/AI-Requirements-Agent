"""The Excel report of autonomous testing sessions: Summary, Test cases, Defects, Device comparison, Requirement
traceability and Coverage (see consolidated.py for the content).

Every value that came from the tested application, a requirement or a model is text, never a formula: a cell that
would begin with a character a spreadsheet reads as the start of a formula is written with a leading apostrophe and
typed as a string. Evidence stays on the server; a sheet names it and links to nothing.
"""

from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

DANGEROUS = ("=", "+", "-", "@", "\t", "\r", "\n")
HEAD = PatternFill("solid", fgColor="101E2B")
CELL_LIMIT = 32000


def safe(value):
    """A cell value that cannot be executed by a spreadsheet."""
    if value is None:
        return ""
    if isinstance(value, bool | int | float):
        return value
    text = str(value)[:CELL_LIMIT]
    return "'" + text if text.startswith(DANGEROUS) else text


def sheet(book, title, header, rows, widths):
    page = book.create_sheet(title)
    page.append([safe(h) for h in header])
    for cell in page[1]:
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD
    for row in rows:
        page.append([safe(v) for v in row])
    for line in page.iter_rows(min_row=2):
        for cell in line:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for number, width in enumerate(widths, 1):
        page.column_dimensions[get_column_letter(number)].width = width
    page.freeze_panes = "A2"
    return page


def build(session, reviews):
    """The workbook of one finished session as bytes: the same sheets as a report over several devices."""
    from .consolidated import workbook_bytes

    return workbook_bytes([(session, reviews)])
