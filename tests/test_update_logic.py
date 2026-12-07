"""Offline tests for downloading, validating and swapping data (GitHub is faked)."""
import json

import pytest
import requests

from manager.data_manager import DataManager, DataValidationError


def make_data(civs=('Britons', 'Franks')):
    main = {
        'civs': {civ: {'help_string_id': 120000 + i, 'name_string_id': 10270 + i}
                 for i, civ in enumerate(civs)},
        'data': {
            'Unit': {'4': {'LanguageNameId': 5083, 'internal_name': 'ARCHR', 'HP': 30,
                           'Attack': 4, 'Armours': [{'Class': 4, 'Amount': 0},
                                                    {'Class': 3, 'Amount': 0}],
                           'Attacks': [{'Class': 27, 'Amount': 3}]}},
            'Tech': {'22': {'LanguageNameId': 7022, 'internal_name': 'Loom'}},
            'Building': {'12': {'LanguageNameId': 5135, 'internal_name': 'Barracks Age1'}},
        },
    }
    strings = {str(i): f'string {i}' for i in range(200)}
    strings.update({
        '14083': 'Archer',
        '26083': 'Create <b>Archer</b><br>\nAll-purpose Foot Archer. '
                 'Strong vs. Infantry. Weak vs. Skirmishers.',
        '17022': 'Loom',
        '14135': 'Barracks',
    })
    for i, civ in enumerate(civs):
        strings[str(120000 + i)] = (f'{civ} civilization<br>\n<br>\n• Bonus one<br>\n'
                                    f'<b>Team Bonus:</b><br>\nTeam thing')
    return main, strings


class FakeGitHub:
    """Stands in for the GitHub API and raw.githubusercontent.com."""

    def __init__(self, sha='aaa111', civs=('Britons', 'Franks'), message='Implement DE Update 100001'):
        self.calls = []
        self.fail_raw = False
        self.set(sha, civs, message)

    def set(self, sha, civs, message='Implement DE Update 100001'):
        self.sha, self.civs, self.message = sha, civs, message
        self.main, self.strings = make_data(civs)

    def api_get(self, path, params=None):
        self.calls.append(('api', path))
        if path.endswith('/commits'):
            return [{'sha': self.sha,
                     'commit': {'message': f'{self.message}\n\nhttps://www.ageofempires.com/news/x/',
                                'committer': {'date': '2026-10-27T19:43:17Z'}}}]
        if path.endswith('/contents/data/trees'):
            return [{'type': 'file', 'name': f'{civ.upper()}.json'} for civ in self.civs]
        raise AssertionError(path)

    def raw_get(self, ref, path):
        self.calls.append(('raw', path))
        assert ref == self.sha, "downloads must be pinned to the commit SHA"
        if self.fail_raw:
            raise requests.ConnectionError("boom")
        if path == 'data/data.json':
            return json.dumps(self.main).encode()
        if path == 'data/locales/en/strings.json':
            return json.dumps(self.strings).encode()
        if path.startswith('data/trees/'):
            return json.dumps({'buildings': [], 'units_techs': []}).encode()
        raise AssertionError(path)


@pytest.fixture
def github():
    return FakeGitHub()


@pytest.fixture
def make_dm(tmp_path, github, monkeypatch):
    monkeypatch.setattr(DataManager, '_api_get', lambda self, path, params=None: github.api_get(path, params))
    monkeypatch.setattr(DataManager, '_raw_get', lambda self, ref, path: github.raw_get(ref, path))

    def factory(**kwargs):
        return DataManager(data_dir=tmp_path, **kwargs)
    return factory


def test_first_start_downloads_everything(make_dm, tmp_path):
    dm = make_dm()
    assert dm.get_civ_names() == ['Britons', 'Franks']
    assert set(dm.civ_trees) == {'Britons', 'Franks'}
    assert dm.version['sha'] == 'aaa111'
    assert dm.version['patch'] == 'Update 100001'
    assert dm.version['patch_notes_url'] == 'https://www.ageofempires.com/news/x/'
    assert (tmp_path / 'current' / 'version.json').exists()
    assert not (tmp_path / '.staging').exists()


def test_restart_uses_cache_without_network(make_dm, github):
    make_dm()
    github.calls.clear()
    dm = make_dm()
    assert dm.get_civ_names() == ['Britons', 'Franks']
    assert github.calls == []


def test_no_download_when_sha_unchanged(make_dm, github):
    dm = make_dm()
    github.calls.clear()
    result = dm.refresh()
    assert not result.downloaded and not result.changed
    assert github.calls == [('api', '/repos/SiegeEngineers/aoe2techtree/commits')]


def test_new_commit_is_downloaded_and_reported(make_dm, github):
    dm = make_dm()
    github.set('bbb222', ('Britons', 'Franks', 'Danes'), 'Implement DE Update 200002')
    result = dm.refresh()
    assert result.downloaded and result.changed
    assert result.new_civs == ['Danes']
    assert result.previous_counts['civs'] == 2 and result.counts['civs'] == 3
    assert dm.version['sha'] == 'bbb222'
    assert 'Danes' in dm.get_civ_names() and 'Danes' in dm.civ_trees


def test_failed_download_keeps_old_data(make_dm, github, tmp_path):
    dm = make_dm()
    github.set('ccc333', ('Britons',))
    github.fail_raw = True
    with pytest.raises(requests.ConnectionError):
        dm.refresh()
    assert dm.version['sha'] == 'aaa111'
    assert dm.get_civ_names() == ['Britons', 'Franks']
    assert not (tmp_path / '.staging').exists()
    # still on disk for the next restart
    assert make_dm().version['sha'] == 'aaa111'


def test_broken_upstream_data_is_rejected(make_dm, github):
    dm = make_dm()
    github.set('ddd444', ('Britons',))
    github.main['data']['Unit'] = {}
    with pytest.raises(DataValidationError):
        dm.refresh()
    assert dm.version['sha'] == 'aaa111'


def test_update_check_failure_is_raised_and_recorded(make_dm, github, monkeypatch):
    dm = make_dm()

    def offline(self, path, params=None):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr(DataManager, '_api_get', offline)
    with pytest.raises(requests.RequestException):
        dm.refresh()
    assert dm.last_check_error


def test_legacy_cache_files_are_removed(make_dm, tmp_path):
    for name in ('data.json', 'strings.json', 'data.json.meta', 'tree_britons.json'):
        (tmp_path / name).write_text('{}')
    make_dm()
    assert sorted(p.name for p in tmp_path.iterdir()) == ['current']


def test_names_and_descriptions_resolve(make_dm):
    dm = make_dm()
    assert dm.get_unit_names() == ['Archer']
    assert dm.get_tech_names() == ['Loom']
    assert dm.get_building_names() == ['Barracks']
    archer = dm.get_unit_data('archer')
    assert archer['Description_Info']['strong_vs'] == ['Infantry']
    assert archer['Description_Info']['weak_vs'] == ['Skirmishers']
    assert archer['Attacks_Parsed'] == {'vs Spearmen': 3}


def test_unknown_armor_class_is_reported(make_dm, github):
    github.main['data']['Unit']['4']['Armours'].append({'Class': 999, 'Amount': 1})
    dm = make_dm()
    assert dm.unknown_armor_classes == {999}
    assert dm.get_unit_data('Archer')['Armor_Parsed']['Class 999'] == 1
