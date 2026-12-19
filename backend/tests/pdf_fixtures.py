"""Generates small PDFs for tests so the repository needs no binary fixtures."""

from pathlib import Path

import pymupdf
from eval.synthetic import LEAVE_POLICY, make_pdf

__all__ = ["LEAVE_POLICY", "make_pdf"]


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
