import pytest

from manager.retriever import BUILDING_ALIASES, CIV_ALIASES, TECH_ALIASES, UNIT_ALIASES

pytestmark = pytest.mark.network


@pytest.mark.parametrize('aliases,getter', [
    (UNIT_ALIASES, 'get_all_units'),
    (CIV_ALIASES, 'get_all_civs'),
    (TECH_ALIASES, 'get_all_techs'),
    (BUILDING_ALIASES, 'get_all_buildings'),
])
def test_alias_targets_exist(live_retriever, aliases, getter):
    names = set(getattr(live_retriever, getter)())
    assert sorted({target for target in aliases.values() if target not in names}) == []


@pytest.mark.parametrize('query,expected', [
    ('Knight', 'Knight'),
    ('knght', 'Knight'),
    ('knights', 'Knight'),
    ('archers', 'Archer'),
    ('paladni', 'Paladin'),
    ('skirms', 'Skirmisher'),
    ('e skirm', 'Elite Skirmisher'),
    ('elite skirms', 'Elite Skirmisher'),
    ('hca', 'Heavy Cavalry Archer'),
    ('teuton knight', 'Teutonic Knight'),
    ('xy', None),
])
def test_unit_matching(live_retriever, query, expected):
    assert live_retriever.fuzzy_match_unit(query) == expected


@pytest.mark.parametrize('query,expected', [
    ('briton', 'Britons'),
    ('brits', 'Britons'),
    ('mongol', 'Mongols'),
    ('byz', 'Byzantines'),
    ('zzzz', None),
])
def test_civ_matching(live_retriever, query, expected):
    assert live_retriever.fuzzy_match_civ(query) == expected


def test_tech_and_building_matching(live_retriever):
    assert live_retriever.fuzzy_match_tech('ballistic') == 'Ballistics'
    assert live_retriever.fuzzy_match_tech('fletch') == 'Fletching'
    assert live_retriever.fuzzy_match_building('tc') == 'Town Center'
    assert live_retriever.fuzzy_match_building('castle') == 'Castle'


def test_autocomplete_suggestions(live_retriever):
    assert live_retriever.suggest_units('kni')[0] == 'Knight'
    assert all(name.startswith('B') for name in live_retriever.suggest_civs('b')[:4])
    assert len(live_retriever.suggest_units('')) == 25
