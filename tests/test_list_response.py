import pytest
from pydantic import ValidationError

from scim2_models import Context
from scim2_models import EnterpriseUser
from scim2_models import Group
from scim2_models import ListResponse
from scim2_models import Pagination
from scim2_models import Resource
from scim2_models import ResourceType
from scim2_models import ResponseParameters
from scim2_models import ScimProvider
from scim2_models import ServiceProviderConfig
from scim2_models import User
from scim2_models.exceptions import InvalidCursorException
from scim2_models.urn import URN


def test_user(load_sample):
    resource_payload = load_sample("rfc7643-8.1-user-minimal.json")
    payload = {
        "totalResults": 1,
        "itemsPerPage": 10,
        "startIndex": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [resource_payload],
    }
    response = ListResponse[User].model_validate(payload)
    obj = response.resources[0]
    assert isinstance(obj, User)


def test_enterprise_user(load_sample):
    resource_payload = load_sample("rfc7643-8.3-enterprise_user.json")
    payload = {
        "totalResults": 1,
        "itemsPerPage": 10,
        "startIndex": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [resource_payload],
    }
    response = ListResponse[User[EnterpriseUser]].model_validate(payload)
    obj = response.resources[0]
    assert isinstance(obj, User)


def test_group(load_sample):
    resource_payload = load_sample("rfc7643-8.4-group.json")
    payload = {
        "totalResults": 1,
        "itemsPerPage": 10,
        "startIndex": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [resource_payload],
    }
    response = ListResponse[Group].model_validate(payload)
    obj = response.resources[0]
    assert isinstance(obj, Group)


def test_service_provider_configuration(load_sample):
    resource_payload = load_sample("rfc7643-8.5-service_provider_configuration.json")
    payload = {
        "totalResults": 1,
        "itemsPerPage": 10,
        "startIndex": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [resource_payload],
    }
    response = ListResponse[ServiceProviderConfig].model_validate(payload)
    obj = response.resources[0]
    assert isinstance(obj, ServiceProviderConfig)


def test_resource_type(load_sample):
    """Test returning a list of resource types.

    https://datatracker.ietf.org/doc/html/rfc7644#section-4
    """
    user_resource_type_payload = load_sample("rfc7643-8.6-resource_type-user.json")
    group_resource_type_payload = load_sample("rfc7643-8.6-resource_type-group.json")
    payload = {
        "totalResults": 2,
        "itemsPerPage": 10,
        "startIndex": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [user_resource_type_payload, group_resource_type_payload],
    }
    response = ListResponse[ResourceType].model_validate(payload)
    obj = response.resources[0]
    assert isinstance(obj, ResourceType)


def test_mixed_types(load_sample):
    """Check that given the good type, a ListResponse can handle several resource types."""
    user_payload = load_sample("rfc7643-8.1-user-minimal.json")
    group_payload = load_sample("rfc7643-8.4-group.json")
    payload = {
        "totalResults": 2,
        "itemsPerPage": 10,
        "startIndex": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [user_payload, group_payload],
    }
    response = ListResponse[User | Group].model_validate(payload)
    user, group = response.resources
    assert isinstance(user, User)
    assert isinstance(group, Group)
    assert response.model_dump() == payload


class Foobar(Resource):
    __schema__ = URN("urn:example:foobar")


def test_mixed_types_type_missing(load_sample):
    """Check that ValidationError are raised when unknown schemas are met."""
    user_payload = load_sample("rfc7643-8.1-user-minimal.json")
    group_payload = load_sample("rfc7643-8.4-group.json")
    payload = {
        "totalResults": 2,
        "itemsPerPage": 10,
        "startIndex": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [user_payload, group_payload],
    }

    ListResponse[User | Group].model_validate(payload)

    with pytest.raises(ValidationError):
        ListResponse[User | Foobar].model_validate(payload)

    with pytest.raises(ValidationError):
        ListResponse[User].model_validate(payload)


def test_missing_resource_payload():
    """Check that validation fails if resources schemas are missing."""
    payload = {
        "totalResults": 2,
        "itemsPerPage": 10,
        "startIndex": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [{}],
    }

    with pytest.raises(ValidationError):
        ListResponse[User | Group].model_validate(payload, strict=True)

    # TODO: This should raise a ValidationError
    ListResponse[User].model_validate(payload, strict=True)


def test_missing_resource_schema():
    """Check that validation fails if resources schemas are missing."""
    payload = {
        "totalResults": 2,
        "itemsPerPage": 10,
        "startIndex": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [{"id": "foobar"}],
    }

    with pytest.raises(ValidationError):
        ListResponse[User | Group].model_validate(payload, strict=True)

    # TODO: This should raise a ValidationError
    ListResponse[User].model_validate(payload, strict=True)


def test_resources_without_schemas_are_read(load_sample):
    """Resources omitting their 'schemas' attribute are read against the ListResponse parameter.

    The :rfc:`RFC7644 §3.4.3 <7644#section-3.4.3>` example displays resources
    bearing no 'schemas' attribute, which `erratum 8084
    <https://www.rfc-editor.org/errata/eid8084>`_ restores; servers in the
    wild still omit it. A single-typed ListResponse knows their type, so they
    are read as-is and the attribute is rebuilt on serialization.
    """
    payload = load_sample("rfc7644-3.4.3-list_response-post_query.json")
    for resource in payload["Resources"]:
        del resource["schemas"]

    response = ListResponse[User].model_validate(
        payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE
    )

    assert [resource.id for resource in response.resources] == [
        "2819c223-7f76-413861904646",
        "c8596b90-7539-4f20968d1908",
    ]
    assert all(resource.schemas == [] for resource in response.resources)
    assert all(
        resource["schemas"] == ["urn:ietf:params:scim:schemas:core:2.0:User"]
        for resource in response.model_dump()["Resources"]
    )


def test_resources_without_schemas_need_a_single_type(load_sample):
    """A ListResponse holding several types cannot guess the type of an unlabelled resource.

    Stripped of the 'schemas' `erratum 8084
    <https://www.rfc-editor.org/errata/eid8084>`_ adds, the :rfc:`RFC7644
    §3.4.3 <7644#section-3.4.3>` example is undecidable: its second resource
    only bears 'id' and 'displayName', which both :class:`~scim2_models.User`
    and :class:`~scim2_models.Group` define.
    """
    payload = load_sample("rfc7644-3.4.3-list_response-post_query.json")
    for resource in payload["Resources"]:
        del resource["schemas"]

    with pytest.raises(ValidationError) as exc_info:
        ListResponse[User | Group].model_validate(
            payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE
        )

    assert [error["type"] for error in exc_info.value.errors()] == [
        "union_tag_not_found",
        "union_tag_not_found",
    ]


def test_zero_results():
    """:rfc:`RFC7644 §3.4.2 <7644#section-3.4.2>` indicates that ListResponse.Resources is required when ListResponse.totalResults is non- zero.

    This MAY be a subset of the full set of resources if pagination
    (Section 3.4.2.4) is requested. REQUIRED if "totalResults" is non-
    zero.
    """
    payload = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "totalResults": 1,
        "Resources": [
            {
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "foobar",
                "id": "foobar",
            }
        ],
    }
    ListResponse[User].model_validate(payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE)

    payload = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "totalResults": 1,
        "Resources": [],
    }
    ListResponse[User].model_validate(payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE)

    payload = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "totalResults": 1,
    }
    with pytest.raises(ValidationError):
        ListResponse[User].model_validate(
            payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE
        )


def test_list_response_schema_ordering():
    """Test that the "schemas" attribute order does not impact behavior.

    https://datatracker.ietf.org/doc/html/rfc7643#section-3
    """
    payload = {
        "totalResults": 1,
        "Resources": [
            {
                "schemas": [
                    "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User",
                    "urn:ietf:params:scim:schemas:core:2.0:User",
                ],
                "userName": "bjensen@example.com",
            }
        ],
    }
    ListResponse[User[EnterpriseUser] | Group].model_validate(payload)


def test_attributes_inclusion():
    """ListResponse.model_dump propagates the 'attributes' parameter to embedded resources."""
    response = ListResponse[User](
        total_results=1,
        resources=[
            User(id="user-id", user_name="user-name", display_name="display-name")
        ],
    )
    payload = response.model_dump(
        scim_ctx=Context.RESOURCE_QUERY_RESPONSE,
        response_parameters=ResponseParameters(attributes=["userName"]),
    )
    assert payload == {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "totalResults": 1,
        "Resources": [
            {
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "id": "user-id",
                "userName": "user-name",
            }
        ],
    }


def test_excluded_attributes():
    """ListResponse.model_dump propagates the 'excluded_attributes' parameter to embedded resources."""
    response = ListResponse[User](
        total_results=1,
        resources=[
            User(id="user-id", user_name="user-name", display_name="display-name")
        ],
    )
    payload = response.model_dump(
        scim_ctx=Context.RESOURCE_QUERY_RESPONSE,
        response_parameters=ResponseParameters(excluded_attributes=["displayName"]),
    )
    assert "displayName" not in payload["Resources"][0]
    assert payload["Resources"][0]["userName"] == "user-name"


def test_attributes_inclusion_with_full_urn():
    """ListResponse propagates full URN attributes to embedded resources."""
    response = ListResponse[User](
        total_results=1,
        resources=[
            User(id="user-id", user_name="user-name", display_name="display-name")
        ],
    )
    payload = response.model_dump(
        scim_ctx=Context.RESOURCE_QUERY_RESPONSE,
        response_parameters=ResponseParameters(
            attributes=["urn:ietf:params:scim:schemas:core:2.0:User:userName"]
        ),
    )
    resource = payload["Resources"][0]
    assert resource["userName"] == "user-name"
    assert "displayName" not in resource


def test_excluded_attributes_with_full_urn():
    """ListResponse propagates full URN excluded attributes to embedded resources."""
    response = ListResponse[User](
        total_results=1,
        resources=[
            User(id="user-id", user_name="user-name", display_name="display-name")
        ],
    )
    payload = response.model_dump(
        scim_ctx=Context.RESOURCE_QUERY_RESPONSE,
        response_parameters=ResponseParameters(
            excluded_attributes=[
                "urn:ietf:params:scim:schemas:core:2.0:User:displayName"
            ]
        ),
    )
    resource = payload["Resources"][0]
    assert "displayName" not in resource
    assert resource["userName"] == "user-name"


def test_attributes_with_union_type(load_sample):
    """ListResponse with a Union type resolves attributes against the matching resource type."""
    user_payload = load_sample("rfc7643-8.1-user-minimal.json")
    group_payload = load_sample("rfc7643-8.4-group.json")
    payload = {
        "totalResults": 2,
        "itemsPerPage": 10,
        "startIndex": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [user_payload, group_payload],
    }
    response = ListResponse[User | Group].model_validate(payload)
    dumped = response.model_dump(
        scim_ctx=Context.RESOURCE_QUERY_RESPONSE,
        response_parameters=ResponseParameters(attributes=["userName"]),
    )
    user_resource = dumped["Resources"][0]
    assert "userName" in user_resource
    assert "displayName" not in user_resource


def test_attributes_with_empty_resources():
    """ListResponse serialization handles empty resources when attributes are set."""
    response = ListResponse[User](total_results=0, resources=[])
    payload = response.model_dump(
        scim_ctx=Context.RESOURCE_QUERY_RESPONSE,
        response_parameters=ResponseParameters(attributes=["userName"]),
    )
    assert payload["Resources"] == []


def test_model_dump_without_scim_context():
    """ListResponse.model_dump works without a SCIM context."""
    response = ListResponse[User](
        total_results=1,
        resources=[User(id="user-id", user_name="user-name")],
    )
    payload = response.model_dump(scim_ctx=None)
    assert payload["resources"][0]["user_name"] == "user-name"


def test_cursor_pagination():
    payload = {
        "totalResults": 3,
        "itemsPerPage": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "nextCursor": "cursor-abc",
        "previousCursor": "cursor-xyz",
        "Resources": [
            {
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "id": "user-1",
                "userName": "bjensen",
            }
        ],
    }
    response = ListResponse[User].model_validate(payload)
    assert response.next_cursor == "cursor-abc"
    assert response.previous_cursor == "cursor-xyz"
    dumped = response.model_dump(scim_ctx=Context.RESOURCE_QUERY_RESPONSE)
    assert dumped["nextCursor"] == "cursor-abc"
    assert dumped["previousCursor"] == "cursor-xyz"


def test_cursor_pagination_first_page():
    payload = {
        "totalResults": 5,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "nextCursor": "cursor-abc",
        "Resources": [
            {
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "id": "user-1",
                "userName": "bjensen",
            }
        ],
    }
    response = ListResponse[User].model_validate(payload)
    assert response.next_cursor == "cursor-abc"
    assert response.previous_cursor is None
    dumped = response.model_dump(scim_ctx=Context.RESOURCE_QUERY_RESPONSE)
    assert "nextCursor" in dumped
    assert "previousCursor" not in dumped


def test_invalid_cursor_exception():
    """An invalid cursor value raises InvalidCursorException."""
    payload = {
        "totalResults": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "nextCursor": "not a valid cursor!",
        "Resources": [
            {
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "id": "user-1",
                "userName": "bjensen",
            }
        ],
    }
    with pytest.raises(ValidationError) as exc_info:
        ListResponse[User].model_validate(payload)

    error = exc_info.value.errors()[0]
    assert error["type"] == "scim_invalidCursor"
    assert error["ctx"]["scim_type"] == InvalidCursorException.scim_type
    assert error["ctx"]["status"] == InvalidCursorException.status


@pytest.mark.parametrize("cursor_field", ["nextCursor", "previousCursor"])
def test_empty_cursor_in_response_is_rejected(cursor_field):
    """An empty cursor requests the first page, so a client following it would loop forever."""
    payload = {
        "totalResults": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        cursor_field: "",
        "Resources": [
            {
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "id": "user-1",
                "userName": "bjensen",
            }
        ],
    }
    with pytest.raises(ValidationError) as exc_info:
        ListResponse[User].model_validate(payload)

    assert exc_info.value.errors()[0]["type"] == "scim_invalidCursor"


def test_cursor_absent_when_none():
    response = ListResponse[User](
        total_results=1,
        resources=[User(id="user-1", user_name="bjensen")],
    )
    assert response.next_cursor is None
    assert response.previous_cursor is None
    dumped = response.model_dump(scim_ctx=Context.RESOURCE_QUERY_RESPONSE)
    assert "nextCursor" not in dumped
    assert "previousCursor" not in dumped


def test_total_results_required():
    """ListResponse.total_results is required if the provider does not specify cursor based pagination support."""
    payload = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "Resources": [
            {
                "schemas": [
                    "urn:ietf:params:scim:schemas:core:2.0:User",
                ],
                "userName": "bjensen@example.com",
                "id": "foobar",
            }
        ],
    }

    with pytest.raises(
        ValidationError,
        match="Field 'totalResults' is required but value is missing or null",
    ):
        ListResponse[User].model_validate(
            payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE
        )


def test_total_results_not_required_for_cursor_pagination():
    """ListResponse.total_results is not required when the service provider supports cursor-based pagination."""
    spc = ServiceProviderConfig(pagination=Pagination(cursor=True))
    payload = {
        "itemsPerPage": 1,
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "nextCursor": "cursor-abc",
        "previousCursor": "cursor-xyz",
        "Resources": [
            {
                "schemas": [
                    "urn:ietf:params:scim:schemas:core:2.0:User",
                ],
                "userName": "bjensen@example.com",
                "id": "foobar",
            }
        ],
    }
    response = ListResponse[User].model_validate(
        payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE, scim_spc=spc
    )
    assert response.next_cursor == "cursor-abc"
    assert response.previous_cursor == "cursor-xyz"
    dumped = response.model_dump(scim_ctx=Context.RESOURCE_QUERY_RESPONSE)
    assert dumped["nextCursor"] == "cursor-abc"
    assert dumped["previousCursor"] == "cursor-xyz"


LAST_PAGE = {
    "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
    "itemsPerPage": 1,
    "Resources": [
        {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "userName": "bjensen@example.com",
            "id": "foobar",
        }
    ],
}
CURSOR_SPC = ServiceProviderConfig(pagination=Pagination(cursor=True, index=False))


def test_last_page_with_configuration_passed_at_the_call():
    """The last page of a cursor-only server needs neither a cursor nor totalResults."""
    response = ListResponse[User].model_validate(
        LAST_PAGE, scim_ctx=Context.RESOURCE_QUERY_RESPONSE, scim_spc=CURSOR_SPC
    )
    assert response.total_results is None


def test_last_page_with_configuration_of_the_provider():
    """The configuration of the provider passed at the call is used."""
    provider = ScimProvider(models=[User], config=CURSOR_SPC)
    response = ListResponse[User].model_validate(
        LAST_PAGE, scim_ctx=Context.RESOURCE_QUERY_RESPONSE, scim_provider=provider
    )
    assert response.total_results is None


def test_last_page_with_configuration_of_the_ambient_provider():
    """The configuration of the provider opened around the validation is used."""
    with ScimProvider(models=[User], config=CURSOR_SPC):
        response = ListResponse[User].model_validate(
            LAST_PAGE, scim_ctx=Context.RESOURCE_QUERY_RESPONSE
        )
    assert response.total_results is None


@pytest.mark.parametrize("cursor_field", ["nextCursor", "previousCursor"])
def test_total_results_not_required_when_response_has_a_cursor(cursor_field):
    """A response carrying a cursor uses cursor pagination, so it may omit totalResults without a service provider config."""
    payload = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        cursor_field: "cursor-abc",
        "Resources": [
            {
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "bjensen@example.com",
                "id": "foobar",
            }
        ],
    }
    response = ListResponse[User].model_validate(
        payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE
    )
    assert response.total_results is None


@pytest.mark.parametrize(
    "resource",
    [
        {"schemas": None, "id": "foobar"},
        {"schemas": 5, "id": "foobar"},
        {"schemas": "foobar", "id": "foobar"},
        "foobar",
        5,
        ["foobar"],
    ],
)
def test_malformed_entry_of_a_union_is_a_validation_error(resource):
    """An entry whose type cannot be read fails the validation, as it does without a union."""
    payload = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "totalResults": 1,
        "Resources": [resource],
    }
    with pytest.raises(ValidationError):
        ListResponse[User | Group].model_validate(
            payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE
        )


def test_schemas_of_an_entry_of_a_union_is_case_insensitive():
    """RFC7643 §2.1 makes attribute names case-insensitive, 'schemas' included."""
    payload = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "totalResults": 1,
        "Resources": [
            {
                "Schemas": ["urn:ietf:params:scim:schemas:core:2.0:Group"],
                "id": "foobar",
                "displayName": "Tour Guides",
            }
        ],
    }
    response = ListResponse[User | Group].model_validate(
        payload, scim_ctx=Context.RESOURCE_QUERY_RESPONSE
    )
    assert isinstance(response.resources[0], Group)


@pytest.mark.parametrize("collection", [list, tuple, set])
def test_schemas_of_an_entry_of_a_union_can_be_any_collection(collection):
    """Python input is validated as leniently as it is without a union."""
    payload = {
        "totalResults": 1,
        "Resources": [
            {
                "schemas": collection(["urn:ietf:params:scim:schemas:core:2.0:Group"]),
                "id": "foobar",
            }
        ],
    }
    response = ListResponse[User | Group].model_validate(payload)
    assert isinstance(response.resources[0], Group)
