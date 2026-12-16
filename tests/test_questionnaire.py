import io

import pymupdf
from docx import Document

from enneai.ai.modules.questionnaire.response import _parse_json
from enneai.utils.questionnaire import (
    QuestionnaireReadError,
    extract_questionnaire_text,
    find_google_docs_url,
)


def test_extract_txt():
    text = extract_questionnaire_text("answers.txt", "Вопрос 1\n\nОтвет".encode("utf-8"))
    assert text == "Вопрос 1\n\nОтвет"


def test_extract_docx_includes_tables():
    doc = Document()
    doc.add_paragraph("Вопрос 1")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Ответ"
    table.cell(0, 1).text = "Да"
    buffer = io.BytesIO()
    doc.save(buffer)

    text = extract_questionnaire_text("answers.docx", buffer.getvalue())
    assert "Вопрос 1" in text
    assert "Ответ | Да" in text


def test_extract_pdf():
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Questionnaire text")
    data = pdf.tobytes()
    pdf.close()

    assert "Questionnaire text" in extract_questionnaire_text("answers.pdf", data)


def test_unsupported_extension():
    try:
        extract_questionnaire_text("answers.doc", b"text")
    except QuestionnaireReadError:
        pass
    else:
        raise AssertionError("expected QuestionnaireReadError")


def test_find_google_docs_url():
    text = "Мой опросник: https://docs.google.com/document/d/ABC_123/edit?usp=sharing."
    assert find_google_docs_url(text) == "https://docs.google.com/document/d/ABC_123/edit?usp=sharing"
    assert find_google_docs_url("no link here") is None


def test_parse_json_fenced():
    assert _parse_json('```json\n{"candidates": []}\n```') == {"candidates": []}
