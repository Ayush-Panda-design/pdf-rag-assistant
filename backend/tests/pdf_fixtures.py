"""Generates small PDFs for tests so the repository needs no binary fixtures."""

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


def make_encrypted_pdf(path: Path) -> Path:
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Secret contents " * 10)
    document.save(
        path,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner-secret",
        user_pw="user-secret",
    )
    document.close()
    return path


def make_image_only_pdf(path: Path) -> Path:
    document = pymupdf.open()
    page = document.new_page()
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 100), False)
    pixmap.clear_with(200)
    page.insert_image(pymupdf.Rect(50, 50, 250, 250), pixmap=pixmap)
    document.save(path)
    document.close()
    return path


def make_blank_pdf(path: Path, pages: int = 1) -> Path:
    document = pymupdf.open()
    for _ in range(pages):
        document.new_page()
    document.save(path)
    document.close()
    return path
