import pytest

from scim2_models.base import BaseModel
from scim2_models.urn import URN


def test_urn_syntax_valid_urns():
    """Test that valid SCIM URN paths are accepted."""
    valid_urns = [
        "urn:ietf:params:scim:schemas:core:2.0:User:userName",
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber",
        "urn:custom:namespace:schema:1.0:Resource:attribute",
        "urn:example:extension:v2:MyResource:customField",
    ]

    for urn in valid_urns:
        URN(urn)


@pytest.mark.parametrize("scheme", ["URN", "UrN"])
def test_urn_scheme_is_case_insensitive(scheme):
    """Validate the scheme independently of case without rewriting the value."""
    value = f"{scheme}:Example:Resource"
    assert URN(value) == value


def test_urn_syntax_invalid_urns():
    """Test that invalid SCIM URN paths are rejected."""
    invalid_urns = [
        ("not_an_urn", "does not start with urn:"),
        ("URN:invalid", "at least 3 parts"),
        ("urn:invalid", "at least 3 parts"),
    ]

    for urn, message in invalid_urns:
        with pytest.raises(ValueError, match=message):
            URN(urn)


def test_urn_as_a_type():
    class Foo(BaseModel):
        urn_schema: URN

    Foo.model_validate({"urn_schema": "urn:valid:schema"})
