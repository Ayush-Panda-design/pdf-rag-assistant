"""A small synthetic policy PDF, so evaluation and tests work without any external file."""

import math
from pathlib import Path

import pymupdf

LEAVE_POLICY: list[list[str]] = [
    [
        "Employee Leave Policy",
        "1. Annual Leave",
        "Every full-time employee is entitled to twenty days of paid annual leave in each "
        "calendar year. Leave accrues monthly and may be carried forward up to five days.",
        "Requests for annual leave must be submitted to the line manager at least two weeks "
        "before the intended start date, and are approved subject to operational needs.",
    ],
    [
        "2. Sick Leave",
        "Employees may take up to ten days of paid sick leave per year. A medical certificate "
        "is required for any absence longer than two consecutive days.",
        "3. Parental Leave",
        "Primary caregivers are entitled to twenty-six weeks of paid parental leave. "
        "Secondary caregivers are entitled to four weeks of paid parental leave.",
    ],
    [
        "4. Unpaid Leave",
        "Unpaid leave of up to thirty days may be granted in exceptional circumstances with "
        "written approval from the department head and the human resources office.",
    ],
]


def make_pdf(pages: list[list[str]], path: Path, *, fontsize: float = 10) -> Path:
    document = pymupdf.open()
    for paragraphs in pages:
        page = document.new_page()
        y = 50.0
        for paragraph in paragraphs:
            lines = math.ceil(len(paragraph) / 85) + paragraph.count("\n")
            height = lines * (fontsize * 1.4) + 10
            rect = pymupdf.Rect(50, y, 545, y + height)
            page.insert_textbox(rect, paragraph, fontsize=fontsize)
            y += height + 14
    document.save(path)
    document.close()
    return path
