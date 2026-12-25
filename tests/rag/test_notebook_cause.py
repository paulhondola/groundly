"""A notebook that can't be read is named by what is wrong, never by what it holds."""

import pytest
from groundly_rag.extraction.extract_worker import _notebook_markdown


def test_a_notebook_that_is_not_utf8_puts_no_course_text_in_its_cause(tmp_path):
    notebook = tmp_path / "lab.ipynb"
    notebook.write_bytes(b'{"cells": ["pelican marigold \xff"]}')
    with pytest.raises(SystemExit) as stopped:
        _notebook_markdown(notebook)
    cause = str(stopped.value.code)
    assert "UnicodeDecodeError" in cause and "pelican" not in cause
