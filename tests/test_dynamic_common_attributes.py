import pytest

from scim2_models import Attribute
from scim2_models import Context
from scim2_models import Extension
from scim2_models import Group
from scim2_models import Meta
from scim2_models import Mutability
from scim2_models import Resource
from scim2_models import Returned
from scim2_models import Schema

URN = "urn:ietf:params:scim:schemas:core:2.0:Group"


@pytest.mark.parametrize("meta_name", ["meta", "META"])
def test_generated_resource_accepts_meta_when_schema_lists_it(meta_name):
    schema = Group.to_schema()
    schema.attributes.append(
        Attribute(
            name=meta_name,
            type=Attribute.Type.complex,
            multi_valued=False,
            mutability=Mutability.read_only,
            returned=Returned.default,
            sub_attributes=[
                Attribute(
                    name="version",
                    type=Attribute.Type.string,
                    mutability=Mutability.read_only,
                )
            ],
        )
    )
    model = Resource.from_schema(schema)
    obj = model.model_validate(
        {"schemas": [URN], "id": "1"}, scim_ctx=Context.RESOURCE_QUERY_RESPONSE
    )

    obj.meta = Meta(version='W/"1"')

    assert isinstance(obj.meta, Meta)
    assert obj.model_dump(scim_ctx=Context.RESOURCE_QUERY_RESPONSE)["meta"] == {
        "version": 'W/"1"'
    }

    parsed = model.model_validate(
        {
            "schemas": [URN],
            "id": "2",
            "meta": {"resourceType": "Group", "location": "/Groups/2"},
        },
        scim_ctx=Context.RESOURCE_QUERY_RESPONSE,
    )
    assert isinstance(parsed.meta, Meta)
    assert parsed.meta.resource_type == "Group"
    assert parsed.meta.location == "/Groups/2"


def test_generated_resource_keeps_standard_meta_definition():
    schema = Schema(
        id=URN,
        name="Group",
        attributes=[
            Attribute(name="meta", type=Attribute.Type.complex),
            Attribute(name="displayName", type=Attribute.Type.string),
        ],
    )
    model = Resource.from_schema(schema)

    generated = model.model_fields["meta"]
    common = Resource.model_fields["meta"]
    assert generated.annotation == common.annotation
    assert generated.metadata == common.metadata
    assert generated.alias == common.alias
    assert generated.serialization_alias == common.serialization_alias

    obj = model.model_validate({"schemas": [URN], "displayName": "Team"})
    assert obj.display_name == "Team"


@pytest.mark.parametrize(
    ("name", "field_name"),
    [("id", "id"), ("externalId", "external_id")],
)
def test_generated_resource_keeps_declared_identifier_descriptions(name, field_name):
    schema = Schema(
        id=URN,
        name="Group",
        attributes=[
            Attribute(
                name=name,
                type=Attribute.Type.string,
                description="Identifier of the group.",
            ),
            Attribute(name="meta", type=Attribute.Type.complex),
        ],
    )
    model = Resource.from_schema(schema)

    assert model.model_fields[field_name].description == "Identifier of the group."
    assert model.model_fields[field_name].validation_alias == name
    assert model.get_field_root_type("meta") is Meta


def test_meta_remains_available_to_extensions_and_sub_attributes():
    name = "meta"
    extension = Extension.from_schema(
        Schema(
            id="urn:example:extension",
            name="CustomExtension",
            attributes=[Attribute(name=name, type=Attribute.Type.integer)],
        )
    )
    assert extension.model_validate({name: 3}).model_dump()[name] == 3

    model = Resource.from_schema(
        Schema(
            id=URN,
            name="Group",
            attributes=[
                Attribute(
                    name="box",
                    type=Attribute.Type.complex,
                    sub_attributes=[Attribute(name=name, type=Attribute.Type.integer)],
                )
            ],
        )
    )
    obj = model.model_validate({"schemas": [URN], "box": {name: 3}})
    assert obj.model_dump()["box"] == {name: 3}


def test_duplicate_common_attributes_are_still_refused():
    schema = Schema(
        id=URN,
        name="Group",
        attributes=[
            Attribute(name="meta", type=Attribute.Type.complex),
            Attribute(name="META", type=Attribute.Type.complex),
        ],
    )
    with pytest.raises(ValueError, match="name the same attribute"):
        Resource.from_schema(schema)
