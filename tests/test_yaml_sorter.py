"""Tests for yaml_sorter."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from yamllint import linter
from yamllint.config import YamlLintConfig

from pre_commit_hooks.yaml_sorter import format_yaml, main, sort_yaml_file


@pytest.fixture(autouse=True)
def _run_from_tmp_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """pre-commit runs hooks from the repository root: files must lie under it."""
    monkeypatch.chdir(tmp_path)


def _write(tmp_path: Path, name: str, content: str) -> str:
    p = tmp_path / name
    p.write_text(content, encoding='utf-8')
    return str(p)


class TestSortYamlFile:
    def test_already_sorted_returns_no_change(self) -> None:
        data = {'a': 1, 'b': 2, 'c': 3}
        _changed, result = sort_yaml_file(False, data, {})
        assert not _changed
        assert list(result.keys()) == ['a', 'b', 'c']

    def test_unsorted_returns_change(self) -> None:
        data = {'c': 3, 'a': 1, 'b': 2}
        _changed, result = sort_yaml_file(False, data, {})
        assert _changed
        assert list(result.keys()) == ['a', 'b', 'c']

    def test_nested_dict_sorted(self) -> None:
        data = {'z': {'b': 1, 'a': 2}}
        _changed, result = sort_yaml_file(False, data, {})
        assert list(result['z'].keys()) == ['a', 'b']

    def test_bool_keys_do_not_raise(self) -> None:
        """Regression test for issue #37 — YAML booleans as dict keys."""
        data = {True: 'yes', False: 'no'}
        # Should not raise TypeError
        _changed, result = sort_yaml_file(False, data, {})
        assert isinstance(result, dict)

    def test_mixed_type_keys_do_not_raise(self) -> None:
        """Regression test for issue #37 — mixed-type keys."""
        data = {1: 'int', 'b': 'str', None: 'null'}
        _changed, result = sort_yaml_file(False, data, {})
        assert isinstance(result, dict)

    def test_list_of_scalars_preserved(self) -> None:
        """Scalar sequences keep their original order (YAML sequences are ordered)."""
        data = {'items': ['c', 'a', 'b']}
        _changed, result = sort_yaml_file(False, data, {})
        assert result['items'] == ['c', 'a', 'b']
        assert not _changed

    def test_list_of_dicts_not_sorted(self) -> None:
        """Lists containing dicts should be left as-is."""
        inner = [{'z': 1}, {'a': 2}]
        data = {'items': inner}
        _changed, result = sort_yaml_file(False, data, {})
        assert result['items'] == inner

    def test_healthcheck_sequence_order_preserved(self) -> None:
        """Regression: order-sensitive sequences (e.g. docker-compose healthcheck.test)
        must keep their exact order while sibling mapping keys are still sorted.
        """
        data = {'healthcheck': {'test': ['CMD', 'curl', '-f', 'http://x/health']}}
        _changed, result = sort_yaml_file(False, data, {})
        assert result['healthcheck']['test'] == ['CMD', 'curl', '-f', 'http://x/health']
        assert not _changed


class TestYamlSorterMain:
    def test_sorted_file_returns_0(self, tmp_path: Path) -> None:
        f = _write(tmp_path, 'sorted.yaml', 'a: 1\nb: 2\n')
        assert main([f]) == 0

    def test_unsorted_file_returns_1_and_rewrites(self, tmp_path: Path) -> None:
        f = _write(tmp_path, 'unsorted.yaml', 'b: 2\na: 1\n')
        assert main([f]) == 1
        content = Path(f).read_text()
        assert content.index('a:') < content.index('b:')

    def test_non_dict_yaml_skipped(self, tmp_path: Path) -> None:
        """YAML files whose root is not a dict (e.g. a list) are silently skipped."""
        f = _write(tmp_path, 'list.yaml', '- a\n- b\n')
        assert main([f]) == 0

    def test_empty_args_returns_0(self) -> None:
        assert main([]) == 0


class TestWorkflowCorruptionGuard:
    """Issue #215 — yaml-sorter must never touch GitHub Actions workflows."""

    def test_on_key_is_preserved_when_rewritten(self, tmp_path: Path) -> None:
        """The sorter now loads YAML 1.2 (ruamel round-trip): the top-level `on:`
        trigger key stays the string `on` instead of becoming the boolean True.
        Workflows stay excluded at hook level anyway (sorting reorders `jobs`/`on`).
        """
        wf = _write(
            tmp_path,
            'wf.yaml',
            'on:\n  push:\n    branches: [main]\njobs:\n  a:\n    runs-on: ubuntu-latest\n',
        )
        assert main([wf]) == 1  # `jobs` moved before `on` -> file rewritten
        rewritten = Path(wf).read_text()
        assert 'true:' not in rewritten
        assert 'on:' in rewritten.splitlines()

    def test_hook_definition_excludes_workflows(self) -> None:
        """The yaml-sorter hook must carry an `exclude` that matches
        `.github/workflows/` so consumers never corrupt their workflows.
        """
        hooks_file = Path(__file__).parents[1] / '.pre-commit-hooks.yaml'
        hooks = yaml.safe_load(hooks_file.read_text())
        sorter = next(h for h in hooks if h['id'] == 'yaml-sorter')
        assert 'exclude' in sorter, 'yaml-sorter must exclude unsafe paths'
        assert re.search(sorter['exclude'], '.github/workflows/ci.yml'), (
            f'exclude {sorter["exclude"]!r} must match GitHub workflow paths'
        )


# Fleet yamllint config: shared-standards templates/github-config/pre-commit-common.yaml.
FLEET_YAMLLINT = '{extends: default, rules: {line-length: disable, document-start: disable}}'

PRE_COMMIT_SAMPLE = (
    '# top comment\n'
    'repos:\n'
    '- repo: https://github.com/x/y\n'
    '  rev: v1\n'
    '  hooks:\n'
    '  - id: b\n'
    '  - id: a  # inline comment\n'
    'default_language_version:\n'
    '  python: python3.14\n'
)


def _yamllint_errors(content: str) -> list[str]:
    conf = YamlLintConfig(FLEET_YAMLLINT)
    return [
        f'{problem.line}:{problem.column} {problem.rule} {problem.message}'
        for problem in linter.run(content, conf)
        if problem.level == 'error'
    ]


class TestYamllintCompatibility:
    """DEC-W2V35-05 — yaml-sorter output must pass the fleet yamllint config."""

    @pytest.mark.parametrize(
        'content',
        [
            PRE_COMMIT_SAMPLE,
            'b:\n  - x\n  - y\na:\n  nested:\n  - 1\n  - 2\n',
            'services:\n  web:\n    image: nginx\n    healthcheck:\n      test: [CMD, curl, -f, http://x/]\n',
            '---\nb: 1\na:\n- x\n',
        ],
    )
    def test_output_passes_yamllint(self, content: str) -> None:
        formatted = format_yaml(content)
        assert formatted is not None
        assert _yamllint_errors(formatted) == []

    def test_sequences_are_indented_under_their_key(self) -> None:
        formatted = format_yaml(PRE_COMMIT_SAMPLE)
        assert formatted is not None
        assert '\nrepos:\n  - repo: https://github.com/x/y\n    rev: v1\n    hooks:\n      - id: b\n' in formatted


class TestRoundTrip:
    def test_data_is_unchanged_by_sorting(self) -> None:
        formatted = format_yaml(PRE_COMMIT_SAMPLE)
        assert formatted is not None
        assert yaml.safe_load(formatted) == yaml.safe_load(PRE_COMMIT_SAMPLE)

    def test_keys_are_sorted_and_sequence_order_kept(self) -> None:
        formatted = format_yaml(PRE_COMMIT_SAMPLE)
        assert formatted is not None
        assert formatted.index('default_language_version:') < formatted.index('repos:')
        assert formatted.index('- id: b') < formatted.index('- id: a')
        # Mappings nested in a sequence keep their order (sequences are not walked).
        assert formatted.index('repo:') < formatted.index('rev:') < formatted.index('hooks:')

    def test_comments_are_preserved(self) -> None:
        formatted = format_yaml(PRE_COMMIT_SAMPLE)
        assert formatted is not None
        assert formatted.startswith('# top comment\n')
        # The comment column is kept, so a shifted line may end with one space before `#`.
        assert '- id: a # inline comment\n' in formatted

    def test_quotes_and_anchors_are_preserved(self) -> None:
        content = "b: &anchor\n  k: 'quoted'\na: *anchor\n"
        formatted = format_yaml(content)
        assert formatted is not None
        assert "k: 'quoted'" in formatted
        assert '&anchor' in formatted
        assert '*anchor' in formatted

    def test_explicit_document_start_is_kept(self) -> None:
        formatted = format_yaml('---\nb: 1\na: 2\n')
        assert formatted == '---\na: 2\nb: 1\n'

    def test_long_scalar_is_not_folded(self) -> None:
        long_value = 'x ' * 100
        formatted = format_yaml(f'a: {long_value.strip()}\n')
        assert formatted == f'a: {long_value.strip()}\n'

    @pytest.mark.parametrize('content', ['', '- a\n- b\n', 'a: 1\n---\nb: 2\n'])
    def test_unsupported_documents_are_left_alone(self, content: str) -> None:
        assert format_yaml(content) is None


class TestIdempotence:
    @pytest.mark.parametrize(
        'content',
        [
            PRE_COMMIT_SAMPLE,
            'b:\n  # comment above c\n  c: 1\n  a: 2\na: [1, 2]\n',
            'z:\n- - a\n  - b\n- c\na: {k: v}\n',
        ],
    )
    def test_second_pass_changes_nothing(self, tmp_path: Path, content: str) -> None:
        f = _write(tmp_path, 'f.yaml', content)
        assert main([f]) == 1
        first = Path(f).read_text()
        assert main([f]) == 0
        assert Path(f).read_text() == first

    def test_sorted_but_unindented_file_is_rewritten_once(self, tmp_path: Path) -> None:
        """A file left by the old PyYAML dump (sorted keys, flush sequences) is fixed."""
        f = _write(tmp_path, 'old.yaml', 'a:\n- x\n- y\n')
        assert main([f]) == 1
        assert Path(f).read_text() == 'a:\n  - x\n  - y\n'
        assert main([f]) == 0

    def test_full_line_comment_is_not_lost(self, tmp_path: Path) -> None:
        """Documented limitation: it may move with the entry above it, never vanish."""
        f = _write(tmp_path, 'c.yaml', 'b: 1\n# about a\na: 2\n')
        main([f])
        assert '# about a' in Path(f).read_text()


class TestPathGuard:
    def test_file_outside_working_tree_is_not_touched(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        outside = _write(tmp_path, 'outside.yaml', 'b: 1\na: 2\n')
        inner = tmp_path / 'repo'
        inner.mkdir()
        monkeypatch.chdir(inner)
        assert main([outside]) == 0
        assert Path(outside).read_text() == 'b: 1\na: 2\n'

    def test_missing_file_is_skipped(self) -> None:
        assert main(['missing.yaml']) == 0
