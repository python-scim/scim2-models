Define custom SCIM models
=========================

Use this guide when a service exposes a SCIM resource or extension that is not part of the
standard models. It assumes familiarity with :doc:`../overview`.

Define a resource
-----------------

Subclass :class:`~scim2_models.Resource`, set its schema URN, and declare optional fields using
Python names. scim2-models serializes them with SCIM's camel-case names:

.. doctest::

   >>> from scim2_models import Resource, URN
   >>> class Pet(Resource):
   ...     __schema__ = URN("urn:example:schemas:Pet")
   ...     name: str | None = None
   ...
   >>> Pet(name="Mochi").model_dump()["name"]
   'Mochi'

Use :class:`~scim2_models.ComplexAttribute` for an attribute with sub-attributes. Declare fields
as optional because SCIM can omit an attribute in a valid request or response.

.. doctest::

   >>> from scim2_models import ComplexAttribute
   >>> class PetDetails(ComplexAttribute):
   ...     color: str | None = None
   ...     weight_kg: float | None = None
   ...
   >>> class Pet(Resource):
   ...     __schema__ = URN("urn:example:schemas:Pet")
   ...     name: str | None = None
   ...     details: PetDetails | None = None
   ...
   >>> pet = Pet(name="Mochi", details={"color": "ginger", "weightKg": 4.2})
   >>> pet.details.weight_kg
   4.2
   >>> pet.model_dump()["details"]
   {'color': 'ginger', 'weightKg': 4.2}

Name an attribute
-----------------

A field named in Python takes the camel-case spelling of its name as its SCIM attribute name:
``weight_kg`` becomes ``weightKg``. Reading a payload goes the other way, and
:rfc:`RFC7643 §2.1 <7643#section-2.1>` makes attribute names case-insensitive, so ``weightKg``,
``weightkg`` and ``WEIGHTKG`` all reach ``weight_kg``. Nothing else is folded: the ABNF of that
section makes ``$``, ``-`` and ``_`` part of a name, so ``weight-kg`` is another attribute
altogether, refused as an unknown one. See :doc:`tolerate-a-nonconformant-peer` to accept what a peer
spells its own way.

When the attribute name is not what camel-casing a Python name yields, declare it with a
``serialization_alias``:

.. doctest::

   >>> from pydantic import Field
   >>> class Pet(Resource):
   ...     __schema__ = URN("urn:example:schemas:Pet")
   ...     vet_ref: str | None = Field(None, serialization_alias="$vetRef")
   ...
   >>> Pet.model_validate({"$vetRef": "https://example.com/Vets/1"}).vet_ref
   'https://example.com/Vets/1'

An alias applies to reading as well as to writing. It also wins over the Python name of any other
field. So when the alias of a field is the Python name of another field, that keyword goes to the
field with the alias, in a payload and in the constructor:

.. doctest::

   >>> class Pet(Resource):
   ...     __schema__ = URN("urn:example:schemas:Pet")
   ...     pet_name: str | None = None
   ...     legacy: str | None = Field(None, serialization_alias="pet_name")
   ...
   >>> Pet(pet_name="Mochi").legacy
   'Mochi'

Two fields cannot share one attribute name, since no payload key could reach both. Such a model
raises a :class:`TypeError` when it is defined.

Apply SCIM attribute metadata
-----------------------------

Use :data:`typing.Annotated` to state the rules the service applies. This example requires
``name`` when a client creates or replaces a pet, preserves it after creation, and always returns
it:

.. doctest::

   >>> from typing import Annotated
   >>> from scim2_models import Mutability, Required, Returned
   >>> class Pet(Resource):
   ...     __schema__ = URN("urn:example:schemas:Pet")
   ...     name: Annotated[
   ...         str | None,
   ...         Required.true,
   ...         Mutability.immutable,
   ...         Returned.always,
   ...     ] = None

:doc:`../explanation/scim-contexts` describes when each characteristic is enforced.

Reference another resource
--------------------------

An attribute holding the URI of another resource is typed
:class:`~scim2_models.Reference`, parameterized with the resource types it may point to.
:class:`~scim2_models.External` stands for a resource outside the SCIM service, such as a photo
or a website. :meth:`~scim2_models.Resource.to_schema` publishes those types as the
``referenceTypes`` of the attribute:

.. doctest::

   >>> from scim2_models import External, Group, Reference, User
   >>> class Pet(Resource):
   ...     __schema__ = URN("urn:example:schemas:Pet")
   ...     owner: Reference[User | Group] | None = None
   ...     photo: Reference[External] | None = None
   ...
   >>> pet = Pet(owner="https://example.com/v2/Users/2819c223")
   >>> [(attribute.name, attribute.reference_types) for attribute in Pet.to_schema().attributes]
   [('owner', ['User', 'Group']), ('photo', ['external'])]

Accept values beyond the canonical ones
---------------------------------------

:rfc:`RFC7643 §7 <7643#section-7>` calls the values an attribute suggests *canonical*, and does
not close the list: a peer may send another one. Subclass
:class:`~scim2_models.ExtensibleStringEnum` to declare the expected values without rejecting the
rest, and read the value through the ``value`` of the member:

.. doctest::

   >>> from scim2_models import ExtensibleStringEnum
   >>> class Kind(ExtensibleStringEnum):
   ...     cat = "cat"
   ...     dog = "dog"
   ...
   >>> class Pet(Resource):
   ...     __schema__ = URN("urn:example:schemas:Pet")
   ...     kind: Kind | None = None
   ...
   >>> Pet.model_validate({"schemas": ["urn:example:schemas:Pet"], "kind": "cat"}).kind is Kind.cat
   True
   >>> Pet.model_validate({"schemas": ["urn:example:schemas:Pet"], "kind": "ferret"}).kind.value
   'ferret'

The standard models use the same type, which is why
:attr:`Email.type <scim2_models.Email.type>` reads through ``.value`` rather than as a plain
string.

Define an extension
-------------------

Subclass :class:`~scim2_models.Extension` for attributes that extend an existing resource. Add
the extension as the resource type parameter, then access its values through the extension type:

.. doctest::

   >>> from scim2_models import Extension, User
   >>> class PetOwner(Extension):
   ...     __schema__ = URN("urn:example:schemas:extension:pet:2.0:User")
   ...     pet_name: str | None = None
   ...
   >>> user = User[PetOwner](user_name="bjensen")
   >>> user[PetOwner] = PetOwner(pet_name="Mochi")
   >>> user.model_dump()["urn:example:schemas:extension:pet:2.0:User"]["petName"]
   'Mochi'

An extension can also use a UUID URN. The ``urn:`` scheme is case-insensitive
(:rfc:`RFC8141 §3 <8141#section-3>`). :class:`~scim2_models.URN` preserves the
spelling you supply. Use that spelling for the extension key in the payload:

.. doctest::

   >>> class PetProfile(Extension):
   ...     __schema__ = URN("urn:uuid:627265e8-d95d-41c5-ada9-14212ce6cdb4")
   ...     pet_name: str | None = None
   ...
   >>> key = str(PetProfile.__schema__)
   >>> payload = {
   ...     "schemas": [str(User.__schema__), key],
   ...     key: {"petName": "Mochi"},
   ... }
   >>> owner = User[PetProfile].model_validate(payload)
   >>> owner[key + ":petName"]
   'Mochi'
   >>> key in owner.model_dump()["schemas"]
   True
   >>> owner.model_dump()[key]
   {'petName': 'Mochi'}

Use the full attribute path as above: a bare UUID URN is not a SCIM
attribute path.

An extension is optional unless the parameter says otherwise. Annotate it with
:attr:`Required.true <scim2_models.Required.true>` for a resource type that declares the
extension required, as :rfc:`RFC7643 §6 <7643#section-6>` allows. A creation or a replacement
request that leaves the extension out is then refused:

.. doctest::

   >>> from typing import Annotated
   >>> from pydantic import ValidationError
   >>> from scim2_models import Context, Required, ResourceType
   >>> PetOwnerUser = User[Annotated[PetOwner, Required.true]]
   >>> try:
   ...     PetOwnerUser.model_validate(
   ...         {"schemas": [User.__schema__], "userName": "bjensen"},
   ...         scim_ctx=Context.RESOURCE_CREATION_REQUEST,
   ...     )
   ... except ValidationError as exc:
   ...     print(exc.errors()[0]["msg"])
   Field 'urn:example:schemas:extension:pet:2.0:User' is required but value is missing, null or empty

:meth:`ResourceType.from_resource <scim2_models.ResourceType.from_resource>` publishes that
necessity, so a server announces it on its ``/ResourceTypes`` endpoint:

.. doctest::

   >>> ResourceType.from_resource(PetOwnerUser).schema_extensions[0].required
   True

Publish the schema
------------------

Call :meth:`Resource.to_schema <scim2_models.Resource.to_schema>` or
:meth:`Extension.to_schema <scim2_models.Extension.to_schema>` when building a ``/Schemas``
response:

.. doctest::

   >>> Pet.to_schema().id
   'urn:example:schemas:Pet'

:doc:`describe-a-scim-service` shows how to expose schemas, resource types, and
service-provider configuration from a server.
