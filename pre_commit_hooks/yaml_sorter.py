#!/usr/bin/python3
"""Hook to sort YAML mapping keys alphabetically.

Only mapping (dict) keys are sorted, recursively. YAML sequences (lists)
are ordered by the YAML spec and are always left in their original order:
reordering them corrupts order-sensitive YAML such as docker-compose
``healthcheck.test``, GitHub Actions ``steps`` and command argument lists.

Output style (DEC-W2V35-05): files are written with ruamel.yaml in round-trip
mode, mappings indented by 2 spaces and block sequences indented under their
parent key (``indent(mapping=2, sequence=4, offset=2)``). This is the layout
the fleet yamllint config accepts (``extends: default``, so the
``indentation`` rule with ``indent-sequences: true``) and the one
shared-standards ``pre-commit-merge.py`` writes. The previous PyYAML dump wrote
non-indented sequences, which yamllint rejects: the two hooks fought each other.

A file is rewritten when its sorted, normalized form differs from its content,
so a file whose keys are already sorted but whose sequences are not indented is
rewritten once; a second run changes nothing (idempotent).

Comments: every comment is kept. A comment on the same line as a key, and the
comments at the head of the file, stay with their key. Limitation of the
ruamel.yaml comment model: a full-line comment placed between two keys belongs
to the entry *above* it, so when keys are reordered it moves with that entry.

ruamel.yaml keeps the column of an end-of-line comment: when a line is shifted
right by the new indentation, the comment may end up one space after the value,
which yamllint reports as a ``comments`` warning (not an error in the default
config). A sequence nested directly in a sequence (``- - a``) is emitted as
``-   - a``, which yamllint reports as a ``hyphens`` error; such layouts are rare
in configuration files and were already rejected before this change.

Not rewritten: files whose root is not a mapping, and multi-document files.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap

from pre_commit_hooks.tools.pre_commit_tools import PreCommitTools

# Wide enough that ruamel never folds a long scalar onto several lines.
_LINE_WIDTH = 4096


def _new_yaml() -> YAML:
    """Return a round-trip YAML instance emitting yamllint-default indentation."""
    yaml = YAML(typ='rt')
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.preserve_quotes = True
    yaml.width = _LINE_WIDTH
    return yaml


def _sort_key(item: Any) -> str:
    return str(item)


def _item_sort_key(item: tuple[Any, Any]) -> str:
    return _sort_key(item[0])


def _sort_commented_map(node: CommentedMap) -> bool:
    """Sort a round-trip mapping in place, recursively; return True if reordered.

    Reordering in place (``move_to_end``) keeps the node identity, so anchors,
    tags and the comments attached to each key travel with their entry.
    """
    keys = list(node.keys())
    sorted_keys = sorted(keys, key=_sort_key)
    changed = keys != sorted_keys
    if changed:
        for key in sorted_keys:
            node.move_to_end(key)
    for key in sorted_keys:
        value = node[key]
        # YAML sequences are ordered by spec: never reorder them nor recurse in.
        if isinstance(value, CommentedMap):
            changed |= _sort_commented_map(value)
    return changed


def sort_yaml_file(
    changed_file_state: bool,
    data: dict[Any, Any],
    _initial_sorted: dict[Any, Any] | None = None,
) -> tuple[bool, dict[Any, Any]]:
    """Sort mapping keys recursively; sequences keep their original order."""
    if isinstance(data, CommentedMap):
        changed_file_state |= _sort_commented_map(data)
        return changed_file_state, data
    sorted_data = dict(sorted(data.items(), key=_item_sort_key))
    changed_file_state |= list(sorted_data.keys()) != list(data.keys())
    for key, value in sorted_data.items():
        if isinstance(value, dict):
            changed_file_state, sorted_data[key] = sort_yaml_file(
                changed_file_state,
                value,
            )
        else:
            # Sequences and scalars are kept as-is.
            sorted_data[key] = value
    return changed_file_state, sorted_data


def format_yaml(text: str) -> str | None:
    """Return the sorted, yamllint-compatible form of ``text``.

    Return None when the document is left alone: empty file, multi-document
    stream, or a root that is not a mapping.
    """
    yaml = _new_yaml()
    documents = list(yaml.load_all(text))
    if len(documents) != 1 or not isinstance(documents[0], CommentedMap):
        return None
    data = documents[0]
    _sort_commented_map(data)
    # ruamel drops an explicit document start marker: keep it if present.
    if any(line.rstrip() == '---' for line in text.splitlines() if not line.lstrip().startswith('#')):
        yaml.explicit_start = True
    stream = io.StringIO()
    yaml.dump(data, stream)
    return stream.getvalue()


def _resolve_in_tree(filename: str, root: Path | None = None) -> Path | None:
    """Return the resolved path of ``filename`` when it lies inside ``root``.

    A path argument is untrusted input (the hook is also run by hand and by
    agents): a path that escapes the working tree is neither read nor written.
    ``root`` defaults to the current working directory, the repository root
    pre-commit runs hooks from.
    """
    base = (root or Path.cwd()).resolve()
    try:
        candidate = Path(filename).resolve()
    except (OSError, RuntimeError):  # unresolvable path (symlink loop, ...)
        return None
    if not candidate.is_relative_to(base) or not candidate.is_file():
        return None
    return candidate


def main(argv: Sequence[str] | None = None) -> int:
    """Sort YAML file keys alphabetically and return 1 if any file was modified."""
    tools_instance = PreCommitTools()
    tools_instance.set_params(help_msg='sort yaml file')
    args, _ = tools_instance.get_args(argv=argv)
    changed_file_state = False
    for file in args.filenames:
        path = _resolve_in_tree(file)
        if path is None:
            continue
        original = path.read_text(encoding='utf-8')
        formatted = format_yaml(original)
        if formatted is None or formatted == original:
            continue
        path.write_text(formatted, encoding='utf-8')
        changed_file_state = True
    return int(changed_file_state)


if __name__ == '__main__':
    raise SystemExit(main())
