"""Binding a syntactic attribute path to the attribute a model declares."""

from dataclasses import dataclass
from dataclasses import replace
from inspect import isclass
from typing import Any
from typing import cast
from typing import get_args

from pydantic import EmailStr
from pydantic import TypeAdapter
from pydantic import ValidationError

from ..annotations import CaseExact
from ..annotations import Mutability
from ..base import BaseModel
from ..exceptions import InvalidFilterException
from ..exceptions import PathNotFoundException
from ..policy import ScimPolicy
from ..policy import _effective_policy
from ..utils import _find_field_name
from ..utils import _normalize_attribute_name
from .expressions import ORDERING_OPERATORS
from .expressions import STRING_OPERATORS
from .expressions import AttrPath
from .expressions import CompareOperator

# Python types that RFC7644 §3.4.2.2 forbids comparing with an ordering operator.
_UNORDERABLE_TYPES = (bool, bytes)

# Operators a write-only attribute may be compared with, per RFC7643 §4.1.1.
_EQUALITY_OPERATORS = frozenset({CompareOperator.eq, CompareOperator.ne})

_RESOLVED_ATTRS = "__scim_resolved_attrs__"
"""The attribute a model keeps its resolved paths under."""


def _unwrap_annotated(type_: Any) -> type | None:
    """Strip the metadata of an typing.Annotated type.

    A ``binary`` attribute is declared as ``Base64Bytes``, which is an
    annotated bytes rather than a class of its own.
    """
    metadata = getattr(type_, "__metadata__", None)
    unwrapped = get_args(type_)[0] if metadata else type_
    return cast("type | None", unwrapped)


@dataclass(frozen=True)
class AttributeBinding:
    """A syntactic attribute path bound to the model it designates.

    Transpilers get everything they need to emit a query out of this: which
    table or column, whether a join is required, and whether the comparison
    should be case-sensitive.
    """

    model: type[BaseModel]
    """The model holding the head attribute, either a resource or an extension."""

    field_name: str
    """The Python name of the head attribute, e.g. ``emails``."""

    field_type: type | None
    """The Python type of the head attribute, e.g. ``Email``."""

    is_multivalued: bool
    """Whether the head attribute holds several values, which usually means a join."""

    sub_field_name: str | None = None
    """The Python name of the sub-attribute, e.g. ``type`` in ``emails.type``."""

    sub_field_type: type | None = None
    """The Python type of the sub-attribute."""

    case_exact: bool = False
    """Whether the compared attribute is case-sensitive."""

    urn: str = ""
    """The fully qualified URN of the compared attribute."""

    @property
    def target_type(self) -> type | None:
        """The type of the attribute actually compared, sub-attribute included.

        Annotated types are unwrapped, so a ``binary`` attribute declared as
        ``Base64Bytes`` reports :class:`bytes`.
        """
        raw = self.sub_field_type if self.sub_field_name else self.field_type
        return _unwrap_annotated(raw)

    @property
    def target_model(self) -> type[BaseModel] | None:
        """The model holding the attribute actually compared."""
        if not self.sub_field_name:
            return self.model
        if isclass(self.field_type) and issubclass(self.field_type, BaseModel):
            return self.field_type
        return None

    @property
    def target_field_name(self) -> str:
        """The Python name of the attribute actually compared."""
        return self.sub_field_name or self.field_name

    @property
    def target_is_multivalued(self) -> bool | None:
        """Whether the attribute actually compared holds several values.

        This differs from :attr:`is_multivalued`, which describes the head
        attribute: ``emails.value`` designates one value per entry, while
        ``emails`` holds several.
        """
        model = self.target_model
        if model is None:
            return None
        return model.get_field_multiplicity(self.target_field_name)

    def get_annotation(self, annotation_type: type) -> Any:
        """Return an annotation of the attribute the path designates.

        The sub-attribute answers when the path names one, the head attribute
        otherwise, so ``emails.value`` reports the annotations of ``value``.

        :param annotation_type: The annotation class, such as ``Mutability``.
        :returns: The annotation value, or :data:`None` when the attribute
            carries none, or when the head attribute holds no sub-attribute to
            answer for.
        """
        model = self.target_model
        if model is None:
            return None
        return model.get_field_annotation(self.target_field_name, annotation_type)

    def comparable(self, value: Any, policy: ScimPolicy | None = None) -> Any:
        """Return what comparisons use in place of a value of the attribute.

        Filters, sorting and uniqueness checks compare values in this form, so
        a storage that keeps it can compare as :meth:`~scim2_models.ScimFilter.match`
        does. Strings go through the
        :attr:`~scim2_models.ScimPolicy.comparison_key` of the policy. By
        default, they are normalized to NFC, and mapped to lowercase unless the
        attribute is ``caseExact``. Other values are returned unchanged.

        >>> from scim2_models import Path, User
        >>> binding = Path[User]("userName").resolve()
        >>> binding.comparable("BJensen")
        'bjensen'

        :param value: A value of the attribute.
        :param policy: The policy to compare under. Without one, the policy of
            the innermost open block applies, or else the default one.
        :returns: What comparisons use in place of the value.
        :raises ValueError: If the policy cannot prepare the string.
        """
        if not isinstance(value, str):
            return value
        return _effective_policy(policy).comparison_key(self, value)

    def _nested_in(self, urn: str) -> "AttributeBinding":
        """Return the same attribute, qualified by the URN it was resolved under.

        An attribute resolved inside a value selection is resolved against a
        complex model, which has no schema of its own, so its URN is only
        complete once the URN of the enclosing attribute is known.
        """
        return replace(self, urn=f"{urn}.{self.urn}")


def attribute_host(obj: Any, resolved: AttributeBinding) -> Any:
    """Return the object actually holding a resolved attribute.

    An attribute qualified by an extension URN lives on the extension instance,
    which hangs off the resource under the extension class name.

    :param obj: The resource the attribute was resolved against.
    :param resolved: The attribute to look for.
    :returns: The object to read the attribute from, or :data:`None` when the
        extension holding it is not set.
    """
    from ..resources.resource import Extension

    model = resolved.model
    if not (isclass(model) and issubclass(model, Extension)):
        return obj
    if isinstance(obj, model):
        return obj
    return getattr(obj, model.__name__, None)


def _extension_models(model: type[BaseModel]) -> dict[str, type[BaseModel]]:
    """Return the extension models of a resource, keyed by schema URN."""
    from ..resources.resource import Resource

    if not (isclass(model) and issubclass(model, Resource)):
        return {}
    return dict(model.get_extension_models())


def _designated_model(model: type[BaseModel], path: str) -> type[BaseModel] | None:
    """Return the model a path designates when it is a bare schema URN.

    Nothing tells a schema URN from a qualified path syntactically:
    ``urn:ietf:params:scim:schemas:core:2.0:User`` reads as the attribute
    ``User`` of the schema ``urn:ietf:params:scim:schemas:core:2.0``. So the
    whole path is compared to the schemas the model knows, its own and those of
    its extensions. It answers the model the path is the schema of, or None
    when it is not one.
    """
    from ..resources.resource import Extension
    from ..resources.resource import Resource

    if not (isclass(model) and issubclass(model, Resource | Extension)):
        return None

    path = path.lower()
    if model.__schema__ and path == model.__schema__.lower():
        return model

    for schema, extension_model in _extension_models(model).items():
        if path == schema.lower():
            return extension_model
    return None


def _target_model(
    model: type[BaseModel], attr_path: AttrPath, *, strict: bool
) -> type[BaseModel] | None:
    """Resolve which model an attribute path applies to.

    A path without a URN applies to the resource itself. A qualified path
    applies either to the resource or to one of its extensions, and a URN
    designating neither is refused when ``strict``, with a
    PathNotFoundException.
    """
    from ..resources.resource import Extension
    from ..resources.resource import Resource

    if attr_path.uri is None:
        return model

    uri = attr_path.uri.lower()

    own_schema = getattr(model, "__schema__", None) if isclass(model) else None
    if own_schema and uri == own_schema.lower():
        return model

    for schema, extension_model in _extension_models(model).items():
        if uri == schema.lower():
            return extension_model

    if not strict:
        return None

    # RFC7644 §3.10 has a URN qualify the name of an attribute a schema
    # declares, and the ABNF of §3.4.2.2 has the path inside a value selection
    # name a sub-attribute of the attribute it selects from. A complex
    # attribute declares no schema of its own, so nothing resolved against one
    # can be qualified.
    if not (isclass(model) and issubclass(model, Resource | Extension)):
        raise PathNotFoundException(
            path=str(attr_path),
            detail=f"'{attr_path.attr}' is a sub-attribute, which the schema "
            f"'{attr_path.uri}' cannot qualify",
        )

    raise PathNotFoundException(path=str(attr_path), field=attr_path.attr)


def _resolve_attr_path(
    model: type[BaseModel], attr_path: AttrPath, *, strict: bool = True
) -> AttributeBinding | None:
    """Bind an attribute path to the field it designates on a model.

    An attribute the model does not declare raises PathNotFoundException under
    ``strict``, and answers None otherwise. Results are cached and shared,
    which is safe since AttributeBinding is immutable.
    """
    # The cache is held by the model rather than by this module, so that it
    # cannot outlive the model it describes: a resolved attribute names the
    # model it was resolved on, which a cache keyed by that model would keep
    # alive for as long as the process runs.
    cache: dict[tuple[str | None, str, str | None], AttributeBinding] | None
    cache = model.__dict__.get(_RESOLVED_ATTRS)
    if cache is None:
        cache = {}
        setattr(model, _RESOLVED_ATTRS, cache)

    # Paths come from clients. Folding their case and leaving out the unknown
    # ones bounds the cache to the names the model accepts, however many
    # spellings a client sends.
    key = (
        attr_path.uri.lower() if attr_path.uri else None,
        _normalize_attribute_name(attr_path.attr),
        _normalize_attribute_name(attr_path.sub_attr) if attr_path.sub_attr else None,
    )
    if key in cache:
        return cache[key]

    binding = _resolve_attr_path_uncached(model, attr_path, strict=strict)
    if binding is not None:
        cache[key] = binding
    return binding


def _resolve_attr_path_uncached(
    model: type[BaseModel], attr_path: AttrPath, *, strict: bool
) -> AttributeBinding | None:
    """Bind an attribute path, without going through the cache of the model."""
    target = _target_model(model, attr_path, strict=strict)
    if target is None:
        return None

    field_name = _find_field_name(target, attr_path.attr)
    if field_name is None:
        if strict:
            raise PathNotFoundException(path=str(attr_path), field=attr_path.attr)
        return None

    field_type = target.get_field_root_type(field_name)
    sub_field_name: str | None = None

    if attr_path.sub_attr is not None:
        if not (isclass(field_type) and issubclass(field_type, BaseModel)):
            if strict:
                raise PathNotFoundException(
                    path=str(attr_path), field=attr_path.sub_attr
                )
            return None

        sub_field_name = _find_field_name(field_type, attr_path.sub_attr)
        if sub_field_name is None:
            if strict:
                raise PathNotFoundException(
                    path=str(attr_path), field=attr_path.sub_attr
                )
            return None

    return _bind(target, field_name, sub_field_name)


def _bind(
    model: type[BaseModel], field_name: str, sub_field_name: str | None = None
) -> AttributeBinding:
    """Bind a field of a model, and one of its sub-attributes, by their Python names."""
    field_type = model.get_field_root_type(field_name)
    sub_model = cast(type[BaseModel], field_type)
    sub_field_type = (
        sub_model.get_field_root_type(sub_field_name) if sub_field_name else None
    )

    # A sub-attribute is only resolved on a model, so the holder is always one.
    case_exact_holder = sub_model if sub_field_name else model
    case_exact = (
        case_exact_holder.get_field_annotation(sub_field_name or field_name, CaseExact)
        == CaseExact.true
    )

    return AttributeBinding(
        model=model,
        field_name=field_name,
        field_type=field_type,
        is_multivalued=model.get_field_multiplicity(field_name),
        sub_field_name=sub_field_name,
        sub_field_type=sub_field_type,
        case_exact=case_exact,
        urn=_build_urn(model, field_name, field_type, sub_field_name),
    )


def _addresses_entry_values(resolved: AttributeBinding) -> bool:
    """Whether a comparison against this attribute applies to ``value`` instead."""
    return (
        resolved.sub_field_name is None
        and resolved.is_multivalued
        and isclass(resolved.field_type)
        and issubclass(resolved.field_type, BaseModel)
        and _find_field_name(resolved.field_type, "value") is not None
    )


def _resolve_comparison_path(
    model: type[BaseModel], attr_path: AttrPath, *, strict: bool = True
) -> AttributeBinding | None:
    """Bind the attribute a comparison applies to.

    RFC7644 §3.4.2.2 uses ``emails co "example.com"`` and ``emails.value co
    "example.org"`` in the same expression, so a comparison against a multi-
    valued complex attribute applies to the ``value`` sub-attribute its entries
    carry (RFC7643 §2.4). Presence tests and value selections keep addressing
    the attribute itself, since ``pr`` is defined on "a non-empty node for
    complex attributes".

    An attribute the model does not declare raises PathNotFoundException under
    ``strict``, and answers None otherwise.
    """
    resolved = _resolve_attr_path(model, attr_path, strict=strict)
    if resolved is None or not _addresses_entry_values(resolved):
        return resolved

    return _resolve_attr_path(
        model, AttrPath(attr_path.attr, "value", attr_path.uri), strict=strict
    )


def _resolve_filter_path(
    model: type[BaseModel],
    attr_path: AttrPath,
    *,
    strict: bool = True,
    for_comparison: bool = False,
) -> AttributeBinding | None:
    """Bind an attribute path taken from a filter.

    An attribute a model does not declare makes the *filter* invalid rather
    than the path, since RFC7644 §3.12 defines ``invalidPath`` for the ``path``
    of a PATCH operation, and ``invalidFilter`` for "the specified attribute
    and filter comparison combination".

    With ``for_comparison``, the path is the one of a comparison, and follows
    the ``value`` convention of ``_resolve_comparison_path``. An attribute the
    model does not declare raises InvalidFilterException under ``strict``, and
    answers None otherwise.
    """
    resolve = _resolve_comparison_path if for_comparison else _resolve_attr_path
    try:
        return resolve(model, attr_path, strict=strict)
    except PathNotFoundException as exc:
        raise InvalidFilterException(detail=str(exc)) from exc


def _build_urn(
    model: type[BaseModel],
    field_name: str,
    field_type: type | None,
    sub_field_name: str | None,
) -> str:
    """Build the fully qualified URN of a resolved attribute.

    The URN is spelled as the schema declares it, whatever case the path used.
    """
    schema = getattr(model, "__schema__", None)
    suffix = model._scim_name(field_name)
    if sub_field_name is not None:
        sub_model = cast(type[BaseModel], field_type)
        suffix = f"{suffix}.{sub_model._scim_name(sub_field_name)}"
    return f"{schema}:{suffix}" if schema else suffix


def coerce_value(
    resolved: AttributeBinding, value: Any, op: CompareOperator | None = None
) -> Any:
    """Convert a raw comparison value to the Python type of its attribute.

    A filter carries JSON values, but a model holds Python ones: a
    ``dateTime`` attribute compared against ``"2011-05-13T04:42:34Z"`` has to
    be compared against a :class:`~datetime.datetime`.

    The substring operators are exempt, since they match a fragment rather than
    a whole value: ``emails[value co "example"]`` is a legitimate filter even
    though ``"example"`` is not a valid email address on its own. So are the
    ordering operators on strings, whose operand is a bound rather than a value
    of the attribute: ``emails[value ge "m"]``.

    :param resolved: The attribute the value is compared against.
    :param value: The raw value read from the filter.
    :param op: The operator the value is used with, when known.
    :returns: The value converted to the attribute type, left untouched when
        no conversion applies.
    :raises InvalidFilterException: If the value is not valid for the attribute.
    """
    # The annotated form is what carries a decoder, so a base64 operand of a
    # binary attribute is decoded rather than taken for raw bytes.
    annotated_type = (
        resolved.sub_field_type if resolved.sub_field_name else resolved.field_type
    )
    target_type = resolved.target_type
    if value is None or annotated_type is None or target_type is Any:
        return value

    if op is not None and op in STRING_OPERATORS:
        return value

    if not isclass(target_type) or issubclass(target_type, BaseModel):
        return value

    if (
        op in ORDERING_OPERATORS
        and isinstance(value, str)
        and issubclass(target_type, (str, EmailStr))
    ):
        return value

    if isinstance(value, target_type) and not issubclass(target_type, bytes):
        return value

    try:
        return TypeAdapter(annotated_type).validate_python(value)
    except ValidationError as exc:
        raise InvalidFilterException(
            detail=f"value {value!r} is not valid for attribute '{resolved.urn}'"
        ) from exc


def _validate_operator(resolved: AttributeBinding, op: CompareOperator) -> None:
    """Check that an operator may be applied to an attribute.

    RFC7644 §3.4.2.2 requires boolean and binary attributes to be rejected for
    the ordering operators. The same is done for the substring operators, which
    have no meaning on those types either. A write-only attribute only takes
    an equality test. A combination that is not supported raises
    InvalidFilterException.
    """
    # RFC7643 §4.1.1 has password compared "(i.e., filter for equality)", and
    # returned "in any form" otherwise: a substring or an ordering would tell
    # a client about the value, where "ne" only negates the equality test.
    mutabilities = (
        resolved.model.get_field_annotation(resolved.field_name, Mutability),
        resolved.get_annotation(Mutability),
    )
    if Mutability.write_only in mutabilities and op not in _EQUALITY_OPERATORS:
        raise InvalidFilterException(
            detail=f"operator '{op.value}' cannot be applied to the write-only attribute '{resolved.urn}'"
        )

    target_type = resolved.target_type
    if not isclass(target_type) or not issubclass(target_type, _UNORDERABLE_TYPES):
        return

    if op not in ORDERING_OPERATORS | STRING_OPERATORS:
        return

    kind = "boolean" if issubclass(target_type, bool) else "binary"
    raise InvalidFilterException(
        detail=f"operator '{op.value}' cannot be applied to the {kind} attribute '{resolved.urn}'"
    )


def _validate_value_selection(resolved: AttributeBinding) -> None:
    """Check that a value selection applies to a multi-valued attribute.

    RFC7644 §3.5.2 defines the ``valuePath`` rule as selecting "specific values
    of a complex multi-valued attribute", so an attribute holding a single
    value has nothing to select from, and raises InvalidFilterException.
    """
    if resolved.is_multivalued:
        return

    raise InvalidFilterException(
        detail=f"attribute '{resolved.urn}' is not multi-valued and holds no values to select"
    )
