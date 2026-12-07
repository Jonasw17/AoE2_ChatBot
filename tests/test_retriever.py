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


@pytest.mark.parametrize('query,expected', [
    ('arbalester britons', ('arbalester', 'Britons')),
    ('arb brits', ('arb', 'Britons')),
    ('elite skirm brit', ('elite skirm', 'Britons')),
    ('mangudai mongol', ('mangudai', 'Mongols')),
    ('knight', ('knight', None)),
    ('teutonic knight', ('teutonic knight', None)),
    ('varangian guard', ('varangian guard', None)),
    ('magyar huszar', ('magyar huszar', None)),
])
def test_unit_civ_suffix(live_retriever, query, expected):
    assert live_retriever.split_unit_and_civ(query) == expected


def test_unit_type_techs_exist_in_trees(live_retriever):
    from manager.retriever import UNIT_TYPE_TECHS
    dm = live_retriever.data_manager
    names = sorted({tech for techs in UNIT_TYPE_TECHS.values() for tech in techs})
    seen = set()
    for civ in dm.get_civ_names():
        seen |= {t for t, ok in dm.get_civ_tech_status(civ, names).items() if ok is not None}
    assert sorted(set(names) - seen) == []


def test_unit_and_counter_embeds_render_for_every_unit(live_retriever):
    from bot.formatting import counter_embed, unit_embed
    civ = live_retriever.get_all_civs()[0]
    for name in live_retriever.get_all_units():
        for embed in (unit_embed(live_retriever.get_unit_report(name)),
                      unit_embed(live_retriever.get_unit_report(f"{name} {civ}")),
                      counter_embed(live_retriever.get_counter_report(name))):
            assert len(embed) <= 6000, name
            assert all(len(f.value) <= 1024 and f.value for f in embed.fields), name
