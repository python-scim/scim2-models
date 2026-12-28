"""Tests for SCIM path validation utilities."""

from typing import Any
from typing import Union

import pydantic
import pytest

from scim2_models import URN
from scim2_models import AttributeBinding
from scim2_models import CaseExact
from scim2_models import ComplexAttribute
from scim2_models import Email
from scim2_models import EnterpriseUser
from scim2_models import Error
from scim2_models import Extension
from scim2_models import Group
from scim2_models import InvalidPathException
from scim2_models import Manager
from scim2_models import Mutability
from scim2_models import Name
from scim2_models import PatchOp
from scim2_models import PathNotFoundException
from scim2_models import Reference
from scim2_models import Required
from scim2_models import Resource
from scim2_models import Returned
from scim2_models import Schema
from scim2_models import Uniqueness
from scim2_models import User
from scim2_models.base import BaseModel
from scim2_models.path import Path


def test_validate_scim_path_syntax_valid_paths():
    """Test that valid SCIM paths are accepted."""
    valid_paths = [
        "userName",
        "name.familyName",
        "emails.value",
        "groups.display",
        "urn:ietf:params:scim:schemas:core:2.0:User:userName",
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber",
        'emails[type eq "work"].value',
        'groups[display eq "Admin"]',
        "meta.lastModified",
        "a",  # Single character
        "a.b",  # Simple dotted
        "a_b",  # Underscore
        "a-b",  # Hyphen
    ]

    for path in valid_paths:
        Path(path)


def test_validate_scim_path_syntax_invalid_paths():
    """Test that invalid SCIM paths are rejected."""
    invalid_paths = [
        "   ",  # Whitespace only
        "123invalid",  # Starts with digit
        "invalid..path",  # Double dots
        "invalid@path",  # Invalid character
        "urn:invalid",  # Invalid URN format
        "urn:too:short",  # URN too short
        "urn:ending:with:a:comma:",  # URN ending with a comma
    ]

    for path in invalid_paths:
        with pytest.raises(InvalidPathException) as raised:
            Path(path)
        assert raised.value.scim_type == "invalidPath"


def test_a_reference_sub_attribute_is_a_valid_path():
    """RFC 7643 spells the reference of a complex attribute ``$ref``."""
    path = Path[Group]("members.$ref")
    path._check_attribute_notation()
    assert path.resolve().target_field_name == "ref"
    assert path.attr == "members.$ref"

    qualified = Path[User[EnterpriseUser]](
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:manager.$ref"
    )
    assert qualified.resolve().target_field_name == "ref"

    group = Group(
        display_name="admins",
        members=[{"value": "1", "$ref": "https://example.com/Users/1"}],
    )
    assert Path("members.$ref").get(group) == ["https://example.com/Users/1"]
    assert Path("members.$ref").set(group, "https://example.com/Users/2")
    assert group.members[0].ref == "https://example.com/Users/2"


def test_a_malformed_path_in_a_message_answers_invalid_path():
    """§3.12 names ``invalidPath`` for a path that is "invalid or malformed".

    The exception is carried through the pydantic error, so the field it was
    read from is still named, and a message holding a malformed path answers
    the same ``scimType`` as one holding an unknown attribute.
    """
    with pytest.raises(pydantic.ValidationError) as raised:
        PatchOp[User].model_validate(
            {"Operations": [{"op": "replace", "path": "a..b", "value": "x"}]}
        )

    reported = raised.value.errors()[0]
    assert reported["loc"] == ("Operations", 0, "path")
    error = Error.from_validation_error(reported)
    assert error.status == 400
    assert error.scim_type == "invalidPath"


def test_empty_path_is_valid():
    """Empty path represents the resource root."""
    path = Path("")
    assert str(path) == ""


def test_path_generic_type_is_accepted():
    """Path with or without type parameter accepts any valid syntax."""

    class ModelWithType(BaseModel):
        path: Path[User]

    class ModelWithoutType(BaseModel):
        path: Path

    ModelWithType.model_validate({"path": "userName"})
    ModelWithType.model_validate({"path": "anyAttribute"})
    ModelWithoutType.model_validate({"path": "anyAttribute"})


def test_path_validation_from_path_instance():
    """Path field accepts another Path instance."""

    class ModelWithPath(BaseModel):
        path: Path[User]

    source_path = Path("userName")
    model = ModelWithPath.model_validate({"path": source_path})
    assert str(model.path) == "userName"


def test_path_validation_rejects_invalid_type():
    """A Path field takes a string, not something that merely renders as one.

    ``True`` renders as ``"True"``, which is a valid path, so a value of the
    wrong type would otherwise be taken for the attribute it spells.
    """

    class ModelWithPath(BaseModel):
        path: Path[User]

    for value in (123, True):
        with pytest.raises(pydantic.ValidationError, match="Expected str or Path"):
            ModelWithPath.model_validate({"path": value})


# --- Path bound to model tests ---


def test_a_bound_path_resolves_to_the_attribute_it_designates():
    """The binding names the model holding the attribute, its field and its URN."""
    resolved = Path[User]("userName").resolve()
    assert resolved.target_model is User
    assert resolved.target_field_name == "user_name"
    assert resolved.urn == "urn:ietf:params:scim:schemas:core:2.0:User:userName"


def test_a_sub_attribute_resolves_to_the_complex_type_holding_it():
    resolved = Path[User]("name.familyName").resolve()
    assert resolved.target_model is Name
    assert resolved.target_field_name == "family_name"
    assert resolved.urn == "urn:ietf:params:scim:schemas:core:2.0:User:name.familyName"


def test_an_extension_attribute_resolves_to_the_extension_declaring_it():
    enterprise = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
    resolved = Path[User[EnterpriseUser]](f"{enterprise}:employeeNumber").resolve()
    assert resolved.target_model is EnterpriseUser
    assert resolved.target_field_name == "employee_number"
    assert resolved.urn == f"{enterprise}:employeeNumber"

    nested = Path[User[EnterpriseUser]](f"{enterprise}:manager.value").resolve()
    assert nested.target_model is Manager
    assert nested.target_field_name == "value"


def test_a_qualified_path_resolves_to_the_urn_it_spells():
    path = Path[User]("urn:ietf:params:scim:schemas:core:2.0:User:userName")
    assert path.resolve().urn == str(path)


@pytest.mark.parametrize(
    "path",
    [
        "invalidAttribute",
        "invalidAttr.familyName",
        "userName.subField",
        "name.invalidField",
    ],
)
def test_a_path_naming_an_unknown_attribute_resolves_to_nothing(path):
    """A missing head, a sub-attribute of a scalar, a missing sub-attribute alike."""
    assert Path[User](path).resolve() is None


def test_path_caching():
    """Path[Model] classes are cached."""
    path_class_1 = Path[User]
    path_class_2 = Path[User]
    assert path_class_1 is path_class_2


def test_path_different_models():
    """Different models create different Path classes."""
    path_class_user = Path[User]
    path_class_group = Path[Group]
    assert path_class_user is not path_class_group


# --- Path.get() tests ---


def test_get_simple_attribute():
    """Get a simple attribute value."""
    user = User(user_name="john.doe")
    path = Path("userName")
    assert path.get(user) == "john.doe"


def test_get_complex_attribute():
    """Get a complex attribute sub-value."""
    user = User(user_name="john", name=Name(family_name="Doe", given_name="John"))
    path = Path("name.familyName")
    assert path.get(user) == "Doe"


def test_get_with_schema_urn_prefix():
    """Get value using full schema URN prefix."""
    user = User(user_name="john.doe")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:userName")
    assert path.get(user) == "john.doe"


def test_get_extension_attribute():
    """Get an extension attribute value."""
    user = User[EnterpriseUser](user_name="john")
    user[EnterpriseUser] = EnterpriseUser(employee_number="12345")
    path = Path(
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
    )
    assert path.get(user) == "12345"


def test_get_extension_root():
    """Get the entire extension object."""
    user = User[EnterpriseUser](user_name="john")
    user[EnterpriseUser] = EnterpriseUser(employee_number="12345")
    path = Path("urn:ietf:params:scim:schemas:extension:enterprise:2.0:User")
    result = path.get(user)
    assert isinstance(result, EnterpriseUser)
    assert result.employee_number == "12345"


def test_get_none_when_attribute_missing():
    """Get returns None when attribute is not set."""
    user = User(user_name="john")
    path = Path("displayName")
    assert path.get(user) is None


def test_get_none_when_parent_missing():
    """Get returns None when parent complex attribute is not set."""
    user = User(user_name="john")
    path = Path("name.familyName")
    assert path.get(user) is None


def test_get_invalid_attribute():
    """Get raises PathNotFoundException for invalid attribute."""
    user = User(user_name="john")
    path = Path("invalidAttribute")
    with pytest.raises(PathNotFoundException):
        path.get(user)


def test_get_extension_complex_subattribute():
    """Get a sub-attribute from extension complex attribute."""
    user = User[EnterpriseUser](user_name="john")
    user[EnterpriseUser] = EnterpriseUser(
        manager=Manager(value="mgr-123", display_name="Boss")
    )
    path = Path(
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:manager.value"
    )
    assert path.get(user) == "mgr-123"


def test_get_invalid_first_part_in_complex_path():
    """Get raises PathNotFoundException when first part of complex path is invalid."""
    user = User(user_name="john", name=Name(family_name="Doe"))
    path = Path("invalidAttr.subField")
    with pytest.raises(PathNotFoundException):
        path.get(user)


def test_get_main_schema_prefix_strips_correctly():
    """Get value with main schema prefix handles stripping."""
    user = User(user_name="john", display_name="John Doe")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:displayName")
    assert path.get(user) == "John Doe"


def test_get_extension_attribute_uppercase_urn():
    """Get extension attribute with uppercase URN."""
    user = User[EnterpriseUser](user_name="john")
    user[EnterpriseUser] = EnterpriseUser(employee_number="12345")
    path = Path(
        "URN:IETF:PARAMS:SCIM:SCHEMAS:EXTENSION:ENTERPRISE:2.0:USER:employeeNumber"
    )
    assert path.get(user) == "12345"


@pytest.mark.parametrize("spelling", ["DISPLAYNAME", "displayname", "DisplayName"])
def test_an_attribute_is_reached_whatever_the_spelling_of_its_name(spelling):
    """Attribute names are case-insensitive per :rfc:`RFC7643 §2.1 <7643#section-2.1>`."""
    user = User(user_name="john", display_name="John")
    path = Path(spelling)

    assert path.get(user) == "John"
    assert path.set(user, "Changed") is True
    assert user.display_name == "Changed"
    assert path.delete(user) is True
    assert user.display_name is None


@pytest.mark.parametrize("spelling", ["NAME.FAMILYNAME", "name.familyname"])
def test_a_sub_attribute_is_reached_whatever_the_spelling_of_its_name(spelling):
    """Each segment of a path is matched regardless of its case."""
    user = User(user_name="john", name=Name(family_name="Doe"))
    path = Path(spelling)

    assert path.get(user) == "Doe"
    assert path.set(user, "Changed") is True
    assert user.name.family_name == "Changed"
    assert path.delete(user) is True
    assert user.name.family_name is None


def test_a_foreign_schema_urn_designates_nothing():
    """A qualified path is expressed in the schema of the model it applies to."""
    path = Path[EnterpriseUser]("urn:totally:unrelated:employeeNumber")
    assert path.model is None
    assert path.resolve() is None


def test_an_extension_urn_may_extend_the_urn_of_the_resource_it_extends():
    """The longest matching schema designates the model, not the first one.

    Nothing keeps an extension from naming itself under the namespace of the
    resource it extends, and both URNs then prefix the path.
    """

    class Ext(Extension):
        __schema__ = URN("urn:example:2.0:Thing:Ext")

        label: str | None = None

    class Thing(Resource):
        __schema__ = URN("urn:example:2.0:Thing")

        title: str | None = None

    thing = Thing[Ext](title="thing")
    thing[Ext] = Ext(label="labelled")

    path = Path[Thing[Ext]]("urn:example:2.0:Thing:Ext:label")
    resolved = path.resolve()
    assert resolved.target_model is Ext
    assert resolved.target_field_name == "label"
    assert resolved.urn == "urn:example:2.0:Thing:Ext:label"
    assert path.get(thing) == "labelled"
    assert path.set(thing, "renamed") is True
    assert thing[Ext].label == "renamed"


# --- Path.set() tests ---


def test_set_simple_attribute():
    """Set a simple attribute value."""
    user = User(user_name="john")
    path = Path("displayName")
    result = path.set(user, "John Doe")
    assert result is True
    assert user.display_name == "John Doe"


def test_set_complex_attribute():
    """Set a complex attribute sub-value, creating parent if needed."""
    user = User(user_name="john")
    path = Path("name.familyName")
    result = path.set(user, "Doe")
    assert result is True
    assert user.name.family_name == "Doe"


def test_set_with_schema_urn_prefix():
    """Set value using full schema URN prefix."""
    user = User(user_name="john")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:displayName")
    result = path.set(user, "John Doe")
    assert result is True
    assert user.display_name == "John Doe"


def test_set_extension_attribute():
    """Set an extension attribute value, creating extension if needed."""
    user = User[EnterpriseUser](user_name="john")
    path = Path(
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
    )
    result = path.set(user, "12345")
    assert result is True
    assert user[EnterpriseUser].employee_number == "12345"


def test_set_extension_root():
    """Set the entire extension object."""
    user = User[EnterpriseUser](user_name="john")
    path = Path("urn:ietf:params:scim:schemas:extension:enterprise:2.0:User")
    result = path.set(user, EnterpriseUser(employee_number="99999"))
    assert result is True
    assert user[EnterpriseUser].employee_number == "99999"


def test_set_extension_attribute_uppercase_urn():
    """Set extension attribute with uppercase URN."""
    user = User[EnterpriseUser](user_name="john")
    path = Path(
        "URN:IETF:PARAMS:SCIM:SCHEMAS:EXTENSION:ENTERPRISE:2.0:USER:employeeNumber"
    )
    result = path.set(user, "12345")
    assert result is True
    assert user[EnterpriseUser].employee_number == "12345"


def test_set_multivalued_wraps_single_value():
    """Set wraps single value in list for multi-valued attributes."""
    user = User(user_name="john")
    path = Path("emails")
    email = Email(value="john@example.com")
    result = path.set(user, email)
    assert result is True
    assert user.emails == [email]


def test_set_invalid_attribute():
    """Set raises PathNotFoundException for invalid attribute."""
    user = User(user_name="john")
    path = Path("invalidAttribute")
    with pytest.raises(PathNotFoundException):
        path.set(user, "value")


def test_set_extension_complex_subattribute():
    """Set a sub-attribute on extension complex attribute."""
    user = User[EnterpriseUser](user_name="john")
    path = Path(
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:manager.value"
    )
    result = path.set(user, "mgr-456")
    assert result is True
    assert user[EnterpriseUser].manager.value == "mgr-456"


def test_set_invalid_first_part_in_complex_path():
    """Set raises PathNotFoundException when first part of complex path is invalid."""
    user = User(user_name="john")
    path = Path("invalidAttr.subField")
    with pytest.raises(PathNotFoundException):
        path.set(user, "value")


def test_set_main_schema_prefix_strips_correctly():
    """Set value with main schema prefix handles stripping."""
    user = User(user_name="john")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:displayName")
    result = path.set(user, "John Doe")
    assert result is True
    assert user.display_name == "John Doe"


def test_set_creates_intermediate_objects():
    """Set creates intermediate complex objects when needed."""
    user = User(user_name="john")
    assert user.name is None
    path = Path("name.givenName")
    result = path.set(user, "John")
    assert result is True
    assert user.name.given_name == "John"


def test_set_schema_only_path_merges_dict():
    """Set with schema-only path merges dict into resource."""
    user = User(user_name="john")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User")
    result = path.set(user, {"displayName": "Test"})
    assert result is True
    assert user.display_name == "Test"


def test_set_writes_a_subattribute_of_every_entry():
    """An unfiltered path designates the sub-attribute of each entry."""
    user = User(
        user_name="john",
        emails=[
            Email(value="john@example.com", type="work"),
            Email(value="j@example.org", type="home"),
        ],
    )
    assert Path("emails.value").set(user, "new@example.com") is True
    assert [email.value for email in user.emails] == [
        "new@example.com",
        "new@example.com",
    ]
    assert [email.type for email in user.emails] == ["work", "home"]


def test_set_leaves_an_unassigned_multivalued_attribute_alone():
    """Entries that do not exist have no sub-attribute to write to."""
    user = User(user_name="john")
    assert Path("emails.value").set(user, "john@example.com") is False
    assert user.emails is None


def test_set_reports_no_change_when_every_entry_already_holds_the_value():
    """Writing what the entries already carry changes nothing to report."""
    user = User(
        user_name="john",
        emails=[Email(value="john@example.com"), Email(value="john@example.com")],
    )
    assert Path("emails.value").set(user, "john@example.com") is False


def test_get_reads_a_subattribute_of_every_entry():
    """The sub-attributes come back in the order of the entries holding them."""
    user = User(
        user_name="john",
        emails=[
            Email(value="john@example.com", type="work"),
            Email(value="j@example.org"),
        ],
    )
    assert Path("emails.value").get(user) == ["john@example.com", "j@example.org"]
    assert Path("emails.type").get(user) == ["work", None]


def test_get_a_subattribute_no_entry_carries():
    """An entry carrying nothing still answers for itself, as a write would reach it."""
    user = User(
        user_name="john",
        emails=[Email(value="john@example.com"), Email(value="j@example.org")],
    )
    assert Path("emails.type").get(user) == [None, None]


def test_get_reads_a_single_entry_as_a_list():
    """Crossing a multi-valued attribute answers with a list however many entries it holds."""
    user = User(user_name="john", emails=[Email(value="john@example.com")])
    assert Path("emails.value").get(user) == ["john@example.com"]


def test_get_an_unassigned_multivalued_attribute():
    """An attribute holding no entry holds no sub-attribute either."""
    user = User(user_name="john")
    assert Path("emails.value").get(user) is None


def test_get_an_empty_multivalued_attribute():
    """An empty array is the unassigned state, per :rfc:`RFC7643 §2.5 <7643#section-2.5>`."""
    user = User(user_name="john", emails=[])
    assert Path("emails.value").get(user) is None


def test_get_a_subattribute_of_a_scalar_list():
    """A list of scalars holds no sub-attribute to read."""
    user = User(user_name="john")
    with pytest.raises(PathNotFoundException):
        Path("schemas.value").get(user)


def test_a_scalar_attribute_holds_no_subattribute():
    """A path may only descend into a complex attribute."""
    user = User(user_name="john", active=True)
    for expression in ("userName.foo", "active.foo"):
        with pytest.raises(PathNotFoundException):
            Path(expression).get(user)
        with pytest.raises(PathNotFoundException):
            Path(expression).set(user, "value")
        with pytest.raises(PathNotFoundException):
            Path(expression).delete(user)


def test_a_subattribute_of_a_scalar_attribute_is_tolerated_when_asked():
    """The refusal is swallowed like any other, so that a reader may stay lax."""
    user = User(user_name="john")
    assert Path("userName.foo").get(user, strict=False) is None


def test_an_unknown_subattribute_is_refused_however_the_resource_is_filled():
    """The segments are resolved against the model, not against the values.

    An attribute the model does not declare is named wrongly whatever the
    resource carries, so the answer may not depend on what it carries.
    """
    for user in (
        User(user_name="john", name=Name(family_name="Doe")),
        User(user_name="john"),
    ):
        with pytest.raises(PathNotFoundException):
            Path("name.nonexistent").get(user)


def test_a_qualified_path_reaches_nothing_on_a_sub_object():
    """A schema URN designates a resource or one of its extensions, nothing else."""
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:familyName")
    assert path.get(Name(family_name="Doe")) is None


def test_get_an_unknown_subattribute_of_a_multivalued_attribute():
    """A name the entries do not declare is refused, entries or not."""
    user = User(user_name="john", emails=[Email(value="john@example.com")])
    with pytest.raises(PathNotFoundException):
        Path("emails.unknownAttr").get(user)


def test_delete_removes_a_subattribute_from_every_entry():
    """The entries stay in place, stripped of the sub-attribute the path names."""
    user = User(
        user_name="john",
        emails=[
            Email(value="john@example.com", type="work"),
            Email(value="j@example.org", type="home"),
        ],
    )
    assert Path("emails.type").delete(user) is True
    assert [email.type for email in user.emails] == [None, None]
    assert [email.value for email in user.emails] == [
        "john@example.com",
        "j@example.org",
    ]


def test_delete_reports_no_change_when_no_entry_holds_the_subattribute():
    """Removing what no entry carries leaves the resource untouched."""
    user = User(
        user_name="john",
        emails=[Email(value="john@example.com"), Email(value="j@example.org")],
    )
    assert Path("emails.type").delete(user) is False


def test_delete_an_unassigned_multivalued_attribute():
    """An attribute holding no entry has nothing to remove."""
    user = User(user_name="john")
    assert Path("emails.value").delete(user) is False


def test_delete_a_value_of_a_singular_attribute():
    """Removing one value of a list makes no sense on an attribute holding one value."""
    user = User(user_name="john", display_name="John")
    assert Path("displayName").delete(user, "John") is False
    assert user.display_name == "John"


def test_getitem_reads_a_subattribute_of_every_entry():
    """Subscripting a resource resolves the path the same way :meth:`Path.get` does."""
    user = User(
        user_name="john",
        emails=[Email(value="john@example.com"), Email(value="j@example.org")],
    )
    assert user["emails.value"] == ["john@example.com", "j@example.org"]


def test_set_invalid_last_part_in_complex_path():
    """Set raises PathNotFoundException when last part of complex path is invalid."""
    user = User(user_name="john", name=Name(family_name="Doe"))
    path = Path("name.invalidField")
    with pytest.raises(PathNotFoundException):
        path.set(user, "value")


# --- Path.iter_paths() tests ---


def test_iter_paths_simple_attributes():
    """Iterate over simple attributes of a model."""
    paths = list(Path[User].iter_paths(include_subattributes=False))
    path_strings = [str(p) for p in paths]

    assert "userName" in path_strings
    assert "displayName" in path_strings
    assert "name" in path_strings
    assert "emails" in path_strings


def test_iter_paths_with_subattributes():
    """Iterate includes sub-attributes when enabled."""
    paths = list(Path[User].iter_paths(include_subattributes=True))
    path_strings = [str(p) for p in paths]

    assert "name" in path_strings
    assert "name.familyName" in path_strings
    assert "name.givenName" in path_strings
    assert "emails" in path_strings
    assert "emails.value" in path_strings
    assert "emails.type" in path_strings


def test_iter_paths_excludes_meta_id_schemas():
    """Iterate excludes meta, id, and schemas fields."""
    paths = list(Path[User].iter_paths())
    path_strings = [str(p) for p in paths]

    assert "meta" not in path_strings
    assert "id" not in path_strings
    assert "schemas" not in path_strings


def test_iter_paths_includes_extensions():
    """Iterate includes extension model attributes."""
    paths = list(Path[User[EnterpriseUser]].iter_paths(include_subattributes=False))
    path_strings = [str(p) for p in paths]

    assert "userName" in path_strings
    assert (
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
        in path_strings
    )
    assert (
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:department"
        in path_strings
    )


def test_iter_paths_excludes_extensions():
    """Iterate excludes extension attributes when include_extensions=False."""
    paths = list(
        Path[User[EnterpriseUser]].iter_paths(
            include_subattributes=False, include_extensions=False
        )
    )
    path_strings = [str(p) for p in paths]

    assert "userName" in path_strings
    assert not any("enterprise" in p.lower() for p in path_strings)


def test_iter_paths_returns_bound_paths():
    """Iterate returns paths bound to the model."""
    paths = list(Path[User[EnterpriseUser]].iter_paths(include_subattributes=False))

    user_name_path = next(p for p in paths if str(p) == "userName")
    assert user_name_path.resolve().target_model is User[EnterpriseUser]

    ext_path = next(
        p
        for p in paths
        if str(p)
        == "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
    )
    assert ext_path.resolve().target_model is EnterpriseUser


def test_iter_paths_without_extensions():
    """Iterate over model without extensions."""
    paths = list(Path[User].iter_paths(include_subattributes=False))
    path_strings = [str(p) for p in paths]

    assert "userName" in path_strings
    assert "displayName" in path_strings
    assert not any("enterprise" in p.lower() for p in path_strings)


def test_iter_paths_requires_bound_path():
    """Iterate raises TypeError if Path is not bound to a model."""
    with pytest.raises(TypeError, match="requires a Path bound to one model"):
        list(Path.iter_paths())


def test_iter_paths_spells_a_reference_sub_attribute_as_ref():
    """A reference is serialized under ``$ref``, the name a path has to spell."""
    group_paths = list(Path[Group].iter_paths())
    assert "members.$ref" in group_paths
    assert "members.ref" not in group_paths
    assert all(path.resolve() is not None for path in group_paths)

    user_paths = list(Path[User[EnterpriseUser]].iter_paths())
    assert "groups.$ref" in user_paths
    assert (
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:manager.$ref"
        in user_paths
    )


def test_a_path_binds_to_a_union_of_resource_types():
    """A root query carries a ``sortBy`` that no single resource type resolves."""
    assert Path[User | Group]("userName").models == (User, Group)
    assert Path[User]("userName").models == (User,)
    assert Path("userName").models == ()

    assert Path[User | Group] is Path[User | Group]
    assert Path[Union[User, Group]] is Path[User | Group]  # noqa: UP007
    assert Path[User | Group].__name__ == "Path[User, Group]"


def test_a_union_path_resolves_against_the_first_type_declaring_it():
    assert Path[User | Group]("userName").resolve().target_model is User
    assert Path[User | Group]("userName").resolve().target_field_name == "user_name"
    assert Path[User | Group]("members").resolve().target_model is Group
    assert Path[User | Group]("members").resolve().target_field_name == "members"

    assert (
        Path[User | Group]("displayName").resolve().urn
        == "urn:ietf:params:scim:schemas:core:2.0:User:displayName"
    )
    assert (
        Path[User | Group]("members.$ref").resolve().urn
        == "urn:ietf:params:scim:schemas:core:2.0:Group:members.$ref"
    )

    schema_only = Path[User | Group]("urn:ietf:params:scim:schemas:core:2.0:Group")
    assert schema_only.model is Group
    assert schema_only.resolve() is None


def test_a_union_path_answers_none_for_an_attribute_no_type_declares():
    path = Path[User | Group]("nonexistent")
    assert path.model is None
    assert path.resolve() is None


def test_a_union_path_reads_an_attribute_the_resource_declares():
    path = Path[User | Group]("displayName")
    assert path.get(User(user_name="bjensen", display_name="Babs")) == "Babs"
    assert path.get(Group(display_name="admins")) == "admins"


def test_a_union_path_reading_an_attribute_the_resource_lacks():
    """Reading is explicit, where a query would leave the resource out."""
    path = Path[User | Group]("userName")
    group = Group(display_name="admins")

    with pytest.raises(PathNotFoundException, match="userName"):
        path.get(group)

    assert path.get(group, strict=False) is None


def test_iterating_the_paths_of_a_union_takes_one_resource_type_at_a_time():
    with pytest.raises(TypeError, match="requires a Path bound to one model"):
        list(Path[User | Group].iter_paths())


# --- Path.set() with is_add=True tests ---


def test_set_add_to_empty_list():
    """Add a value to an empty multi-valued attribute."""
    user = User(user_name="john")
    email = Email(value="john@example.com")
    path = Path("emails")
    result = path.set(user, email, is_add=True)
    assert result is True
    assert user.emails == [email]


def test_set_add_to_existing_list():
    """Add a value to an existing multi-valued attribute."""
    email1 = Email(value="john@example.com")
    user = User(user_name="john", emails=[email1])
    email2 = Email(value="john@work.com")
    path = Path("emails")
    result = path.set(user, email2, is_add=True)
    assert result is True
    assert len(user.emails) == 2
    assert email1 in user.emails
    assert email2 in user.emails


def test_set_add_duplicate_not_added():
    """Adding a duplicate value returns False."""
    email = Email(value="john@example.com")
    user = User(user_name="john", emails=[email])
    path = Path("emails")
    result = path.set(user, Email(value="john@example.com"), is_add=True)
    assert result is False
    assert len(user.emails) == 1


def test_set_add_multiple_values():
    """Add multiple values at once."""
    user = User(user_name="john")
    emails = [Email(value="a@example.com"), Email(value="b@example.com")]
    path = Path("emails")
    result = path.set(user, emails, is_add=True)
    assert result is True
    assert len(user.emails) == 2


def test_set_add_extension_attribute():
    """Add value to extension attribute with is_add (non-list, behaves like replace)."""
    user = User[EnterpriseUser](user_name="john")
    path = Path(
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
    )
    result = path.set(user, "12345", is_add=True)
    assert result is True
    assert user[EnterpriseUser].employee_number == "12345"


# --- Path.delete() tests ---


def test_delete_simple_attribute():
    """Delete a simple attribute value."""
    user = User(user_name="john", display_name="John Doe")
    path = Path("displayName")
    result = path.delete(user)
    assert result is True
    assert user.display_name is None


def test_delete_attribute_already_none():
    """Delete returns False when attribute is already None."""
    user = User(user_name="john")
    path = Path("displayName")
    result = path.delete(user)
    assert result is False


def test_delete_from_list_specific_value():
    """Delete a specific value from a multi-valued attribute."""
    email1 = Email(value="john@example.com")
    email2 = Email(value="john@work.com")
    user = User(user_name="john", emails=[email1, email2])
    path = Path("emails")
    result = path.delete(user, Email(value="john@example.com"))
    assert result is True
    assert len(user.emails) == 1
    assert user.emails[0].value == "john@work.com"


def test_delete_from_list_value_not_found():
    """Delete returns False when value not in list."""
    email = Email(value="john@example.com")
    user = User(user_name="john", emails=[email])
    path = Path("emails")
    result = path.delete(user, Email(value="other@example.com"))
    assert result is False
    assert len(user.emails) == 1


def test_delete_last_item_from_list():
    """Delete last item from list sets attribute to None."""
    email = Email(value="john@example.com")
    user = User(user_name="john", emails=[email])
    path = Path("emails")
    result = path.delete(user, email)
    assert result is True
    assert user.emails is None


def test_delete_extension_attribute():
    """Delete an extension attribute."""
    user = User[EnterpriseUser](user_name="john")
    user[EnterpriseUser] = EnterpriseUser(employee_number="12345")
    path = Path(
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
    )
    result = path.delete(user)
    assert result is True
    assert user[EnterpriseUser].employee_number is None


def test_delete_extension_root():
    """Delete entire extension."""
    user = User[EnterpriseUser](user_name="john")
    user[EnterpriseUser] = EnterpriseUser(employee_number="12345")
    path = Path("urn:ietf:params:scim:schemas:extension:enterprise:2.0:User")
    result = path.delete(user)
    assert result is True
    assert user[EnterpriseUser] is None


def test_delete_extension_attribute_uppercase_urn():
    """Delete extension attribute with uppercase URN."""
    user = User[EnterpriseUser](user_name="john")
    user[EnterpriseUser] = EnterpriseUser(employee_number="12345")
    path = Path(
        "URN:IETF:PARAMS:SCIM:SCHEMAS:EXTENSION:ENTERPRISE:2.0:USER:employeeNumber"
    )
    result = path.delete(user)
    assert result is True
    assert user[EnterpriseUser].employee_number is None


def test_delete_complex_subattribute():
    """Delete a sub-attribute of a complex attribute."""
    user = User(user_name="john", name=Name(family_name="Doe", given_name="John"))
    path = Path("name.familyName")
    result = path.delete(user)
    assert result is True
    assert user.name.family_name is None
    assert user.name.given_name == "John"


def test_delete_invalid_path():
    """Delete raises PathNotFoundException for invalid path."""
    user = User(user_name="john")
    path = Path("invalidAttribute")
    with pytest.raises(PathNotFoundException):
        path.delete(user)


# --- Path component properties (schema, attr, parts) tests ---


def test_schema_simple_path():
    """Simple path has no schema."""
    path = Path("userName")
    assert path.schema is None


def test_schema_dotted_path():
    """Dotted path without URN has no schema."""
    path = Path("name.familyName")
    assert path.schema is None


def test_schema_urn_path():
    """URN path returns schema portion."""
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:userName")
    assert path.schema == "urn:ietf:params:scim:schemas:core:2.0:User"


def test_schema_extension_path():
    """Extension path returns extension schema."""
    path = Path(
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
    )
    assert path.schema == "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"


def test_schema_schema_only_path():
    """Schema-only path returns the full schema."""
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User")
    assert path.schema == "urn:ietf:params:scim:schemas:core:2.0"


def test_attr_simple_path():
    """Simple path attr is the path itself."""
    path = Path("userName")
    assert path.attr == "userName"


def test_attr_dotted_path():
    """Dotted path attr is the full dotted path."""
    path = Path("name.familyName")
    assert path.attr == "name.familyName"


def test_attr_urn_path():
    """URN path attr is the attribute after the schema."""
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:userName")
    assert path.attr == "userName"


def test_attr_urn_dotted_path():
    """URN path with dotted attribute."""
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:name.familyName")
    assert path.attr == "name.familyName"


def test_attr_schema_only_path():
    """A schema-only path reads as the last name of its own URN.

    Nothing tells one from a qualified path, the URN of a schema being itself a
    colon-separated name, and only :attr:`~scim2_models.Path.model` tells the
    schema from the attribute.
    """
    path = Path[User]("urn:ietf:params:scim:schemas:core:2.0:User")
    assert path.attr == "User"
    assert path.model is User


def test_attr_empty_path():
    """Empty path has empty attr."""
    path = Path("")
    assert path.attr == ""


def test_parts_simple_path():
    """Simple path has single part."""
    path = Path("userName")
    assert path.parts == ("userName",)


def test_parts_dotted_path():
    """Dotted path splits into parts."""
    path = Path("name.familyName")
    assert path.parts == ("name", "familyName")


def test_parts_urn_path():
    """URN path parts are from attr portion only."""
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:userName")
    assert path.parts == ("userName",)


def test_parts_urn_dotted_path():
    """URN path with dotted attribute splits correctly."""
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:name.familyName")
    assert path.parts == ("name", "familyName")


def test_parts_empty_path():
    """Empty path has no parts."""
    path = Path("")
    assert path.parts == ()


def test_parts_rejects_more_than_one_sub_attribute():
    """A path cannot nest beyond a single sub-attribute.

    The ``attrPath`` ABNF rule reads ``*1subAttr``, and SCIM defines no nested
    complex attributes.
    """
    with pytest.raises(InvalidPathException):
        Path("a.b.c.d")


def test_parts_value_filter_is_not_a_segment():
    """A value selection does not appear in the path segments."""
    path = Path('emails[type eq "work"].value')
    assert path.parts == ("emails", "value")


# --- Bound path resolution edge cases ---


def test_a_bare_extension_urn_designates_the_extension():
    """The path names the extension itself, so it resolves to no attribute."""
    path = Path[User[EnterpriseUser]](
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
    )
    assert path.model is EnterpriseUser
    assert path.resolve() is None


def test_an_unknown_extension_urn_designates_nothing():
    path = Path[User[EnterpriseUser]](
        "urn:ietf:params:scim:schemas:extension:unknown:2.0:User:field"
    )
    assert path.model is None
    assert path.resolve() is None


def test_the_root_of_a_complex_attribute_designates_it():
    """A complex attribute is a model too, and its root names it."""
    assert Path[Name]("").model is Name
    assert Path[Name]("").resolve() is None


def test_get_extension_attribute_when_extension_is_none():
    """Get returns None when extension object doesn't exist."""
    user = User[EnterpriseUser](user_name="john")
    path = Path(
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
    )
    assert path.get(user) is None


def test_get_unknown_extension_raises():
    """Get raises InvalidPathException for unknown extension URN."""
    user = User[EnterpriseUser](user_name="john")
    path = Path("urn:ietf:params:scim:schemas:extension:unknown:2.0:User:field")
    with pytest.raises(InvalidPathException):
        path.get(user)


def test_get_strict_false_returns_none_on_invalid_path():
    """Get with strict=False returns None instead of raising."""
    user = User(user_name="john")
    path = Path("invalidAttribute")
    assert path.get(user, strict=False) is None


def test_get_urn_on_extension_instance():
    """Get with URN path on Extension instance (not Resource)."""
    ext = EnterpriseUser(employee_number="12345")
    path = Path(
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
    )
    assert path.get(ext) == "12345"


def test_get_mismatched_urn_on_extension_instance():
    """Get with mismatched URN on Extension returns None."""
    ext = EnterpriseUser(employee_number="12345")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:userName")
    assert path.get(ext) is None


# --- set() edge cases ---


def test_reading_an_unset_extension_does_not_bring_it_into_being():
    """Only a write instantiates an extension that carries no value.

    Reaching through one to read or to remove leaves the resource as it was,
    where instantiating it would add its schema to a dump of the assigned
    attributes and answer a resource the peer never sent.
    """
    path = Path[User[EnterpriseUser]](
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
    )

    for read in (Path.get, Path.delete):
        user = User[EnterpriseUser](user_name="bjensen")
        assert read(path, user) in (None, False)
        assert user[EnterpriseUser] is None

    written = User[EnterpriseUser](user_name="bjensen")
    assert path.set(written, "701984")
    assert written[EnterpriseUser].employee_number == "701984"


@pytest.mark.parametrize("attribute", ["invalidAttribute", "manager.invalidField"])
def test_a_refused_write_does_not_bring_an_unset_extension_into_being(attribute):
    """A write refused for an unknown attribute leaves the extension unset.

    The extension used to be instantiated before the attribute was looked up,
    so a refused write left its schema on a resource it did not change.
    """
    user = User[EnterpriseUser](user_name="bjensen")
    path = Path(
        f"urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:{attribute}"
    )

    with pytest.raises(PathNotFoundException):
        path.set(user, "x")
    assert user[EnterpriseUser] is None


def test_set_explicit_schema_path_with_non_dict_raises():
    """Set with explicit schema path and non-dict value raises InvalidPathException."""
    user = User(user_name="john")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User")
    with pytest.raises(InvalidPathException):
        path.set(user, "not a dict")


def test_set_schema_path_with_all_invalid_fields():
    """Set with schema path where all fields are invalid returns False."""
    user = User(user_name="john")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User")
    result = path.set(user, {"invalidField1": "a", "invalidField2": "b"})
    assert result is False


def test_set_schema_path_with_unchanged_value():
    """Set with schema path where value equals existing returns False."""
    user = User(user_name="john", display_name="John")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User")
    result = path.set(user, {"displayName": "John"})
    assert result is False


def test_set_strict_false_returns_false_on_invalid_path():
    """Set with strict=False returns False instead of raising."""
    user = User(user_name="john")
    path = Path("invalidAttribute")
    result = path.set(user, "value", strict=False)
    assert result is False


def test_set_add_list_all_duplicates():
    """Set with is_add=True returns False when all list values are duplicates."""
    email = Email(value="john@example.com")
    user = User(user_name="john", emails=[email])
    path = Path("emails")
    result = path.set(
        user,
        [Email(value="john@example.com")],
        is_add=True,
    )
    assert result is False
    assert len(user.emails) == 1


def test_set_unchanged_value():
    """Set returns False when new value equals existing value."""
    user = User(user_name="john", display_name="John Doe")
    path = Path("displayName")
    result = path.set(user, "John Doe")
    assert result is False


# --- delete() edge cases ---


def test_delete_strict_false_returns_false_on_invalid_path():
    """Delete with strict=False returns False instead of raising."""
    user = User(user_name="john")
    path = Path("invalidAttribute")
    result = path.delete(user, strict=False)
    assert result is False


def test_delete_from_non_list_with_value():
    """Delete with value parameter on non-list attribute returns False."""
    user = User(user_name="john", display_name="John Doe")
    path = Path("displayName")
    result = path.delete(user, "John Doe")
    assert result is False
    assert user.display_name == "John Doe"


def test_delete_extension_already_none():
    """Delete extension that is already None returns False."""
    user = User[EnterpriseUser](user_name="john")
    path = Path("urn:ietf:params:scim:schemas:extension:enterprise:2.0:User")
    result = path.delete(user)
    assert result is False


def test_get_schema_only_path_returns_resource():
    """Get with schema-only path returns the resource itself."""
    user = User(user_name="john", display_name="John")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User")
    result = path.get(user)
    assert result is user


def test_get_empty_path_returns_resource():
    """The resource root designates the resource itself."""
    user = User(user_name="john", display_name="John")
    assert Path("").get(user) is user


def test_set_on_extension_with_mismatched_urn():
    """Set on Extension instance with mismatched URN returns False."""
    ext = EnterpriseUser(employee_number="12345")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:userName")
    result = path.set(ext, "newValue")
    assert result is False


def test_set_empty_path_non_dict_value():
    """Set with empty path and non-dict value returns False."""
    user = User(user_name="john")
    path = Path("")
    result = path.set(user, "not a dict")
    assert result is False


def test_set_a_subattribute_of_an_untyped_attribute():
    """An attribute declared without a type holds no sub-attribute to write to."""

    class TestResource(User):
        untyped: Any = None

    resource = TestResource(user_name="john")
    with pytest.raises(PathNotFoundException):
        Path("untyped.sub").set(resource, "value")


def test_delete_on_extension_with_mismatched_urn():
    """Delete on Extension instance with mismatched URN returns False."""
    ext = EnterpriseUser(employee_number="12345")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:userName")
    result = path.delete(ext)
    assert result is False


def test_delete_schema_only_path_raises():
    """Delete with schema-only path raises InvalidPathException."""
    user = User(user_name="john")
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User")
    with pytest.raises(InvalidPathException):
        path.delete(user)


def test_delete_empty_path_raises():
    """The resource root names no attribute to unassign."""
    user = User(user_name="john")
    with pytest.raises(InvalidPathException):
        Path("").delete(user)
    assert user.user_name == "john"


def test_delete_dotted_path_intermediate_none():
    """Delete returns False when intermediate object in path is None."""
    user = User(user_name="john")
    assert user.name is None
    path = Path("name.familyName")
    result = path.delete(user)
    assert result is False


def test_model_extension_bound_with_mismatched_urn():
    """A path bound to an extension designates nothing under a foreign URN."""
    path = Path[EnterpriseUser]("urn:ietf:params:scim:schemas:core:2.0:User:userName")
    assert path.model is None
    assert path.resolve() is None


def test_iter_paths_on_extension():
    """Iterate paths on an Extension model (not a Resource)."""
    paths = list(Path[EnterpriseUser].iter_paths(include_subattributes=False))
    path_strings = [str(p) for p in paths]

    assert (
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:employeeNumber"
        in path_strings
    )
    assert (
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:department"
        in path_strings
    )


# --- What the binding of a path reports ---


def test_the_binding_reports_the_python_type_of_the_attribute():
    """A multi-valued attribute reports the type of its entries."""
    assert Path[User]("userName").resolve().target_type is str
    assert Path[User]("name").resolve().target_type is Name
    assert Path[User]("emails").resolve().target_type is Email
    assert Path[User]("name.familyName").resolve().target_type is str


def test_the_binding_answers_the_annotations_of_the_attribute():
    """A sub-attribute answers for itself, not for the attribute holding it."""
    resolved = Path[User]("userName").resolve()
    assert resolved.get_annotation(Required) is Required.true
    assert resolved.get_annotation(Mutability) is Mutability.read_write

    nested = Path[User]("name.familyName").resolve()
    assert nested.get_annotation(Mutability) is Mutability.read_write


# --- iter_paths() with filters tests ---


def test_iter_paths_filter_by_required():
    """iter_paths with required filter only yields matching paths."""
    paths = list(
        Path[User].iter_paths(include_subattributes=False, required=[Required.true])
    )
    path_strings = [str(p) for p in paths]

    assert "userName" in path_strings
    for path in paths:
        assert path.resolve().get_annotation(Required) == Required.true


def test_iter_paths_filter_by_mutability():
    """iter_paths with mutability filter only yields matching paths."""
    paths = list(
        Path[User].iter_paths(
            include_subattributes=False, mutability=[Mutability.read_only]
        )
    )

    for path in paths:
        assert path.resolve().get_annotation(Mutability) == Mutability.read_only


def test_iter_paths_filter_by_required_and_mutability():
    """iter_paths with both filters applies both."""
    paths = list(
        Path[User].iter_paths(
            include_subattributes=False,
            required=[Required.true],
            mutability=[Mutability.read_write],
        )
    )

    for path in paths:
        assert path.resolve().get_annotation(Required) == Required.true
        assert path.resolve().get_annotation(Mutability) == Mutability.read_write


def test_iter_paths_filter_includes_subattributes():
    """iter_paths filters are applied to subattributes too."""
    paths = list(
        Path[User].iter_paths(include_subattributes=True, required=[Required.true])
    )

    for path in paths:
        assert path.resolve().get_annotation(Required) == Required.true


def test_iter_paths_filter_no_match():
    """iter_paths with filter that matches nothing yields empty."""
    paths = list(
        Path[User].iter_paths(
            include_subattributes=False,
            required=[Required.true],
            mutability=[Mutability.immutable],
        )
    )
    assert "userName" not in [str(p) for p in paths]


def test_iter_paths_filter_excludes_subattributes():
    """iter_paths filters exclude non-matching subattributes."""
    paths_with_filter = list(
        Path[User].iter_paths(
            include_subattributes=True,
            required=[Required.true],
        )
    )
    paths_without_filter = list(Path[User].iter_paths(include_subattributes=True))
    assert len(paths_with_filter) < len(paths_without_filter)

    for path in paths_with_filter:
        assert path.resolve().get_annotation(Required) == Required.true


def test_iter_paths_filter_skips_non_matching_subattributes():
    """iter_paths skips subattributes that don't match the filter.

    Group.members has read_write mutability but its subattributes have
    immutable (value, ref, type) or read_only (display) mutability.
    When filtering by read_write, members is yielded but fewer subattributes.
    """
    paths_with_filter = list(
        Path[Group].iter_paths(
            include_subattributes=True,
            mutability=[Mutability.read_write],
        )
    )
    paths_no_filter = list(Path[Group].iter_paths(include_subattributes=True))
    path_strings = [str(p) for p in paths_with_filter]

    assert "members" in path_strings
    assert len(paths_with_filter) < len(paths_no_filter)


def test_iter_paths_filter_by_uniqueness():
    """iter_paths with uniqueness filter only yields matching paths."""
    paths = list(
        Path[User].iter_paths(
            include_subattributes=False, uniqueness=[Uniqueness.server]
        )
    )
    path_strings = [str(p) for p in paths]

    assert "userName" in path_strings
    for path in paths:
        assert path.resolve().get_annotation(Uniqueness) == Uniqueness.server


def test_iter_paths_filter_by_returned():
    """iter_paths with returned filter only yields matching paths."""
    paths = list(
        Path[User].iter_paths(include_subattributes=False, returned=[Returned.never])
    )
    path_strings = [str(p) for p in paths]

    assert "password" in path_strings
    for path in paths:
        assert path.resolve().get_annotation(Returned) == Returned.never


def test_iter_paths_filter_by_case_exact():
    """iter_paths with case_exact filter only yields matching paths."""
    paths = list(
        Path[User].iter_paths(include_subattributes=False, case_exact=[CaseExact.true])
    )
    path_strings = [str(p) for p in paths]

    assert "externalId" in path_strings
    for path in paths:
        assert path.resolve().get_annotation(CaseExact) == CaseExact.true


def test_iter_paths_filter_by_target_type_reaches_sub_attributes_and_extensions():
    """The target_type filter looks inside complex attributes and extensions."""
    paths = list(Path[User[EnterpriseUser]].iter_paths(target_type=[Reference]))

    assert [str(p) for p in paths] == [
        "profileUrl",
        "photos.value",
        "groups.$ref",
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:manager.$ref",
    ]


def test_iter_paths_filter_by_target_type_without_subattributes():
    """Without sub-attributes, only top-level attributes of the type are yielded."""
    paths = list(
        Path[User[EnterpriseUser]].iter_paths(
            include_subattributes=False, target_type=[Reference]
        )
    )

    assert [str(p) for p in paths] == ["profileUrl"]


def test_iter_paths_filter_by_target_type_matches_parameterized_references():
    """Reference["User"] and the like are generated subclasses of Reference."""
    paths = list(Path[Group].iter_paths(target_type=[Reference]))

    assert [str(p) for p in paths] == ["members.$ref"]
    assert paths[0].resolve().target_type.__reference_types__ == ("User", "Group")


def test_iter_paths_filter_by_target_type_unwraps_annotated_types():
    """Binary attributes declared as Base64Bytes match bytes."""
    paths = list(Path[User].iter_paths(target_type=[bytes]))

    assert [str(p) for p in paths] == ["x509Certificates.value"]


def test_iter_paths_filter_by_several_target_types():
    """A path is yielded when its value matches any of the given types."""
    paths = list(Path[Group].iter_paths(target_type=[Reference, bytes]))
    path_strings = [str(p) for p in Path[User].iter_paths(target_type=[bytes, bool])]

    assert [str(p) for p in paths] == ["members.$ref"]
    assert "active" in path_strings
    assert "emails.primary" in path_strings
    assert "x509Certificates.value" in path_strings


def test_iter_paths_filter_by_target_type_combines_with_other_filters():
    """The target_type filter applies on top of the annotation filters."""
    paths = list(
        Path[User].iter_paths(
            target_type=[Reference], mutability=[Mutability.read_only]
        )
    )

    assert [str(p) for p in paths] == ["groups.$ref"]


def test_iter_paths_filter_by_target_type_on_models_built_from_schemas(load_sample):
    """Models built from Schema resources expose their references too."""
    user_model = Resource.from_schema(
        Schema.model_validate(load_sample("rfc7643-8.7.1-schema-user.json"))
    )
    enterprise_model = Extension.from_schema(
        Schema.model_validate(load_sample("rfc7643-8.7.1-schema-enterprise_user.json"))
    )
    group_model = Resource.from_schema(
        Schema.model_validate(load_sample("rfc7643-8.7.1-schema-group.json"))
    )

    user_paths = Path[user_model[enterprise_model]].iter_paths(target_type=[Reference])
    group_paths = Path[group_model].iter_paths(target_type=[Reference])

    assert [str(p) for p in user_paths] == [
        "profileUrl",
        "photos.value",
        "groups.$ref",
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:manager.$ref",
    ]
    assert [str(p) for p in group_paths] == ["members.$ref"]


def test_path_init_with_path_object():
    """Path can be initialized with another Path object."""
    original = Path("userName")
    copy = Path(original)
    assert str(copy) == "userName"
    assert copy == original


def test_a_path_is_a_string():
    """A path goes wherever a string does, and the string operators leave it.

    Deriving one no longer builds a path out of the result, so an operation
    whose outcome is no longer a valid path does not fail on the way out.
    """
    path = Path("urn:ietf:params:scim:schemas:core:2.0:User:userName")
    assert isinstance(path, str)
    assert path == "urn:ietf:params:scim:schemas:core:2.0:User:userName"
    assert path.rsplit(":", 1) == [
        "urn:ietf:params:scim:schemas:core:2.0:User",
        "userName",
    ]
    assert type(path.lower()) is str


def test_path_json_schema_generation():
    """Test that models with Path fields can generate JSON Schema."""

    class ModelWithPath(BaseModel):
        path: Path[User] | None = None

    schema = ModelWithPath.model_json_schema()
    assert schema["type"] == "object"
    assert "path" in schema["properties"]


def test_a_schema_urn_carries_an_attribute_behind_a_colon():
    """``…:2.0:UserId`` is not the ``Id`` attribute of ``…:2.0:User``.

    Recognised on its prefix alone, a schema would lend its attributes to every
    URN that merely starts like it.
    """
    assert (
        Path[User]("urn:ietf:params:scim:schemas:core:2.0:User:id")
        .resolve()
        .target_field_name
        == "id"
    )
    assert Path[User]("urn:ietf:params:scim:schemas:core:2.0:UserId").resolve() is None


def test_an_extension_urn_carries_an_attribute_behind_a_colon():
    """The URN of a declared extension answers to the same rule."""
    enterprise = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
    user = User[EnterpriseUser](user_name="bjensen")
    user[EnterpriseUser] = EnterpriseUser(employee_number="701984")
    bound = Path[User[EnterpriseUser]]

    assert bound(f"{enterprise}:employeeNumber").get(user) == "701984"
    with pytest.raises(InvalidPathException):
        bound(f"{enterprise}EmployeeNumber").get(user)


def test_resolving_a_path_binds_it_to_the_attribute_it_designates():
    resolved = Path[User]("name.familyName").resolve()
    assert isinstance(resolved, AttributeBinding)
    assert resolved.model is User
    assert resolved.field_name == "name"
    assert resolved.sub_field_name == "family_name"
    assert resolved.target_model is Name
    assert resolved.target_field_name == "family_name"


def test_a_path_designating_a_model_rather_than_an_attribute_resolves_to_nothing():
    """The resource root and a bare schema URN both name a model, an attribute path none."""
    assert Path[User]("").resolve() is None
    assert Path[User]("").model is User

    extension_urn = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
    schema_only = Path[User[EnterpriseUser]](extension_urn)
    assert schema_only.resolve() is None
    assert schema_only.model is EnterpriseUser

    assert Path[User]("userName").model is None
    assert Path[User]("name.familyName").model is None


def test_a_union_path_resolves_against_the_model_passed():
    """A transpiler working on one type of a union needs the attribute of that type."""
    path = Path[User | Group]("displayName")
    assert path.resolve(Group).model is Group
    assert (
        path.resolve(Group).urn
        == "urn:ietf:params:scim:schemas:core:2.0:Group:displayName"
    )
    assert Path[User | Group]("userName").resolve(Group) is None


def test_an_unbound_path_resolves_against_the_model_passed():
    """A path parsed without a model can still be resolved once the type is known."""
    resolved = Path("name.familyName").resolve(User)
    assert resolved.model is User
    assert resolved.sub_field_name == "family_name"


def test_a_path_designating_the_model_passed_resolves_to_nothing():
    """The resource root and a schema URN stay models whichever type they are resolved on."""
    assert Path("").resolve(User) is None
    extension_urn = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
    assert Path(extension_urn).resolve(User[EnterpriseUser]) is None


def test_an_unbound_or_unknown_path_resolves_to_nothing():
    assert Path("userName").resolve() is None
    assert Path[User]("nonexistent").resolve() is None
    assert Path("").model is None
    assert Path("userName").model is None


def test_a_path_bound_to_a_complex_attribute_resolves_its_sub_attributes():
    """A complex attribute is a model too, though it carries no schema."""
    resolved = Path[Name]("familyName").resolve()
    assert resolved.target_model is Name
    assert resolved.target_field_name == "family_name"
    assert resolved.target_type is str
    assert resolved.get_annotation(Mutability) is Mutability.read_write


def test_the_type_of_an_annotated_attribute_is_unwrapped():
    """A ``binary`` attribute declared as Base64Bytes reports bytes."""
    assert Path[User]("x509Certificates.value").resolve().target_type is bytes


def test_a_sub_attribute_of_a_multivalued_attribute_is_not_multivalued():
    """``emails`` holds several values, ``emails.value`` designates one per entry."""
    assert Path[User]("emails").resolve().target_is_multivalued is True
    assert Path[User]("emails.value").resolve().target_is_multivalued is False
    assert Path[User]("userName").resolve().target_is_multivalued is False
    assert Path[User]("name.familyName").resolve().target_is_multivalued is False


@pytest.mark.parametrize(
    "model",
    [
        pytest.param(User, id="User"),
        pytest.param(User[EnterpriseUser], id="User with an extension"),
        pytest.param(Group, id="Group"),
    ],
)
def test_every_enumerated_path_resolves_or_names_a_schema(model):
    """Every path ``iter_paths`` yields designates an attribute or a schema.

    This covers the full attribute surface of a resource and its extensions at
    once, and breaks if the enumeration and the resolution stop agreeing.
    """
    paths = list(Path[model].iter_paths())
    assert paths

    for path in paths:
        resolved = path.resolve()
        if resolved is None:
            assert path.model is not None
            continue

        assert path.model is None
        assert resolved.target_field_name in resolved.target_model.model_fields
        assert resolved.target_type is not None
        assert resolved.target_is_multivalued is not None
        assert resolved.urn.endswith(path.attr)


def test_delete_from_list_a_value_described_by_a_mapping():
    """A mapping describes the entry to remove as well as a model does."""
    user = User(
        user_name="john",
        emails=[Email(value="john@example.com"), Email(value="john@work.com")],
    )
    assert Path("emails").delete(user, {"value": "john@example.com"}) is True
    assert [email.value for email in user.emails] == ["john@work.com"]


def test_iter_paths_returns_the_same_paths_on_repeated_calls():
    """A second identical call yields the paths computed by the first one."""
    first = list(Path[Group].iter_paths(target_type=[Reference]))
    second = list(Path[Group].iter_paths(target_type=[Reference]))
    assert first == second == ["members.$ref"]
    assert all(a is b for a, b in zip(first, second, strict=True))


def test_iter_paths_keeps_results_of_different_filters_apart():
    """Calls with different filters on one model do not share their paths."""
    references = list(Path[Group].iter_paths(target_type=[Reference]))
    read_write = list(Path[Group].iter_paths(mutability=[Mutability.read_write]))
    every_path = list(Path[Group].iter_paths())
    assert references == ["members.$ref"]
    assert read_write == ["externalId", "displayName", "members", "members.display"]
    assert "displayName" in every_path
    assert list(Path[Group].iter_paths(include_subattributes=False)) == [
        path for path in every_path if "." not in path
    ]


def test_iter_paths_keeps_results_of_different_models_apart():
    """A resource and the same resource with an extension do not share their paths."""
    plain = list(Path[User].iter_paths(target_type=[Reference]))
    extended = list(Path[User[EnterpriseUser]].iter_paths(target_type=[Reference]))
    assert (
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:manager.$ref"
        in extended
    )
    assert not any(path.startswith("urn:") for path in plain)


def test_comparable_lowercases_a_case_insensitive_string():
    """A case-insensitive string is compared without its case."""
    binding = Path[User]("userName").resolve()
    assert binding.comparable("BJensen") == "bjensen"


def test_comparable_keeps_the_case_of_a_case_exact_string():
    """A case-exact string keeps its case."""
    binding = Path[User]("externalId").resolve()
    assert binding.comparable("BJensen") == "BJensen"


@pytest.mark.parametrize("attribute", ["userName", "externalId"])
def test_comparable_gives_composed_and_decomposed_strings_the_same_form(attribute):
    """Strings are normalized to NFC, whatever their case sensitivity."""
    binding = Path[User](attribute).resolve()
    assert binding.comparable("Jos\u00e9") == binding.comparable("Jose\u0301")


def test_comparable_leaves_other_values_unchanged():
    """Only strings have a comparison form of their own."""
    binding = Path[User]("active").resolve()
    assert binding.comparable(True) is True


def test_set_add_list_repeating_a_value():
    """A value repeated in the added list is only added once."""
    group = Group(display_name="Guides", members=[{"value": "1"}])

    assert Path("members").set(
        group, [{"value": "2"}, {"value": "2"}, {"value": "1"}], is_add=True
    )
    assert [member.value for member in group.members] == ["1", "2"]


def test_set_add_list_repeating_an_unhashable_value():
    """A repeated value is only added once, even when it cannot be hashed."""

    class Tag(ComplexAttribute):
        value: Any | None = None

    class Tagged(Resource[Any]):
        __schema__ = URN("urn:example:2.0:Tagged")
        tags: list[Tag] | None = None

    tagged = Tagged(tags=[{"value": ["a"]}])

    assert Path("tags").set(
        tagged, [{"value": ["b"]}, {"value": ["b"]}, {"value": ["a"]}], is_add=True
    )
    assert [tag.value for tag in tagged.tags] == [["a"], ["b"]]
