"""Serialize PDFium calls made by the research service's worker threads."""
from threading import Lock

PDFIUM_LOCK = Lock()
