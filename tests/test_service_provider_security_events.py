import pytest
from pydantic import ValidationError

from scim2_models import Context
from scim2_models import Mutability
from scim2_models import Required
from scim2_models import ServiceProviderConfig


@pytest.fixture
def payload(load_sample):
    return load_sample("rfc7643-8.5-service_provider_configuration.json")


@pytest.mark.parametrize(
    "value, expected",
    [
        ("none", "none"),
        ("long", "long"),
        ("request", "request"),
        ("NONE", "none"),
        ("Long", "long"),
        ("ReQuEsT", "request"),
    ],
)
def test_security_events_round_trip(payload, value, expected):
    """Test reading and writing the security events discovered through RFC 9967."""
    event_uris = [
        "urn:ietf:params:scim:event:create",
        "urn:ietf:params:scim:event:patch",
    ]
    payload["securityEvents"] = {"asyncRequest": value, "eventUris": event_uris}

    config = ServiceProviderConfig.model_validate(
        payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE
    )
    dumped = {
        **payload,
        "securityEvents": {"asyncRequest": expected, "eventUris": event_uris},
    }
    assert config.model_dump(scim_ctx=Context.RESOURCE_QUERY_RESPONSE) == dumped


@pytest.mark.parametrize(
    "security_events",
    [
        {"asyncRequest": "none"},
        {"eventUris": ["urn:ietf:params:scim:event:delete"]},
    ],
)
def test_security_events_subattributes_are_optional(payload, security_events):
    payload["securityEvents"] = security_events
    config = ServiceProviderConfig.model_validate(payload)
    assert config.model_dump()["securityEvents"] == security_events


def test_security_events_without_subattributes(payload):
    config = ServiceProviderConfig.model_validate(payload)
    assert config.security_events is None
    assert "securityEvents" not in config.model_dump()

    config = ServiceProviderConfig.model_validate({**payload, "securityEvents": {}})
    assert config.security_events is not None
    assert config.security_events.async_request is None
    assert config.security_events.event_uris is None


@pytest.mark.parametrize(
    "security_events",
    [
        {"asyncRequest": "always"},
        {"asyncRequest": 1},
        {"eventUris": "urn:ietf:params:scim:event:create"},
        {"eventUris": [1]},
        {"unknown": True},
    ],
)
def test_security_events_rejects_invalid_values(payload, security_events):
    payload["securityEvents"] = security_events
    with pytest.raises(ValidationError) as exc_info:
        ServiceProviderConfig.model_validate(payload)
    error = exc_info.value.errors()[0]
    assert error["loc"][0] == "securityEvents"
    assert len(error["loc"]) > 1


def test_security_events_schema():
    schema = ServiceProviderConfig.to_schema()
    attribute = next(
        attr for attr in schema.attributes if attr.name == "securityEvents"
    )
    assert attribute.type == "complex"
    assert attribute.required == Required.false
    assert attribute.mutability == Mutability.read_only
    subattributes = {attr.name: attr for attr in attribute.sub_attributes}
    assert set(subattributes) == {"asyncRequest", "eventUris"}
    assert subattributes["asyncRequest"].type == "string"
    assert subattributes["asyncRequest"].canonical_values == [
        "none",
        "long",
        "request",
    ]
    assert subattributes["eventUris"].type == "string"
    assert subattributes["eventUris"].multi_valued is True
