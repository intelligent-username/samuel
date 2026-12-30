from uuid import UUID

import pytest
from pydantic import ValidationError

from app.schemas import GenerateRequest


def test_jd_too_long_rejected():
    with pytest.raises(ValidationError) as exc_info:
        GenerateRequest(resume_id=UUID(int=1), job_description="a" * 24001)
    assert any(error["loc"] == ("job_description",) for error in exc_info.value.errors())


def test_jd_exact_24000_succeeds():
    jd = "a" * 24000
    request = GenerateRequest(resume_id=UUID(int=1), job_description=jd)
    assert request.job_description == jd


def test_jd_whitespace_only_rejected():
    with pytest.raises(ValidationError) as exc_info:
        GenerateRequest(resume_id=UUID(int=1), job_description=" " * 10)
    assert any(error["loc"] == ("job_description",) for error in exc_info.value.errors())


def test_jd_10_chars_boundary():
    request = GenerateRequest(resume_id=UUID(int=1), job_description="  1234567890  ")
    assert request.job_description == "1234567890"


def test_jd_9_chars_too_short():
    with pytest.raises(ValidationError) as exc_info:
        GenerateRequest(resume_id=UUID(int=1), job_description="123456789")
    assert any(error["loc"] == ("job_description",) for error in exc_info.value.errors())
