"""Reading and writing a resource through a path, plain or selecting values."""

from inspect import isclass
from typing import TYPE_CHECKING
from typing import Any
from typing import NamedTuple
from typing import cast
from typing import get_args
from typing import get_origin

from ..base import BaseModel
from ..exceptions import InvalidPathException
from ..exceptions import NoTargetException
from ..exceptions import PathNotFoundException
from ..utils import UNION_TYPES
from ..utils import _find_field_name
from .filter import _validate_value_filter
from .resolution import AttributeBinding
from .resolution import _bind
from .resolution import _designated_model
from .resolution import _resolve_attr_path
from .resolution import _target_model
from .resolution import _validate_value_selection
from .resolution import attribute_host
from .visitor import _Evaluator

if TYPE_CHECKING:
    from .path import Path


def _accepts_none(model: type[BaseModel], field_name: str) -> bool:
    """Whether the annotation of a field allows None."""
    annotation = model.model_fields[field_name].annotation
    return get_origin(annotation) in UNION_TYPES and type(None) in get_args(annotation)


def _to_comparable(value: Any) -> Any:
    """Convert a value to a comparable form (dict for BaseModel)."""
    return value.model_dump() if isinstance(value, BaseModel) else value


def _values_match(value1: Any, value2: Any) -> bool:
    """Check if two values match, handling BaseModel comparison.

    Two models of the same type compare their fields directly, which spares a
    dump of each.
    """
    if isinstance(value1, BaseModel) and type(value1) is type(value2):
        return bool(value1 == value2)
    return bool(_to_comparable(value1) == _to_comparable(value2))


def _as_entry(model: type[BaseModel], field_name: str, value: Any) -> Any:
    """Read a mapping as an entry of a multi-valued complex attribute.

    The entry is compared by the values of its attributes, whatever the
    spelling of their names.
    """
    item_type = model.get_field_root_type(field_name)
    if (
        isinstance(value, dict)
        and isclass(item_type)
        and issubclass(item_type, BaseModel)
    ):
        return item_type.model_validate(value)
    return value


class _SameValue:
    """Tell whether two values of a multi-valued attribute are the same value.

    Strings are compared in the form the policy gives them, as a filter
    compares them. The entries of a complex attribute are compared one
    sub-attribute at a time. The bindings are built once, and serve every pair
    of values compared.
    """

    def __init__(self, model: type[BaseModel], field_name: str):
        self.model = model
        self.field_name = field_name
        self.bindings: dict[str | None, AttributeBinding] = {}

    def __call__(self, value1: Any, value2: Any) -> bool:
        if isinstance(value1, BaseModel) and type(value1) is type(value2):
            return all(
                self._same_string(name, getattr(value1, name), getattr(value2, name))
                for name in type(value1).model_fields
            )
        return self._same_string(None, value1, value2)

    def _binding(self, sub_field_name: str | None) -> AttributeBinding:
        """Return the binding of the attribute, or of one of its sub-attributes."""
        if sub_field_name not in self.bindings:
            self.bindings[sub_field_name] = _bind(
                self.model, self.field_name, sub_field_name
            )
        return self.bindings[sub_field_name]

    def _same_string(
        self, sub_field_name: str | None, value1: Any, value2: Any
    ) -> bool:
        """Whether two values are equal, strings compared in the form the policy gives them.

        A string the policy cannot prepare is equal to no other value.
        """
        if not (isinstance(value1, str) and isinstance(value2, str)):
            return _values_match(value1, value2)
        binding = self._binding(sub_field_name)
        try:
            return bool(binding.comparable(value1) == binding.comparable(value2))
        except ValueError:
            return False

    def _key(self, value: Any) -> Any:
        """Return a hashable key that is equal for two values that are the same.

        Entries of different types get different keys.
        """
        if isinstance(value, BaseModel):
            return (
                type(value),
                tuple(
                    self._string_key(name, getattr(value, name))
                    for name in type(value).model_fields
                ),
            )
        return self._string_key(None, value)

    def _string_key(self, sub_field_name: str | None, value: Any) -> Any:
        """Return the key of a value, strings taken in the form the policy gives them."""
        if not isinstance(value, str):
            return _to_comparable(value)
        try:
            return self._binding(sub_field_name).comparable(value)
        except ValueError:
            return object()

    def new_values(self, current: list[Any], entries: list[Any]) -> list[Any]:
        """Return the entries that are not among the current values, each once.

        Keys spare comparing each entry to every current value. A value that
        cannot be hashed is compared pair by pair instead.
        """
        new: list[Any] = []
        try:
            keys = {self._key(item) for item in current}
            for entry in entries:
                if (key := self._key(entry)) not in keys:
                    keys.add(key)
                    new.append(entry)
        except TypeError:
            new = []
            for entry in entries:
                if not any(self(item, entry) for item in (*current, *new)):
                    new.append(entry)
        return new


def _require_field(model: type[BaseModel], name: str, path: str) -> str:
    """Return the field a path segment names, or report it as missing."""
    if (field_name := _find_field_name(model, name)) is None:
        raise PathNotFoundException(path=path, field=name)
    return field_name


class _Root(NamedTuple):
    """The path designates the object itself rather than one of its attributes.

    ``explicit`` tells a bare schema URN from the empty path: both land on the
    object, but only the former spells it out, and a write of anything but a
    mapping through it is a mistake to report rather than a no-op.
    """

    explicit: bool


class _Target(NamedTuple):
    """The objects a path lands on, and the field it designates on each.

    A path crossing a multi-valued attribute designates one field per entry, so
    ``emails.value`` lands on every email rather than on a single object.
    """

    hosts: list["BaseModel"]
    field_name: str
    multivalued: bool


class _Selection(NamedTuple):
    """The entries a value-selecting path matched, and where they live.

    ``sub_attr`` is the attribute targeted past the brackets, which RFC7644
    §3.5.2 allows a PATCH path to name.
    """

    host: Any
    field_name: str
    matched: list[Any]
    sub_attr: str | None


def _walk(
    path: "Path[Any]", resource: BaseModel, *, create: bool = False
) -> "_Root | _Target | None":
    """Locate the objects holding the attribute a path designates.

    The path is resolved against the type of the resource rather than the model
    it is bound to, so an unbound path reads and writes like a bound one, and a
    path bound to a union answers for the type it is applied to. A path
    crossing a multi-valued attribute fans out over its entries, as RFC7644
    §3.5.2 has an unfiltered path designate every one of them.

    With ``create``, an unassigned extension or complex attribute is
    instantiated rather than ending the walk; nothing is created for a path
    that resolves to nothing. The walk answers the root when the path
    designates the resource itself, the target otherwise, and None when nothing
    is left to walk to.

    A path qualified by a URN designating neither the resource nor one of its
    extensions raises InvalidPathException, and one naming an attribute the
    model does not declare, or a sub-attribute of one that has none, raises
    PathNotFoundException.
    """
    from ..resources.resource import Resource

    if path.ast is None:
        return _Root(explicit=False)

    model = type(resource)
    if (designated := _designated_model(model, str(path))) is not None:
        if isinstance(resource, designated):
            return _Root(explicit=True)
        return _Target([resource], designated.__name__, False)

    attr_path = path._designated_attr_path()
    assert attr_path is not None

    # A URN that designates no model the resource declares is refused on a
    # resource, and reaches nothing on an object handled on its own.
    if attr_path.uri and _target_model(model, attr_path, strict=False) is None:
        if isinstance(resource, Resource):
            raise InvalidPathException(path=str(path))
        return None

    resolved = _resolve_attr_path(model, attr_path, strict=True)
    assert resolved is not None

    host = attribute_host(resource, resolved)
    if host is None:
        if not create:
            return None
        host = resolved.model()
        setattr(resource, resolved.model.__name__, host)

    if resolved.sub_field_name is None:
        return _Target([host], resolved.field_name, False)

    head = getattr(host, resolved.field_name)
    if head is None and create:
        head = _create_intermediate(host, resolved.field_name)
    if head is None:
        return None
    if isinstance(head, list):
        return _Target(list(head), resolved.sub_field_name, True) if head else None
    return _Target([head], resolved.sub_field_name, False)


def _create_intermediate(host: BaseModel, field_name: str) -> BaseModel | None:
    """Instantiate an unassigned complex attribute so a value can be set under it.

    The walk has already established that the attribute is complex, so only a
    multi-valued one is left alone: entries that do not exist have no field to
    write to, and inventing one would guess what the caller meant to address.
    """
    if type(host).get_field_multiplicity(field_name):
        return None
    field_type = cast("type[BaseModel]", type(host).get_field_root_type(field_name))
    sub_obj = field_type()
    setattr(host, field_name, sub_obj)
    return sub_obj


def _select(path: "Path[Any]", resource: BaseModel) -> "_Selection | None":
    """Resolve a value-selecting path against a resource.

    The filter between the brackets is evaluated strictly, so an attribute the
    model does not declare is reported rather than silently matching nothing.
    Tolerance belongs to ``get``, ``set`` and ``delete``, which swallow the
    failure when asked to.

    The selection carries the object holding the attribute, the Python field
    name and the matching entries; a path that selects no value answers None.
    An unknown selected attribute raises PathNotFoundException, and a filter
    naming an attribute the selected model does not declare raises
    InvalidFilterException.
    """
    value_path = path._as_value_path()
    if value_path is None:
        return None

    model = type(resource)
    resolved = _resolve_attr_path(model, value_path.attr_path, strict=False)
    if resolved is None:
        raise PathNotFoundException(path=str(path), field=value_path.attr_path.attr)

    # Checked before reading the resource, so that a selection that cannot
    # apply is rejected whether or not the attribute happens to be set.
    _validate_value_selection(resolved)
    _validate_value_filter(resolved, value_path.val_filter)

    host = attribute_host(resource, resolved)
    if host is None:
        return _Selection(None, resolved.field_name, [], value_path.sub_attr)

    matched = _Evaluator(model, resource).select(value_path)
    return _Selection(host, resolved.field_name, matched, value_path.sub_attr)


def _get_value(path: "Path[Any]", resource: BaseModel) -> Any:
    """Read the value a path designates on a resource."""
    if (selection := _select(path, resource)) is not None:
        if selection.sub_attr is None:
            return selection.matched or None
        values = [
            getattr(
                item,
                _require_field(type(item), selection.sub_attr, str(path)),
                None,
            )
            for item in selection.matched
            if isinstance(item, BaseModel)
        ]
        return values or None

    target = _walk(path, resource)
    if target is None:
        return None
    if isinstance(target, _Root):
        return resource

    values = [getattr(host, target.field_name) for host in target.hosts]
    return values if target.multivalued else values[0]


def _set_selected(path: "Path[Any]", selection: "_Selection", value: Any) -> bool:
    """Apply a value to every entry matched by a value selection.

    A selection matching nothing raises NoTargetException. RFC7644 §3.5.2.3
    requires it for replace, and Table 9 of §3.12 defines noTarget for a filter
    that "yields no match", which applies to add too.

    Without a sub-attribute, each matched entry is replaced in place, so it
    stays the same object. Entries have no identity other than the object.
    """
    host, field_name, matched, sub_attr = selection

    if not matched:
        raise NoTargetException(
            detail=f"no value of '{field_name}' matches the path filter"
        )

    if sub_attr is None:
        new_value = _as_entry(type(host), field_name, value)
        changed = [item for item in matched if not _values_match(item, new_value)]
        if not changed:
            return False
        if isinstance(new_value, BaseModel):
            for item in changed:
                item.__dict__.update(new_value.__dict__)
                object.__setattr__(
                    item, "__pydantic_fields_set__", set(new_value.model_fields_set)
                )
            return True
        replacement = [
            new_value if any(item is entry for entry in changed) else item
            for item in getattr(host, field_name)
        ]
        setattr(host, field_name, replacement)
        return True

    modified = False
    for item in matched:
        item_field = _require_field(type(item), sub_attr, str(path))
        if getattr(item, item_field) != value:
            setattr(item, item_field, value)
            modified = True
    return modified


def _delete_selected(path: "Path[Any]", selection: "_Selection") -> bool:
    """Remove every entry matched by a value selection.

    A selection that matches nothing leaves the resource untouched and
    succeeds: RFC7644 §3.5.2.2 requires ``noTarget`` only for a missing
    ``path``, and its removal example states that "if the user was not a member
    of this group, no changes should be made to the resource, and a success
    response should be returned".
    """
    host, field_name, matched, sub_attr = selection

    if not matched:
        return False

    if sub_attr is not None:
        modified = False
        for item in matched:
            item_field = _require_field(type(item), sub_attr, str(path))
            if getattr(item, item_field) is not None:
                setattr(item, item_field, None)
                modified = True
        return modified

    remaining = [
        item
        for item in getattr(host, field_name)
        if not any(item is candidate for candidate in matched)
    ]
    # An attribute left without any value is unassigned, which RFC7643 §2.5
    # makes an empty list as much as null. "schemas" is the one annotated
    # without None, so it is emptied where the others are unset. Refusing to
    # unassign a required attribute belongs to PatchOp, which answers
    # "mutability" rather than silently leaving a value behind.
    if not remaining and _accepts_none(type(host), field_name):
        setattr(host, field_name, None)
    else:
        setattr(host, field_name, remaining)
    return True


def _set_value(
    path: "Path[Any]", resource: BaseModel, value: Any, *, is_add: bool = False
) -> bool:
    """Write a value where a path designates on a resource."""
    if (selection := _select(path, resource)) is not None:
        return _set_selected(path, selection, value)

    target = _walk(path, resource, create=value is not None)
    if target is None:
        return False
    if isinstance(target, _Root):
        return _merge(path, resource, value, explicit=target.explicit)

    changed = [
        _set_field_value(host, target.field_name, value, is_add)
        for host in target.hosts
    ]
    return any(changed)


def _set_values(
    resource: BaseModel, writes: list[tuple["Path[Any]", Any]], *, is_add: bool = False
) -> None:
    """Write several values, resolving every selection before writing anything.

    A value may write the sub-attributes a filter compares. Resolving first
    keeps the rest of the value writing to the same entries.
    """
    selections = [_select(path, resource) for path, _ in writes]
    for (path, value), selection in zip(writes, selections, strict=True):
        if selection is None:
            _set_value(path, resource, value, is_add=is_add)
        else:
            _set_selected(path, selection, value)


def _merge(path: "Path[Any]", obj: BaseModel, value: Any, *, explicit: bool) -> bool:
    """Write the attributes a mapping names onto the object the path designates.

    With ``explicit``, the object was designated by its schema URN, and a value
    that is not a mapping raises InvalidPathException rather than being
    ignored.
    """
    if not isinstance(value, dict):
        if explicit:
            raise InvalidPathException(path=str(path))
        return False
    filtered_value = {
        k: v for k, v in value.items() if _find_field_name(type(obj), k) is not None
    }
    if not filtered_value:
        return False
    old_data = obj.model_dump()
    updated_data = {**old_data, **filtered_value}
    if updated_data == old_data:
        return False
    updated_obj = type(obj).model_validate(updated_data)
    obj.__dict__.update(updated_obj.__dict__)
    obj.__pydantic_fields_set__.update(updated_obj.__pydantic_fields_set__)
    return True


def _set_field_value(obj: BaseModel, field_name: str, value: Any, is_add: bool) -> bool:
    """Set or add a value to a field."""
    is_multivalued = obj.get_field_multiplicity(field_name)

    if is_add and is_multivalued and value is not None:
        current_list = getattr(obj, field_name) or []
        entries = [
            _as_entry(type(obj), field_name, item)
            for item in (value if isinstance(value, list) else [value])
        ]
        new_values = _SameValue(type(obj), field_name).new_values(current_list, entries)
        if not new_values:
            return False
        setattr(obj, field_name, current_list + new_values)
        return True

    if is_multivalued and not isinstance(value, list) and value is not None:
        value = [value]

    old_value = getattr(obj, field_name)
    if old_value == value:
        return False

    setattr(obj, field_name, value)
    return True


def _delete_value(
    path: "Path[Any]", resource: BaseModel, value: Any | None = None
) -> bool:
    """Unassign what a path designates on a resource, or remove a value from it."""
    if (selection := _select(path, resource)) is not None:
        return _delete_selected(path, selection)

    target = _walk(path, resource)
    if target is None:
        return False
    if isinstance(target, _Root):
        raise InvalidPathException(path=str(path))

    changed = [
        _delete_field_value(host, target.field_name, value) for host in target.hosts
    ]
    return any(changed)


def _delete_field_value(
    obj: BaseModel, field_name: str, value: Any | None = None
) -> bool:
    """Unassign a field, or remove the matching entries of a multi-valued one."""
    if (current_value := getattr(obj, field_name)) is None:
        return False

    if value is None:
        setattr(obj, field_name, None)
        return True

    if not isinstance(current_value, list):
        return False

    same = _SameValue(type(obj), field_name)
    new_list = [item for item in current_value if not same(item, value)]
    if len(new_list) == len(current_value):
        return False

    setattr(obj, field_name, new_list or None)
    return True
